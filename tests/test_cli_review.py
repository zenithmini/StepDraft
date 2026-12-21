"""Offline tests. Only the stubs created in the test directory may run."""
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

import cli_review as cli


@unittest.skipUnless(os.name == "posix", "Vendor CLI stubs require /bin/sh and POSIX permissions")
class ReviewAdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / "test bin"
        self.bin.mkdir()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "PATH": str(self.bin), "XAI_API_KEY": "test",
            "OPENAI_API_KEY": "test", "CODEX_API_KEY": "test",
            "GROK_XAI_API_BASE_URL": "test", "NODE_OPTIONS": "test",
        }, clear=True))
        self.enterContext(patch.object(cli, "_paths", return_value=(self.bin,)))

    def install(self, name, body):
        exe = self.bin / name
        # The extracted kit and therefore the virtualenv can be in a path
        # containing spaces. A Python shebang would truncate that path.
        stub = exe.with_suffix(".py")
        stub.write_text("import os, sys, json, time\n" + body, encoding="utf-8")
        exe.write_text("#!/bin/sh\nexec " + shlex.join([sys.executable, str(stub)]) +
                       ' "$@"\n', encoding="utf-8")
        exe.chmod(0o700)

    def test_discovery_only_and_unknown_providers(self):
        self.assertFalse(cli.available("codex"))
        self.install("grok", "sys.exit(42)")
        with patch("subprocess.Popen") as mock:
            self.assertTrue(cli.available("grok"))
            self.assertFalse(cli.available("../grok"))
            self.assertFalse(cli.available([]))
            with self.assertRaises(ValueError):
                cli.ask([], "摘要")
            with self.assertRaisesRegex(ValueError, "官方 CLI"):
                cli.ask("codex", "摘要")
            mock.assert_not_called()
        self.assertFalse((self.home / ".stepdraft").exists())

    def test_vendor_login_matches_review_and_does_not_forward_keys(self):
        prompt = "測試摘要\n不要執行 $(echo 123) 或 ; echo hello。"
        for provider in ("codex", "grok"):
            with self.subTest(provider=provider):
                self.install(provider, """
assert os.listdir(os.getcwd()) == []
assert not any(k in os.environ for k in ("NODE_OPTIONS", "XAI_API_KEY", "CODEX_API_KEY",
                                        "OPENAI_API_KEY", "GROK_XAI_API_BASE_URL"))
profile = os.environ.get("CODEX_HOME") or os.environ["GROK_HOME"]
flag = os.path.join(profile, "login-stub")
if "--help" in sys.argv:
    print("Grok Build TUI")
    print("  whoami  Show account")
elif "login" in sys.argv:
    assert sys.argv[1:] in (["--no-auto-update", "login", "--oauth"], ["login", "-c", 'forced_login_method="chatgpt"'])
    with open(flag, "w") as f:
        f.write(os.environ["HOME"])
else:
    with open(flag) as f:
        assert f.read() == os.environ["HOME"]
    print(json.dumps([sys.argv[1:], sys.stdin.read(), profile, os.getcwd()]))
""")
                cli.login(provider)
                args, stdin, profile, cwd = json.loads(cli.ask(provider, prompt))
                self.assertFalse(Path(cwd).exists())
                self.assertEqual(Path(profile).parent, self.home / ".stepdraft" / "cli" / provider)
                self.assertEqual(Path(profile).stat().st_mode & 0o077, 0)
                if provider == "codex":
                    self.assertEqual(stdin, prompt)
                    self.assertNotIn(prompt, args)
                    self.assertIn("--strict-config", args)
                    self.assertIn("--ephemeral", args)
                    self.assertIn("--ignore-user-config", args)
                    self.assertIn('forced_login_method="chatgpt"', args)
                    self.assertIn("features.shell_tool=false", args)
                    self.assertIn("permissions.stepdraft.network.enabled=false", args)
                    self.assertIn('permissions.stepdraft.filesystem={":root"="deny"}', args)
                else:
                    self.assertEqual(stdin, prompt)
                    self.assertNotIn(prompt, args)
                    self.assertEqual(args[-1], "-p")
                    self.assertEqual(args[args.index("--sandbox")+1], "strict")
                    self.assertEqual(args[args.index("--tools")+1], "read_file")
                    self.assertIn("read_file", args[args.index("--disallowed-tools")+1].split(","))
                    self.assertIn("--disable-web-search", args)
                    self.assertIn("--no-memory", args)
                    self.assertIn("MCPTool", args)
                    self.assertIn("dontAsk", args)
                    self.assertNotIn("--always-approve", args)

    def test_managed_user_policy_stops_before_running(self):
        self.install("grok", "print('unexpected')")
        root = self.home / ".grok"
        root.mkdir()
        (root / "requirements.toml").touch()
        with self.assertRaisesRegex(ValueError, "公司管理"):
            cli.login("grok")
        with self.assertRaisesRegex(ValueError, "公司管理"):
            cli.ask("grok", "摘要")

    def test_profile_symlink_rejected(self):
        self.install("codex", "print('unexpected')")
        (self.home / ".stepdraft").symlink_to(self.bin, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "資料夾"):
            cli.ask("codex", "摘要")

    def test_invalid_requests_do_not_reach_cli(self):
        self.install("grok", "print('unexpected')")
        with patch("subprocess.Popen") as mock:
            for text in ("", "  ", "a" * 32001, "\0", "@doc", " --flag", "/command"):
                with self.assertRaises(ValueError):
                    cli.ask("grok", text)
            mock.assert_not_called()

    def test_failure_does_not_leak_stderr_stdout_or_prompt(self):
        self.install("grok", "print('private'); print('private', file=sys.stderr); sys.exit(4)")
        with self.assertRaises(ValueError) as ctx:
            cli.ask("grok", "sensitive")
        self.assertNotIn("private", str(ctx.exception))
        self.assertNotIn("sensitive", str(ctx.exception))
        for body in ("print('')", "print('x'*70000)", "print('a\\x1bb')"):
            self.install("grok", body)
            with self.assertRaises(ValueError):
                cli.ask("grok", "摘要")

    def test_timeout_does_not_retry(self):
        self.install("codex", "time.sleep(30)")
        with patch.object(cli, "_TIMEOUT", 0.10):
            with self.assertRaisesRegex(ValueError, "逾時"):
                cli.ask("codex", "摘要")
