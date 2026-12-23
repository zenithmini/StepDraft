"""Windows-specific policies, also exercised on non-Windows build hosts."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cli_review
import cloud
from convert import convert
import learning
import libredwg_tools
import model
import references


WINDOWS = SimpleNamespace(platform="win32")
SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "MP-120.step"


class WindowsRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root / "本機 資料")))
        os.environ.pop("STEPDRAFT_DATA", None)

    def test_library_is_in_user_data_and_respects_account_override(self):
        with patch.object(learning, "sys", WINDOWS):
            base = self.root / "本機 資料" / "StepDraft"
            self.assertEqual(learning.data_root(), base)
            self.assertEqual(learning.profile("plate"), learning.DEFAULT)
            self.assertTrue((base / "examples.sqlite3").is_file())
            os.environ["STEPDRAFT_DATA"] = str(base / "pdm-test")
            self.assertEqual(learning.data_root(), (base / "pdm-test").resolve())

    def test_native_exe_lookup_ignores_cmd_and_implicit_current_directory(self):
        with (patch.object(libredwg_tools, "sys", WINDOWS),
              patch.object(libredwg_tools.installer, "ROOT", self.root / "none")):
            folder = self.root / "安裝 目錄"
            folder.mkdir()
            os.environ["LIBREDWG_BIN"] = str(folder)
            (folder / "dwg2dxf.cmd").touch()
            self.assertIsNone(libredwg_tools.locate("dwg2dxf"))
            tool = folder / "dwg2dxf.exe"
            tool.touch()
            self.assertEqual(libredwg_tools.locate("dwg2dxf"), str(tool))
            del os.environ["LIBREDWG_BIN"]
            os.environ["PATH"] = os.pathsep.join([".", str(folder)])
            with patch.object(Path, "cwd", return_value=folder):
                self.assertIsNone(libredwg_tools.locate("dwg2dxf"))

    def test_windows_uses_native_cli_and_private_profile(self):
        with (patch.object(cli_review, "sys", WINDOWS),
              patch.object(Path, "home", return_value=self.root),
              patch.object(cli_review.cli_platform, "windows_find", return_value="native.exe"),
              patch.dict(os.environ, OPENAI_API_KEY="placeholder", XAI_API_KEY="placeholder"),
              patch("subprocess.Popen") as spawn):
            self.assertEqual(cloud.Review().status()["methods"], [])
            for provider in ("codex", "grok"):
                executable, env = cli_review._setup(provider)
                self.assertEqual(executable, "native.exe")
                expected = self.root / ".stepdraft" / "cli" / provider
                self.assertEqual(Path(env["USERPROFILE"]), expected)
                self.assertEqual(Path(env[provider.upper()+"_HOME"]), expected / ("." + provider))
                self.assertNotIn("placeholder", env.values())
            spawn.assert_not_called()

    def test_worker_environment_retains_system_paths_without_credentials(self):
        with patch.dict(os.environ, SYSTEMROOT="system", TMP="temp", USERPROFILE="user",
                        OPENAI_API_KEY="placeholder", CODEX_HOME="auth"):
            env = references._worker_env()
            self.assertEqual([env[k] for k in ("SYSTEMROOT", "TMP", "USERPROFILE")],
                             ["system", "temp", "user"])
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("CODEX_HOME", env)

    def test_stream_import_and_windows_reserved_output_name(self):
        source = self.root / "樣本 零件.stp"
        source.write_bytes(SAMPLE.read_bytes())
        folder = self.root / "製圖"
        with patch.object(model, "sys", WINDOWS):
            result = convert(source, folder, name="CON.rev2.step", dwg=False)
        self.assertEqual(result["size"], [120, 80, 16])
        self.assertTrue((folder / "_CON.rev2.dxf").is_file())
