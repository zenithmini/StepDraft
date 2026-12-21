"""Explicit, text-only one-shot reviews via local vendor CLIs on macOS.

Use `python3 cli_review.py login codex` or `... login grok` in a terminal.
Each vendor manages its own profile and browser sign-in. Never read tokens or
silently fall back to API keys. Grok's headless CLI takes the prompt in argv
and saves sessions. Treat local process and history visibility accordingly.
"""
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile


_LABEL = {"codex": "Codex", "grok": "Grok"}
_TIMEOUT = 100
_POLICY = "已有公司管理的個人設定。請資訊部門確認專用設定檔符合公司政策後再連線。"
_BAD_PROFILE = "無法使用安全的專用設定資料夾，請檢查家目錄及其權限。"


def _paths():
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
    if sys.platform == "win32":
        return None
    if not isinstance(provider, str) or provider not in _LABEL:
        return None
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
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError(_BAD_PROFILE)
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
            raise ValueError(_POLICY)
    base = _private_dir(home / ".stepdraft")
    isolated = _private_dir(_private_dir(base / "cli") / provider)
    config = _private_dir(isolated / ("." + provider))
    keep = ("LANG", "LC_CTYPE", "LC_ALL", "TERM", "USER", "LOGNAME",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY",
            "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({"PATH": os.pathsep.join(map(str, _paths())), "HOME": str(isolated),
                key: str(config), "NO_COLOR": "1"})
    if provider == "grok":
        env.update(GROK_DISABLE_AUTOUPDATER="1", GROK_MEMORY="0",
                   GROK_WRITE_FILE="0", GROK_WEB_FETCH="0", GROK_SUBAGENTS="0",
                   GROK_GOAL="0", GROK_LSP_TOOLS="0", GROK_SANDBOX="strict")
        for source in ("CURSOR", "CLAUDE"):
            for feature in ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS"):
                env[f"GROK_{source}_{feature}_ENABLED"] = "0"
    return env


def _setup(provider):
    # POSIX profile permissions and process group cleanup are required.
    if sys.platform == "win32":
        raise ValueError("Windows 請使用手動複製摘要，未啟用官方 CLI。")
    if not isinstance(provider, str) or provider not in _LABEL:
        raise ValueError("請選取 Codex 或 Grok。")
    executable = _find(provider)
    if executable is None:
        raise ValueError(f"找不到 {_LABEL[provider]}，請先安裝官方 CLI。")
    try:
        return executable, _environment(provider)
    except (OSError, RuntimeError):
        raise ValueError(_BAD_PROFILE) from None


def login(provider: str) -> None:
    """Only for an interactive local terminal. Never expose as an HTTP action."""
    executable, env = _setup(provider)
    args = [executable, "login"]
    if provider == "codex":
        args.extend(["-c", 'forced_login_method="chatgpt"'])
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-login-") as cwd:
            status = subprocess.run(args, cwd=cwd, env=env).returncode
    except OSError:
        status = 1
    if status:
        raise ValueError("官方 CLI 登入未完成，請確認帳號權限和公司政策。")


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
    # Grok documents -p <PROMPT>, unlike Codex's literal "-" stdin convention.
    # Avoid slash commands, option injection and @file expansion.
    if "@" in prompt or prompt.lstrip().startswith(("-", "/")):
        raise ValueError("請移除文字中的 @ 引用及開頭的命令符號。")
    args = [executable, "--no-auto-update", "--sandbox", "strict",
            "--permission-mode", "dontAsk", "--tools", "", "--no-memory",
            "--disable-web-search", "--no-subagents", "--no-plan",
            "--max-turns", "1", "--output-format", "plain"]
    for tool in ("Bash", "Edit", "Read", "Grep", "MCPTool", "WebFetch", "WebSearch"):
        args.extend(["--deny", tool])
    return [*args, "-p", prompt], b""


def ask(provider: str, prompt: str) -> str:
    """Run one review, without auto-retry or fallback to weaker settings."""
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000
            or any(ord(c) < 32 and c not in "\r\n\t" for c in prompt)
            or any(0xD800 <= ord(c) <= 0xDFFF for c in prompt)):
        raise ValueError("請提供不含控制字元的文字摘要，最多 32,000 字。")
    executable, env = _setup(provider)
    args, content = _review_args(executable, provider, prompt)
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-review-") as cwd:
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=cwd, env=env,
                                  start_new_session=True) as process:
                try:
                    output, _ = process.communicate(content, timeout=_TIMEOUT)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    raise ValueError("雲端回覆逾時，未自動重送。請檢查網路或稍後重試。") from None
    except OSError:
        raise ValueError("無法啟動官方 CLI，請檢查安裝及執行權限。") from None
    if process.returncode:
        raise ValueError("雲端請求失敗。請確認已透過 StepDraft 登入、官方 CLI 為最新版，且公司允許使用並有可用額度。")
    if len(output) > 65536:
        raise ValueError("雲端回覆過長，請縮小審查範圍。")
    reply = output.decode("utf-8", errors="replace").strip()
    if not reply or any(ord(c) < 32 and c not in "\r\n\t" for c in reply):
        raise ValueError("未收到可顯示的文字回覆，請確認登入及使用權限。")
    return reply


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "login":
        sys.exit("用法  python3 cli_review.py login codex  或  python3 cli_review.py login grok")
    try:
        login(sys.argv[2])
    except ValueError as error:
        sys.exit(str(error))
    print("官方 CLI 登入程序完成。請在 StepDraft 用範例測試連線。")
