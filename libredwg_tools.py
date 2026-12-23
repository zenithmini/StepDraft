"""Detect and prepare local DWG converters. Conversions never install software."""
from http.client import HTTPException
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

import libredwg_install as installer

issue = ""
SAMPLE = Path(__file__).resolve().parent / "examples" / "MP-120" / "MP-120.dwg"


def _from(folder, name):
    if name not in installer.COMMANDS:
        return None
    folder = Path(folder)
    if not folder.is_absolute():
        return None
    path = folder / (name + ".exe" if sys.platform == "win32" else name)
    if path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK)):
        return str(path)
    return None


def _system(name):
    # Never implicitly run a command from the extracted checkout, the current
    # directory, a relative PATH entry or a Windows .cmd/.bat shim.
    excluded = {Path.cwd().resolve(), Path(__file__).resolve().parent}
    directories = os.get_exec_path()
    if sys.platform == "darwin":
        directories += ["/opt/homebrew/bin", "/usr/local/bin"]
    for entry in directories:
        directory = Path(entry.strip('"'))
        if not directory.is_absolute() or directory.drive.startswith("\\"):
            continue
        try:
            if directory.resolve() not in excluded and (path := _from(directory, name)):
                return path
        except (OSError, RuntimeError):
            continue
    return None


def locate(name):
    if os.environ.get("_STEPDRAFT_DWG_FAILED"):
        return None
    folder = os.getenv("LIBREDWG_BIN") or installer.cached()
    return _from(folder, name) if folder else _system(name)


def command_env(executable):
    """Restrict DLL/dylib settings to the native child. Never forward AI/API keys."""
    allowed = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT", "WINDIR",
               "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "LD_LIBRARY_PATH",
               "DYLD_LIBRARY_PATH")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    directory = Path(executable).parent
    if sys.platform == "darwin" and (directory / "libredwg.0.dylib").is_file():
        # Load the signed Homebrew library by basename without changing its install name.
        env["DYLD_LIBRARY_PATH"] = str(directory)
    return env


def _probe(reader, *, complete=False):
    """Check a real drawing, catching e.g. a missing DLL or an incompatible CPU."""
    if not reader:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-probe-") as tmp:
            folder = Path(tmp)
            opts = dict(cwd=folder, env=command_env(reader), timeout=15, check=True,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if complete:
                for name in installer.COMMANDS:
                    executable = _from(Path(reader).parent, name)
                    if not executable:
                        return False
                    subprocess.run([executable, "--version"], **opts)
            shutil.copyfile(SAMPLE, folder / "fixture.dwg")
            subprocess.run([reader, "-o", "fixture.dxf", "fixture.dwg"], **opts)
            output = folder / "fixture.dxf"
            if not output.is_file() or output.stat().st_size > 8 * 1024**2:
                return False
            data = output.read_bytes()
            return b"SECTION" in data and b"DIMENSION" in data and data.rstrip().endswith(b"EOF")
    except (OSError, subprocess.SubprocessError):
        return False


def prepare():
    """Run once at startup. Failed probes must not be retried by CAD workers."""
    global issue
    issue = ""
    os.environ.pop("_STEPDRAFT_DWG_FAILED", None)
    try:
        explicit = os.getenv("LIBREDWG_BIN")
        if explicit:
            if not _probe(_from(explicit, "dwg2dxf")):
                raise RuntimeError("請確認 LIBREDWG_BIN 指向可執行 dwg2dxf 的完整目錄，或取消設定後重啟。")
            print("DWG 匯入已就緒（LIBREDWG_BIN）。")
            return True

        def probe(folder):
            return _probe(_from(folder, "dwg2dxf"), complete=True)

        installed = installer.cached()
        if installed and probe(installed):
            print("DWG 匯入已就緒（沿用本機 LibreDWG）。")
        elif _probe(reader := _system("dwg2dxf")):
            os.environ["LIBREDWG_BIN"] = str(Path(reader).parent)
            print("DWG 匯入已就緒（系統 LibreDWG）。")
            return True
        else:
            key = installer.target()
            if not key or os.environ.get("STEPDRAFT_DWG_AUTO") == "0":
                raise RuntimeError("未找到 dwg2dxf，自動下載未啟用。請洽資訊人員。")
            installed = installer.install(key, probe)
            print("LibreDWG 安裝完成，範例 DWG 匯入測試通過。")
        # Only StepDraft and its child processes see this value.
        os.environ["LIBREDWG_BIN"] = str(installed)
        return True
    except RuntimeError as exc:
        detail = str(exc)
    except subprocess.SubprocessError:
        detail = "本機編譯未完成。請確認 Apple 命令列工具和可用磁碟空間。"
    except (OSError, HTTPException, tarfile.TarError,
            zipfile.BadZipFile, KeyError, ValueError, EOFError):
        detail = "請檢查網路、下載權限及可用磁碟空間，或請資訊人員設定 LIBREDWG_BIN。"
    os.environ["_STEPDRAFT_DWG_FAILED"] = "1"
    issue = f"DWG 暫時無法使用。{detail} 仍可使用 DXF、PDF，修正後請重新啟動。"
    print(issue, file=sys.stderr)
    return False
