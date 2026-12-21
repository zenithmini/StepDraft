"""Read-only cp-pdm documents client. Only the user login endpoint accepts POST.

The origin is fixed at construction. Requests never follow redirects, reuse
cookies, accept document-supplied URLs or persist account data.
"""
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import re
import ssl
import time
from urllib.parse import urlencode, urlsplit


_FILE_LIMIT = 40 * 1024 * 1024
_JSON_LIMIT = 16 * 1024 * 1024
_PAGE_SIZE = 200
_MAX_DOCS = 10_000
_TIMEOUT = 30
_BAD_URL = "請輸入 PDM 的 HTTPS 網址，可含 /api。HTTP 僅限本機 127.0.0.1 或 [::1]。"
_BAD_DATA = "PDM 回傳資料格式異常，請核對伺服器網址與版本。"
_CHANGED = "PDM 文件清單有變動或不完整，請重新掃描。"
_LIMIT_MSG = "PDM 檔案不得超過 40 MiB。"


def _number(value):
    if type(value) is not int or value < 1:
        raise ValueError("PDM 識別碼必須為正整數。")
    return value


def _bearer(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,8192}", token):
        raise ValueError("PDM 登入憑證格式無效，請重新登入。")
    return token


def _endpoint(url):
    if (not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,2048}", url)
            or any(c in url for c in "?#@\\%")):
        raise ValueError(_BAD_URL)
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError(_BAD_URL) from None
    if (not host or port == 0 or parsed.path not in ("", "/", "/api", "/api/")
            or parsed.netloc.endswith(":") or parsed.scheme not in ("http", "https")
            or (parsed.scheme == "http" and host not in ("127.0.0.1", "::1"))):
        raise ValueError(_BAD_URL)
    authority = f"[{host}]" if ":" in host else host
    if port:
        authority += f":{port}"
    if parsed.netloc.lower() != authority:
        raise ValueError(_BAD_URL)
    return host, port, f"{parsed.scheme}://{authority}", parsed.scheme == "https"


class _Failure(Exception):
    """Only fixed, non-confidential error text leaves the transport."""


def _receive(response, binary, deadline):
    code = response.status
    if 300 <= code < 400:
        raise _Failure("PDM 要求重新導向。已停止，請使用服務本身的正確 HTTPS 網址。")
    if code == 401:
        raise _Failure("PDM 帳號驗證失敗或登入已過期，請重新登入。")
    if code == 403:
        if response.getheader("X-PDM-Must-Change-Password") == "1":
            raise _Failure("請先登入 PDM 網頁完成密碼變更。")
        raise _Failure("PDM 拒絕存取。請確認帳號權限，下載 CAD 原檔須有工程師或管理員權限。")
    if code == 404:
        raise _Failure("找不到 PDM 文件、版本或衍生檔，請確認網址並重新掃描。")
    if code == 429:
        raise _Failure("PDM 存取次數達上限，請稍後再試。")
    if code != 200:
        raise _Failure(f"PDM 服務回傳 HTTP {code}，請檢查服務狀態。")
    if response.getheader("Content-Encoding", "identity").lower() != "identity":
        raise _Failure(_BAD_DATA)
    limit = _FILE_LIMIT if binary else _JSON_LIMIT
    too_large = _LIMIT_MSG if binary else "PDM 清單過大，請縮小查詢範圍。"
    length = response.getheader("Content-Length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,15}", length) or response.chunked:
            raise _Failure(_BAD_DATA)
        if int(length) > limit:
            raise _Failure(too_large)
    data = bytearray()
    # FastAPI streams CAD downloads without a Content-Length.
    while True:
        if time.monotonic() > deadline:
            raise TimeoutError
        chunk = response.read1(min(256 * 1024, limit + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > limit:
            raise _Failure(too_large)
    if not data or (length is not None and int(length) != len(data)):
        raise _Failure("PDM 回覆為空或傳輸不完整，請重新讀取。")
    return bytes(data)


class Client:
    def __init__(self, url: str, *, ca_file=None, token=None):
        self._host, self._port, self.origin, secure = _endpoint(url)
        self._tls = None
        self._token = None if token is None else _bearer(token)
        if secure:
            try:
                self._tls = ssl.create_default_context()
                if ca_file:
                    self._tls.load_verify_locations(cafile=ca_file)
            except (OSError, ValueError, TypeError):
                raise ValueError("無法載入公司 CA 憑證，請確認 PEM 檔案。") from None

    def _request(self, path, *, form=None, binary=False):
        headers = {"Accept-Encoding": "identity", "Accept": "*/*" if binary else "application/json"}
        if form is not None:
            if path != "/api/auth/login":
                raise ValueError("不允許修改 PDM 資料。")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            if not self._token:
                raise ValueError("請先登入 PDM。")
            headers["Authorization"] = "Bearer " + self._token
        deadline = time.monotonic() + (180 if binary else 60)
        try:
            if self._tls is not None:
                conn = HTTPSConnection(self._host, self._port, context=self._tls, timeout=_TIMEOUT)
            else:
                conn = HTTPConnection(self._host, self._port, timeout=_TIMEOUT)
            try:
                conn.request("GET" if form is None else "POST", path, form, headers)
                with conn.getresponse() as response:
                    data = _receive(response, binary, deadline)
            finally:
                conn.close()
            return data if binary else json.loads(data)
        except _Failure as exc:
            raise ValueError(str(exc)) from None
        except ssl.SSLError:
            raise ValueError("PDM 的 TLS 驗證或握手失敗，請檢查網址與公司 CA 憑證。") from None
        except TimeoutError:
            raise ValueError("PDM 連線或下載逾時，請檢查內網或 VPN。") from None
        except (OSError, HTTPException):
            raise ValueError("無法連線至 PDM 或傳輸中斷，請確認網址、內網或 VPN。") from None
        except (ValueError, RecursionError):
            raise ValueError(_BAD_DATA) from None

    def login(self, username, password):
        self._token = None
        if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
            raise ValueError("請輸入 PDM 帳號及密碼。")
        body = urlencode({"username": username.strip(), "password": password}).encode("ascii")
        result = self._request("/api/auth/login", form=body)
        if not isinstance(result, dict) or str(result.get("token_type", "bearer")).lower() != "bearer":
            raise ValueError(_BAD_DATA)
        self._token = _bearer(result.get("access_token"))

    def me(self) -> dict:
        user = self._request("/api/auth/me")
        if not isinstance(user, dict) or user.get("role") not in ("admin", "engineer", "viewer"):
            raise ValueError(_BAD_DATA)
        return user

    def projects(self) -> list[dict]:
        rows = self._request("/api/projects")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(_BAD_DATA)
        for row in rows:
            _number(row.get("id"))
        return rows

    def documents(self, kind: str, project_id: int | None, q: str):
        if kind not in ("model_3d", "drawing_2d") or not isinstance(q, str):
            raise ValueError("請確認查詢類型與條件。")
        params = dict(doc_type=kind, released_only="true", include_obsolete="false", limit=_PAGE_SIZE)
        if project_id is not None:
            params["project_id"] = _number(project_id)
        if q.strip():
            params["q"] = q.strip()
        seen = set()
        total = None
        while total is None or len(seen) < total:
            params["offset"] = len(seen)
            page = self._request("/api/documents?" + urlencode(params))
            if not isinstance(page, dict) or type(page.get("total")) is not int:
                raise ValueError(_BAD_DATA)
            if total is not None and page["total"] != total:
                raise ValueError(_CHANGED)
            total = page["total"]
            if total > _MAX_DOCS:
                raise ValueError("單一類型超過一萬份文件，請用專案或圖號縮小範圍。")
            rows = page.get("items")
            if (not isinstance(rows, list) or len(rows) > _PAGE_SIZE
                    or len(rows) + len(seen) > total or (not rows and total > len(seen))):
                raise ValueError(_CHANGED)
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError(_BAD_DATA)
                doc_id = _number(row.get("id"))
                project = row.get("project")
                if (doc_id in seen or row.get("doc_type") != kind or row.get("state") == "obsolete"
                        or (project_id is not None and (not isinstance(project, dict)
                                                        or project.get("id") != project_id))):
                    raise ValueError(_CHANGED)
                seen.add(doc_id)
                yield row

    def document(self, doc_id: int) -> dict:
        result = self._request(f"/api/documents/{_number(doc_id)}")
        if not isinstance(result, dict) or _number(result.get("id")) != doc_id:
            raise ValueError(_CHANGED)
        return result

    def download(self, doc_id: int, version: dict, *, rendition: bool = False) -> bytes:
        if not isinstance(version, dict):
            raise ValueError(_BAD_DATA)
        prefix = f"/api/documents/{_number(doc_id)}/versions/{_number(version.get('id'))}"
        if rendition:
            # The version's sha256 and size describe the native CAD original only.
            kinds = version.get("renditions")
            if not isinstance(kinds, list) or "step" not in kinds:
                raise ValueError("此版本缺少 STEP 衍生檔，請先在 PDM 確認轉檔狀態。")
            payload = self._request(prefix + "/rendition/step?download=true", binary=True)
            if b"ISO-10303-21" not in payload[:4096].upper():
                raise ValueError("PDM 回傳的衍生檔缺少 STEP 檔頭。")
            return payload
        size, digest = version.get("size"), version.get("sha256")
        if type(size) is not int or size < 1 or not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest):
            raise ValueError("PDM 的原檔大小或 SHA-256 資料不完整。")
        if size > _FILE_LIMIT:
            raise ValueError(_LIMIT_MSG)
        payload = self._request(prefix + "/download", binary=True)
        if len(payload) != size or sha256(payload).hexdigest() != digest.lower():
            raise ValueError("PDM 原檔的大小或 SHA-256 比對失敗，請重新掃描。")
        return payload
