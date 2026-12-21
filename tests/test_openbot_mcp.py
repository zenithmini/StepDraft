"""Exercise the OpenBot protocol against loopback only. No subscription required."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import time
import unittest
from unittest.mock import patch

import openbot_mcp as mcp


TOKEN = "A" * 43
AGENT = "agent-example"
PROMPT = "請檢查圖層。"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body=b"", kind="application/json", **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_POST(self):
        packet = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers, packet))
        mode = self.server.mode
        if mode == "redirect":
            return self.send(307, Location="/other")
        if mode == "denied":
            return self.send(403, TOKEN.encode())
        if mode == "too_large":
            return self.send(200, b" " * (mcp._LIMIT + 1))
        if mode == "timeout":
            time.sleep(0.4)
        if packet["method"] == "notifications/initialized":
            return self.send(202)
        response = {"jsonrpc": "2.0", "id": packet["id"]}
        extra = {}
        if packet["method"] == "initialize":
            response["result"] = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}}
            extra["Mcp-Session-Id"] = "test-session"
        elif packet["params"]["name"] == "start_task":
            response["result"] = {"structuredContent": {"receipt": "sample", "state": "queued"}}
            if mode == "unknown":
                response["result"] = {"isError": True, "content": [{"type": "text", "text": TOKEN}]}
        else:
            state = "completed" if mode in ("ok", "sse") else mode
            if mode == "sse" and len(self.server.calls) == 4:
                state = "running"
            response["result"] = {"structuredContent": {
                "receipt": "sample", "state": state, "answer": "  已完成  " if mode != "echo" else TOKEN,
            }}
            if mode == "sse":
                data = b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                return self.send(200, data + b"data: " + json.dumps(response).encode() + b"\n\n",
                                 "text/event-stream")
        self.send(200, json.dumps(response).encode(), **extra)


class OpenBotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.url = "http://127.0.0.1:%d/mcp" % cls.server.server_port
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def invoke(self, mode):
        self.server.mode = mode
        self.server.calls = []
        return mcp.ask(self.url, TOKEN, AGENT, PROMPT)

    def test_protocol_and_exact_task(self):
        for mode in ("ok", "sse"):
            with self.subTest(mode=mode):
                self.assertEqual(self.invoke(mode), "已完成")
                calls = self.server.calls
                self.assertEqual([p["method"] for _, _, p in calls[:2]],
                                 ["initialize", "notifications/initialized"])
                self.assertNotIn("id", calls[1][2])
                for i, (path, headers, packet) in enumerate(calls):
                    self.assertEqual(path, "/mcp")
                    self.assertNotIn("Origin", headers)
                    self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
                    self.assertNotIn(TOKEN, json.dumps(packet))
                    if i:
                        self.assertEqual(headers["Mcp-Session-Id"], "test-session")
                        self.assertEqual(headers["MCP-Protocol-Version"], "2025-11-25")
                start = calls[2][2]["params"]
                self.assertEqual(start["name"], "start_task")
                args = start["arguments"]
                self.assertEqual(set(args), {"agentId", "text", "requestId"})
                self.assertEqual((args["agentId"], args["text"]), (AGENT, PROMPT))
                self.assertTrue(args["requestId"])
                self.assertEqual(len(calls), 5 if mode == "sse" else 4)
                for _, _, packet in calls[3:]:
                    self.assertEqual(packet["params"]["name"], "wait_for_task")
                    self.assertEqual(packet["params"]["arguments"], {"receipt": "sample", "seconds": 20})

    def test_errors_sanitized_without_duplicate_starts(self):
        for mode in ("unknown", "waiting_for_person", "failed", "denied", "redirect", "too_large"):
            with self.subTest(mode=mode), self.assertRaises(ValueError) as caught:
                self.invoke(mode)
            self.assertNotIn(TOKEN, str(caught.exception))
            self.assertNotIn(PROMPT, str(caught.exception))
            count = sum(p["params"].get("name") == "start_task" for _, _, p in self.server.calls)
            self.assertLessEqual(count, 1)
            if mode == "redirect":
                self.assertEqual(len(self.server.calls), 1)

    def test_reject_unsafe_endpoints_before_connecting(self):
        for url in ("http://ai.example/mcp", "http://127.1/mcp", "http://localhost.evil/mcp",
                    "http://127.0.0.1@evil.example/mcp", self.url + "?secret", self.url + "#123",
                    "file:///mcp", "https://user:pass@ai.example/mcp", self.url + "\r\n"):
            with self.subTest(url=url), self.assertRaises(ValueError), patch("socket.create_connection") as conn:
                try:
                    mcp.ask(url, TOKEN, AGENT, PROMPT)
                finally:
                    conn.assert_not_called()

    def test_timeout(self):
        with patch.object(mcp, "_TIMEOUT", 0.05), self.assertRaisesRegex(ValueError, "仍在執行"):
            self.invoke("timeout")
