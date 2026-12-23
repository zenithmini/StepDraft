"""Local, advisory STEP/drawing comparison. No network or persistent sample store."""
from collections import Counter
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def _step_features():
    from model import read_solid, analyze
    from classify import descriptors

    oriented, report = analyze(read_solid(Path("part.step")), orientation="auto")
    features, _, _ = descriptors(oriented)
    kinds = Counter(row["kind"] for row in report["holes"])
    info = {
        "family": report["family"], "size": report["size"],
        "features": {key: round(value, 6) for key, value in features.items()},
        "stats": {"holes": report["hole_count"], "through": kinds["THRU"],
                  "blind": kinds["BLIND"], "other": kinds.total() - kinds["THRU"] - kinds["BLIND"]},
    }


    if Path("match").exists():
        from correspondence import geometry
        try:
            info["geometry"] = geometry(oriented, report)
        except (ValueError, RuntimeError, ArithmeticError):
            info["geometry"] = None
    return info


def _inspect_step(step, *, align=False):
    from cad_runtime import cad_python
    import references

    if not isinstance(step, bytes) or not 0 < len(step) <= references.MAX_INPUT:
        raise ValueError("請選擇 40 MiB 以內的非空 STEP 檔。")
    if b"ISO-10303-21" not in step[:4096].upper():
        raise ValueError("找不到 STEP 檔頭，請確認檔案格式。")
    try:
        with tempfile.TemporaryDirectory(prefix="stepdraft-pdm-") as tmp:
            folder = Path(tmp)
            (folder / "part.step").write_bytes(step)
            if align:
                (folder / "match").touch()
            # Keep Open CASCADE diagnostics separate from the JSON response.
            env = references._worker_env()
            env["TMPDIR"] = tmp
            subprocess.run([cad_python(), "-I", "-X", "utf8", str(Path(__file__).resolve()), "--step-worker"],
                           env=env, cwd=folder, timeout=90, check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return json.loads((folder / "result.json").read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        raise ValueError("讀取 STEP 逾時，請先簡化模型。") from None
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, UnicodeError):
        raise ValueError("無法分析 STEP，請確認模型為單一有效的封閉實體。") from None


def _matches(extents, measurements):
    """Match sorted ranges greedily. Never count a dimension twice for equal extents."""
    targets = sorted(extents)
    matched = 0
    for value in sorted(measurements):
        while targets and value > targets[0] + .05:
            targets.pop(0)
        if not targets:
            break
        if value >= targets[0] - .05:
            targets.pop(0)
            matched += 1
    return matched


def compare_dimensions(doc, extents):
    """Run inside the drawing worker. Only return counts and a layer color."""
    total = 0
    colors = Counter()
    reasons = set()
    values = []
    for layout in doc.layouts:
        for entity in layout:
            if entity.dxftype() != "DIMENSION":
                continue
            total += 1
            if entity.dxf.layer in doc.layers:
                color = abs(doc.layers.get(entity.dxf.layer).dxf.color)
                if 1 <= color <= 255:
                    colors[color] += 1
            if not layout.is_modelspace:
                reasons.add("配置空間的尺寸未納入外形比對。")
                continue
            if entity.dimtype not in (0, 1):
                continue
            text = entity.dxf.text
            # A literal label or suppressed dimension may disagree with geometry.
            if text and "<>" not in text:
                reasons.add("已排除手動覆寫文字或隱藏讀值的線性尺寸。")
                continue
            try:
                # DIMSCALE affects annotation graphics. DIMLFAC scales the
                # measured value, so non-unit factors need manual review.
                if float(entity.override().get("dimlfac", 1)) != 1:
                    reasons.add("已排除量測比例 DIMLFAC 不為 1 的線性尺寸。")
                    continue
                length = float(entity.get_measurement())
                if not math.isfinite(length) or length <= 0:
                    raise ValueError
            except (LookupError, ValueError, TypeError, ArithmeticError, AttributeError):
                reasons.add("有線性尺寸無法讀取有效量測值，已排除。")
                continue
            values.append(length)

    aci = next((color for color, count in colors.items() if count * 2 > total), None)
    matched = None
    if doc.units != 4:
        reasons.add("參考圖未指定毫米單位或使用其他單位，已略過外形比對。")
    elif not values:
        reasons.add("模型空間沒有可供比對的原生線性尺寸。")
    else:
        matched = _matches(extents, values)
        if matched < 3:
            reasons.add(f"只有 {matched} 項外形尺寸找到相近讀值，請核對圖面是否漏標或版本不同。")
    return {"aci": aci, "matched_extents": matched, "warnings": sorted(reasons)}


def prepare(step: bytes, drawing: bytes, ext: str, *, include_rules=False) -> dict:
    """The local review panel may also request temporary projection geometry."""
    import references

    data = _inspect_step(step, align=include_rules)
    reference = references.summarize(drawing, ext, extents=data["size"], include_rules=include_rules,
                                     geometry=data.pop("geometry", None))
    if include_rules:
        data["rules"] = reference.pop("rules")
        data["alignment"] = reference.pop("alignment")
        if not data["alignment"]["views"]:
            reference["warnings"].append("無法唯一對齊毫米原尺寸正投影，僅提取圖層與樣式。")
    data["matched_extents"] = reference.pop("matched_extents")
    warnings = reference.pop("warnings")
    warnings.append("外形比對只查找相差不超過 0.05 mm 的線性尺寸，請另核對料號與版次。")
    data["stats"].update(layers=reference["layer_count"], dimensions=reference["dimensions"])
    height, color = reference["dim_text_height"], reference["aci"]
    suggestion = None
    if not reference["dimensions"]:
        warnings.append("未找到原生標註，無法提取尺寸樣式。")
    elif color is None:
        warnings.append("沒有超過半數原生標註共用的圖層色號，請手動選色。")
    elif height not in (2.5, 3.5):
        warnings.append("未讀到支援的常用字高，請手動選擇 2.5 或 3.5 mm。")
    elif reference["unit"] == "mm":
        suggestion = {"height": height, "aci": color}
    return {**data, "reference": reference, "warnings": warnings, "suggested": suggestion}


if __name__ == "__main__" and sys.argv[1:] == ["--step-worker"]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    Path("result.json").write_text(json.dumps(_step_features(), allow_nan=False), encoding="utf-8")
