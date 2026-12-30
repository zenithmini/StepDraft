"""Per-process sign-in state. Credentials always stay with the vendor CLI."""
from threading import Event, RLock, Thread
from time import monotonic

import cli_review

PROVIDERS = ("codex", "grok")
READY = ("signed_in", "verified")
MESSAGES = {
    "checking": "正在檢查官方工具與本機登入狀態。",
    "missing": "找不到官方工具。安裝後請重新檢查。",
    "signed_out": "請在官方登入頁選擇公司帳號與工作區。",
    "signing_in": "請在預設瀏覽器完成授權後回到這裡。若未開啟，請取消後重試。",
    "signed_in": "已確認本機登入。可測試公司帳號是否有使用權限。",
    "verified": "上次雲端請求已收到回覆。",
    "testing": "正在等候測試回覆，請勿重複送出。",
    "signing_out": "正在登出這台電腦的 StepDraft 帳號。",
    "unknown": "無法確認登入狀態。請檢查官方工具版本與公司授權。",
    "error": "操作未完成，請重新檢查。",
}
PENDING = {"refresh": "checking", "login": "signing_in", "logout": "signing_out", "test": "testing"}
TEST_PROMPT = "請只回覆 OK。"


def _status(provider):
    try:
        state = cli_review.auth_status(provider)
        return state, MESSAGES[state]
    except cli_review.CLIError as exc:
        return "unknown", str(exc)
    except Exception:
        return "unknown", MESSAGES["unknown"]


class Accounts:
    def __init__(self, request_lock):
        self.request_lock = request_lock
        self._lock = RLock()
        self._jobs = {}
        self._state = {}
        self._closed = False
        self._preferred = None
        self._reviewing = None

    def snapshot(self, preferred="manual", extra=None):
        with self._lock:
            accounts = {}
            for provider in PROVIDERS:
                state, message = self._state.get(provider, ("checking", MESSAGES["checking"]))
                accounts[provider] = {"state": state, "message": message}
            methods = [p for p in PROVIDERS if accounts[p]["state"] in READY]
            if extra:
                methods.append(extra)
            selected = next((p for p in (self._preferred, preferred, *methods) if p in methods), "manual")
            return {"methods": methods, "preferred": selected, "accounts": accounts}

    def action(self, action, data):
        with self._lock:
            if self._closed:
                raise ValueError("本機服務正在關閉。")
            if action == "status" and not data:
                # Polling only reads snapshots. Probe once at startup and on request.
                for provider in PROVIDERS:
                    if provider not in self._state:
                        self._start(provider, "refresh")
                return
            provider = data.get("provider")
            confirmed = action in ("logout", "test")
            keys = {"provider", "confirmed"} if confirmed else {"provider"}
            if (action not in (*PENDING, "cancel") or provider not in PROVIDERS
                    or set(data) != keys or (confirmed and data["confirmed"] is not True)):
                raise ValueError("請確認所選服務及操作。")
            state = self._state.get(provider, (None,))[0]
            if action == "cancel":
                if state != "signing_in" or provider not in self._jobs:
                    raise ValueError("目前沒有等待中的登入。")
                self._jobs[provider][1].set()
                self._state[provider] = (state, "正在取消登入並重新檢查帳號。")
                return
            if provider in self._jobs or provider == self._reviewing:
                raise ValueError("此服務仍在處理上一個操作，請稍後再試。")
            if confirmed and state not in READY:
                raise ValueError("請先登入並確認帳號狀態。")
            if action == "login" and state in READY:
                raise ValueError("已登入，切換帳號請先登出。")
            self._start(provider, action)

    def _start(self, provider, action):
        if action == "test" and not self.request_lock.acquire(blocking=False):
            raise ValueError("上一則請求仍在等待回應，請稍後再試。")
        cancel = Event()
        job = Thread(target=self._run, args=(provider, action, cancel), daemon=True)
        self._jobs[provider] = job, cancel
        state = PENDING[action]
        self._state[provider] = state, MESSAGES[state]
        try:
            job.start()
        except RuntimeError:
            del self._jobs[provider]
            self._state[provider] = "error", MESSAGES["error"]
            if action == "test":
                self.request_lock.release()
            raise

    def _run(self, provider, action, cancel):
        result = "error", MESSAGES["error"]
        try:
            if action == "test":
                self._request(provider, TEST_PROMPT, test=True)
                return
            failure = ""
            try:
                if action == "login":
                    cli_review.login(provider, cancel)
                elif action == "logout":
                    cli_review.logout(provider)
            except cli_review.CLIError as exc:
                failure = str(exc)
            state, message = _status(provider)
            # The browser callback may have completed just as the user cancelled.
            if action == "login" and state == "signed_out":
                message = ("已取消登入。" if cancel.is_set() else
                           failure or "未完成登入，請重新登入並在官方頁面確認授權。")
            if action == "logout" and state == "signed_in":
                message = failure or "仍為登入狀態，請重新登出。"
            result = state, message
        except Exception:
            # Never forward a subprocess exception or its arguments to the UI.
            pass
        finally:
            with self._lock:
                if action == "test":
                    self.request_lock.release()
                else:
                    self._state[provider] = result
                    if action == "login" and result[0] == "signed_in":
                        self._preferred = provider
                del self._jobs[provider]

    def review(self, provider, prompt, *, images=()):
        """The caller holds request_lock. Block logout until this review finishes."""
        with self._lock:
            if (self._closed or provider in self._jobs or
                    self._state.get(provider, (None,))[0] not in READY):
                raise ValueError("請先確認登入狀態。")
            self._reviewing = provider
        try:
            return self._request(provider, prompt, test=False, images=images)
        finally:
            with self._lock:
                self._reviewing = None

    def _request(self, provider, prompt, *, test, images=()):
        state, message = _status(provider)
        try:
            if state != "signed_in":
                raise ValueError("無法確認登入，未送出請求。請重新檢查帳號。")
            try:
                if images:
                    answer = cli_review.ask(provider, prompt, images=images)
                else:
                    answer = cli_review.ask(provider, prompt)
                if test and answer.strip().upper().rstrip(".。!") != "OK":
                    raise cli_review.CLIError("未收到預期的 OK 回覆。請確認官方工具版本與帳號授權。")
            except Exception as exc:
                state, message = _status(provider)
                reason = (str(exc) if isinstance(exc, cli_review.CLIError)
                          else "雲端請求未完成，請確認帳號授權與網路。")
                if state == "signed_in":
                    message = reason
                raise ValueError(reason) from None
            state, message = "verified", MESSAGES["verified"]
            return answer
        finally:
            with self._lock:
                self._state[provider] = state, message

    def close(self):
        with self._lock:
            self._closed = True
            jobs = list(self._jobs.values())
            for _, cancel in jobs:
                cancel.set()
        deadline = monotonic() + 6
        for thread, _ in jobs:
            thread.join(max(deadline - monotonic(), 0))
