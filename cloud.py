"""Opt-in, one text request at a time. The browser never receives credentials."""
from getpass import getpass
from http.client import HTTPSConnection, HTTPException
import json
import re
import sys
from threading import Lock

from accounts import Accounts
import cli_review
import openbot_mcp

API_HOSTS = {"openai": "api.openai.com", "xai": "api.grok.com"}


def api_review(provider, model, key, prompt):
    # Fixed hosts only. Never follow redirects or add tools, drawings or file IDs.
    host = API_HOSTS[provider]
    body = json.dumps(dict(model=model, input=prompt, store=False,
                           max_output_tokens=1500), ensure_ascii=False).encode()
    conn = HTTPSConnection(host, timeout=95)
    try:
        conn.request("POST", "/v1/responses", body, {
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        status = response.status
        raw = response.read(1024 * 1024 + 1)
    except (HTTPException, OSError):
        raise ValueError("API 連線失敗或逾時，請先確認公司網路與服務的用量紀錄。") from None
    finally:
        conn.close()
    if status in (401, 403):
        raise ValueError("API 拒絕存取。請確認金鑰、專案及模型授權。")
    if status == 429:
        raise ValueError("API 額度或頻率已達限制，請先確認用量。")
    if status != 200 or len(raw) > 1024 * 1024:
        raise ValueError("API 未回傳完整回覆。請核對模型代號及 Responses API 支援情形。")
    try:
        result = json.loads(raw)
        if result.get("status") == "completed":
            answer = "\n".join(c["text"] for part in result["output"] if part["type"] == "message"
                               for c in part["content"] if c["type"] == "output_text")
            if answer.strip():
                return answer.replace(key, "[已隱藏金鑰]")
    except (TypeError, AttributeError, KeyError, ValueError):
        pass
    raise ValueError("未收到完整文字建議，請至服務端確認結果。")


class Review:
    def __init__(self):
        self.lock = Lock()
        self.accounts = Accounts(self.lock)
        self.extra = None
        self.preferred = "manual"

    def setup(self):
        if sys.platform == "win32":
            raise ValueError("Windows 請從 StepDraft 網頁右上角登入 AI 帳號。")
        if not sys.stdin.isatty():
            raise ValueError("請從本機終端機執行 connect_ai.command。")
        print("""
選擇公司核准的登入方式
  1   GPT   ·  登入官方 Codex CLI
  2   Grok  ·  登入官方 Grok CLI
  3   OpenBot  ·  連接指定代理的 MCP
  4   OpenAI API  ·  另需 API 授權及額度
  5   Grok API    ·  另需 API 授權及額度
  0   只在本機試用或手動複製摘要
官方 CLI 登入會保留登入狀態。API 和 MCP 金鑰只在本次執行期間使用。
請勿輸入聊天網站密碼或 Cookie。""")
        choice = input("輸入 0 到 5，再按 Return  ").strip() or "0"
        if choice in ("1", "2"):
            name = "codex" if choice == "1" else "grok"
            cli_review.login(name)
            self.preferred = name
        elif choice == "3":
            url = input("OpenBot MCP 網址（含 /mcp）  ").strip()
            agent = input("指定的 Agent ID（agent- 開頭）  ").strip()
            token = getpass("MCP 金鑰（輸入時隱藏）  ").strip()
            if not token or not agent.startswith("agent-"):
                raise ValueError("缺少有效的 MCP 金鑰或 Agent ID。")
            self.extra = ("openbot", (url, token, agent))
            self.preferred = "openbot"
        elif choice in ("4", "5"):
            name = "openai" if choice == "4" else "xai"
            print("將使用 https://" + API_HOSTS[name] + "/v1/responses，費用由公司 API 專案負擔。")
            model = input("公司核准的模型代號  ").strip()
            key = getpass("API 金鑰（輸入時隱藏）  ").strip()
            if not re.fullmatch(r"[a-zA-Z0-9._:-]{1,160}", model) or not re.fullmatch(r"[!-~]{10,1024}", key):
                raise ValueError("請確認模型代號和 API 金鑰格式。")
            self.extra = (name, (model, key))
            self.preferred = name
        elif choice != "0":
            raise ValueError("請選擇 0 至 5。")

    def status(self):
        return self.accounts.snapshot(self.preferred, self.extra[0] if self.extra else None)

    def auth(self, operation, data):
        self.accounts.action(operation, data)
        return self.status()

    def close(self):
        self.accounts.close()

    def ask(self, data):
        provider, prompt = data.get("provider"), data.get("prompt")
        if data.get("confirmed") is not True or provider not in self.status()["methods"]:
            raise ValueError("請先設定並確認送出的服務。")
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= len(prompt) <= 5000 or "\x00" in prompt:
            raise ValueError("請確認摘要不為空白且不超過 5000 字。")
        if not self.lock.acquire(blocking=False):
            raise ValueError("上一則請求仍在等待回應，請稍後再試。")
        try:
            if provider in ("grok", "codex"):
                answer = self.accounts.review(provider, prompt)
            elif provider == "openbot":
                answer = openbot_mcp.ask(*self.extra[1], prompt)
            else:
                answer = api_review(provider, *self.extra[1], prompt)
            return {"answer":answer[:12000]}
        finally:
            self.lock.release()
