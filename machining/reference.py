"""Extract candidate labels, never silently approve or train on an imported drawing."""

import csv
import re
import unicodedata
from pathlib import Path

from .learning import KINDS, LABELS, allowed, clean, face_color, observation

WORDS = {
    **{v: k for k, v in LABELS.items()},
    "磨削": "grind",
    "精磨": "grind",
    "銑孔": "mill",
    "銑面": "mill",
    "攻絲": "tap",
    "攻螺紋": "tap",
}
BLOCK = re.compile(
    r"無須|毋須|暫緩|不(?!加工)|未|免|勿|禁止|無需|取消|非|[?？]|嚴禁|待定|待確認|除外|選用|如需|例外"
)
LEGEND_ROW = re.compile(r"^(平面|孔位|孔壁|孔|其他面)\s*(?:[:：|｜]\s*|\s+)(.+)$")
NUM = r"([+-]?(?:\d+\.?\d*|\.\d+))"
XYD = [re.compile(key + r"\s*[:=]?\s*" + NUM, re.IGNORECASE) for key in ("X", "Y", "[Ø⌀Φø]")]


def _swatches(page):
    """Solid small color chips, not strokes or arbitrary text colors."""
    for path in page.get_drawings():
        fill, box = path.get("fill"), path["rect"]
        if not fill or len(fill) != 3 or path.get("fill_opacity", 0) < 0.99:
            continue
        if 3 <= box.width <= 30 and 3 <= box.height <= 24 and 0.7 < box.width / box.height < 1.6:
            yield box, "#" + "".join(f"{round(v * 255):02X}" for v in fill)


def pdf_lines(path):
    import pymupdf

    with pymupdf.open(path, filetype="pdf") as doc:
        if doc.needs_pass or doc.page_count > 40:
            raise ValueError("請提供未加密且不超過 40 頁的加工圖。")
        for page in doc:
            rows = []
            # Merge separate table cells only on the same baseline.
            for x, y, _, b, word, *_ in sorted(page.get_text("words"), key=lambda w: (w[1] + w[3], w[0])):
                mid = (y + b) / 2
                if not rows or abs(rows[-1][0] - mid) > 2.2:
                    rows.append((mid, []))
                rows[-1][1].append((x, word))
            chips = None
            for mid, row in rows:
                where = f"頁 {page.number + 1}"
                text = " ".join(w for _, w in sorted(row))
                match = LEGEND_ROW.match(text)
                if match and "#" not in text:
                    if chips is None:
                        chips = list(_swatches(page))
                    left = min(row)[0]
                    colors = [
                        color
                        for box, color in chips
                        if 0 <= left - box.x1 <= 18 and abs((box.y0 + box.y1) / 2 - mid) < 3
                    ]
                    if len(colors) == 1:
                        where += " 色塊"
                        text = f"{match[1]} {colors[0]} {match[2]}"
                yield where, text


def dxf_lines(path):
    import ezdxf

    doc = ezdxf.readfile(path)
    for space in doc.layouts:
        for entity in space.query("TEXT MTEXT ATTRIB"):
            for line in ezdxf.decode_dxf_unicode(entity.plain_text()).splitlines():
                where = clean(space.name, 30)
                match = LEGEND_ROW.match(line.strip())
                if match and "#" not in line and entity.rgb is not None:
                    color = "#" + bytes(entity.rgb).hex().upper()
                    where += " 文字真彩色"
                    line = f"{match[1]} {color} {match[2]}"
                yield where, line


def match_text(line, raw):
    line = unicodedata.normalize("NFKC", line)
    if len(line) > 280 or BLOCK.search(line):
        return
    methods = [(word, p) for word, p in WORDS.items() if word in line]
    if len(methods) != 1:
        return
    word, process = methods[0]
    colors = re.findall(r"#[a-f\d]{6}(?![a-f\d])", line, re.IGNORECASE)
    if colors:
        kinds = [k for k, v in KINDS.items() if v in line[: line.index("#")]]
        if len(kinds) == len(colors) == 1:
            return {
                "kind": kinds[0],
                "color": colors[0],
                "process": process,
                "note": line.split(word, 1)[1].strip(" ，｜|·-"),
            }, "圖例"
        return
    found = [r.findall(line) for r in XYD]
    if all(len(m) == 1 for m in found):
        x, y, d = (float(m[0]) for m in found)
        candidates = [
            f
            for f in raw["features"]
            if f["kind"] == "hole"
            and abs(f["axis"][2]) > 0.999999
            and max(abs(f["center"][0] - x), abs(f["center"][1] - y), abs(f["diameter"] - d)) < 1e-5
        ]
    elif not any(found) and sum(line.count(w) for w in ("上表面", "下表面")) == 1:
        sign = 1 if "上表面" in line else -1
        z = raw["max" if sign > 0 else "min"][2]
        candidates = [
            f
            for f in raw["features"]
            if f["kind"] == "plane" and f["normal"][2] * sign > 0.999999 and abs(f["center"][2] - z) < 1e-5
        ]
    else:
        return
    if len(candidates) == 1:
        f = candidates[0]
        if face_color(f):
            return {"kind": f["kind"], "color": face_color(f), "process": process}, f["id"]


def csv_rows(path, raw):
    by_id = {f["id"]: f for f in raw["features"]}
    with open(path, encoding="utf-8-sig", newline="") as fp:
        rows = csv.DictReader(fp)
        fields = rows.fieldnames or []
        if not {"kind", "color", "process"}.issubset(fields) or len(fields) != len(set(fields)):
            raise ValueError("缺少必要欄位，請使用圖例 CSV 範本。")
        for n, row in enumerate(rows, 2):
            if None in row or None in row.values():
                raise ValueError(f"第 {n} 行欄位數量與標頭不符。")
            if "approved" in row and (row["approved"] or "").strip().lower() != "yes":
                continue
            if row.get("process") == "unknown":
                continue
            if row.get("id"):
                f = by_id.get(row["id"])
                if not f or f["kind"] != row["kind"] or f["color"] != (row["color"] or None):
                    raise ValueError(f"第 {n} 行與目前模型不符，請確認版次。")
                if not face_color(f):
                    continue
                for field, val in zip(
                    ("x_mm", "y_mm", "z_mm", "diameter_mm", "cyl_length_mm"),
                    [*f["center"], f.get("diameter"), f.get("depth")],
                ):
                    if val is not None and field in row and not abs(float(row[field]) - val) < 1e-5:
                        raise ValueError(f"第 {n} 行幾何資料不符。")
            row["process"] = WORDS.get(row["process"], row["process"])
            yield f"行 {n}", row, row.get("id") or "圖例", clean(row.get("note"))


def extract(path, origin, raw):
    suffix = Path(path).suffix.lower()

    def text_rows():
        for where, line in (pdf_lines if suffix == ".pdf" else dxf_lines)(path):
            match = match_text(line, raw)
            if match:
                yield where, *match, clean(line)

    if suffix not in (".csv", ".pdf", ".dxf"):
        raise ValueError("圖例與加工圖僅接受 CSV、PDF 或 DXF。")
    rows = csv_rows(path, raw) if suffix == ".csv" else text_rows()
    output = {}
    for where, row, feature, line in rows:
        if suffix != ".csv" and not allowed(row["kind"], row["process"]):
            continue
        r = observation({**row, "origin": row.get("origin") or origin})
        key = (r["kind"], r["color"], r["process"], r["origin"], r["note"] if suffix == ".csv" else "")
        if key not in output:
            r.update(
                evidence=[],
                count=sum(
                    1 for f in raw["features"] if f["kind"] == r["kind"] and face_color(f) == r["color"]
                ),
            )
            output[key] = r
        elif r["note"] and r["note"] != output[key]["note"]:
            output[key]["note"] = "請核對原圖各處的註記" if output[key]["note"] else r["note"]
        if len(output[key]["evidence"]) < 8:
            output[key]["evidence"].append(f"{where} · {feature}  {line}")
        if len(output) > 500:
            raise ValueError("候選項過多，請分批匯入。")
    if not output:
        raise ValueError("找不到明確的文字圖例或相符的孔位。掃描圖、轉曲文字及未著色面請改用人工標註或 CSV。")
    return list(output.values())
