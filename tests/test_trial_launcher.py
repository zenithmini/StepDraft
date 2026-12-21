"""Exercise the cross-platform launcher without touching a real browser or user library."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import mac_trial as trial


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_windows_uses_elapsed_time_only_and_opens_loopback(self):
        server = self.enterContext(patch.object(trial.app, "ThreadingHTTPServer"))
        server.return_value.__enter__.return_value.server_port = 12345
        self.enterContext(patch.object(trial, "sys", SimpleNamespace(platform="win32")))
        self.enterContext(patch.object(trial, "sample_drawing", return_value={}))
        browser = self.enterContext(patch.object(trial.webbrowser, "open"))
        self.assertNotIn("MiB", trial.metrics(trial.time.monotonic(), child=True))
        trial.serve(portal=SimpleNamespace(session=""))
        server.assert_called_once_with(("127.0.0.1", 0), trial.app.Service)
        browser.assert_called_once_with("http://127.0.0.1:12345/")

    def test_check_avoids_user_library_and_removes_its_temporary_folder(self):
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA="regular-data"))
        run = self.enterContext(patch.object(trial.subprocess, "run"))
        sample = dict(size=[120, 80, 16], hole_count=7, files={"dxf", "pdf", "zip"})
        self.enterContext(patch.object(trial.app, "results", return_value=sample))
        self.assertEqual(trial.sample_drawing(isolated=True), sample)
        args = run.call_args.kwargs
        output = Path(args["cwd"])
        self.assertEqual(Path(args["env"]["STEPDRAFT_DATA"]).parent, output)
        self.assertEqual(os.environ["STEPDRAFT_DATA"], "regular-data")
        self.assertFalse(output.exists())
