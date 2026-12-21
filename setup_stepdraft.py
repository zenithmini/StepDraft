"""Bootstrap the local CAD worker independently of the Python running StepDraft."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
BIN = "Scripts" if os.name == "nt" else "bin"
PYTHON = "python.exe" if os.name == "nt" else "python"
CAD = VENV / BIN / PYTHON
REQUIREMENTS = ROOT / "requirements.txt"
TRAIN_PACKAGE = "scikit-learn==1.8.0"
UV_PACKAGE = "uv==0.14.0"


def cad_minor(system, machine):
    # nlopt no longer publishes cp314 wheels for Intel Macs.
    return 13 if system == "Darwin" and machine == "x86_64" else 14


def validate_host():
    if (sys.implementation.name != "cpython" or not (3, 12) <= sys.version_info[:2] <= (3, 15)
            or sys.version_info.releaselevel != "final" or sys.maxsize <= 2**32
            or sysconfig.get_config_var("Py_GIL_DISABLED")):
        raise RuntimeError("請使用一般版 64 位元 CPython 3.12 至 3.15，建議使用 3.15 最新穩定版。")
    if os.name == "nt" and sysconfig.get_platform() != "win-amd64":
        raise RuntimeError("Windows 請安裝 x64 版 Python。")


def local_python(minor):
    if sys.version_info.minor <= minor:
        return [sys.executable]
    version = f"3.{minor}"
    if os.name == "nt":
        launcher = shutil.which("py.exe")
        candidate = [launcher, "-" + version] if launcher else None
    else:
        executable = shutil.which("python" + version)
        candidate = [executable] if executable else None
    if candidate:
        check = ("import sys, sysconfig; sys.exit(0 if "
                 f"sys.version_info[:2] == (3, {minor}) and sys.maxsize > 2**32 "
                 "and sys.version_info.releaselevel == 'final' and sys.implementation.name == 'cpython' "
                 "and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)")
        result = subprocess.run([*candidate, "-I", "-c", check],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, "PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"})
        if result.returncode == 0:
            return candidate
    return None


def run(*cmd, **kwargs):
    subprocess.run(cmd, cwd=ROOT, check=True, **kwargs)


def create_cad_env(minor):
    local = local_python(minor)
    if local:
        run(*local, "-I", "-m", "venv", VENV)
        return

    print(f"將用 uv 在專案內準備 CAD 專用 Python 3.{minor}，系統的 Python 版本不變。", flush=True)
    # Keep the bootstrap disposable and the second interpreter private to this checkout.
    with tempfile.TemporaryDirectory(prefix="stepdraft-uv-") as temp:
        tools = Path(temp) / "tools"
        run(sys.executable, "-I", "-m", "venv", tools)
        run(tools / BIN / PYTHON, "-I", "-m", "pip", "install",
            "--only-binary=:all:", "--no-deps", UV_PACKAGE)
        env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(ROOT / ".venv-python"),
               "UV_CACHE_DIR": str(Path(temp) / "cache")}
        run(tools / BIN / ("uv.exe" if os.name == "nt" else "uv"),
            "venv", "--no-config", "--no-project", "--managed-python",
            "--python", f"3.{minor}", VENV, env=env)
    run(CAD, "-I", "-m", "ensurepip", "--upgrade")


def prepare(training=False):
    validate_host()
    minor = cad_minor(platform.system(), platform.machine())
    print("StepDraft · 主程式 Python", platform.python_version(), platform.machine(), flush=True)
    if not CAD.is_file():
        if VENV.exists():
            raise RuntimeError(".venv 不完整。請完整解壓縮至新資料夾再啟動。")
        create_cad_env(minor)

    # Never install into an unrelated interpreter, or overwrite a moved/invalid environment.
    probe = ("import sys, sysconfig, platform; print('CAD · Python', platform.python_version()); "
             "sys.exit(0 if sys.prefix != sys.base_prefix and sys.maxsize > 2**32 "
             f"and (3,12) <= sys.version_info[:2] <= (3,{minor}) "
             "and sys.version_info.releaselevel == 'final' and sys.implementation.name == 'cpython' "
             "and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)")
    # -I ignores PYTHONUTF8. Force UTF-8 also for Windows redirected output.
    if subprocess.run([CAD, "-I", "-X", "utf8", "-c", probe]).returncode:
        raise RuntimeError("CAD 環境不相容。請保留舊版，將新版本完整解壓縮到另一個資料夾。")

    marker = VENV / "stepdraft-packages.txt"
    digest = sha256(REQUIREMENTS.read_bytes()).hexdigest()
    previous = marker.read_text(encoding="ascii").splitlines() if marker.is_file() else []
    if previous[:1] != [digest] or (training and TRAIN_PACKAGE not in previous):
        packages = [TRAIN_PACKAGE] if training else []
        print("正在安裝本機 CAD 套件…", flush=True)
        run(CAD, "-I", "-m", "pip", "install", "--only-binary=:all:", "-r", REQUIREMENTS, *packages)
        imports = "import cadquery, ezdxf, pymupdf"
        if training:
            imports += "; from sklearn.ensemble import RandomForestClassifier"
        run(CAD, "-I", "-c", imports)
        marker.write_text("\n".join([digest, *packages]), encoding="ascii")
    return CAD


def main():
    parser = argparse.ArgumentParser(description="StepDraft 本機啟動程式")
    parser.add_argument("mode", choices=("draw", "train", "pdm", "connect"), nargs="?", default="draw")
    parser.add_argument("--check", action="store_true", help="試跑合成零件出圖與 PDM 分析後結束")
    args = parser.parse_args()
    os.environ.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
                      PIP_NO_INPUT="1", OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2",
                      MKL_NUM_THREADS="2", VECLIB_MAXIMUM_THREADS="2")
    for name in ("PYTHONHOME", "PYTHONPATH"):
        os.environ.pop(name, None)
    mode = "--check" if args.check and args.mode != "train" else args.mode
    try:
        cad = prepare(training=mode == "train")
        os.environ["STEPDRAFT_CAD_PYTHON"] = str(cad)
        run(sys.executable, "-u", "-X", "utf8", ROOT / "mac_trial.py", mode)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f"StepDraft 未完成。{exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
