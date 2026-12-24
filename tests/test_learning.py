"""Local examples, native CAD exports and the confirmed text boundary."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
import unittest
from unittest.mock import patch

import ezdxf
import app
import cloud
import learning
import pdm
from convert import convert
from dwg import available

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "MP-120.step"
STATS = dict(holes=7, through=5, blind=2, other=0, layers=11, dimensions=8, name="PRIVATE")
APPROVED = dict(family="plate", note="核對孔深", height=2.5, aci=3, stats=STATS)


class Records(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA=self.directory))

    def test_latest_tie_most_common_and_remove(self):
        save = lambda **kw: learning.update("save", dict(APPROVED, **kw))
        first = save()
        self.assertNotIn("PRIVATE", json.dumps(first))
        self.assertIn("孔位 7", first["records"][0]["example"])
        self.assertEqual(learning.profile("shaft"), learning.DEFAULT)
        latest = save(aci=7)
        self.assertEqual(latest["style"]["aci"], 7)
        third = save()
        self.assertEqual(third["votes"], 2)
        self.assertEqual(third["style"]["aci"], 3)
        notes = save(aci=None, height=None)
        self.assertEqual(notes["total"], 3)
        self.assertEqual(len(notes["records"]), 4)
        rowid = third["records"][0]["id"]
        with self.assertRaises(ValueError):
            learning.update("remove", {"family":"block", "id":rowid})
        result = learning.update("remove", {"family":"plate", "id":rowid})
        self.assertEqual(result["style"]["aci"], 7)
        database = Path(self.directory) / "examples.sqlite3"
        self.assertTrue(database.is_file())
        # Windows uses ACLs inherited from the per-user data directory.
        if os.name == "posix":
            self.assertEqual(database.stat().st_mode & 0o777, 0o600)

    def test_no_unapproved_values(self):
        for kw in (dict(height=6),dict(aci=True),dict(aci=0),dict(note="x"*601),
                   dict(stats={"holes":"Secret"}),dict(family="unknown")):
            with self.assertRaises(ValueError):
                learning.update("save", dict(APPROVED, **kw))
        self.assertEqual(learning.profile("plate"), learning.DEFAULT)

    def test_geometry_unchanged(self):
        learning.update("save", APPROVED)
        out = Path(self.directory)/"drawing"
        meta=convert(SAMPLE, out, use_library=True)
        self.assertEqual(meta['dwg_verified'],available())
        self.assertEqual(meta["layers"]["DIM"]["aci"],3)
        self.assertNotIn("核對孔深",(out/"MP-120.json").read_text(encoding="utf-8"))
        doc=ezdxf.readfile(out/"MP-120.dxf")
        self.assertEqual(doc.layers.get("DIM").dxf.color,3)
        self.assertEqual(doc.dimstyles.get("JIS-MM").dxf.dimtxt,2.5)
        self.assertEqual([round(e.get_measurement(),4) for e in doc.modelspace().query("DIMENSION")],
                         [120,80,16,96,12,56,12,8])
        self.assertFalse(doc.audit().has_errors)


class Boundary(unittest.TestCase):
    def setUp(self):
        self.server = app.ThreadingHTTPServer(("127.0.0.1",0),app.Service)
        self.server.portal = pdm.Portal(directory=self.enterContext(TemporaryDirectory()))
        self.server.review = cloud.Review()
        self.server.sample = None
        self.port=self.server.server_port
        self.origin="http://127.0.0.1:"+str(self.port)
        self.thread = Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.enterContext(patch.object(cloud.cli_review,"auth_status",return_value="signed_in"))
        self.addCleanup(self.server.review.close)
        self.server.review.auth("status", {})
        for _ in range(100):
            if len(self.server.review.status()["methods"]) == 2:
                break
            sleep(0.01)
        self.assertEqual(self.server.review.status()["methods"], ["codex", "grok"])

    def send(self, data, route="/ai/review", **kw):
        client=HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            headers={"Origin":self.origin,"X-StepDraft":"local","X-PDM-Session":self.server.portal.session,
                     "Content-Type":"application/json",**kw}
            client.request("POST",route,json.dumps(data).encode(),headers)
            response=client.getresponse()
            return response.status,json.loads(response.read())
        finally:
            client.close()

    def test_duet_same_origin_and_session_required(self):
        with patch.object(cloud.cli_review, "ask") as ask:
            data = dict(grades={"LINES": "==+"}, rounds=1)
            route = "/ai/duet/preview"
            for headers in ({"Origin": "null"}, {"X-PDM-Session": "wrong"},
                            {"X-StepDraft": ""}, {"Sec-Fetch-Site": "cross-site"}):
                self.assertEqual(self.send(data, route, **headers)[0], 403)
            self.assertEqual(self.send(data, route+"?extra=1")[0], 400)
            status, preview = self.send(data, route)
            self.assertEqual(status, 200)
            body = dict(id=preview["id"], ticket=preview["ticket"], confirmed=[True, True])
            self.assertEqual(self.send(body, "/ai/duet/next", **{"Origin": "null"})[0], 403)
            ask.assert_not_called()
            ask.return_value = "STOP"
            self.assertEqual(self.send(body, "/ai/duet/next"), (200, dict(done=True, code="STOP")))
            self.assertEqual(ask.call_args.args, ("grok", preview["groups"][0][0]))

    def preview(self, provider):
        status, result = self.send(dict(provider=provider,topic="views",format="rules"),"/ai/review/preview")
        self.assertEqual(status,200)
        self.assertEqual(result["prompt"],cloud.teaching_question("views","rules"))
        return dict(provider=provider,ticket=result["ticket"],confirmed=True)

    def test_require_consent_and_same_origin(self):
        with patch.object(cloud.cli_review,"ask",return_value="回覆") as ask:
            body = self.preview("codex")
            for kw in [{"Origin":"https://different.test"}, {"X-StepDraft":""},
                       {"Host":"other.test"}, {"Sec-Fetch-Site":"cross-site"},{"X-PDM-Session":""}]:
                self.assertEqual(self.send(body,**kw)[0],403)
            self.assertEqual(self.send(body,**{"Content-Type":"text/plain"})[0],400)
            for k in (dict(confirmed=False),dict(prompt="工件資料"),dict(name="part.step"),
                      dict(preview="private"),dict(confirmed="yes"),dict(ticket=[])):
                self.assertEqual(self.send(dict(body,**k))[0],422)
            ask.assert_not_called()
            self.assertEqual(self.send(body),(200,{"answer":"回覆"}))
            self.assertEqual(self.send(body)[0],422)
            ask.assert_called_once_with("codex",cloud.teaching_question("views","rules"))

    def test_no_free_text_wrong_service_replay_or_expired_approval(self):
        with patch.object(cloud.cli_review,"ask") as ask:
            for k in (dict(note="private"),dict(format="a.dwg"),dict(topic="H01"),dict(topic=[])):
                data = dict(provider="grok",topic="views",format="rules")
                data.update(k)
                self.assertEqual(self.send(data,"/ai/review/preview")[0],422)
            self.assertEqual(self.send(dict(provider="grok",confirmed=True,prompt="private"))[0],422)
            body = self.preview("grok")
            self.assertEqual(self.send(dict(body, provider="codex"))[0],422)
            self.assertEqual(self.send(body)[0],422)
            with patch.object(cloud,"monotonic",return_value=10):
                body = self.preview("grok")
            with patch.object(cloud,"monotonic",return_value=310):
                self.assertEqual(self.send(body)[0],422)
            body = self.preview("grok")
            self.server.review.auth("refresh", dict(provider="grok"))
            self.assertEqual(self.send(body)[0],422)
            ask.assert_not_called()

    def test_review_failure_burns_ticket(self):
        with patch.object(cloud.cli_review,"ask",side_effect=TimeoutError) as ask:
            body = self.preview("grok")
            self.assertEqual(self.send(body)[0],422)
            self.assertEqual(self.send(body)[0],422)
            ask.assert_called_once_with("grok",cloud.teaching_question("views","rules"))

    def test_api_methods_no_credentials_or_tools_in_body(self):
        for provider,host in (("xai","api.grok.com"),("openai","api.openai.com")):
            self.server.review.extra=(provider,("company-model","mock-token"))
            with patch.object(cloud,"HTTPSConnection") as connect:
                conn=connect.return_value
                res=conn.getresponse.return_value
                res.status=200
                res.read.return_value=json.dumps(dict(status="completed",output=[
                    dict(type="message",content=[dict(type="output_text",text="answer")])])).encode()
                body=self.preview(provider)
                self.assertEqual(self.send(body),(200,{"answer":"answer"}))
                self.assertNotIn("mock-token",str(self.server.review.status()))
                self.assertEqual(connect.call_args.args[0],host)
                method,path,payload,headers=conn.request.call_args.args
                self.assertEqual((method,path),("POST","/v1/responses"))
                self.assertEqual(headers["Authorization"],"Bearer mock-token")
                self.assertEqual(json.loads(payload),dict(input=cloud.teaching_question("views","rules"),model="company-model",
                                                           store=False,max_output_tokens=1500))
                res.status=307
                res.read.return_value=b"mock-token"
                code,info=self.send(self.preview(provider))
                self.assertEqual(code,422)
                self.assertNotIn("mock-token",str(info))
                self.assertEqual(conn.request.call_count,2)

    def test_openbot_route(self):
        args=("http://127.0.0.1:28418/mcp","dummy-token","agent-demo")
        self.server.review.extra=("openbot",args)
        with patch.object(cloud.openbot_mcp,"ask",return_value="ok") as ask:
            self.assertEqual(self.send(self.preview("openbot")),
                             (200,{"answer":"ok"}))
            ask.assert_called_once_with(*args,cloud.teaching_question("views","rules"))
