"""Loopback-only cp-pdm transport tests. Never contact a deployed service."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pdm_client as pdm


STEP = b"ISO-10303-21;\nHEADER;\n"
DWG = b"AC1032-synthetic"
VERSION = {"id": 21, "size": len(DWG), "sha256": sha256(DWG).hexdigest()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def request_data(self):
        url = urlsplit(self.path)
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        query = parse_qs(url.query)
        auth = self.headers.get("Authorization")
        self.server.calls.append((self.command, url.path, query, auth, form))
        if url.path == "/api/auth/login":
            if auth or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                return 400, {}
            return 200, {"access_token": "stub.jwt.local", "token_type": "bearer"}
        if auth != "Bearer stub.jwt.local":
            return 401, {}
        if url.path == "/api/auth/me":
            return 200, {"role": "engineer"}
        if url.path == "/api/projects":
            return 200, [{"id": 11, "code": "測試"}]
        if url.path == "/api/documents":
            return 200, self.server.pages.pop(0)
        if url.path == "/api/documents/3":
            return 200, {"id": 3, "latest_released_version": VERSION}
        if url.path == "/api/documents/3/versions/21/download":
            return 200, DWG
        if url.path == "/api/documents/9/versions/44/rendition/step":
            return 200, STEP
        return 404, {}

    def do_GET(self):
        code, result = self.request_data()
        if self.server.custom:
            code, result = self.server.custom
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "/api/projects")
        if isinstance(result, bytes):
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(f"{len(result):x}\r\n".encode() + result + b"\r\n0\r\n\r\n")
        else:
            payload = json.dumps(result).encode()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    do_POST = do_GET


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.origin = "http://127.0.0.1:" + str(cls.server.server_port)
        thread = Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.calls = []
        self.server.pages = []
        self.server.custom = None
        self.client = pdm.Client(self.origin + "/api/", token="stub.jwt.local")

    def test_fixed_origin_and_tls(self):
        self.assertEqual(self.client.origin, self.origin)
        tls = pdm.Client("https://EXAMPLE.invalid:444/api")
        self.assertEqual(tls.origin, "https://example.invalid:444")
        self.assertTrue(tls._tls.check_hostname)
        self.assertEqual(tls._tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(pdm.Client("http://[::1]/").origin, "http://[::1]")
        for origin in ("http://example.invalid", "file:///local", "https://a@b",
                       "https://example.invalid/#a", "https://example.invalid?token=secret",
                       "https://example.invalid\n", "https://example.invalid/bad/path",
                       "http://127.0.0.1:0", "http://[::1]bad"):
            with self.assertRaises(ValueError):
                pdm.Client(origin)
        with self.assertRaisesRegex(ValueError, "CA"):
            pdm.Client("https://example.invalid", ca_file="/invalid/nonexistent-test-ca.pem")
        with self.assertRaises(ValueError):
            pdm.Client(self.origin, token="invalid\r\n")

    def test_login_and_read_operations(self):
        client = pdm.Client(self.origin)
        with self.assertRaises(ValueError):
            client.me()
        client.login("公司\\工程師", "a +&%")
        self.assertEqual(client.me()["role"], "engineer")
        self.assertEqual(client.projects()[0]["id"], 11)
        self.assertEqual(client.document(3)["latest_released_version"], VERSION)
        self.assertEqual(self.server.calls[0], ("POST","/api/auth/login",{},None,
                          {"username":["公司\\工程師"], "password":["a +&%"]}))
        for method, _, _, auth, form in self.server.calls[1:]:
            self.assertEqual((method,auth,form), ("GET","Bearer stub.jwt.local",{}))

    def test_pages(self):
        rows = [{"id": i+1, "doc_type":"drawing_2d", "project":{"id":11}} for i in range(202)]
        self.server.pages = [{"total":202,"items":rows[:200]}, {"total":202,"items":rows[200:]}]
        self.assertEqual(list(self.client.documents("drawing_2d", 11, "測試&A")), rows)
        query1, query2 = [call[2] for call in self.server.calls]
        self.assertEqual(query1, {"q":["測試&A"],"doc_type":["drawing_2d"],"limit":["200"],
                                  "offset":["0"],"project_id":["11"],"released_only":["true"],
                                  "include_obsolete":["false"]})
        self.assertEqual(query2["offset"], ["200"])
        self.server.pages = [{"total":0,"items":[]}]
        self.assertEqual(list(self.client.documents("model_3d", None, "")), [])

    def test_reject_inconsistent_pages_and_wrong_scope(self):
        row = dict(id=1,doc_type="model_3d",project={"id":11})
        first = dict(total=2,items=[row])
        for bad in (first,dict(total=2,items=[]),dict(total=3,items=[dict(row,id=2)]),
                    dict(total=2,items=[dict(row,id=2,project={"id":22})]),
                    dict(total=2,items=[dict(row,id=2,state="obsolete")]),
                    dict(total=2,items=[dict(row,id=2,doc_type="drawing_2d")])):
            self.server.pages = [first,bad]
            with self.assertRaises(ValueError):
                list(self.client.documents("model_3d",11,""))
        self.server.pages = [{"total":10001,"items":[]}]
        with self.assertRaisesRegex(ValueError, "一萬"):
            list(self.client.documents("model_3d",None,""))

    def test_original_and_rendition_are_separate(self):
        self.assertEqual(self.client.download(3,VERSION),DWG)
        derived = dict(VERSION,id=44,renditions=["step","stl"],size=100000000)
        self.assertEqual(self.client.download(9,derived,rendition=True),STEP)
        self.assertEqual(self.server.calls[-1][2],{"download":["true"]})
        for wrong in (dict(VERSION,sha256="0"*64),dict(VERSION,size=4),dict(VERSION,size=-1),
                      dict(VERSION,sha256=None),dict(VERSION,size=41*1024**2)):
            with self.assertRaises(ValueError):
                self.client.download(3,wrong)
        with self.assertRaises(ValueError):
            self.client.download(9,VERSION,rendition=True)
        with patch.object(pdm,"_FILE_LIMIT",8), self.assertRaisesRegex(ValueError,"40 MiB"):
            self.client.download(9,derived,rendition=True)
        self.server.custom = (200,b"not a STEP")
        with self.assertRaisesRegex(ValueError,"STEP"):
            self.client.download(9,derived,rendition=True)

    def test_never_echo_body_or_follow_redirect(self):
        for status in (302,401,403,404,429,500,200):
            self.server.calls = []
            self.server.custom = (status,b"private payload")
            with self.assertRaises(ValueError) as exc:
                self.client.me()
            self.assertNotIn("private",str(exc.exception))
            self.assertNotIn("stub.jwt",str(exc.exception))
            self.assertEqual(len(self.server.calls),1)
        with self.assertRaises(ValueError):
            self.client.document("../auth/me")
