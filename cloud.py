"""Opt-in, one review request at a time. The browser never receives credentials."""
from getpass import getpass
from http.client import HTTPSConnection, HTTPException
import json
import re
import secrets
from time import monotonic
import sys
from threading import Lock

from accounts import Accounts
from duet import Dialogue
import preferences
from inspection import Inspections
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


# Deliberately independent of CAD, example stores, CP-PDM, browser text and names.
# Only these public teaching questions can become review content.
QUESTIONS = {
    "views": ("視圖與投影", "從單一 STEP 實體產生第三角法加工圖時，如何選正視方向、對齊三視圖並判斷是否需要剖視？"),
    "dimensions": ("選擇必要尺寸", "如何從外形、台階和孔群選取必要尺寸，區分加工尺寸與參考尺寸，避免漏標與封閉尺寸鏈？"),
    "layout": ("標註位置與避讓", "如何安排尺寸、尺寸界線、孔群引線及文字的間距，降低互相遮蔽或跨越視圖的機會？"),
    "bores": ("孔、沉孔與孔群", "如何判斷孔徑、孔深、階梯孔及重複孔群需要哪些標註與視圖？哪些資訊無法只憑幾何判斷？"),
    "datums": ("加工基準與公差", "選擇加工基準、配合與公差前，需要向設計及製程人員取得哪些功能與檢驗條件？"),
    "layers": ("圖層與線型", "如何區分可見輪廓、隱藏線、中心線、尺寸、備註與圖框，檢查 CAD 圖層、線型及列印線寬？"),
    "quality": ("驗證 3D 與 2D 對應", "如何檢驗 STEP 特徵和 2D 標註的對應品質，分辨重複尺寸、不確定的視圖配對與真正漏標？"),
}
FORMATS = {
    "checklist": ("檢查清單", "請列出可逐項核對的檢查清單。"),
    "example": ("虛構零件示例", "請以自行虛構的零件示範判斷步驟，清楚標明假設。"),
    "rules": ("自動出圖規則", "請整理成可用簡單幾何測試的判斷規則、例外和需人工確認的條件。"),
}


def catalog():
    return {name: {key: value[0] for key, value in group.items()}
            for name, group in (("questions", QUESTIONS), ("formats", FORMATS))}


def teaching_question(topic, form):
    if (not isinstance(topic, str) or topic not in QUESTIONS or
            not isinstance(form, str) or form not in FORMATS):
        raise ValueError("請選擇通用製圖問題和回答方式。")
    return "\n".join(("請以繁體中文說明一般機械製圖原則，參考 JIS B 0001 常用規則。",
                      QUESTIONS[topic][1], FORMATS[form][1],
                      "未提供實際圖檔。請勿使用工具、讀取檔案、猜測設計公差或宣稱已驗證合規。"))


class Review:
    def __init__(self):
        self.lock = Lock()
        self._guard = Lock()
        self._pending = {}
        self._dialogues = {}
        self.inspections = Inspections(self)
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
  0   只在本機試用或手動複製通用問題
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
        with self._guard:
            self.accounts.action(operation, data)
            if operation != "status":
                self._pending.clear()
                self._dialogues.clear()
                self.inspections.clear()
        return self.status()

    def close(self):
        with self._guard:
            self._pending.clear()
            self._dialogues.clear()
            self.inspections.clear()
        self.accounts.close()

    def preview(self, data):
        # No network, file or user data access. Short-lived receipts are process-local.
        if set(data) != {"provider", "topic", "format"}:
            raise ValueError("僅允許預覽通用問題。")
        provider = data["provider"]
        prompt = teaching_question(data["topic"], data["format"])
        with self._guard:
            if provider == "manual":
                return dict(provider=provider, prompt=prompt)
            if provider not in self.status()["methods"]:
                raise ValueError("請確認已登入所選服務。")
            now = monotonic()
            self._pending = {k: v for k, v in self._pending.items() if v[0] > now}
            if len(self._pending) >= 8:
                self._pending.pop(next(iter(self._pending)))
            ticket = secrets.token_urlsafe(32)
            self._pending[ticket] = (now + 300, provider, prompt)
            return dict(provider=provider, prompt=prompt, ticket=ticket)

    def ask(self, data):
        if (set(data) != {"provider", "ticket", "confirmed"} or data["confirmed"] is not True
                or not isinstance(data["ticket"], str)):
            raise ValueError("請預覽通用問題，並確認本次內容及接收服務。")
        provider = data["provider"]
        with self._guard:
            # Consume before I/O, even on timeouts. Never retry a confirmed send.
            entry = self._pending.pop(data["ticket"], None)
            if (not entry or monotonic() >= entry[0] or provider != entry[1]
                    or provider not in self.status()["methods"]):
                raise ValueError("確認已失效，請重新預覽並核對接收服務。")
            prompt = entry[2]
            if not self.lock.acquire(blocking=False):
                raise ValueError("上一則請求仍在等待回應，請稍後重新預覽。")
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

    def duet(self, action, data):
        with self._guard:
            now = monotonic()
            sessions = self._dialogues
            for key in list(sessions):
                if sessions[key][0] <= now:
                    del sessions[key]
            if action == "preview":
                profile = preferences.active()
                data = dict(data)
                if data.pop("version", preferences.version(profile)) != preferences.version(profile):
                    raise ValueError(preferences.STALE)
                flow = Dialogue(data, profile)
                while len(sessions) >= 8:
                    del sessions[next(iter(sessions))]
                key, ticket = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
                sessions[key] = (now+300, ticket, flow)
                return dict(id=key, ticket=ticket, groups=flow.preview())

            key = data.get("id")
            if not isinstance(key, str) or action not in ("cancel", "next"):
                raise ValueError("請重新開啟雙 AI 協作。")
            if action == "cancel" and set(data) == {"id"}:
                sessions.pop(key, None)
                return dict(done=True)
            session = sessions.get(key)
            if (action != "next" or not session or not session[1]
                    or data.get("ticket") != session[1]):
                raise ValueError("授權已使用或失效，請重新核對。")
            flow = session[2]
            if flow.version != preferences.version(preferences.active()):
                del sessions[key]
                raise ValueError(preferences.STALE)
            fields = {"id", "ticket"}
            if not flow.step:
                fields.add("confirmed")
                flags = data.get("confirmed")
                if (not isinstance(flags, list) or len(flags) != len(flow.groups)
                        or any(flag is not True for flag in flags)):
                    raise ValueError("請逐項核對接收服務與所有可能的訊息。")
            if set(data) != fields:
                raise ValueError("不接受其他資料。")
            if not {"grok", "codex"} <= set(self.status()["methods"]):
                del sessions[key]
                raise ValueError("請先登入 Grok 和 ChatGPT。")
            provider, prompt = flow.outgoing()
            if not self.lock.acquire(blocking=False):
                raise ValueError("上一則請求仍在等待回應。")
            # Burn this receipt before I/O. Concurrent cancellation also invalidates the next step.
            sessions[key] = (now+300, None, flow)
        try:
            reply = self.accounts.review(provider, prompt)
            with self._guard:
                if key not in sessions or monotonic() >= sessions[key][0]:
                    raise ValueError("協作已停止或授權已失效。")
                if flow.version != preferences.version(preferences.active()):
                    del sessions[key]
                    raise ValueError(preferences.STALE)
                result = flow.receive(reply)
                if result["done"]:
                    del sessions[key]
                else:
                    result["ticket"] = secrets.token_urlsafe(32)
                    sessions[key] = (monotonic()+300, result["ticket"], flow)
                return result
        except Exception:
            with self._guard:
                sessions.pop(key, None)
            raise
        finally:
            self.lock.release()
