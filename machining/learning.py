"""Conservative, incremental classifier for shop-specific machining conventions.

Each user-approved observation supplies a vote for (surface kind, exact sRGB).
Unanimity is required. Dimensions and tolerances are never learned from color.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from pathlib import Path

LABELS = {
    "grind": "研磨",
    "mill": "銑削",
    "drill": "鑽孔",
    "ream": "鉸孔",
    "tap": "攻牙",
    "inspect": "檢驗",
    "none": "不加工",
    "unknown": "待確認",
}
PALETTE = {
    "grind": "#F18B36",
    "mill": "#129589",
    "drill": "#2476D5",
    "ream": "#8253C8",
    "tap": "#CB517B",
    "inspect": "#A7821D",
    "none": "#A3AEBD",
    "unknown": "#BDC9D6",
}
KINDS = {"hole": "孔", "plane": "平面", "other": "其他面"}
HEX = re.compile("#[0-9A-F]{6}")
ROOT = Path(__file__).resolve().parent.parent
NOTE = {
    "grind": "核對研磨餘量、粗糙度、形位公差與熱處理順序",
    "mill": "確認裝夾基準與刀具干涉",
    "tap": "螺紋規格、底孔及有效牙深須由圖面確認",
    "ream": "確認配合公差、預留鉸量與有效深度",
    "drill": "確認孔徑公差與出入口去毛刺要求",
    "inspect": "確認檢測基準、量具與允收範圍",
    "unknown": "請核對原圖、圖例及加工要求",
    "none": "核對保留面要求",
}


def clean(value, limit=120):
    return " ".join(str(value or "").replace("\0", "").split())[:limit]


def allowed(kind, process):
    return kind in KINDS and process in LABELS and (kind == "hole" or process not in {"drill", "ream", "tap"})


def face_color(f):
    if f.get("color_scope") in ("part", "shape", "inherited") or f.get("color_conflict"):
        return None
    return f.get("color")


def observation(row):
    kind, color, process = (clean(row.get(key)) for key in ("kind", "color", "process"))
    color = color.upper()
    if not HEX.fullmatch(color) or not allowed(kind, process) or process == "unknown":
        raise ValueError("請依圖例範本填入特徵類別、#RRGGBB 與適用的工法。")
    return {
        "kind": kind,
        "color": color,
        "process": process,
        "note": clean(row.get("note")),
        "origin": clean(row.get("origin"), 90) or "人工確認",
    }


def demo_rules():
    with (ROOT / "examples/machining/legend.csv").open(encoding="utf-8-sig") as src:
        return [observation({**row, "origin": "示範圖例"}) for row in csv.DictReader(src)]


def classify(raw, name, demo=False, rules=(), edits=None):
    """Keep the input B-rep analysis untouched for subsequent edits."""
    edits = edits or {}
    if len(rules) > 2000:
        raise ValueError("單一規則庫最多 2,000 筆，請先匯出備份並整理。")
    groups = defaultdict(list)
    for row in demo_rules() if demo else rules:
        sample = observation(row)
        groups[(sample["kind"], sample["color"])].append(sample)
    if not set(edits).issubset({f["id"] for f in raw["features"]}):
        raise ValueError("特徵編號不符，請重新載入同一版模型。")
    # Aggregate once per colour, even for large hole patterns.
    decisions = {k: {r["process"] for r in rows} for k, rows in groups.items()}
    notes = {k: {r["note"] for r in rows if r["note"]} for k, rows in groups.items()}
    result = dict(raw, name=name, demo=demo, features=[])
    for base in raw["features"]:
        f = dict(base)
        kind, color = f["kind"], face_color(f)
        matches = groups[(kind, color)]
        p, note, source, basis = "unknown", "", "unknown", "無對應色碼"
        if not color:
            basis = "非獨立面色" if f.get("color") else "無面色"
        elif len(decisions.get((kind, color), ())) > 1:
            source, basis = "conflict", "色碼規則衝突"
            note = "同類同色有不同工法，請核對圖例並逐面確認"
        elif matches:
            p = matches[0]["process"]
            hints = notes[(kind, color)]
            if len(hints) == 1:
                note = next(iter(hints))
            elif len(hints) > 1:
                note = "歷史註記不同，逐項核對原圖"
            source, basis = ("demo", "示範圖例") if demo else ("learned", f"色碼推定 ×{len(matches)}")
        if f["id"] in edits:
            edit = edits[f["id"]]
            p = edit.get("process")
            if not allowed(kind, p):
                raise ValueError("工法與所選特徵種類不符。")
            note, source, basis = clean(edit.get("note")), "manual", "本件標註"
        checks = list(f.get("warnings", []))
        if kind == "hole":
            ht = f["hole_type"]
            if ht == "blind" and not checks:
                checks.append("盲孔長度僅計圓柱段，確認鑽尖、孔底形狀與剩餘壁厚")
            elif ht == "through":
                checks.append("核對出口毛刺及背面避空")
            elif ht == "unknown":
                checks.append("通盲或階段關係未明，請核對剖面與有效深度")
        if p == "grind":
            checks.append("研磨前核對基準、餘量和熱處理順序，完成後量測尺寸、粗糙度及形位公差")
        f.update(
            process=p,
            label=LABELS[p],
            display_color=PALETTE[p],
            source=source,
            basis=basis,
            note=note or NOTE[p],
            checks=checks,
            evidence=matches,
        )
        result["features"].append(f)
    return result


def sheet_csv(data):
    """Machine-readable, round-trippable review sheet with explicit units."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "drawing_id",
            "kind",
            "color",
            "process",
            "note",
            "label",
            "basis",
            "x_mm",
            "y_mm",
            "z_mm",
            "diameter_mm",
            "cyl_length_mm",
            "hole_type",
            "area_mm2",
            "axis_or_normal",
            "checks",
        ]
    )

    def safe(x):
        if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + x
        return x

    for f in data["features"]:
        row = [f.get(k) for k in ["id", "drawing_id", "kind", "color", "process", "note", "label", "basis"]]
        row.extend(round(v, 6) for v in f["center"])
        row.extend(f.get(k) for k in ["diameter", "depth", "hole_type", "area"])
        row.extend([" ".join(str(v) for v in f.get("axis", f.get("normal", []))), " / ".join(f["checks"])])
        writer.writerow(map(safe, row))
    return buf.getvalue().encode("utf-8-sig")
