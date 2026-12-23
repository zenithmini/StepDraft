"""Pinned, per-checkout LibreDWG packages. Only the launcher invokes install()."""
from hashlib import file_digest
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parent / ".venv" / "libredwg"
COMMANDS = ("dwg2dxf", "dxf2dwg", "dwgread")
VERSION = "0.15"
# LibreDWG's release dist.sha256, Homebrew/core arm64_sequoia bottle, GNU source.
WINDOWS = "d1470a554df855d6adc6423e6e6dc564ff1ac64506d552c34816ce6b454e23da"
SEQUOIA = "1bd96cc918ad05f71961a904a31dc7b9a48b80bc77d4270777a70d3e7e2ffd4f"
SOURCE = "0be320387464f1ef272cd0fdfe89ef3cebe2f9e01de53371a98e4baf6e7784ac"
PACKAGES = {
    "win-x64": ("https://github.com/LibreDWG/libredwg/releases/download/0.15/libredwg-0.15-win64.zip", WINDOWS),
    "mac-arm64": ("https://ghcr.io/v2/homebrew/core/libredwg/blobs/sha256:" + SEQUOIA, SEQUOIA),
    "source": ("https://ftp.gnu.org/gnu/libredwg/libredwg-0.15.tar.xz", SOURCE),
    # pkg-config is required by the GNU configure script but does not ship with Xcode.
    "pkgconf-x86_64": (
        "https://files.pythonhosted.org/packages/df/ea/3d7f83f95f53190d1b9abb9f67b5dfdc3ece092110a0bc1fc60115dcfad9/"
        "pkgconf-3.0.7.post0-py3-none-macosx_10_9_x86_64.whl",
        "3a688f02e12602b4a2be79d9a54ed598d5c44fc2fe042a7501aae53054e4688d"),
    "pkgconf-arm64": (
        "https://files.pythonhosted.org/packages/bf/67/fcd20a9e78fd6bba952e982a86e98e0240a95a216143eab389cbef045d43/"
        "pkgconf-3.0.7.post0-py3-none-macosx_11_0_arm64.whl",
        "47cbf6889d84297b9a4e1741ae016daa4e198f3ec8bab7ce74554cc50b77cce4"),
}
# Also validate cached binaries before use, including the libraries loaded by them.
FILES = {
    "win-x64": {
        "dwg2dxf.exe": "0d6dcd09bbc2c9639fcece144f0f50e017c95d0b188aab54f410a3a73d6ba8c6",
        "dxf2dwg.exe": "403f419825abc8bc58fe7f84628456903b4d2c62bd0791af5b434eea69f62306",
        "dwgread.exe": "b12d0468e75759a544718dcfc0b7e07cb02020e113d28969f76e351f61380436",
        "libiconv-2.dll": "ff31fa811f9c07cc7fdaa68c9e8bca3a7b4fdf6e0a079a58175ea58ba139c7ae",
        "libredwg-0.dll": "2d88ce61663c0d3a88a5a9c05a068171c3e19c88a8b3fa5c9107c327a1d19dc9",
    },
    "mac-arm64": {
        "dwg2dxf": "ce8a72facb832aa8c7532746184f10209475fcb6e623249d7e2c70c9e0eb94c1",
        "dxf2dwg": "00dcc7938ab3bcf6c7373e5b04e8c8a78dd3ac237b63c4be8d261cbf0d125142",
        "dwgread": "1a8eb50331402f6792462fbf6ef6fc5a372484105942e189f3b6e23fd98b7b14",
        "libredwg.0.dylib": "9ebcddc34f6c407e974a8acd25ed04193c6118f613d7e7e5507ec63949e14afc",
    },
}


def target():
    if sys.platform == "win32" and sysconfig.get_platform() == "win-amd64":
        return "win-x64"
    if sys.platform == "darwin":
        arch = platform.machine()
        if arch == "arm64" and int(platform.mac_ver()[0].split(".")[0] or 0) >= 15:
            return "mac-arm64"
        if arch in ("arm64", "x86_64"):
            return "source-" + arch
    return None


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def valid(folder, key):
    try:
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            return False
        if key in FILES:
            expected = FILES[key]
        else:
            # Locally built executables vary by compiler and SDK.
            marker = folder / "checksums"
            if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 256:
                return False
            expected = dict(zip(COMMANDS, marker.read_text(encoding="ascii").splitlines(), strict=True))
        if {item.name for item in folder.iterdir()} - set(expected) - {"checksums", ".DS_Store"}:
            return False
        for name, checksum in expected.items():
            path = folder / name
            if not path.is_file() or path.is_symlink() or digest(path) != checksum:
                return False
            if name in COMMANDS and not os.access(path, os.X_OK):
                return False
        return True
    except (OSError, ValueError):
        return False


def cached():
    key = target()
    if key and not ROOT.is_symlink() and not ROOT.is_junction():
        path = ROOT / (VERSION + "-" + key)
        if valid(path, key):
            return path
    return None


def download(package, archive):
    url, expected = PACKAGES[package]
    request = Request(url, headers={"User-Agent": "StepDraft LibreDWG installer"})
    if package == "mac-arm64":
        # Anonymous public GHCR access. Do not forward this header on redirects.
        request.add_unredirected_header("Authorization", "Bearer QQ==")
    deadline = time.monotonic() + 120
    with urlopen(request, timeout=25) as response, archive.open("xb") as output:
        if not response.geturl().startswith("https://"):
            raise RuntimeError("下載來源未使用 HTTPS。")
        while chunk := response.read(256 * 1024):
            if time.monotonic() > deadline or output.tell() + len(chunk) > 24 * 1024**2:
                raise RuntimeError("套件下載逾時或大小超出限制。")
            output.write(chunk)
    if digest(archive) != expected:
        raise RuntimeError("下載檔案的 SHA-256 不符，已停止安裝。")


def unpack(archive, folder, package):
    # Never extract a supplied pathname, symlink, or additional program.
    if package == "win-x64":
        with zipfile.ZipFile(archive) as bundle:
            for name in FILES[package]:
                with bundle.open(name) as source, (folder / name).open("xb") as output:
                    shutil.copyfileobj(source, output)
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            for name in FILES[package]:
                subdir = "bin" if name in COMMANDS else "lib"
                member = bundle.getmember(f"libredwg/{VERSION}/{subdir}/{name}")
                if not member.isfile():
                    raise RuntimeError("套件檔案格式不符。")
                with bundle.extractfile(member) as source, (folder / name).open("xb") as output:
                    shutil.copyfileobj(source, output)
                (folder / name).chmod(0o700)


def _build_env(work):
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
           "LC_ALL": "C", "CFLAGS": "-O0 -g0"}
    if shutil.which("pkg-config", path=env["PATH"]) is None:
        package = "pkgconf-" + platform.machine()
        archive = work / "pkgconf.whl"
        download(package, archive)
        tool = work / "pkg-config"
        with zipfile.ZipFile(archive) as bundle:
            tool.write_bytes(bundle.read("pkgconf/.bin/pkgconf"))
        tool.chmod(0o700)
        env["PATH"] = str(work) + os.pathsep + env["PATH"]
        env["PKG_CONFIG"] = str(tool)
    return env


def build(archive, folder):
    # Older macOS and Intel bottles predate important DWG reader fixes.
    # Build the pinned GNU distribution instead, without installing system files.
    print("正在本機編譯 LibreDWG，首次準備可能需要幾分鐘。", flush=True)
    with tempfile.TemporaryDirectory(prefix="stepdraft-build-") as tmp:
        work = Path(tmp)
        with tarfile.open(archive, "r:xz") as bundle:
            bundle.extractall(work, filter="data")
        source = work / ("libredwg-" + VERSION)
        env = _build_env(work)
        for args in (
            ["./configure", "--disable-shared", "--enable-static", "--disable-bindings",
             "--disable-docs", "--disable-python", "--disable-json", "--disable-dependency-tracking",
             "--disable-werror", "--disable-Werror"],
            ["/usr/bin/make", "-j2", "-C", "src", "libredwg.la"],
            ["/usr/bin/make", "-j2", "-C", "programs", *COMMANDS],
        ):
            result = subprocess.run(args, cwd=source, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
            if result.returncode:
                # Keep the compiler diagnostic in the local terminal, out of the browser.
                print(result.stdout[-3000:].decode("utf-8", errors="replace"), file=sys.stderr)
                result.check_returncode()
        for name in COMMANDS:
            shutil.copyfile(source / "programs" / name, folder / name)
            (folder / name).chmod(0o700)
        (folder / "checksums").write_text("\n".join(digest(folder / n) for n in COMMANDS),
                                          encoding="ascii")


def install(key, probe):
    package = "source" if key.startswith("source-") else key
    if package == "source":
        if subprocess.run(["/usr/bin/xcode-select", "-p"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=10).returncode:
            raise RuntimeError("此 Mac 需要 Apple 命令列工具。請執行 xcode-select --install 後再啟動。")
    print(f"正在下載 GNU LibreDWG {VERSION} 並驗證套件（{key}）…", flush=True)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.is_junction():
        raise RuntimeError("無法使用工具目錄連結。")
    dest = ROOT / (VERSION + "-" + key)
    with tempfile.TemporaryDirectory(prefix="setup-", dir=ROOT) as tmp:
        archive, stage = Path(tmp) / "download", Path(tmp) / "tools"
        download(package, archive)
        stage.mkdir(mode=0o700)
        if package == "source":
            build(archive, stage)
        else:
            unpack(archive, stage, package)
        if not valid(stage, key) or not probe(stage):
            raise RuntimeError("LibreDWG 未通過完整性或執行測試。")
        # Publish only after validation. Preserve a failed installation if replacing fails.
        old = Path(tmp) / "previous"
        if dest.exists():
            if dest.is_symlink() or dest.is_junction() or not dest.is_dir():
                raise RuntimeError("無法使用現有工具目錄。")
            allowed = set(FILES.get(key, COMMANDS)) | {"checksums", ".DS_Store"}
            if any(p.name not in allowed or not p.is_file() or p.is_symlink() for p in dest.iterdir()):
                raise RuntimeError("現有工具目錄包含其他檔案。請將 StepDraft 解壓縮到新資料夾。")
            dest.rename(old)
        try:
            stage.rename(dest)
        except OSError:
            if old.exists() and not dest.exists():
                old.rename(dest)
            raise
    return dest
