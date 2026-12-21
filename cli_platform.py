"""Platform-specific native CLI discovery, profile isolation and process cleanup."""
import os
from pathlib import Path
import re
import signal
import stat
import subprocess


_PROJECT = Path(__file__).resolve().parent
_X64 = "x86_64-pc-windows-msvc"


def _local(path):
    # No UNC/device paths, drive-relative components, or implicit cwd lookup.
    return path.is_absolute() and not path.drive.startswith("\\") and ".." not in path.parts


def _trusted_location(path):
    return (_local(path) and not path.is_relative_to(_PROJECT)
            and path != Path.cwd().resolve())


def windows_paths():
    """Return only existing, absolute CLI search roots, never the checkout."""
    home = Path.home()
    paths = []
    if os.environ.get("LOCALAPPDATA"):
        paths.append(Path(os.environ["LOCALAPPDATA"]) / "Programs/OpenAI/Codex/bin")
    if os.environ.get("GROK_HOME"):
        paths.append(Path(os.environ["GROK_HOME"]) / "bin")
    paths.extend((home / ".grok/bin", home / ".local/bin"))
    if os.environ.get("APPDATA"):
        paths.append(Path(os.environ["APPDATA"]) / "npm")
    paths.extend(Path(item.strip('"')) for item in os.get_exec_path())
    for directory in dict.fromkeys(paths):
        try:
            # The native Codex installer uses a junction to a versioned directory.
            if (_trusted_location(directory) and directory.is_dir()
                    and _trusted_location(directory.resolve(strict=True))):
                yield directory
        except (OSError, RuntimeError):
            continue


def _native_candidates(directory, provider):
    yield directory / (provider + ".exe")
    if provider == "codex":
        # npm's .cmd and .ps1 shims would parse prompt text through a shell.
        # Select the bundled native binary directly for all three npm layouts.
        scope = directory / "node_modules/@openai"
        for package in (scope / "codex/node_modules/@openai/codex-win32-x64",
                        scope / "codex-win32-x64", scope / "codex"):
            vendor = package / "vendor" / _X64
            yield vendor / "bin/codex.exe"
            yield vendor / "codex/codex.exe"


def windows_find(provider):
    if provider not in ("codex", "grok"):
        return None
    for directory in windows_paths():
        for candidate in _native_candidates(directory, provider):
            try:
                if not candidate.is_file():
                    continue
                target = candidate.resolve(strict=True)
                if target.suffix.lower() == ".exe" and _trusted_location(target.parent):
                    return str(candidate)
            except (OSError, RuntimeError):
                continue
    return None


def _private_acl(path):
    """Verify CPython's protected 0700 DACL, also when reusing a profile."""
    import ctypes as c
    from ctypes.wintypes import DWORD

    security = c.WinDLL("advapi32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    owner, descriptor, sddl = c.c_void_p(), c.c_void_p(), c.c_wchar_p()
    # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION.
    result = security.GetNamedSecurityInfoW(c.c_wchar_p(str(path)), 1, 5,
                                           c.byref(owner), None, None, None,
                                           c.byref(descriptor))
    if result:
        raise c.WinError(result)
    try:
        # TokenUser starts with a pointer to the user's SID. The current process
        # token pseudo-handle is valid on all supported Windows versions (10+).
        token = c.create_string_buffer(128)
        size = DWORD()
        if not security.GetTokenInformation(c.c_void_p(-4), 1, token, len(token), c.byref(size)):
            raise c.WinError(c.get_last_error())
        if not owner.value or not (security.EqualSid(owner, c.c_void_p.from_buffer(token))
                                   or security.IsWellKnownSid(owner, 26)):  # Administrators
            return False
        if not security.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, 4, c.byref(sddl), None):
            raise c.WinError(c.get_last_error())
        # Full, inheritable access only to owner rights, SYSTEM and administrators.
        return bool(re.fullmatch(r"D:P(?:AI)?(?:\(A;OICI;FA;;;(?:OW|S-1-3-4|SY|BA)\))+",
                                 sddl.value or ""))
    finally:
        if sddl:
            kernel.LocalFree(sddl)
        kernel.LocalFree(descriptor)


def windows_private_dir(path):
    """The caller creates each path component separately, starting at .stepdraft."""
    base = Path.home() / ".stepdraft"
    if not _local(path) or not path.is_relative_to(base):
        raise PermissionError("Invalid StepDraft profile path")
    # Verify parents from the top down so lstat never traverses a junction
    # hidden behind a previously unchecked parent.
    ancestor = base
    for child in path.relative_to(base).parts:
        _check_directory(ancestor)
        ancestor = ancestor / child
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass  # lstat below rejects links as well as unrelated files.
    _check_directory(path)
    return path


def _check_directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise PermissionError("Invalid StepDraft profile directory")
    if os.name == "nt" and not _private_acl(path):
        raise PermissionError("Unsafe StepDraft profile permissions")


def windows_env(isolated):
    """Windows process essentials while keeping CLI settings per provider."""
    keys = ("SYSTEMROOT", "WINDIR", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMW6432", "COMMONPROGRAMFILES", "OS", "USERNAME", "PROCESSOR_ARCHITECTURE")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    if env.get("SYSTEMROOT"):
        env["COMSPEC"] = str(Path(env["SYSTEMROOT"]) / "System32/cmd.exe")
    appdata = windows_private_dir(isolated / "AppData")
    tmp = windows_private_dir(isolated / "Temp")
    env.update(HOME=str(isolated), USERPROFILE=str(isolated), HOMEDRIVE=isolated.drive,
               HOMEPATH=str(isolated)[len(isolated.drive):],
               APPDATA=str(windows_private_dir(appdata / "Roaming")),
               LOCALAPPDATA=str(windows_private_dir(appdata / "Local")),
               TMP=str(tmp), TEMP=str(tmp))
    return env


def popen_options():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(process):
    """Cancel only StepDraft's child process group on timeout or explicit cancellation."""
    if process.poll() is not None:
        return
    if os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    root = Path(os.environ.get("SYSTEMROOT", ""))
    if _local(root):
        try:
            subprocess.run([str(root / "System32/taskkill.exe"), "/PID", str(process.pid),
                            "/T", "/F"], timeout=5, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        process.kill()
