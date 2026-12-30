"""Local vendor CLIs own credentials. Only confirmed reviews may include images."""
import binascii
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

import cli_platform


_LABEL = {"codex": "Codex", "grok": "Grok"}
_TIMEOUT = 100
_REPLY_LIMIT = 65536
_POLICY = "已有公司管理的個人設定。請資訊部門確認專用設定檔符合公司政策後再連線。"
_BAD_PROFILE = "無法使用安全的專用設定資料夾，請檢查家目錄及其權限。"

# Visual inspection only. Keep provider-side constraints simple and always
# validate target IDs, item counts and content against the local part as well.
_INSPECTION_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["decision", "findings"],
    "properties": {
        "decision": {"type": "string", "enum": ["PASS", "STOP", "REDRAW"]},
        "findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["kind", "target", "detail"],
            "properties": {
                "kind": {"type": "string", "enum": ["DIM", "HOLE", "GRIND", "NOTE"]},
                "target": {"type": "string"},
                "detail": {"type": "string"},
            },
        }},
    },
}


class CLIError(ValueError):
    """Only local, redacted messages may reach the browser."""


def _paths():
    if sys.platform == "win32":
        yield from cli_platform.windows_paths()
        return
    home = Path.home()
    candidates = [*os.get_exec_path(), "/opt/homebrew/bin", "/usr/local/bin",
                  home / ".local/bin", home / ".grok/bin", home / ".npm-global/bin",
                  "/usr/bin", "/bin"]
    # Never look up CLI programs in a project/extraction directory or via ".".
    excluded = {Path.cwd().resolve(), Path(__file__).resolve().parent}
    for path in dict.fromkeys(map(Path, candidates)):
        if not path.is_absolute():
            continue
        try:
            if path.resolve() not in excluded and not path.stat().st_mode & stat.S_IWOTH:
                yield path
        except (OSError, RuntimeError):
            continue


def _find(provider):
    if not isinstance(provider, str) or provider not in _LABEL:
        return None
    if sys.platform == "win32":
        return cli_platform.windows_find(provider)
    for path in _paths():
        candidate = path / provider
        try:
            mode = candidate.stat().st_mode
            if (stat.S_ISREG(mode) and not mode & stat.S_IWOTH
                    and os.access(candidate, os.X_OK)):
                # Some vendor launchers use the symlink name to select a mode.
                return str(candidate)
        except OSError:
            continue
    return None


def available(provider: str) -> bool:
    """Check installation, never login state. Does not run the CLI."""
    return _find(provider) is not None


def _private_dir(path):
    if sys.platform == "win32":
        return cli_platform.windows_private_dir(path)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise CLIError(_BAD_PROFILE)
    return path


def _environment(provider):
    key = provider.upper() + "_HOME"
    home = Path.home()
    # A dedicated profile must never silently omit per-user enterprise pins.
    # System MDM, /etc and service-level controls are still enforced by the CLI.
    roots = {home / ("." + provider)}
    if os.environ.get(key):
        roots.add(Path(os.environ[key]).expanduser())
    for root in roots:
        for filename in ("managed_config.toml", "requirements.toml"):
            try:
                (root / filename).lstat()
            except FileNotFoundError:
                continue
            raise CLIError(_POLICY)
    base = _private_dir(home / ".stepdraft")
    isolated = _private_dir(_private_dir(base / "cli") / provider)
    config = _private_dir(isolated / ("." + provider))
    keep = ("LANG", "LC_CTYPE", "LC_ALL", "TERM", "USER", "LOGNAME",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY",
            "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({"PATH": os.pathsep.join(map(str, _paths())), "HOME": str(isolated),
                key: str(config), "NO_COLOR": "1"})
    if sys.platform == "win32":
        env.update(cli_platform.windows_env(isolated))
    if provider == "grok":
        env.update(GROK_DISABLE_AUTOUPDATER="1", GROK_MEMORY="0",
                   GROK_WRITE_FILE="0", GROK_WEB_FETCH="0", GROK_SUBAGENTS="0",
                   GROK_WORKFLOWS="0", GROK_GOAL="0", GROK_LSP_TOOLS="0")
        for source in ("CURSOR", "CLAUDE"):
            for feature in ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS"):
                env[f"GROK_{source}_{feature}_ENABLED"] = "0"
    return env


def _setup(provider):
    if not isinstance(provider, str) or provider not in _LABEL:
        raise CLIError("請選取 Codex 或 Grok。")
    executable = _find(provider)
    if executable is None:
        raise CLIError(f"找不到 {_LABEL[provider]}，請先安裝官方 CLI。")
    try:
        return executable, _environment(provider)
    except (OSError, RuntimeError):
        raise CLIError(_BAD_PROFILE) from None


def _check_images(provider, images):
    """Only accept bounded in-memory CAD renders. No paths or user-named files."""
    if (provider != "codex" or not isinstance(images, tuple) or len(images) > 8
            or any(not isinstance(png, bytes) for png in images)
            or sum(map(len, images)) > 24 * 1024**2):
        raise CLIError("僅可送出本機預覽的圖片至 GPT，最多 8 張，共 24 MiB。")
    for png in images:
        if not _render_png(png):
            raise CLIError("審圖圖片格式或大小不符，請重新產生預覽。")


def _render_png(png):
    # Bound dimensions before invoking the decoder. Check framing, chunk CRCs
    # and termination without inflating pixel data in the launcher.
    if not (57 <= len(png) <= 8 * 1024**2 and
            png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")):
        return False
    if not all(0 < int.from_bytes(png[i:i+4], "big") <= 4096 for i in (16, 20)):
        return False
    pos, pixels = 8, False
    data = memoryview(png)
    while pos + 12 <= len(png):
        end = pos + 8 + int.from_bytes(data[pos:pos+4], "big")
        kind = png[pos+4:pos+8]
        if end + 4 > len(png) or binascii.crc32(data[pos+4:end]) != int.from_bytes(data[end:end+4], "big"):
            return False
        if kind == b"IEND":
            return pixels and end == pos+8 and end+4 == len(png)
        if kind == b"acTL" or (kind == b"IHDR" and pos != 8):
            return False
        pixels |= kind == b"IDAT" and end > pos+8
        pos = end + 4
    return False


def _invoke(args, env, *, timeout=15, content=None, status=False, cancel=None, images=()):
    """Don't log provider diagnostics, browser URLs, user identities or prompts."""
    capture = status or (content is not None and not images)
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-cli-") as cwd:
            if images:
                # --image is variadic. A named option after the last image
                # keeps the '-' stdin prompt separate from all image paths.
                args = args[:-1]
                for index, png in enumerate(images):
                    image = Path(cwd) / f"view-{index}.png"
                    image.write_bytes(png)
                    args.extend(["--image", image.name])
                schema = Path(cwd) / "schema.json"
                schema.write_text(json.dumps(_INSPECTION_SCHEMA), encoding="utf-8")
                final = Path(cwd) / "review.txt"
                args.extend(["--output-schema", schema.name, "--output-last-message", final.name, "-"])
            with subprocess.Popen(
                args, cwd=cwd, env=env, **cli_platform.popen_options(),
                stdin=subprocess.PIPE if content is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.PIPE if status else subprocess.DEVNULL,
            ) as process:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        wait = timeout if cancel is None else 0.25
                        out, err = process.communicate(content, timeout=wait)
                        if images and not process.returncode:
                            # Never interpret a progress line or CLI banner as a decision.
                            if not final.exists() or not stat.S_ISREG(final.lstat().st_mode):
                                raise CLIError("未取得 GPT 的最終審圖回覆，請確認 Codex CLI 支援圖片。")
                            with final.open("rb") as reply:
                                out = reply.read(_REPLY_LIMIT + 1)
                        return process.returncode, out or b"", err or b""
                    except subprocess.TimeoutExpired:
                        content = None
                        if cancel is not None and not cancel.is_set() and time.monotonic() < deadline:
                            continue
                        cli_platform.kill_tree(process)
                        if cancel is not None and cancel.is_set():
                            raise CLIError("已取消登入。") from None
                        raise CLIError("官方 CLI 回應逾時，未自動重送。請檢查網路或稍後重試。") from None
    except OSError:
        raise CLIError("無法啟動官方 CLI，請檢查安裝及執行權限。") from None


def _auth_command(provider):
    executable, env = _setup(provider)
    if provider == "codex":
        return [executable], env
    # Older third-party commands named grok may interpret 'whoami' as a prompt.
    args = [executable, "--no-auto-update"]
    code, help_text, _ = _invoke([*args, "--help"], env, status=True)
    if (code or b"Grok Build" not in help_text or
            not any(line.lstrip().startswith(b"whoami ") for line in help_text.splitlines())):
        raise CLIError("請安裝支援 grok whoami 的新版官方 Grok Build CLI。")
    return args, env


def auth_status(provider: str) -> str:
    """Use only documented local status operations. Never infer access from exit 0."""
    if not available(provider):
        return "missing"
    args, env = _auth_command(provider)
    if provider == "codex":
        code, out, err = _invoke([*args, "login", "status"], env, status=True)
        lines = (out + b"\n" + err).splitlines()
        if code == 0 and b"Logged in using ChatGPT" in lines:
            return "signed_in"
        if code == 1 and b"Not logged in" in lines:
            return "signed_out"
    else:
        code, out, _ = _invoke([*args, "whoami", "--format", "json"], env, status=True)
        if code == 0:
            try:
                account = json.loads(out)
            except ValueError:
                return "unknown"
            if isinstance(account, dict):
                if account.get("isAuthenticated") is True:
                    return "signed_in"
                if account.get("isAuthenticated") is False:
                    return "signed_out"
    return "unknown"


def login(provider: str, cancel=None) -> None:
    args, env = _auth_command(provider)
    if cancel is not None and cancel.is_set():
        raise CLIError("已取消登入。")
    flags = (["-c", 'forced_login_method="chatgpt"'] if provider == "codex" else ["--oauth"])
    code, _, _ = _invoke([*args, "login", *flags], env, timeout=240, cancel=cancel)
    if code:
        raise CLIError("官方 CLI 登入未完成，請確認帳號權限和公司政策。")


def logout(provider: str) -> None:
    args, env = _auth_command(provider)
    code, _, _ = _invoke([*args, "logout"], env, timeout=30)
    if code:
        raise CLIError("官方 CLI 登出未完成，請重新確認狀態。")


def _review_args(executable, provider, prompt):
    if provider == "codex":
        # Do not combine permission profiles with --sandbox. The latter would
        # override the deny-by-default filesystem profile on current clients.
        args = [executable, "exec", "--strict-config", "--skip-git-repo-check", "--ephemeral",
                "--ignore-user-config", "--color", "never"]
        for config in ('forced_login_method="chatgpt"', 'web_search="disabled"',
                       'default_permissions="stepdraft"',
                       'permissions.stepdraft.filesystem={":root"="deny"}',
                       'permissions.stepdraft.network.enabled=false',
                       'include_environment_context=false', 'project_doc_max_bytes=0'):
            args.extend(["-c", config])
        for feature in ("shell_tool", "view_image", "shell_snapshot", "apps",
                        "plugins", "hooks", "memories", "image_generation",
                        "multi_agent", "multi_agent_v2", "js_repl", "code_mode"):
            args.extend(["-c", f"features.{feature}=false"])
        return [*args, "-"], prompt.encode("utf-8")
    # With no positional prompt Grok Build reads -p input from stdin.
    # Avoid slash commands, option injection and @file expansion.
    if "@" in prompt or prompt.lstrip().startswith(("-", "/")):
        raise CLIError("請移除文字中的 @ 引用及開頭的命令符號。")
    args = [executable, "--no-auto-update", "--sandbox", "strict",
            "--permission-mode", "dontAsk", "--tools", "read_file", "--no-memory",
            "--disallowed-tools", "read_file,run_terminal_cmd,task,search_replace,write,web_fetch,web_search",
            "--disable-web-search", "--no-subagents", "--no-plan",
            "--max-turns", "1", "--output-format", "plain"]
    for tool in ("Bash", "Edit", "Write", "Read", "Grep", "MCPTool", "WebFetch", "WebSearch"):
        args.extend(["--deny", tool])
    return [*args, "-p"], prompt.encode("utf-8")


def ask(provider: str, prompt: str, *, images=()) -> str:
    """Run one review, without auto-retry or fallback to weaker settings."""
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000
            or any(ord(c) < 32 and c not in "\r\n\t" for c in prompt)
            or any(0xD800 <= ord(c) <= 0xDFFF for c in prompt)):
        raise CLIError("請提供不含控制字元的文字摘要，最多 32,000 字。")
    if images != ():
        _check_images(provider, images)
    executable, env = _setup(provider)
    args, content = _review_args(executable, provider, prompt)
    code, output, _ = _invoke(args, env, content=content, timeout=_TIMEOUT, images=images)
    if code:
        raise CLIError("雲端請求失敗。請確認已透過 StepDraft 登入、官方 CLI 為最新版，且公司允許使用並有可用額度。")
    if len(output) > _REPLY_LIMIT:
        raise CLIError("雲端回覆過長，請縮小審查範圍。")
    reply = output.decode("utf-8", errors="replace").strip()
    if not reply or any(ord(c) < 32 and c not in "\r\n\t" for c in reply):
        raise CLIError("未收到可顯示的文字回覆，請確認登入及使用權限。")
    return reply


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "login":
        sys.exit("用法  python3 cli_review.py login codex  或  python3 cli_review.py login grok")
    try:
        login(sys.argv[2])
        if auth_status(sys.argv[2]) != "signed_in":
            raise CLIError("無法確認登入狀態，請重新檢查。")
    except ValueError as error:
        sys.exit(str(error))
    print("官方 CLI 登入程序完成。請在 StepDraft 用範例測試連線。")
