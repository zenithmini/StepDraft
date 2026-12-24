"""Pairing and persistence regression tests against the bundled cp-pdm fixture."""
from copy import deepcopy
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import app
import learning
import pdm
from pdm_demo import DemoClient

DATA=dict(family="plate", size=[120,80,16], features={"thickness":.2},
          stats=dict(holes=7, through=5, blind=2, other=0, layers=11, dimensions=8),
          matched_extents=3, suggested=dict(height=3.5, aci=150), reference={}, warnings=[])
CHOICE=dict(aci=5, height=2.5, note="Private test", confirmed=True)


class Pairing(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,STEPDRAFT_DATA=self.tmp))
        self.client=DemoClient()
        self.portal=pdm.Portal(self.client, self.tmp)
        self.prepare=self.enterContext(patch("pdm_analysis.prepare",return_value=DATA))

    def scan(self, **query):
        return {r["base"]:r for r in self.portal.run("scan",query)["rows"]}

    def test_selects_specific_release_not_draft(self):
        with patch.object(self.client,"download",wraps=self.client.download) as download:
            found=self.scan(project_id=1)
            download.assert_not_called()
            self.assertEqual(found["MP-120"]["revision"],"01")
            self.assertEqual(found["MP-120"]["model"],"MP-120.step")
            self.assertTrue(found["DEMO-REV"]["reason"])
            self.assertTrue(found["DEMO-3D"]["can_model"])
            with self.assertRaises(ValueError):
                self.portal.run("analyze",found["DEMO-3D"])
            self.assertTrue(self.portal.run("model",found["DEMO-3D"]).startswith(b"ISO-10303-21"))
            self.portal.run("analyze", found["MP-120"])
            self.assertEqual([c.args[1]["id"] for c in download.call_args_list],[107,101,102])
            self.assertEqual(self.portal.export()["samples"],[])

    def test_exact_project_state_type_release_and_titles(self):
        edits=[dict(state="obsolete"),dict(project={"id":31,"code":"OTHER"})]
        original=self.client.document(2)
        for edit in edits:
            self.client.rows[2]=dict(original,**edit)
            self.assertTrue(self.scan()["MP-120"]["reason"])
        for edit in (dict(full_number="DIFFERENT"),dict(revision="1"),dict(watermark_state="superseded"),
                     dict(titleblock={"status":"mismatch"}),dict(titleblock={"stale":True}),
                     dict(released_at=None),dict(filename="drawing.pdf"),dict(size=0)):
            self.client.rows[2]=deepcopy(original)
            self.client.rows[2]["latest_released_version"].update(edit)
            self.assertTrue(self.scan()["MP-120"]["reason"])
        self.client.rows[2]=original
        self.client.rows[15]=dict(original,id=15)
        self.assertIn("多個",self.scan()["MP-120"]["reason"])

    def test_recheck_stale_and_reject_cross_scan(self):
        row=self.scan()["MP-120"]
        self.portal.run("analyze",row)
        self.client.rows[1]["latest_released_version"]["id"]+=20
        with self.assertRaisesRegex(ValueError,"變動"):
            self.portal.run("approve",dict(row,**CHOICE))
        with self.assertRaisesRegex(ValueError,"變動"):
            self.portal.run("model",row)
        self.assertEqual(self.portal.export()["samples"],[])
        self.scan()
        with self.assertRaises(ValueError):
            self.portal.run("analyze",row)

    def test_approve_dedup_revision_and_rollback(self):
        row=self.scan()["MP-120"]
        payload=dict(row,**CHOICE)
        with self.assertRaises(ValueError):
            self.portal.run("approve",payload)
        self.portal.run("analyze",row)
        with self.assertRaises(ValueError):
            self.portal.run("approve",dict(payload,confirmed=False))
        payload["family"]="shaft"
        self.portal.run("approve",payload)
        self.assertEqual(learning.profile("plate"),dict(height=2.5,aci=5))
        self.assertEqual(learning.profile("shaft"),learning.DEFAULT)
        with self.assertRaises(ValueError):
            self.portal.run("approve",payload)
        record=self.portal.run("export",{})["samples"][0]
        for private in ["MP-120","Private test","120, 80","filename","sha256","released_at"]:
            self.assertNotIn(private,json.dumps(record))
        self.assertTrue(self.scan()["MP-120"]["saved"])
        self.scan(q="CB-240")
        self.assertFalse(self.portal.export()["samples"])
        for i in (1,2):
            self.client.rows[i]["latest_released_version"].update(id=i+200,revision="02",full_number="MP-12002")
        latest=self.scan()["MP-120"]
        self.assertTrue(latest["older"])
        self.assertFalse(self.portal.export()["samples"])
        self.portal.run("analyze",latest)
        with self.assertRaises(ValueError):
            self.portal.run("approve",dict(latest,**CHOICE))
        self.portal.run("approve",dict(latest,**CHOICE,replace=True))
        records=learning.update("list",dict(family="plate"))["records"]
        self.assertEqual(len(records),1)
        learning.update("remove",dict(family="plate",id=records[0]["id"]))
        self.assertEqual(self.portal.export()["samples"],[])
        self.assertEqual(learning.profile("plate"),learning.DEFAULT)

    def test_identical_files_do_not_double_vote(self):
        for i in (1,2):
            doc=self.client.document(i)
            doc.update(id=10+i,base_number="AA-42")
            doc["latest_released_version"].update(full_number="AA-4201")
            self.client.rows[10+i]=doc
            self.client.files[10+i]=self.client.files[i]
        rows=self.scan()
        for key in ("MP-120","AA-42"):
            self.portal.run("analyze",rows[key])
        self.portal.run("approve",dict(rows["MP-120"],**CHOICE))
        with self.assertRaisesRegex(ValueError,"內容已核准"):
            self.portal.run("approve",dict(rows["AA-42"],**CHOICE))

    def test_role_and_rendition_changes(self):
        v=self.client.rows[1]["latest_released_version"]
        v["filename"]="plate.sldasm"
        self.assertFalse(self.scan()["MP-120"]["can_model"])
        v["filename"]="plate.sldprt"
        self.assertIn("衍生",self.scan()["MP-120"]["reason"])
        v["renditions"]=["step"]
        row=self.scan()["MP-120"]
        self.assertFalse(row["reason"])
        with patch.object(self.client,"me",return_value=dict(role="viewer")):
            for action in ["analyze","export","model","approve"]:
                with self.assertRaisesRegex(ValueError,"權限"):
                    self.portal.run(action,row)
        with patch.object(self.client,"download",side_effect=[b"A",b"D",b"B"]) as dl:
            self.portal.run("analyze",row)
            self.assertTrue(dl.call_args_list[0].kwargs["rendition"])
            with self.assertRaisesRegex(ValueError,"衍生檔已更新"):
                self.portal.run("approve",dict(row,**CHOICE))

    def test_local_session_and_no_foreign_origin(self):
        srv=app.ThreadingHTTPServer(("127.0.0.1",0),app.Service)
        self.addCleanup(srv.server_close)
        srv.portal=self.portal
        thr=threading.Thread(target=srv.serve_forever,daemon=True)
        thr.start()
        self.addCleanup(srv.shutdown)
        url=f"http://127.0.0.1:{srv.server_port}"
        # Safari uses the page's referrer policy to compute Origin on local
        # same-origin mode POSTs. Never work around a null origin by trusting it.
        for path in ("/", "/index.html"):
            with self.subTest(path=path):
                conn=HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
                try:
                    conn.request("GET",path)
                    response=conn.getresponse()
                    self.assertEqual(response.status,200)
                    self.assertEqual(response.getheader("Referrer-Policy"),"same-origin")
                    self.assertNotIn(self.portal.session.encode(),response.read())
                finally:
                    conn.close()
        for origin,secret,code in ((url,"",403),("https://foreign.invalid",self.portal.session,403),
                                    ("null",self.portal.session,403),
                                    (url,self.portal.session,200)):
            conn=HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
            conn.request("POST","/ai/pdm/info",b"{}",{"Origin":origin,"X-StepDraft":"local","X-PDM-Session":secret,
                                                       "Sec-Fetch-Site":"same-origin","Sec-Fetch-Mode":"same-origin"})
            response=conn.getresponse()
            body=response.read()
            self.assertNotIn(self.portal.session.encode(),body)
            self.assertEqual(response.status,code)
            conn.close()
