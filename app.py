"""Private local UI for StepDraft. CAD parsing runs in a disposable process."""
import argparse
from base64 import b64encode
from collections import Counter
from cad_runtime import cad_python
from machining import session as shop
import learning
import inspection
import preferences
from layout_choices import STRATEGIES, grades
import libredwg_tools
import references
import secrets
import pdm
import folder_pairs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
MAX_BYTES = 40*1024*1024
CAPACITY = BoundedSemaphore(1)
TYPES = {"dxf":"application/octet-stream","dwg":"application/octet-stream",
         "pdf":"application/pdf","zip":"application/zip","svg":"image/svg+xml"}


def data_url(path):
    return "data:"+TYPES[path.suffix[1:]]+";base64,"+b64encode(path.read_bytes()).decode("ascii")


def results(folder):
    info = next(folder.glob("*.json"))
    meta = json.loads(info.read_text(encoding="utf-8"))
    data = {k:meta[k] for k in ("name","size","hole_count","warnings","family","score")}
    if "machining" in meta:
        data["machining"] = meta["machining"]
    data["frame"] = meta.get("frame","standard")
    data["dimension_plan"] = meta.get("dimension_plan", [])
    data["layers"] = meta.get("layers", {})
    data["layout"] = meta.get("layout", "BASE")
    data["layout_options"] = meta.get("layout_options", {})
    data["grades"] = grades(data["layout_options"])
    data["preference_version"] = preferences.version(meta.get("dimension_preferences", {}))
    data["preference_count"] = len(meta.get("dimension_preferences", {}))
    data["style"] = meta.get("dimension_style", learning.DEFAULT)
    data["bore_types"] = dict(Counter(h["kind"] for h in meta.get("holes", [])))
    data["preview"] = data_url(info.with_suffix(".svg"))
    data["files"] = {k:data_url(info.with_suffix("."+k)) for k in ("dxf","dwg","pdf","zip")
                     if info.with_suffix("."+k).is_file()}
    return data


def process(payload, filename, orientation, frame="standard", template=None, *, layout="BASE", review="", redraw=None):
    with tempfile.TemporaryDirectory(prefix="stepdraft-") as tmp:
        folder = Path(tmp)
        source = folder / "part.step"
        source.write_bytes(payload)
        (folder/"name.txt").write_text(filename,encoding="utf-8")
        if frame in ("dwg", "dxf"):
            path = folder / ("template." + frame)
            path.write_bytes(template)
            frame = str(path)
        elif frame not in ("standard", "none"):
            raise ValueError("無效的圖框選項。")
        env = references._worker_env()
        env["STEPDRAFT_DATA"] = str(learning.data_root())
        for key in ("LIBREDWG_BIN", "_STEPDRAFT_DWG_FAILED", "MKL_NUM_THREADS"):
            if key in os.environ:
                env[key] = os.environ[key]
        if redraw:
            (folder/"plan.json").write_text(json.dumps(redraw), encoding="utf-8")
        flags = {"": [], "part": ["--machining"], "demo": ["--machining-demo"]}[review]
        result = subprocess.run([cad_python(), "-X", "utf8", str(ROOT/"convert.py"),"--job", *flags,
                                 "--orientation",orientation,"--frame",frame,"--layout",layout,str(source)],
                                cwd=folder,env=env,timeout=180,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if result.returncode:
            details = folder/"error.txt"
            if details.is_file():
                raise ValueError(details.read_text(encoding="utf-8")[:240])
            raise ValueError("模型處理失敗。請確認為單一有效實體，或簡化複雜曲面後再試。")
        data = results(folder/"result")
        if review:
            data["_review"] = json.loads((folder/"review.json").read_text(encoding="utf-8"))
            inspection.evidence(folder, data["_review"], data, template, redraw)
        return data


def framed_drawing(query, payload, *, approved=None):
    # The browser supplies bytes, never a path to open on the host.
    args = parse_qs(query)
    mode = args.get("mode", [""])[0]
    size = args.get("size", [""])[0]
    orientation = args.get("orientation", ["auto"])[0]
    layout = args.get("layout", ["BASE"])[0]
    if layout not in ("BASE", *STRATEGIES):
        raise ValueError("不支援的排版方案。")
    if (mode not in ("standard", "none", "dwg", "dxf") or orientation not in ("auto", "original")
            or not size.isdecimal() or len(size) > 9 or int(size) > MAX_BYTES):
        raise ValueError("請檢查圖框選項與零件大小。")
    size = int(size)
    part, template = payload[:size], payload[size:]
    if not 0 < len(template) <= MAX_BYTES or (mode in ("none", "standard") and template != b"-"):
        raise ValueError("圖框檔案大小或格式不符。")
    if size:
        name = args.get("name", [""])[0].replace(chr(92), "/").split("/")[-1]
        if (len(name)>255 or Path(name).suffix.lower() not in (".step", ".stp")
                or b"ISO-10303-21" not in part[:4096].upper()):
            raise ValueError("請選擇有效的 STEP 檔。")
    else:
        source = ROOT / "examples" / "MP-120.step"
        name, part, orientation = source.name, source.read_bytes(), "auto"
    review = args.get("review", [""])[0]
    if approved:
        plan, previous = approved
        if layout != plan["layout"] or review not in ("part", "demo"):
            raise ValueError(inspection.RELOAD)
        data = process(part, name, orientation, mode, template, layout=layout, review=review, redraw=plan)
        current = data["_review"]["inspection"]
        if (current["fingerprint"] != previous["fingerprint"]
                or data["layout"] != plan["layout"] or data["redraw"]["actions"] != plan["actions"]):
            raise ValueError(inspection.RELOAD)
        if not previous["placed"] <= current["placed"]:
            raise ValueError("重畫會移除原有尺寸，請保留原圖並核對標註空間。")
        if any(f["level"] == "error" for f in current["audit"]["findings"]):
            raise ValueError("重畫後仍有尺寸、孔位或工法錯誤。已保留原圖，請先核對本機清單。")
        if not data["redraw"]["changes"] and layout == "BASE":
            raise ValueError("圖上無法安全補標，請檢查審圖結果並另加詳圖。")
        data["redraw"]["findings"] = current["audit"]["findings"]
        data["redraw"]["preview"] = "data:image/png;base64," + b64encode(current["images"][0]).decode("ascii")
        return data
    if review:
        if review not in ("part", "demo"):
            raise ValueError("無效的加工審圖模式。")
        return process(part, name, orientation, mode, template, layout=layout, review=review)
    if layout != "BASE":
        return process(part, name, orientation, mode, template, layout=layout)
    return process(part, name, orientation, mode, template)


class Service(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Avoid keeping uploaded part names in HTTP access logs.
        pass

    def respond(self, value, status=200, mime="application/json; charset=utf-8"):
        body = value if isinstance(value,bytes) else json.dumps(value, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Security-Policy","default-src 'self'; connect-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src data: 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.send_header("X-Content-Type-Options","nosniff")
            # WebKit sends Origin: null on same-origin POSTs under no-referrer.
            # Keep the local origin for these requests and omit external referrers.
            self.send_header("Referrer-Policy","same-origin")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def local_host(self):
        return (self.server.server_address[0] == "127.0.0.1" and
                self.headers.get("Host") in (f"127.0.0.1:{self.server.server_port}",
                                            f"localhost:{self.server.server_port}"))

    def do_GET(self):
        if not self.local_host():
            return self.respond({"error": "限本機連線。"}, 403)
        route = urlsplit(self.path).path
        if route in ("/","/index.html"):
            return self.respond((ROOT/"index.html").read_bytes(),mime="text/html; charset=utf-8")
        if route in ("/preferences.js", "/preferences.css", "/duet.js", "/duet.css", "/inspection.js", "/inspection.css", "/decision.js", "/teach.js", "/teach.css", "/pdm.js", "/pdm.css", "/session.js", "/auth.js", "/auth.css"):
            mime = "text/javascript" if route.endswith(".js") else "text/css"
            return self.respond((ROOT/route[1:]).read_bytes(), mime=mime+"; charset=utf-8")
        if route.startswith("/machining/"):
            # A fixed allowlist, no local directory browsing or user paths.
            asset = route.removeprefix("/machining/")
            if asset in ("workbench.js", "vendor.js", "scene.js", "software.js", "panel.html", "style.css"):
                mime = {".js":"text/javascript", ".html":"text/html", ".css":"text/css"}[Path(asset).suffix]
                return self.respond((ROOT/"machining"/"ui"/asset).read_bytes(), mime=mime+"; charset=utf-8")
            if asset in ("sample.step", "variant.step", "reference.pdf", "legend.csv"):
                mime = {"reference.pdf":"application/pdf","legend.csv":"text/csv"}.get(asset,"application/octet-stream")
                return self.respond((ROOT/"examples"/"machining"/asset).read_bytes(), mime=mime)
        if route == "/api/frame-example.dxf":
            if not CAPACITY.acquire(blocking=False):
                return self.respond({"error":"正在出圖，請稍後重試。"},503)
            try:
                worker = subprocess.run([cad_python(), "-X", "utf8", str(ROOT/"make_frame.py")],
                    env=references._worker_env(), timeout=45, check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if b"SECTION" not in worker.stdout or not worker.stdout.rstrip().endswith(b"EOF"):
                    raise ValueError
                return self.respond(worker.stdout, mime=TYPES["dxf"])
            except (subprocess.SubprocessError, ValueError, OSError):
                return self.respond({"error":"無法建立空白圖框，請檢查本機 CAD 安裝。"},500)
            finally:
                CAPACITY.release()
        if route=="/api/sample":
            if getattr(self.server, "sample", False) is None:
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"正在處理其他零件，請稍後重試。"},503)
                try:
                    source = ROOT/"examples"/"MP-120.step"
                    self.server.sample = process(source.read_bytes(), source.name, "auto")
                except Exception:
                    return self.respond({"error":"重繪範例失敗。請檢查安裝及本機設定。"},500)
                finally:
                    CAPACITY.release()
            if getattr(self.server, "sample", None) is not None:
                return self.respond(self.server.sample)
            sample = ROOT/"examples"/"MP-120"
            try:
                return self.respond(results(sample))
            except (OSError,StopIteration):
                return self.respond({"error":"範例圖檔不完整，仍可匯入自己的零件。"},404)
        return self.respond({"error":"找不到資源。"},404)

    def ai_request(self, url):
        expected = "http://" + self.headers.get("Host", "")
        if (self.headers.get("Origin") != expected or self.headers.get("X-StepDraft") != "local"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.respond({"error":"無法驗證網頁來源。請用啟動程式開啟的本機分頁，或在瀏覽器貼上終端機顯示的完整網址。"},403)
        portal = getattr(self.server, "portal", None)
        if portal and portal.session and not secrets.compare_digest(
                self.headers.get("X-PDM-Session", "").encode(), portal.session.encode()):
            return self.respond({"error":"此分頁未連接本機工作階段，請使用終端機顯示的完整網址。"},403)
        action = url.path.removeprefix("/ai/")
        if action in ("review", "review/preview") or action.startswith(("auth/", "duet/", "inspect/")):
            if not portal or not portal.session:
                return self.respond({"error":"請從本機啟動網址開啟 StepDraft。"},403)
            if url.query or self.headers.get_content_type() != "application/json":
                return self.respond({"error":"無效的帳號操作。"},400)
        if (action == "frame" or action.startswith("machining/")) and (not portal or not portal.session):
            return self.respond({"error":"請使用本機啟動網址。"},403)
        limit = MAX_BYTES if action == "reference" else 32_768
        if action.startswith("preferences/"):
            if not portal or not portal.session:
                return self.respond({"error":"請從本機啟動網址開啟 StepDraft。"},403)
            operation = action.removeprefix("preferences/")
            mime = self.headers.get_content_type()
            if url.query or not (
                operation == "import" and mime in ("application/octet-stream", "application/pdf", "text/plain")
                or operation in ("list", "remove") and mime == "application/json"
            ):
                return self.respond({"error":"請選擇帶批註的 PDF 或貼上批註紀錄。"},400)
            if operation == "import":
                limit = preferences.LIMIT
        if action == "frame":
            limit = 2 * MAX_BYTES
        if action.startswith("machining/"):
            if action == "machining/reference":
                limit = shop.LIMIT
            elif action in ("machining/state", "machining/update") and self.headers.get_content_type() == "application/json":
                limit = 4 * 1024 * 1024
            else:
                return self.respond({"error":"無效的工法操作。"},400)
        if action in ("pdm/approve", "folder/approve"):
            # A review can include hundreds of dimension and datum decisions.
            limit = 256 * 1024
        if action.startswith("folder/"):
            if not portal or not portal.session:
                return self.respond({"error":"請從本機啟動網址開啟 StepDraft。"},403)
            if action == "folder/analyze":
                limit = 2 * MAX_BYTES
            elif action == "folder/scan":
                limit = 4 * 1024 * 1024
        length = self.headers.get("Content-Length","")
        if not length.isdecimal() or len(length)>10 or not 0<int(length)<=limit:
            return self.respond({"error":"請確認送出資料的大小。"},413)
        try:
            self.connection.settimeout(60)
            payload = self.rfile.read(int(length))
            if len(payload)!=int(length):
                return self.respond({"error":"未讀到完整資料。"},400)
            if action.startswith("preferences/"):
                if operation == "list":
                    return self.respond(preferences.update(operation, json.loads(payload)))
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"本機正在出圖，請稍後再變更偏好。"},503)
                try:
                    result = preferences.update(operation, payload if operation == "import" else json.loads(payload))
                    if result["changed"]:
                        self.server.sample = None
                    return self.respond(result)
                finally:
                    CAPACITY.release()
            if action.startswith("machining/"):
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"正在處理其他零件，請稍後重試。"},503)
                try:
                    operation = action.removeprefix("machining/")
                    return self.respond(shop.handle(self.server, operation, url.query, payload))
                except subprocess.TimeoutExpired:
                    return self.respond({"error":"參考圖處理逾時，請簡化後重試。"},408)
                finally:
                    CAPACITY.release()
            if action == "frame":
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"正在出圖，請稍後重試。"},503)
                try:
                    token = self.headers.get("X-StepDraft-Plan")
                    approved = self.server.review.inspections.take(
                        token, getattr(self.server, "machining_jobs", {})) if token else None
                    data = framed_drawing(url.query, payload, approved=approved)
                    return self.respond(shop.register(self.server, data))
                except subprocess.TimeoutExpired:
                    return self.respond({"error":"處理逾時，請簡化零件或圖框。"},408)
                finally:
                    CAPACITY.release()
            if action == "reference":
                ext = parse_qs(url.query).get("ext",[""])[0]
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"正在處理其他零件，請稍後重試。"},503)
                try:
                    return self.respond(references.summarize(payload, ext))
                finally:
                    CAPACITY.release()
            if action == "folder/analyze":
                data = {"id": parse_qs(url.query).get("id", [""])[0]}
            else:
                data = json.loads(payload)
            if not isinstance(data,dict):
                return self.respond({"error":"無效的參數。"},400)
            if action.startswith("inspect/"):
                return self.respond(self.server.review.inspections.handle(
                    action.removeprefix("inspect/"), data, getattr(self.server, "machining_jobs", {})))
            if action.startswith("duet/"):
                return self.respond(self.server.review.duet(action.removeprefix("duet/"), data))
            if action.startswith("auth/"):
                return self.respond(self.server.review.auth(action.removeprefix("auth/"), data))
            if action == "standards" and portal:
                return self.respond(learning.overview())
            if action.startswith(("pdm/", "folder/")) and portal:
                operation = action.split("/",1)[1]
                if not CAPACITY.acquire(blocking=False):
                    return self.respond({"error":"正在處理其他零件，請稍後重試。"},503)
                try:
                    if action.startswith("folder/"):
                        if not hasattr(portal, "folder"):
                            portal.folder = folder_pairs.Folder()
                        result = portal.folder.run(operation, data, payload)
                    else:
                        result = portal.run(operation, data)
                    if operation == "approve":
                        self.server.sample = None
                    if operation == "model":
                        return self.respond(result,mime="application/octet-stream")
                    return self.respond(result)
                finally:
                    CAPACITY.release()
            if action in ("list","save","remove"):
                result = learning.update(action, data)
                if action != "list":
                    self.server.sample = None
                import cloud
                result["catalog"] = cloud.catalog()
                result["connection"] = self.server.review.status()
                result["dwg_issue"] = libredwg_tools.issue
                return self.respond(result)
            if action == "review/preview":
                return self.respond(self.server.review.preview(data))
            if action == "review":
                return self.respond(self.server.review.ask(data))
            return self.respond({"error":"找不到此項功能。"},404)
        except (UnicodeError,json.JSONDecodeError):
            return self.respond({"error":"資料格式錯誤。"},400)
        except ValueError as exc:
            return self.respond({"error":str(exc)[:320]},422)
        except Exception:
            return self.respond({"error":"本機服務未完成操作。請檢查設定與資料夾權限。"},500)

    def do_POST(self):
        if not self.local_host():
            return self.respond({"error":"限本機連線。"},403)
        url = urlsplit(self.path)
        if url.path.startswith("/ai/"):
            return self.ai_request(url)
        if url.path!="/api/convert":
            return self.respond({"error":"找不到資源。"},404)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return self.respond({"error":"請由轉圖頁面上傳檔案。"},403)
        query = parse_qs(url.query)
        name = query.get("name",[""])[0].replace(chr(92),"/").split("/")[-1]
        direction = query.get("orientation",["auto"])[0]
        if direction not in ("auto","original") or len(name)>255 or Path(name).suffix.lower() not in (".step",".stp"):
            return self.respond({"error":"請選擇一個 .step 或 .stp 檔。"},400)
        size = self.headers.get("Content-Length","")
        if not size.isdecimal() or len(size)>10 or not (0<int(size)<=MAX_BYTES):
            return self.respond({"error":"請選擇 40 MB 以內的非空檔案。"},413)
        if not CAPACITY.acquire(blocking=False):
            return self.respond({"error":"正在處理其他零件，請稍後重試。"},503)
        try:
            self.connection.settimeout(60)
            payload = self.rfile.read(int(size))
            if len(payload)!=int(size) or b"ISO-10303-21" not in payload[:4096].upper():
                raise ValueError("找不到完整 STEP 檔頭，請確認檔案格式。")
            self.respond(process(payload,name,direction))
        except ValueError as exc:
            self.respond({"error":str(exc)},422)
        except (TimeoutError,subprocess.TimeoutExpired):
            self.respond({"error":"處理逾時。請簡化模型或使用命令列轉檔。"},408)
        except Exception:
            self.respond({"error":"無法讀取出圖結果，請確認安裝環境及模型有效性。"},500)
        finally:
            CAPACITY.release()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description="StepDraft 轉圖工具")
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",default=3000,type=int)
    parser.add_argument("--libredwg",type=Path,help="LibreDWG bin directory")
    parser.add_argument("--work",type=Path,help="Optional temporary work and cache directory")
    opts=parser.parse_args()
    if opts.libredwg:
        os.environ["LIBREDWG_BIN"]=str(opts.libredwg.resolve())
    if opts.work:
        work=opts.work.resolve()
        work.mkdir(exist_ok=True,parents=True)
        os.environ["TMPDIR"]=str(work)
        if sys.platform == "win32":
            os.environ.update(TEMP=str(work), TMP=str(work))
        os.environ["XDG_CACHE_HOME"]=str(work/"cache")
    if opts.host not in ("localhost","127.0.0.1"):
        parser.error("此版本只供本機使用。")
    from cloud import Review
    libredwg_tools.prepare()
    preferences.start_desktop()
    with ThreadingHTTPServer((opts.host,opts.port),Service) as server:
        server.review = Review()
        server.portal = pdm.Portal()
        server.sample = None
        print("以下網址僅供本機使用，請勿分享或截圖。")
        print(f"StepDraft  http://{opts.host}:{server.server_port}/#pdm={server.portal.session}",flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.review.close()
