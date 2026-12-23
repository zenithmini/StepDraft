"""Offline launcher tests. No downloads or actual tools are used here."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import libredwg_install as install
import libredwg_tools as tools


def checksum(content):
    return sha256(content).hexdigest()


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        self.error = self.enterContext(redirect_stderr(io.StringIO()))
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.temp / "製圖 測試" / ".venv" / "libredwg"
        self.enterContext(patch.object(install, "ROOT", self.root))
        self.enterContext(patch.object(tools, "issue", ""))
        self.enterContext(patch.dict(os.environ, PATH=""))
        for key in ("LIBREDWG_BIN", "STEPDRAFT_DWG_AUTO", "_STEPDRAFT_DWG_FAILED"):
            os.environ.pop(key, None)
        self.web = self.enterContext(patch.object(install, "urlopen"))

    def test_platform_routes(self):
        with patch.object(install, "sys", SimpleNamespace(platform="win32")), \
                patch.object(install.sysconfig, "get_platform", return_value="win-amd64"):
            self.assertEqual(install.target(), "win-x64")
        for arch, version, key in (("arm64", "15.1", "mac-arm64"), ("arm64", "26.1", "mac-arm64"),
                                   ("arm64", "14.5", "source-arm64"), ("x86_64", "15", "source-x86_64")):
            with (patch.object(install, "sys", SimpleNamespace(platform="darwin")),
                  patch.object(install.platform, "machine", return_value=arch),
                  patch.object(install.platform, "mac_ver", return_value=(version, None, None))):
                self.assertEqual(install.target(), key)

    def response(self, data):
        stream = io.BytesIO(data)
        stream.geturl = lambda: "https://example.invalid/pinned"
        self.web.return_value = stream

    def windows(self):
        key = "win-x64"
        self.enterContext(patch.object(tools, "sys", SimpleNamespace(platform="win32", stderr=self.error)))
        self.enterContext(patch.object(install, "target", return_value=key))
        self.enterContext(patch.object(tools, "_system", return_value=None))
        content = io.BytesIO()
        hashes = {}
        with zipfile.ZipFile(content, "w") as bundle:
            for name in install.FILES[key]:
                data = name.encode()
                hashes[name] = checksum(data)
                bundle.writestr(name, data)
            bundle.writestr("../escape", b"other")
            bundle.writestr("unexpected.exe", b"other")
        self.binary = content.getvalue()
        self.enterContext(patch.dict(install.PACKAGES, {key: ("https://example.invalid/", checksum(self.binary))}))
        self.enterContext(patch.dict(install.FILES, {key: hashes}))
        self.response(self.binary)

    def test_install_once_validate_repair_and_reuse_without_network(self):
        self.windows()
        with patch.object(tools, "_probe", side_effect=lambda path, **kw: bool(path)):
            self.assertTrue(tools.prepare())
            directory = Path(os.environ.pop("LIBREDWG_BIN"))
            self.assertEqual(directory, install.cached())
            self.assertEqual({p.name for p in directory.iterdir()}, set(install.FILES["win-x64"]))
            self.assertEqual(tools.locate("dwg2dxf"), str(directory / "dwg2dxf.exe"))
            self.assertFalse(list(self.temp.rglob("escape")))
            self.assertTrue(tools.prepare())
            self.web.assert_called_once()
            os.environ.pop("LIBREDWG_BIN")
            (directory / "libiconv-2.dll").write_bytes(b"corrupt")
            self.assertIsNone(install.cached())
            self.response(self.binary)
            self.assertTrue(tools.prepare())
            self.assertEqual(self.web.call_count, 2)
            self.assertEqual(install.cached(), directory)

    def test_download_failure_and_no_automatic_install_policy(self):
        self.windows()
        os.environ["STEPDRAFT_DWG_AUTO"] = "0"
        self.assertFalse(tools.prepare())
        self.web.assert_not_called()
        os.environ.pop("STEPDRAFT_DWG_AUTO")
        self.web.side_effect = OSError("private proxy details")
        self.assertFalse(tools.prepare())
        self.assertIsNone(tools.locate("dwg2dxf"))
        self.assertNotIn("private", self.error.getvalue())
        self.assertIn("DXF", self.error.getvalue())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_execution_on_mismatched_download_or_damaged_extraction(self):
        self.windows()
        with patch.object(tools, "subprocess") as proc:
            self.response(b"damaged")
            self.assertFalse(tools.prepare())
            self.assertIn("SHA-256", self.error.getvalue())
            self.response(self.binary)
            with patch.object(install, "unpack"):
                self.assertFalse(tools.prepare())
            proc.run.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_failed_probe_preserves_previous_installation(self):
        self.windows()
        old = install.install("win-x64", lambda _: True)
        self.response(self.binary)
        with self.assertRaises(RuntimeError):
            install.install("win-x64", lambda _: False)
        self.assertEqual(install.cached(), old)

    def test_mac_build_uses_temporary_pkgconf_without_user_path_or_credentials(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as bundle:
            bundle.writestr("pkgconf/.bin/pkgconf", b"program")
        self.response(content.getvalue())
        with (patch.object(install.platform, "machine", return_value="x86_64"),
              patch.object(install.shutil, "which", return_value=None),
              patch.dict(install.PACKAGES, {"pkgconf-x86_64": ("https://example.invalid/", checksum(content.getvalue()))}),
              patch.dict(os.environ, XAI_API_KEY="private", PATH="untrusted")):
            env = install._build_env(self.temp)
            self.assertNotIn("untrusted", env["PATH"])
            self.assertNotIn("XAI_API_KEY", env)
            self.assertEqual(Path(env["PKG_CONFIG"]).read_bytes(), b"program")
            self.assertEqual(Path(env["PKG_CONFIG"]).parent, self.temp)

    def test_apple_archive_only_extracts_known_files_and_scopes_dyld(self):
        target = self.temp / "mac tools"
        target.mkdir()
        package = self.temp / "test.tar.gz"
        with tarfile.open(package, "w:gz") as bundle:
            for name in install.FILES["mac-arm64"]:
                sub = "bin" if name in install.COMMANDS else "lib"
                info = tarfile.TarInfo(f"libredwg/{install.VERSION}/{sub}/{name}")
                info.size = 1
                bundle.addfile(info, io.BytesIO(b"x"))
            bundle.addfile(tarfile.TarInfo("../ignored"))
        install.unpack(package, target, "mac-arm64")
        self.assertFalse((self.temp / "ignored").exists())
        self.assertTrue(os.access(target / "dwg2dxf", os.X_OK))
        with (patch.object(tools, "sys", SimpleNamespace(platform="darwin")),
              patch.dict(os.environ, OPENAI_API_KEY="secret", DYLD_LIBRARY_PATH="system")):
            env = tools.command_env(target / "dwg2dxf")
            self.assertEqual(env["DYLD_LIBRARY_PATH"], str(target))
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertEqual(os.environ["DYLD_LIBRARY_PATH"], "system")

    def test_reuse_system_if_cached_converter_cannot_run(self):
        system = self.temp / "system" / "dwg2dxf"
        with (patch.object(install, "cached", return_value=self.root),
              patch.object(tools, "_system", return_value=str(system)),
              patch.object(tools, "_probe", side_effect=[False, True])):
            self.assertTrue(tools.prepare())
            self.assertEqual(os.environ["LIBREDWG_BIN"], str(system.parent))
        self.web.assert_not_called()

    def test_explicit_directory_never_replaced(self):
        os.environ["LIBREDWG_BIN"] = str(self.temp)
        with patch.object(tools, "_probe", return_value=False):
            self.assertFalse(tools.prepare())
            self.assertIn("LIBREDWG_BIN", self.error.getvalue())
            self.assertEqual(os.environ["LIBREDWG_BIN"], str(self.temp))
            self.assertIsNone(tools.locate("dwg2dxf"))
        self.web.assert_not_called()

    def test_exit_code_alone_cannot_enable_a_broken_reader(self):
        with patch.object(subprocess, "run") as run:
            self.assertFalse(tools._probe("unused"))
            self.assertEqual(run.call_args.args[0][-1], "fixture.dwg")
            self.assertFalse(run.call_args.kwargs["cwd"].exists())
            run.side_effect = subprocess.TimeoutExpired("dwg2dxf", 15)
            self.assertFalse(tools._probe("unused"))
