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

    def send(self, data, **kw):
        client=HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            headers={"Origin":self.origin,"X-StepDraft":"local",**kw}
            client.request("POST","/ai/review",json.dumps(data).encode(),headers)
            response=client.getresponse()
            return response.status,json.loads(response.read())
        finally:
            client.close()

    def test_require_consent_and_same_origin(self):
        body=dict(provider="codex",prompt="核准摘要",confirmed=True,
                  name="secret.step",preview="not sent")
        with patch.object(cloud.cli_review,"ask",return_value="回覆") as ask:
            for kw in [{"Origin":"https://different.test"}, {"X-StepDraft":""},
                       {"Host":"other.test"}, {"Sec-Fetch-Site":"cross-site"}]:
                self.assertEqual(self.send(body,**kw)[0],403)
            for k in (dict(confirmed=False),dict(prompt=""),dict(provider="manual"),
                      dict(prompt="x"*5001),dict(confirmed="yes")):
                self.assertEqual(self.send(dict(body,**k))[0],422)
            ask.assert_not_called()
            self.assertEqual(self.send(body),(200,{"answer":"回覆"}))
            ask.assert_called_once_with("codex","核准摘要")

    def test_api_methods_no_credentials_or_tools_in_body(self):
        for provider,host in (("xai","api.grok.com"),("openai","api.openai.com")):
            self.server.review.extra=(provider,("company-model","mock-token"))
            with patch.object(cloud,"HTTPSConnection") as connect:
                conn=connect.return_value
                res=conn.getresponse.return_value
                res.status=200
                res.read.return_value=json.dumps(dict(status="completed",output=[
                    dict(type="message",content=[dict(type="output_text",text="answer")])])).encode()
                body=dict(provider=provider,prompt="test",confirmed=True)
                self.assertEqual(self.send(body),(200,{"answer":"answer"}))
                self.assertNotIn("mock-token",str(self.server.review.status()))
                self.assertEqual(connect.call_args.args[0],host)
                method,path,payload,headers=conn.request.call_args.args
                self.assertEqual((method,path),("POST","/v1/responses"))
                self.assertEqual(headers["Authorization"],"Bearer mock-token")
                self.assertEqual(json.loads(payload),dict(input="test",model="company-model",
                                                           store=False,max_output_tokens=1500))
                res.status=307
                res.read.return_value=b"mock-token"
                code,info=self.send(body)
                self.assertEqual(code,422)
                self.assertNotIn("mock-token",str(info))
                self.assertEqual(conn.request.call_count,2)

    def test_openbot_route(self):
        args=("http://127.0.0.1:28418/mcp","dummy-token","agent-demo")
        self.server.review.extra=("openbot",args)
        with patch.object(cloud.openbot_mcp,"ask",return_value="ok") as ask:
            self.assertEqual(self.send(dict(provider="openbot",prompt="test",confirmed=True)),
                             (200,{"answer":"ok"}))
            ask.assert_called_once_with(*args,"test")
