"""One text task for a dedicated OpenBot agent. No tool discovery or file access.

Wire format: https://github.com/openbot-hub/openbot/blob/main/docs/openbot-mcp.md
"""
from http.client import HTTPConnection, HTTPSConnection
import json
import re
from threading import Thread
import time
from urllib.parse import urlsplit
from uuid import uuid4


_TIMEOUT = 110
_LIMIT = 1024 * 1024
_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
_SLOW = "OpenBot 等待逾時。任務可能仍在執行，請先在 OpenBot 查看紀錄，避免重複送出。"
_FAILED = "OpenBot 連線中斷或回覆不完整。請先在 OpenBot 查看任務紀錄，避免重複送出。"
_BAD_URL = "請使用 OpenBot 提供的本機 HTTP 或遠端 HTTPS 網址，路徑須為 /mcp。"


class _Problem(Exception):
    """Only fixed, user-facing text may escape this module."""


def _endpoint(url):
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except (TypeError, ValueError):
        raise _Problem(_BAD_URL) from None
    if (not host or port == 0 or parsed.path not in ("/mcp", "/mcp/") or
            parsed.username is not None or any(c in url for c in "?#\\%") or
            not re.fullmatch(r"[!-~]+", url)):
        raise _Problem(_BAD_URL)
    if parsed.scheme == "https":
        return HTTPSConnection, host, port
    if parsed.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        # OpenBot's local HTTP listener checks for an exact IPv4 Host header.
        return HTTPConnection, "127.0.0.1" if host == "localhost" else host, port
    raise _Problem(_BAD_URL)


def _read_result(response, request_id):
    """Read one JSON-RPC reply. Discard progress events, never execute requests."""
    content_type = response.headers.get_content_type()
    if content_type == "application/json":
        data = response.read(_LIMIT + 1)
        if len(data) <= _LIMIT:
            return json.loads(data)
    elif content_type == "text/event-stream":
        remaining, event = _LIMIT, []
        while remaining > 0:
            line = response.readline(remaining + 1)
            remaining -= len(line)
            if remaining < 0:
                break
            if line.startswith(b"data:"):
                event.append(line[5:].lstrip().rstrip(b"\r\n"))
            if not line.strip() and event:
                message = json.loads(b"\n".join(event))
                if isinstance(message, dict) and message.get("id") == request_id:
                    return message
                event.clear()
            if not line:
                break
    raise _Problem(_FAILED)


class _Client:
    def __init__(self, url, token, deadline):
        self.transport, self.host, self.port = _endpoint(url)
        self.deadline = deadline
        self.sequence = 0
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + token,
        }

    def remaining(self):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError
        return seconds

    def post(self, method, params):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if method != "notifications/initialized":
            self.sequence += 1
            body["id"] = self.sequence
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if len(payload) > 512 * 1024:
            raise _Problem("文字超過 OpenBot 的請求大小上限，請縮短後再送出。")
        # Direct HTTP only. Never follow redirects, use proxy settings or retry a POST.
        connection = self.transport(self.host, self.port, timeout=min(35, self.remaining()))
        try:
            connection.connect()
            connection.sock.settimeout(min(35, self.remaining()))
            connection.request("POST", "/mcp", payload, self.headers)
            with connection.getresponse() as response:
                if response.status in (401, 403):
                    raise _Problem("OpenBot 拒絕連線，請確認 MCP 網址、金鑰與 Tasks 權限。")
                if response.status in (200, 202, 204) and "id" not in body:
                    return
                if response.status != 200:
                    raise _Problem(_FAILED)
                session = response.getheader("Mcp-Session-Id")
                if method == "initialize" and session:
                    if not re.fullmatch(r"[!-~]{1,512}", session):
                        raise _Problem(_FAILED)
                    self.headers["Mcp-Session-Id"] = session
                message = _read_result(response, self.sequence)
        finally:
            connection.close()
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or
                message.get("id") != self.sequence or "error" in message or
                not isinstance(message.get("result"), dict)):
            raise _Problem(_FAILED)
        return message["result"]

    def tool(self, name, **args):
        result = self.post("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            raise _Problem("OpenBot 無法完成要求。請查看任務紀錄、Agent ID、Tasks 權限及用量。")
        content = result.get("structuredContent")
        if not isinstance(content, dict):
            raise _Problem(_FAILED)
        return content

    def run(self, agent, prompt):
        info = self.post("initialize", {
            "protocolVersion": _VERSIONS[0], "capabilities": {},
            "clientInfo": {"name": "StepDraft", "version": "1.0"},
        })
        version = info.get("protocolVersion")
        if version not in _VERSIONS:
            raise _Problem("OpenBot 的 MCP 版本不相容，請確認兩端軟體版本。")
        self.headers["MCP-Protocol-Version"] = version
        self.post("notifications/initialized", {})
        started = self.tool("start_task", agentId=agent, text=prompt, requestId=uuid4().hex)
        receipt = started.get("receipt")
        if not isinstance(receipt, str) or not 1 <= len(receipt) <= 128:
            raise _Problem(_FAILED)
        while self.remaining() > 1:
            seconds = max(1, min(20, int(self.remaining()) - 1))
            reply = self.tool("wait_for_task", receipt=receipt, seconds=seconds)
            if reply.get("receipt") != receipt:
                raise _Problem(_FAILED)
            state = reply.get("state")
            if state == "completed":
                answer = reply.get("answer")
                if isinstance(answer, str) and answer.strip():
                    return answer.strip()
                raise _Problem("OpenBot 已完成任務，但沒有可顯示的文字。請在 OpenBot 查看結果。")
            if state == "waiting_for_person":
                raise _Problem("任務正在等待人工確認，請到 OpenBot 查看該任務。")
            if state not in ("queued", "starting", "running"):
                raise _Problem("OpenBot 任務未完成，請在 OpenBot 查看狀態。")
            time.sleep(0.25)
        raise TimeoutError


def ask(url: str, token: str, agent_id: str, prompt: str) -> str:
    """Send one reviewed text prompt. Return plain text or a safe error."""
    if (not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,512}", token)
            or not isinstance(agent_id, str) or not re.fullmatch(r"agent-[\w.-]{1,122}", agent_id)):
        raise ValueError("請設定 OpenBot MCP 金鑰與包含 agent- 前綴的 Agent ID。")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 50_000:
        raise ValueError("請提供非空白且不超過 50,000 字的摘要。")
    deadline = time.monotonic() + _TIMEOUT
    outcome = {}

    def worker():
        try:
            answer = _Client(url, token, deadline).run(agent_id, prompt)
            outcome["answer"] = answer.replace(token, "[已隱藏金鑰]")
        except _Problem as error:
            outcome["error"] = str(error)
        except TimeoutError:
            outcome["error"] = _SLOW
        except Exception:
            # Never forward exception text, response bodies, credentials or paths.
            outcome["error"] = _FAILED

    # Bound the entire wait even if DNS stalls or an endless stream trickles in.
    thread = Thread(target=worker, daemon=True)
    thread.start()
    thread.join(_TIMEOUT)
    if "answer" not in outcome:
        raise ValueError(outcome.get("error", _SLOW))
    return outcome["answer"]
