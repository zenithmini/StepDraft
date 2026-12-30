"""Offline coverage of confirmed actions and vendor status parsing. No real logins."""
from http.client import HTTPConnection
import json
import os
import sys
import tempfile
from pathlib import Path
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

from accounts import PENDING, TEST_PROMPT
import app
import cli_review as cli
import cloud
import pdm


class VendorCommands(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cli, "_find", side_effect=lambda p: p + ".exe"))
        self.enterContext(patch.object(cli, "_environment", return_value={}))
        self.run = self.enterContext(patch.object(cli, "_invoke"))

    def test_codex_requires_chatgpt(self):
        for output, expected in (
            ((1, b"", b"Not logged in\r\n"), "signed_out"),
            ((0, b"", b"Logged in using ChatGPT\n"), "signed_in"),
            ((0, b"Logged in using ChatGPT\n", b""), "signed_in"),
            ((0, b"", b"Logged in using an API key - private"), "unknown"),
            ((1, b"Logged in using ChatGPT", b""), "unknown"),
            ((0, b"", b""), "unknown"),
        ):
            self.run.return_value = output
            self.assertEqual(cli.auth_status("codex"), expected)
            self.assertEqual(self.run.call_args.args[0], ["codex.exe", "login", "status"])

    def test_grok_does_not_treat_successful_exit_as_login(self):
        help_result = (0, b"Grok Build TUI\n  whoami   Show account", b"")
        for text, expected in (
            (b'{"isAuthenticated":false}', "signed_out"),
            (b'{"isAuthenticated":true,"message":"private"}', "signed_in"),
            (b'{"isAuthenticated":"false"}', "unknown"),
            (b'{"isAuthenticated":1}', "unknown"),
            (b'{}', "unknown"), (b'private', "unknown"),
        ):
            self.run.side_effect = (help_result, (0, text, b""))
            self.assertEqual(cli.auth_status("grok"), expected)
            self.assertEqual(self.run.call_args.args[0],
                             ["grok.exe", "--no-auto-update", "whoami", "--format", "json"])

    def test_unsupported_grok_never_gets_a_prompt_or_signin(self):
        self.run.return_value = (0, b"Legacy client", b"")
        for fn in (cli.auth_status, cli.login, cli.logout):
            with self.assertRaisesRegex(ValueError, "Grok Build"):
                fn("grok")
        self.assertEqual(self.run.call_count, 3)
        for call in self.run.call_args_list:
            self.assertEqual(call.args[0], ["grok.exe", "--no-auto-update", "--help"])

    def test_browser_login_and_logout_flags(self):
        self.run.return_value = (0, b"Grok Build TUI\n  whoami  Show account", b"")
        for provider, prefix, flags in (
            ("grok", ["grok.exe", "--no-auto-update"], ["--oauth"]),
            ("codex", ["codex.exe"], ["-c", 'forced_login_method="chatgpt"']),
        ):
            cli.login(provider)
            self.assertEqual(self.run.call_args.args[0], [*prefix, "login", *flags])
            cli.logout(provider)
            self.assertEqual(self.run.call_args.args[0], [*prefix, "logout"])



class NativeProcessTests(unittest.TestCase):
    def test_browser_wait_can_be_cancelled(self):
        cancel = Event()
        cancel.set()
        with self.assertRaisesRegex(ValueError, "取消"):
            cli._invoke([sys.executable, "-c", "import time; time.sleep(30)"], os.environ.copy(),
                     timeout=10, cancel=cancel)

    def test_platform_round_trip_with_local_stub(self):
        # Run a native child process on Windows and macOS, without calling a shell,
        # starting a browser, or probing any installed tools and credentials.
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(cli, "_find", return_value=sys.executable))
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="test", XAI_API_KEY="test",
                                     CODEX_HOME="", GROK_HOME=""))
        stub = home / "測試 stub.py"
        stub.write_text("""
import json, os, sys
from pathlib import Path
assert "OPENAI_API_KEY" not in os.environ and "XAI_API_KEY" not in os.environ
profile = Path(os.getenv("CODEX_HOME") or os.environ["GROK_HOME"])
assert profile.parent == Path.home()
flag = profile / "login-marker"
args = sys.argv[1:]
if args[0] == "--no-auto-update":
    args.pop(0)
if args == ["--help"]:
    print("Grok Build TUI")
    print("  whoami  Show account")
elif args == ["login", "status"]:
    print("Logged in using ChatGPT" if flag.exists() else "Not logged in", file=sys.stderr)
    sys.exit(0 if flag.exists() else 1)
elif args == ["whoami", "--format", "json"]:
    print(json.dumps({"isAuthenticated": flag.exists()}))
elif args[0] == "login":
    flag.touch()
elif args == ["logout"]:
    flag.unlink()
else:
    assert flag.exists() and args[-1] in ("-", "-p")
    sys.stdout.buffer.write(sys.stdin.buffer.read())
""", encoding="utf-8")
        invoke = cli._invoke

        def simulated(args, env, **options):
            return invoke([args[0], "-I", str(stub), *args[1:]], env, **options)

        with patch.object(cli, "_invoke", side_effect=simulated):
            for provider in ("codex", "grok"):
                self.assertEqual(cli.auth_status(provider), "signed_out")
                cli.login(provider)
                self.assertEqual(cli.auth_status(provider), "signed_in")
                self.assertEqual(cli.ask(provider, "核對孔徑"), "核對孔徑")
                cli.logout(provider)
                self.assertEqual(cli.auth_status(provider), "signed_out")


class AccountFlow(unittest.TestCase):
    def setUp(self):
        self.states = {"codex": "signed_out", "grok": "missing"}
        self.probe = self.enterContext(patch.object(cli, "auth_status", side_effect=self.states.get))
        self.login = self.enterContext(patch.object(cli, "login"))
        self.logout = self.enterContext(patch.object(cli, "logout"))
        self.ask = self.enterContext(patch.object(cli, "ask", return_value="OK"))
        self.review = cloud.Review()
        self.addCleanup(self.review.close)

    def idle(self):
        for _ in range(500):
            result = self.review.status()
            if all(a["state"] not in PENDING.values() for a in result["accounts"].values()):
                return result
            time.sleep(0.01)
        self.fail("Account worker did not finish")

    def start(self):
        self.review.auth("status", {})
        return self.idle()

    def test_status_polls_never_retry_and_never_spend(self):
        result = self.start()
        self.assertEqual(result["methods"], [])
        self.assertEqual(result["accounts"]["grok"]["state"], "missing")
        for _ in range(10):
            self.assertEqual(self.review.auth("status", {}), result)
        self.assertEqual(self.probe.call_count, 2)
        self.login.assert_not_called()
        self.logout.assert_not_called()
        self.ask.assert_not_called()

    def test_login_refresh_confirm_test_and_logout(self):
        self.start()
        self.login.side_effect = lambda provider, cancel: self.states.update({provider: "signed_in"})
        self.logout.side_effect = lambda provider: self.states.update({provider: "signed_out"})
        for provider in ("codex", "grok"):
            self.states[provider] = "signed_out"
            data = {"provider": provider}
            self.review.auth("refresh", data)
            self.assertNotIn(provider, self.idle()["methods"])
            self.review.auth("login", data)
            result = self.idle()
            self.assertEqual(result["preferred"], provider)
            self.assertEqual(result["accounts"][provider]["state"], "signed_in")
            for action in ("test", "logout"):
                for consent in (None, 1, "yes", False):
                    with self.assertRaises(ValueError):
                        self.review.auth(action, dict(data, confirmed=consent))
            self.ask.assert_not_called()
            self.logout.assert_not_called()
            self.review.auth("test", dict(data, confirmed=True))
            self.assertEqual(self.idle()["accounts"][provider]["state"], "verified")
            self.ask.assert_called_once_with(provider, TEST_PROMPT)
            self.review.auth("logout", dict(data, confirmed=True))
            self.assertEqual(self.idle()["methods"], [])
            self.logout.assert_called_once_with(provider)
            self.ask.reset_mock()
            self.logout.reset_mock()

    def test_login_cancel_and_shutdown(self):
        self.start()
        self.login.side_effect = lambda provider, cancel: cancel.wait(5)
        data = {"provider": "codex"}
        self.review.auth("login", data)
        with self.assertRaises(ValueError):
            self.review.auth("login", data)
        self.review.auth("cancel", data)
        result = self.idle()
        self.assertEqual(result["accounts"]["codex"]["state"], "signed_out")
        self.review.auth("login", data)
        self.review.close()
        self.assertEqual(self.idle()["methods"], [])

    def test_cli_exit_does_not_override_status(self):
        self.start()
        self.review.auth("login", {"provider": "codex"})
        self.assertEqual(self.idle()["methods"], [])
        self.states["codex"] = "signed_in"
        self.review.auth("refresh", {"provider": "codex"})
        self.idle()
        data = {"provider": "codex", "confirmed": True}
        self.review.auth("logout", data)
        self.assertEqual(self.idle()["methods"], ["codex"])
        for answer in ("Not logged in", RuntimeError("private")):
            self.ask.side_effect = [answer]
            self.review.auth("test", data)
            result = self.idle()
            self.assertEqual(result["accounts"]["codex"]["state"], "signed_in")
            self.assertNotIn("private", str(result))

    def test_recheck_before_sending_and_after_failure(self):
        self.states["grok"] = "signed_in"
        self.start()
        def confirm():
            preview = self.review.preview(dict(provider="grok", topic="layout", format="example"))
            return dict(provider="grok", confirmed=True, ticket=preview["ticket"])
        data = confirm()
        self.assertEqual(self.review.ask(data), {"answer": "OK"})
        self.assertEqual(self.idle()["accounts"]["grok"]["state"], "verified")
        self.states["grok"] = "signed_out"
        with self.assertRaises(ValueError):
            self.review.ask(confirm())
        self.ask.assert_called_once_with("grok", cloud.teaching_question("layout", "example"))
        self.assertEqual(self.idle()["methods"], [])

    def test_only_forward_visual_data_to_confirmed_account(self):
        self.states["codex"] = "signed_in"
        self.start()
        images = (b"first", b"second")
        self.assertEqual(self.review.accounts.review("codex", "inspect", images=images), "OK")
        self.ask.assert_called_once_with("codex", "inspect", images=images)
        self.states["codex"] = "signed_out"
        with self.assertRaises(ValueError):
            self.review.accounts.review("codex", "inspect", images=images)
        self.ask.assert_called_once()
        self.assertNotIn("first", str(self.idle()))

    def test_test_and_review_share_a_request_limit(self):
        self.states.update(codex="signed_in", grok="signed_in")
        self.start()
        block = Event()
        self.addCleanup(block.set)
        self.ask.side_effect = lambda *_: block.wait(5) and "OK"
        data = dict(provider="grok", confirmed=True)
        self.review.auth("test", data)
        with self.assertRaises(ValueError):
            self.review.auth("logout", data)
        with self.assertRaises(ValueError):
            preview = self.review.preview(dict(provider="codex",topic="views",format="checklist"))
            self.review.ask(dict(provider="codex", confirmed=True, ticket=preview["ticket"]))
        block.set()
        self.assertEqual(self.idle()["accounts"]["grok"]["state"], "verified")

    def test_http_local_session_and_strict_json(self):
        with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Service) as server:
            server.review = self.review
            server.portal = pdm.Portal(directory=self.enterContext(tempfile.TemporaryDirectory()))
            port = server.server_port
            self.assertTrue(server.portal.session)
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                def post(operation, data, **override):
                    conn = HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        headers = {"Origin": f"http://127.0.0.1:{port}", "X-StepDraft": "local",
                                   "X-PDM-Session": server.portal.session,
                                   "Content-Type": "application/json", **override}
                        conn.request("POST", "/ai/auth/"+operation, json.dumps(data), headers)
                        res = conn.getresponse()
                        body = res.read()
                        self.assertNotIn(server.portal.session.encode(), body)
                        return res.status
                    finally:
                        conn.close()

                data = {"provider": "codex"}
                for headers in ({"Origin": "https://foreign.invalid"}, {"X-PDM-Session": ""},
                                {"X-StepDraft": ""}, {"Sec-Fetch-Site": "cross-site"}):
                    self.assertEqual(post("login", data, **headers), 403)
                self.assertEqual(post("login", data, **{"Content-Type": "text/plain"}), 400)
                self.assertEqual(post("login?x=1", data), 400)
                for action, body in (("status", data), ("login", {"provider": ["codex"]}),
                                     ("login", {"provider": "../codex"}),
                                     ("login", dict(data, key="private")), ("run", data),
                                     ("test", dict(data, confirmed=True, prompt="private"))):
                    self.assertEqual(post(action, body), 422)
                self.login.assert_not_called()
                self.probe.assert_not_called()
                self.ask.assert_not_called()
                self.assertEqual(post("status", {}), 200)
                self.idle()
                self.assertEqual(post("login", data), 200)
                self.idle()
                self.login.assert_called_once()
            finally:
                server.shutdown()
