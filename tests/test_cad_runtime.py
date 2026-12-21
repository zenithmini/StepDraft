"""The web interpreter has no CAD packages, not even for the demo or training."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import app
from cad_runtime import cad_python
import mac_trial
import pdm_analysis
import references


class CadRuntimeTests(unittest.TestCase):
    def test_default_and_project_relative_interpreter(self):
        with patch.dict(os.environ):
            os.environ.pop("STEPDRAFT_CAD_PYTHON", None)
            self.assertEqual(cad_python(), sys.executable)
            os.environ["STEPDRAFT_CAD_PYTHON"] = os.path.join("製圖 環境", "python")
            self.assertEqual(cad_python(), str(Path.cwd() / "製圖 環境" / "python"))

    def test_all_workers_use_configured_interpreter(self):
        executable = str(Path.cwd() / "CAD 測試" / "python")
        self.enterContext(patch.dict(os.environ, STEPDRAFT_CAD_PYTHON=executable,
                                     OPENAI_API_KEY="test-only"))
        self.enterContext(redirect_stdout(io.StringIO()))
        run = self.enterContext(patch.object(subprocess, "run"))
        run.return_value.returncode = 0
        sample = dict(size=[120, 80, 16], hole_count=7, files={"dxf", "pdf", "zip"})
        with patch.object(app, "results", return_value=sample):
            mac_trial.sample_drawing(isolated=True)
            app.process(b"test", "test.step", "auto")
        self.assertEqual(mac_trial.experiment(), 0)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][0], executable)
        self.assertEqual(run.call_count, 3)
        self.assertIn("--train-worker", run.call_args.args[0])
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
        run.side_effect = subprocess.TimeoutExpired("worker", 1)
        for function, args in ((references.summarize, (b"test", ".dxf")),
                               (pdm_analysis._inspect_step, (b"ISO-10303-21",))):
            with self.subTest(worker=function.__name__), self.assertRaisesRegex(ValueError, "逾時"):
                function(*args)
            self.assertEqual(run.call_args.args[0][:2], [executable, "-I"])
            self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])

    def test_launcher_loads_with_only_standard_library(self):
        subprocess.run([sys.executable, "-E", "-S", "-c", "import mac_trial, pdm_analysis"],
                       cwd=app.ROOT, timeout=30, check=True)
