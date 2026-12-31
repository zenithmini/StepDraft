"""End-to-end HTTP boundary between the desktop process and CAD workers."""
import base64
from hashlib import sha256
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import app
import pdm
from machining import session, store


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "machining"


class ReviewSession(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA=directory, STEPDRAFT_DWG_AUTO="0"))
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Service)
        self.server.portal = pdm.Portal(directory=directory)
        self.port = self.server.server_port
        self.headers = {"Origin": f"http://127.0.0.1:{self.port}", "X-StepDraft": "local",
                        "X-PDM-Session": self.server.portal.session, "Content-Type": "application/json"}
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, *, expected=200, **headers):
        client = HTTPConnection("127.0.0.1", self.port, timeout=180)
        try:
            if data is None:
                client.request("GET", path)
            else:
                if not isinstance(data, bytes):
                    data = json.dumps(data).encode()
                client.request("POST", path, data, {**self.headers, **headers})
            response = client.getresponse()
            body = response.read()
            self.assertEqual(response.status, expected, body[:200])
            if response.headers.get_content_type() == "application/json":
                return json.loads(body)
            return body
        finally:
            client.close()

    def test_local_only_and_allowlisted_assets(self):
        self.assertIn(b"openReview", self.request("/machining/workbench.js"))
        self.assertIn(b"SoftwareRenderer", self.request("/machining/software.js"))
        self.request("/machining/software.test.js", expected=404)
        for name in ("session.py", "ui/package.json", "../app.py"):
            self.request("/machining/" + name, expected=404)
        route = "/ai/machining/update?ticket=wrong"
        for headers in ({"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"},
                        {"X-PDM-Session": ""}, {"X-StepDraft": ""}):
            self.request(route, {}, expected=403, **headers)
        self.request(route, {}, expected=400, **{"Content-Type": "text/plain"})
        self.request(route, {}, expected=422)
        self.server.portal = None
        self.request(route, {}, expected=403)

    def test_demo_is_read_only_and_cache_is_bounded(self):
        tickets = []
        for i in range(7):
            raw = dict(meshes=[i], min=[0]*3, max=[1]*3, features=[], warnings=[])
            info = dict(raw=raw, demo=True, key="0"*64, name="fixture", revision=0)
            data = session.register(self.server, dict(_review=info, machining={}))
            self.assertNotIn("_review", data)
            self.assertEqual(data["machining"]["meshes"], [i])
            self.assertNotIn("meshes", raw)
            tickets.append(data["machining"]["ticket"])
        self.request("/ai/machining/state?ticket=" + tickets[0], {}, expected=422)
        self.request("/ai/machining/update?ticket=" + tickets[-1],
                     dict(revision=0, approved=True, clear=True), expected=422)
        self.assertEqual(len(self.server.machining_jobs), 6)

    def test_worker_reference_approval_and_revision(self):
        source = (EXAMPLES / "sample.step").read_bytes()
        url = f"/ai/frame?name=part.step&mode=standard&size={len(source)}&review=part"
        data = self.request(url, source + b"-", **{"Content-Type": "application/octet-stream"})
        review = data["machining"]
        self.assertEqual(data["size"], [120, 80, 18])
        self.assertEqual(review["counts"], {"unknown": 28})
        self.assertTrue(review["meshes"])
        self.assertEqual(sum(bool(f.get("drawing_id")) for f in review["features"]), 7)
        self.assertNotIn("_review", data)
        payload = base64.b64decode(data["files"]["zip"].split(",", 1)[1])
        with ZipFile(io.BytesIO(payload)) as archive:
            self.assertIn("part.machining.csv", archive.namelist())
            self.assertNotIn("review.json", archive.namelist())
            report = json.loads(archive.read("part.json"))
            for field in ("ticket", "meshes", "rules", "revision"):
                self.assertNotIn(field, report["machining"])
        route = "/ai/machining/{}?ticket=" + review["ticket"]
        rows = self.request(route.format("reference") + "&name=legend.csv",
                            (EXAMPLES / "legend.csv").read_bytes())
        self.assertEqual(len(rows), 5)
        state = self.request(route.format("state"), {})
        self.assertEqual(state["state"]["rules"], [])
        update = dict(approved=True, revision=0, add=rows)
        self.request(route.format("update"), dict(update, approved=False), expected=422)
        self.request(route.format("update"), dict(update, edits={"X9": {}}), expected=422)
        result = self.request(route.format("update"), update)
        self.assertEqual(result["state"]["revision"], 1)
        self.assertTrue(all("model_key" not in rule for rule in result["state"]["rules"]))
        self.assertEqual(sum(f["process"] == "grind" for f in result["features"]), 1)
        self.assertTrue(result["csv"].startswith("data:text/csv;base64,"))
        self.request(route.format("update"), update, expected=422)
        self.assertEqual(len(store.load(sha256(source).hexdigest())["rules"]), 5)

    def test_visual_review_sends_only_approved_renders_and_repairs_short_offsets(self):
        # Exercise both real CAD subprocesses. The two network calls are mocks.
        import cadquery as cq
        import cli_review
        import cloud

        review = self.server.review = cloud.Review()
        self.addCleanup(review.close)
        review.accounts._state = {p: ("signed_in", "") for p in ("codex", "grok")}
        with TemporaryDirectory() as folder:
            path = Path(folder)/"part.step"
            blank = cq.Workplane("XY").box(120,80,18,centered=(False,False,False))
            cut = cq.Workplane("XY",origin=(1,2,14)).box(52,40,6,centered=(False,False,False))
            blank.cut(cut).val().exportStep(str(path))
            source = path.read_bytes()
        url = f"/ai/frame?name=private.step&mode=standard&size={len(source)}&orientation=original&review=part"
        headers = {"Content-Type":"application/octet-stream"}
        base = self.request(url, source+b"-", **headers)
        route = "/ai/inspect/"
        query = {"source": base["machining"]["ticket"]}
        self.request(route+"preview", query, expected=403, **{"Origin":"null"})
        self.request(route+"preview", query, expected=403, **{"X-PDM-Session":"invalid"})
        preview = self.request(route+"preview", query)
        self.assertNotIn("private.step", preview["prompt"])
        self.assertEqual(len([r for r in preview["findings"] if r["target"] == "P01"]), 2)
        approved = dict(id=preview["id"], ticket=preview["ticket"], confirmed=True, redraw=True)

        def answer(provider, prompt, *, images=()):
            if provider == "codex":
                self.assertEqual(prompt, preview["prompt"])
                self.assertEqual(len(images), 3)
                self.assertTrue(all(cli_review._render_png(p) for p in images))
                self.assertEqual(images, tuple(base64.b64decode(s.split(",")[1]) for s in preview["images"]))
                return '{"decision":"REDRAW","findings":[{"kind":"DIM","target":"P01","detail":"定位漏標"}]}'
            self.assertEqual(provider, "grok")
            self.assertFalse(images)
            self.assertIn("P01", prompt)
            self.assertNotIn("定位漏標", prompt)
            return '{"layout":"BASE","actions":["DIM"]}'

        with patch("cli_review.auth_status", return_value="signed_in"), patch("cli_review.ask", side_effect=answer) as ask:
            check = self.request(route+"check", approved)
            plan = self.request(route+"plan", dict(id=preview["id"], ticket=check["ticket"]))
            self.request(route+"check", approved, expected=422)
            self.assertEqual(ask.call_count, 2)
        headers["X-StepDraft-Plan"] = preview["id"]+"."+plan["ticket"]
        updated = self.request(url, source+b"-", **headers)
        self.request(url, source+b"-", expected=422, **headers)
        self.assertNotEqual(base["files"]["dxf"], updated["files"]["dxf"])
        self.assertFalse(any(f["target"]=="P01" for f in updated["redraw"]["findings"]))
        payload = base64.b64decode(updated["files"]["zip"].split(",")[1])
        with ZipFile(io.BytesIO(payload)) as files:
            self.assertFalse(any(name.endswith(".png") or name in ("plan.json","audit.json") for name in files.namelist()))
            report = json.loads(files.read("private.json"))
            self.assertEqual(len(report["recovered_dimensions"]), 2)
            self.assertNotIn("定位漏標", str(report))
            self.assertTrue(all(r["placed"] for r in report["dimension_plan"] if r["kind"].startswith("pocket_")))

    def test_pdf_preferences_follow_the_approved_visual_redraw(self):
        import cli_review
        import cloud
        import pymupdf

        review = self.server.review = cloud.Review()
        self.addCleanup(review.close)
        review.accounts._state = {p: ("signed_in", "") for p in ("codex", "grok")}
        with pymupdf.open() as doc:
            page = doc.new_page()
            for i, text in enumerate(("孔數用乘號", "尺寸界線間隙 0.85 mm", "私人備註 ABC987")):
                page.add_text_annot((80, 120+i*40), text)
            pdf = doc.tobytes()
        route = "/ai/preferences/"
        headers = {"Content-Type": "application/pdf"}
        self.request(route+"import", pdf, expected=403, **headers, **{"X-PDM-Session": "invalid"})
        self.request(route+"import?path=ignored", pdf, expected=400, **headers)
        self.request(route+"list", {"rules": {"gap": 1}}, expected=422)
        state = self.request(route+"import", pdf, **headers)
        self.assertEqual(len(state["rules"]), 2)
        self.assertNotIn("ABC987", str(state))
        self.assertFalse(self.request(route+"import", pdf, **headers)["changed"])
        source = (EXAMPLES/"sample.step").read_bytes()
        url = f"/ai/frame?name=hidden.step&mode=standard&size={len(source)}&review=demo"
        binary = {"Content-Type":"application/octet-stream"}
        base = self.request(url, source+b"-", **binary)
        self.assertEqual(base["preference_version"], state["version"])
        self.assertEqual(base["preference_count"], 2)
        flow = "/ai/inspect/"
        preview = self.request(flow+"preview", {"source": base["machining"]["ticket"]})
        for prompt in (preview["prompt"], preview["grok"]):
            self.assertIn("乘號", prompt)
            self.assertIn("0.85 mm", prompt)
            self.assertNotIn("ABC987", prompt)
            self.assertNotIn("hidden.step", prompt)
        def answer(provider, prompt, *, images=()):
            if provider == "codex":
                self.assertEqual(prompt, preview["prompt"])
                return '{"decision":"REDRAW","findings":[{"kind":"DIM","target":"P01","detail":"核對尺寸"}]}'
            self.assertEqual(provider, "grok")
            self.assertIn("乘號", prompt)
            self.assertIn("0.85 mm", prompt)
            self.assertNotIn("ABC987", prompt)
            return '{"layout":"LINES","actions":["DIM"]}'
        key = preview["id"]
        with patch("cli_review.auth_status", return_value="signed_in"), patch("cli_review.ask", side_effect=answer):
            check = self.request(flow+"check", dict(id=key, ticket=preview["ticket"], confirmed=True, redraw=True))
            plan = self.request(flow+"plan", dict(id=key, ticket=check["ticket"]))
        binary["X-StepDraft-Plan"] = key+"."+plan["ticket"]
        updated = self.request(url+"&layout=LINES", source+b"-", **binary)
        archive = base64.b64decode(updated["files"]["zip"].split(",")[1])
        with ZipFile(io.BytesIO(archive)) as files:
            report = json.loads(files.read("hidden.json"))
            self.assertEqual(report["dimension_preferences"], {"separator":"×","gap":.85})
            self.assertEqual(report["preference_checks"], {"applied":["gap","separator"], "review":[]})
            self.assertNotIn("ABC987", str(report))
            self.assertTrue(any("×" in x["text"] for x in report["callouts"]))
        self.request(route+"remove", dict(id=state["imports"][0]["id"]))
        self.request(flow+"preview", {"source": updated["machining"]["ticket"]}, expected=422)
