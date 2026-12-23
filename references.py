"""Read-only local CAD style statistics. Never put layer names in a cloud prompt."""
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


MAX_INPUT = 40 * 1024 * 1024
MAX_LAYERS = 24
UNITS = {0: "未指定", 1: "in", 2: "ft", 3: "mi", 4: "mm", 5: "cm", 6: "m",
         7: "km", 8: "µin", 9: "mil", 10: "yd", 11: "Å", 12: "nm", 13: "µm",
         14: "dm", 15: "dam", 16: "hm", 17: "Gm", 18: "au", 19: "ly", 20: "pc",
         21: "US ft", 22: "US in", 23: "US yd", 24: "US mi"}


def _analyze(doc):
    """Keep only top-level model/paper space statistics. Never follow XREFs."""
    counts = Counter()
    dims = Counter()
    heights = Counter()
    names = {}
    for layout in doc.layouts:
        for entity in layout:
            name = entity.dxf.layer
            key = name.casefold()
            names.setdefault(key, name)
            counts[key] += 1
            if entity.dxftype() != "DIMENSION":
                continue
            dims[key] += 1
            # Read DIMTXT including per-entity overrides, never measured values.
            try:
                height = float(entity.override().get("dimtxt"))
            except (LookupError, AttributeError, TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(height) and height > 0:
                heights[height] += 1

    if not counts:
        return None
    layers = []
    for key, count in counts.most_common(MAX_LAYERS):
        name = names[key]
        aci = weight = None
        if name in doc.layers:
            layer = doc.layers.get(name).dxf
            name = layer.name
            # A negative ACI marks an off layer. Negative weights are defaults.
            if 1 <= abs(layer.color) <= 255:
                aci = abs(layer.color)
            if 0 <= layer.lineweight <= 211:
                weight = layer.lineweight / 100
        display = "".join(ch for ch in name[:80] if ch.isprintable())
        layers.append({"name": display or "未命名", "entities": count,
                       "dimensions": dims[key], "aci": aci, "lineweight_mm": weight})

    notes = ["統計模型和配置空間的頂層圖元，未展開圖塊或外部參考。",
             "ACI 和線寬取自圖層設定，個別圖元與列印樣式可能另有設定。"]
    if heights:
        notes.append("字高取最常見的 DIMTXT 設定值，含個別覆寫，未乘標註比例。")
    elif dims:
        notes.append("無法從標註樣式讀取有效的 DIMTXT 字高。")
    else:
        notes.append("未找到原生 DIMENSION，已分解或在圖塊內的標註不列入。")
    if len(counts) > MAX_LAYERS:
        notes.append(f"僅列出圖元最多的 {MAX_LAYERS} 個圖層，總數包含全部使用中的圖層。")
    return {"entities": counts.total(), "dimensions": dims.total(),
            "dim_text_height": heights.most_common(1)[0][0] if heights else None,
            "unit": UNITS.get(doc.units, "未指定"), "layer_count": len(counts),
            "layers": layers, "notes": notes}


def _worker_env():
    # Windows subprocesses require SystemRoot for side-by-side DLL loading.
    return {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR",
            "SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
            "XDG_CACHE_HOME", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH",
            "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS") if key in os.environ}


def summarize(payload: bytes, ext: str, *, extents=None, include_rules=False, geometry=None) -> dict:
    """Inspect a single trusted example in a fresh temporary working directory."""
    # This module also runs directly under -I, without the application on sys.path.
    from cad_runtime import cad_python

    ext = ext.lower() if isinstance(ext, str) else ""
    if ext not in (".dwg", ".dxf"):
        raise ValueError("請選擇 DWG 或 DXF 參考圖。")
    if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_INPUT:
        raise ValueError("請選擇 40 MiB 以內的非空參考圖。")
    fmt = ext[1:].upper()
    if ext == ".dwg":
        if not re.match(rb"AC[0-9]{4}", payload):
            raise ValueError("無法辨識 DWG 檔頭，請重新匯出 DWG 或 DXF。")
        from libredwg_tools import command_env, issue, locate
        convert = locate("dwg2dxf")
        if not convert:
            raise ValueError(issue or "找不到可用的 dwg2dxf。請連網後重新啟動 StepDraft 以安裝 LibreDWG，或先匯入 DXF。")

    # No CAD library or converter runs in the web process. Don't pass AI keys.
    env = _worker_env()
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-ref-") as tmp:
            folder = Path(tmp)
            (folder / ("reference" + ext)).write_bytes(payload)
            if ext == ".dwg":
                subprocess.run([str(Path(convert).absolute()), "-o", "reference.dxf", "reference.dwg"],
                               env=command_env(convert), cwd=folder, timeout=30, check=True, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if (folder / "reference.dxf").stat().st_size > 128 * 1024 * 1024:
                raise ValueError("轉換後的 DXF 超過 128 MiB，請簡化參考圖。")
            result = subprocess.run([cad_python(), "-I", "-X", "utf8", str(Path(__file__).resolve())],
                                    env=env, cwd=folder, timeout=35, check=True,
                                    input=json.dumps([extents, include_rules, geometry], allow_nan=False).encode(),
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            data = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError("讀取參考圖逾時，請先簡化圖面。") from None
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, UnicodeError):
        raise ValueError(f"無法讀取 {fmt} 參考圖，請核對檔案或重新另存為 DXF。") from None
    if data is None:
        raise ValueError("參考圖內沒有可統計的圖元。")
    return {"format": fmt, **data}


if __name__ == "__main__":
    import ezdxf
    doc = ezdxf.readfile("reference.dxf")
    result = _analyze(doc)
    size, include_rules, geometry = json.load(sys.stdin)
    if result and size is not None:
        # Only the local approval panel receives layer conventions and projection sketches.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from pdm_analysis import compare_dimensions
        result = {k: result[k] for k in ("unit", "layer_count", "dimensions", "dim_text_height")}
        result.update(compare_dimensions(doc, size))
        if include_rules:
            from standards import extract
            result["rules"] = extract(doc)
            from correspondence import match
            result["alignment"] = match(doc, geometry)
    print(json.dumps(result, allow_nan=False))
