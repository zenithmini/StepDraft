"""Shared macOS and Windows launcher for drawing, PDM and local training."""
from base64 import b64decode
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import webbrowser

import app
import libredwg_tools
from cad_runtime import cad_python
import pdm
import references

SAMPLE = app.ROOT / "examples" / "MP-120.step"


def metrics(start, *, child=False):
    elapsed = f"耗時 {time.monotonic() - start:.1f} 秒"
    if sys.platform == "win32":
        # Python's resource module is POSIX only. Don't report parent RAM
        # for a conversion that takes place in a different process.
        return elapsed
    import resource
    who = resource.RUSAGE_CHILDREN if child else resource.RUSAGE_SELF
    # Darwin reports bytes. Linux reports KiB. This is not whole-system usage.
    peak = resource.getrusage(who).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)
    return f"{elapsed}，程序峰值記憶體約 {peak:.0f} MiB"


def sample_drawing(*, isolated=False):
    print("正在從 MP-120.step 重新產生範例圖，第一次需建立字型快取。")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="stepdraft-demo-") as temp:
        env = os.environ.copy()
        if isolated:
            env["STEPDRAFT_DATA"] = str(Path(temp) / "check-only")
        subprocess.run([cad_python(), "-X", "utf8", str(app.ROOT / "convert.py"), str(SAMPLE),
                        "--use-library", "-o", temp], check=True, timeout=180, cwd=temp, env=env)
        sample = app.results(Path(temp) / SAMPLE.stem)
    if (sample["size"] != [120, 80, 16] or sample["hole_count"] != 7
            or not {"dxf", "pdf", "zip"}.issubset(sample["files"])):
        raise RuntimeError("範例尺寸、孔位數或圖檔檢查失敗，請先確認安裝環境。")
    print("範例通過  ·  120 × 80 × 16 mm  ·  7 個孔位")
    print(metrics(start, child=True))
    if "dwg" not in sample["files"]:
        print("本次可用 DXF 和 PDF。需要 DWG 時請檢查 LibreDWG 安裝和回讀結果。")
    return sample


def check_installation():
    """Exercise all CAD worker entry points without contacting a live PDM."""
    sample = sample_drawing(isolated=True)
    dxf = b64decode(sample["files"]["dxf"].split(",", 1)[1], validate=True)
    reference = references.summarize(dxf, ".dxf")
    if (reference["unit"], reference["dimensions"], reference["layer_count"]) != ("mm", 8, 11):
        raise RuntimeError("範例 DXF 回讀檢查失敗。")
    if libredwg_tools.locate("dwg2dxf"):
        dwg = references.summarize(libredwg_tools.SAMPLE.read_bytes(), ".dwg")
        if (dwg["unit"], dwg["dimensions"], dwg["layer_count"], dwg["dim_text_height"]) != ("mm", 8, 11, 3.5):
            raise RuntimeError("範例 DWG 匯入檢查失敗。")
        print("DWG 匯入通過  ·  11 個圖層  ·  8 個尺寸  ·  DIMTXT 3.5")
    with tempfile.TemporaryDirectory(prefix="stepdraft-pdm-check-") as temp:
        portal = pdm.Portal(directory=Path(temp))
        rows = portal.run("scan", {"q": SAMPLE.stem})["rows"]
        if len(rows) != 1 or rows[0]["reason"] or rows[0]["revision"] != "01":
            raise RuntimeError("PDM 離線範例發行版配對檢查失敗。")
        analysis = portal.run("analyze", {"id": rows[0]["id"]})
    if (analysis["matched_extents"] != 3 or analysis["stats"]["holes"] != sample["hole_count"]
            or analysis["stats"]["dimensions"] != reference["dimensions"]):
        raise RuntimeError("PDM 離線範例尺寸檢查失敗。")
    print("DXF 回讀與 PDM 離線配對通過  ·  11 個圖層  ·  8 個尺寸  ·  外形尺寸相符 3/3")


def serve(connect=False, portal=None):
    if portal is None:  # Keep personal defaults out of separate PDM account libraries.
        app.preferences.start_desktop()
    portal = portal or pdm.Portal()
    from cloud import Review
    review = Review()
    if connect:
        try:
            review.setup()
        except (ValueError, EOFError) as exc:
            print(exc)
            print("可先在本機使用，完成設定後重啟 connect_ai.command。")
    sample = sample_drawing()
    with app.ThreadingHTTPServer(("127.0.0.1", 0), app.Service) as server:
        server.portal = portal
        server.review = review
        server.sample = sample
        url = f"http://127.0.0.1:{server.server_port}/"
        if portal.session:
            url += "#pdm=" + portal.session
            print("網址僅供此工作階段使用，請勿分享或截圖。")
        print("請保留此終端機視窗。按 Control + C 可停止服務。")
        print("若未自動開啟，請在瀏覽器輸入", url)
        if sys.platform in ("darwin", "win32"):
            try:
                webbrowser.open(url)
            except (webbrowser.Error, OSError):
                pass
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("已停止本機服務。")
        finally:
            review.close()


def experiment():
    """Run the complete optional training in the interpreter with CAD and sklearn."""
    return subprocess.run([cad_python(), "-X", "utf8", "-u", str(Path(__file__).resolve()),
                           "--train-worker"], env=references._worker_env()).returncode


def _train_worker():
    start = time.monotonic()
    print("本機試訓練  ·  300 件合成零件  ·  5 種外形  ·  無需公司圖檔")
    from train import train
    from classify import predict
    from model import read_solid

    folder = app.ROOT / "trial-runs"
    folder.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=folder, prefix=time.strftime("%Y%m%d-%H%M%S-")))
    model = run / "model.json"
    count = train(model)
    result = predict(read_solid(SAMPLE), model_path=model)
    passed = count == 300 and result["family"] == "plate" and result["axis"] == "Z"
    summary = "\n".join([
        "StepDraft 本機試訓練",
        f"{platform.system()} {platform.machine()}  ·  Python {platform.python_version()}",
        f"以 {count} 件合成零件訓練外形分類器，模型大小 {model.stat().st_size:,} bytes。",
        f"MP-120 試辨識結果為 {result['family']}，方向 {result['axis']}。預期為 plate（板件），方向 Z。",
        metrics(start),
        "範例檢查通過。" if passed else "範例檢查未通過。",
        "此測試僅確認單一範例結果。未學習 DWG 標註，未替換轉圖用的原始模型。",
    ])
    (run / "結果.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
    print("結果存放於", run)
    return 0 if passed else 1


if __name__ == "__main__":
    if sys.argv[1:] in (["draw"], ["pdm"], ["connect"], ["--check"]):
        ready = libredwg_tools.prepare()
        if not ready and sys.argv[1:] == ["--check"] and sys.platform in ("win32", "darwin"):
            sys.exit("DWG 安裝檢查失敗。一般啟動仍可使用 STEP、DXF 和 PDF。")
    if sys.argv[1:] == ["--check"]:
        check_installation()
    elif sys.argv[1:] == ["draw"]:
        serve()
    elif sys.argv[1:] == ["pdm"]:
        try:
            portal = pdm.connect()
        except (EOFError,ValueError) as exc:
            sys.exit(str(exc) or "未完成 PDM 登入。")
        serve(portal=portal)
    elif sys.argv[1:] == ["connect"] and sys.platform != "win32":
        serve(connect=True)
    elif sys.argv[1:] == ["train"]:
        sys.exit(experiment())
    elif sys.argv[1:] == ["--train-worker"]:
        sys.exit(_train_worker())
    else:
        sys.exit("請使用 start_windows.bat 或 start_mac.command 啟動。")
