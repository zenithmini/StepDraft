"""Only the standard library may be required in the main Python interpreter."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import setup_stepdraft as setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.venv = directory / "繪圖 環境"
        self.cad = self.venv / setup.BIN / setup.PYTHON
        self.requirements = directory / "requirements.txt"
        self.requirements.write_text("test==1", encoding="ascii")
        self.enterContext(patch.multiple(setup, VENV=self.venv, CAD=self.cad,
                                         REQUIREMENTS=self.requirements))
        self.commands = self.enterContext(patch("setup_stepdraft.subprocess.run"))
        self.commands.return_value.returncode = 0

    def test_supported_cad_interpreters(self):
        for system, machine, version in [("Darwin", "arm64", 14), ("Darwin", "x86_64", 13),
                                         ("Windows", "AMD64", 14), ("Linux", "x86_64", 14)]:
            self.assertEqual(setup.cad_minor(system, machine), version)
        self.assertEqual(setup.local_python(sys.version_info.minor), [sys.executable])

    def test_installs_once_and_rechecks_for_training_and_changed_requirements(self):
        self.cad.parent.mkdir(parents=True)
        self.cad.touch()
        with patch.object(setup, "create_cad_env") as create:
            for training in (False, False, True, True, False):
                self.assertEqual(setup.prepare(training), self.cad)
            create.assert_not_called()
        installs = [call.args[0] for call in self.commands.call_args_list if "pip" in call.args[0]]
        self.assertEqual(len(installs), 2)
        self.assertTrue(all(cmd[0] == self.cad and "--only-binary=:all:" in cmd for cmd in installs))
        self.assertNotIn(setup.TRAIN_PACKAGE, installs[0])
        self.assertIn(setup.TRAIN_PACKAGE, installs[1])
        self.commands.reset_mock()
        self.requirements.write_text("test==2", encoding="ascii")
        setup.prepare()
        self.assertTrue(any("pip" in call.args[0] for call in self.commands.call_args_list))

    def test_incomplete_environment_never_overwritten(self):
        self.venv.mkdir()
        with self.assertRaisesRegex(RuntimeError, "不完整"):
            setup.prepare()
        self.commands.assert_not_called()

    def test_invalid_worker_rejected_before_install(self):
        self.cad.parent.mkdir(parents=True)
        self.cad.touch()
        self.commands.return_value.returncode = 1
        with self.assertRaisesRegex(RuntimeError, "不相容"):
            setup.prepare()
        self.assertEqual(self.commands.call_count, 1)
        probe = self.commands.call_args.args[0]
        self.assertNotIn("pip", probe)
        self.assertEqual(probe[:4], [self.cad, "-I", "-X", "utf8"])
