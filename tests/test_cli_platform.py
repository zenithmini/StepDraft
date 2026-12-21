"""Use temporary profiles, placeholder executables and local test processes only."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cli_platform as native


class WindowsDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.local = self.home / "本機 使用者"
        self.roaming = self.home / "Roaming"
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {
            "LOCALAPPDATA": str(self.local), "APPDATA": str(self.roaming),
            "HOME": str(self.home), "USERPROFILE": str(self.home), "PATH": ""
        }, clear=True))
        self.enterContext(patch.object(native, "_PROJECT", self.home / "checkout"))

    @staticmethod
    def stub(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_native_installers_are_found_even_before_path_refresh(self):
        codex = self.stub(self.local / "Programs/OpenAI/Codex/bin/codex.exe")
        grok = self.stub(self.home / ".grok/bin/grok.exe")
        self.assertEqual(native.windows_find("codex"), str(codex))
        self.assertEqual(native.windows_find("grok"), str(grok))
        custom = self.stub(self.home / "custom/bin/grok.exe")
        os.environ["GROK_HOME"] = str(custom.parents[1])
        self.assertEqual(native.windows_find("grok"), str(custom))
        for name in ("codex.exe", "Grok", "../codex", "", None, []):
            self.assertIsNone(native.windows_find(name))

    def test_npm_launchers_never_invoke_the_shell(self):
        npm = self.roaming / "npm"
        self.stub(npm / "codex.cmd")
        self.stub(npm / "codex.ps1")
        self.stub(npm / "grok.bat")
        with patch.object(subprocess, "Popen") as spawn:
            self.assertIsNone(native.windows_find("codex"))
            self.assertIsNone(native.windows_find("grok"))
            for root in ("codex/node_modules/@openai/codex-win32-x64", "codex-win32-x64", "codex"):
                for name in ("bin", "codex"):
                    path = self.stub(npm / "node_modules/@openai" / root
                                     / "vendor/x86_64-pc-windows-msvc" / name / "codex.exe")
                    self.assertEqual(native.windows_find("codex"), str(path))
                    path.unlink()
            spawn.assert_not_called()

    def test_search_excludes_cwd_relative_and_checkout_paths(self):
        current = self.home / "unpacked"
        project = self.home / "checkout"
        for directory in (current, project, project / "bin"):
            self.stub(directory / "grok.exe")
        allowed = self.home / "trusted tools"
        allowed.mkdir()
        paths = [".", "", "relative/bin", str(current), str(project), str(project / "bin"),
                 str(current / ".." / "trusted tools"), f'"{allowed}"']
        with patch.object(os, "get_exec_path", return_value=paths), \
                patch.object(Path, "cwd", return_value=current):
            self.assertEqual(list(native.windows_paths()), [allowed])
            self.assertIsNone(native.windows_find("grok"))


class WindowsProfileTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=self.home))

    def test_isolated_existing_profile_and_sanitized_environment(self):
        base = native.windows_private_dir(self.home / ".stepdraft")
        parent = native.windows_private_dir(base / "cli")
        profile = native.windows_private_dir(parent / "grok")
        self.assertEqual(native.windows_private_dir(profile), profile)
        with patch.dict(os.environ, OPENAI_API_KEY="test", GROK_XAI_API_BASE_URL="test",
                        OPENAI_BASE_URL="test", NODE_OPTIONS="test", GITHUB_TOKEN="test",
                        XAI_API_KEY="test", BROWSER="test", SYSTEMROOT="windows"):
            env = native.windows_env(profile)
        self.assertEqual(env["SYSTEMROOT"], "windows")
        self.assertEqual(env["USERPROFILE"], str(profile))
        self.assertNotIn("test", env.values())
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            self.assertTrue(Path(env[key]).is_relative_to(profile))
            self.assertTrue(Path(env[key]).is_dir())
        self.assertNotEqual(env["APPDATA"], env["LOCALAPPDATA"])

    def test_rejects_unrelated_paths_and_reparse_points(self):
        base = native.windows_private_dir(self.home / ".stepdraft")
        for path in (self.home / ".codex", base / ".." / ".codex"):
            with self.assertRaises(PermissionError):
                native.windows_private_dir(path)
        junction = SimpleNamespace(st_mode=stat.S_IFDIR,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=junction):
            with self.assertRaises(PermissionError):
                native.windows_private_dir(base / "cli")
        self.assertFalse((base / "cli").exists())

    @unittest.skipUnless(os.name == "nt", "Requires NTFS directory ACLs")
    def test_inherited_acl_does_not_become_a_credential_profile(self):
        base = self.home / ".stepdraft"
        base.mkdir(mode=0o755)
        with self.assertRaises(PermissionError):
            native.windows_private_dir(base)


class ProcessGroupTests(unittest.TestCase):
    def test_kill_tree_and_repeated_cleanup(self):
        # The grandchild inherits stdout. communicate() only returns when both
        # processes have closed the pipe. No CLI or account is involved.
        script = ("import subprocess, sys, time; "
                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
                  "print('ready', flush=True); time.sleep(30)")
        with subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, **native.popen_options()) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), b"ready")
                native.kill_tree(proc)
                proc.communicate(timeout=7)
                self.assertNotEqual(proc.returncode, 0)
                native.kill_tree(proc)
            finally:
                if proc.poll() is None:
                    proc.kill()
