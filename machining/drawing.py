"""Non-plotting CAD metadata and optional A3 machining review appendices."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
import numpy as np
import pymupdf as pdf

APP = "STEPDRAFT_MACHINING"
MM = 72 / 25.4
INK, TEAL, MID = "#102536", "#00685F", "#41596A"
PALE, LINE, WARN = "#EDF4F5", "#C0D0D5", "#A43B19"
HOLE = {"blind": "盲孔", "through": "通孔", "unknown": "待查孔"}
KIND = {"plane": "平面", "other": "其他面", "hole": "孔"}
FONT = pdf.Font("china-t")


def _json(value):
    # DXF R2000 uses legacy code pages. Keep all tags strictly ASCII and short.
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def _record(dictionary, key, value):
    text = _json(value)
    dictionary.add_xrecord(key).reset((1, text[i:i+220]) for i in range(0, len(text), 220))


def tag_dxf(dxf_path, data):
    """Attach STEP feature metadata without adding any plot geometry.

    Read rootdict[APP][feature_id] by joining code-1 values and parsing JSON.
    XDATA on visible hole IDs links repeated/coaxial stages to the ledger.
    """
    path = Path(dxf_path)
    doc = ezdxf.readfile(path)
    if APP in doc.rootdict:
        raise ValueError("此 DXF 已有加工審查字典，請從原始圖面重新匯出。")
    ledger = doc.rootdict.add_new_dict(APP, hard_owned=True)
    if APP not in doc.appids:
        doc.appids.add(APP)
    meta = {k: data[k] for k in ("name", "min", "max", "demo", "warnings",
                                 "rotations_deg", "origin_after_rotation") if k in data}
    meta.update(version=1, units="mm", coordinates="STEP_XYZ",
                drawing_transform="rotate XYZ about origin in listed order, then subtract origin_after_rotation",
                review="draft", count=len(data["features"]))
    _record(ledger, "INFO", meta)
    links = {}
    for feature in data["features"]:
        # Persist the effective rule and checks, not other parts' training data.
        _record(ledger, feature["id"], {k: v for k, v in feature.items()
                                         if k not in ("evidence", "meshes")})
        tag = feature.get("drawing_id")
        if tag and feature["kind"] == "hole":
            links.setdefault(tag, []).append(feature["id"])
    layers = {data.get("layers", {}).get(role, {}).get("name", role).casefold()
              for role in ("HOLE-ID", "TABLE")}
    for entity in doc.modelspace().query("TEXT"):
        key = entity.dxf.text.strip()
        if key in links and entity.dxf.layer.casefold() in layers:
            # Keep well below AutoCAD's 16 KB per-entity XDATA limit.
            ids = links[key]
            tags = [(1000, "drawing_id=" + key)]
            if len(ids) <= 256:
                tags.extend((1000, "feature_id=" + i) for i in ids)
            entity.set_xdata(APP, tags)

    with TemporaryDirectory(dir=path.parent) as td:
        new = Path(td) / "review.dxf"
        doc.saveas(new)
        check = ezdxf.readfile(new)
        if (check.dxfversion != doc.dxfversion or check.audit().has_errors
                or len(check.rootdict[APP]) != len(data["features"])+1):
            raise ValueError("DXF 加工資料回讀失敗，已保留原始圖檔。")
        new.replace(path)


def _fmt(n):
    return f"{n:.3f}".rstrip("0").rstrip(".") if abs(n) >= .0005 else "0"


def _xyz(v):
    return " / ".join(map(_fmt, v))


def _axis(f):
    v = f.get("axis", f.get("normal"))
    if not v:
        return "曲面"
    for i, val in enumerate(v):
        if abs(val) >= 1 - 1e-7:
            return ("+" if val > 0 else "-") + "XYZ"[i]
    return _xyz(v)


def _color(f):
    return f.get("display_color") or "#BCC9D4"


def _rgb(color):
    return tuple(v/255 for v in bytes.fromhex(color[1:]))


def _label(f):
    return f.get("label") or "待確認"


def _oblique(meshes, features, sign):
    """Orthographic isometric mesh image. Resolve visibility per pixel.

    Native dimensions and geometry are unaffected by this display rendering.
    sign reverses both the observer direction and the horizontal screen axis.
    """
    width, height = 1300, 920
    view = np.array([[sign, sign, 0], [1, -1, -2], [sign, -sign, sign]], dtype=float)
    view /= np.linalg.norm(view, axis=1)[:, None]
    index = {f["id"]: i for i, f in enumerate(features)}
    projected = [np.asarray(m["vertices"]).reshape(-1, 3) @ view.T for m in meshes]
    low = np.min([p.min(0) for p in projected], axis=0)
    high = np.max([p.max(0) for p in projected], axis=0)
    scale = min((width-12)/(high[0]-low[0]), (height-12)/(high[1]-low[1]))
    depth = np.full((height, width), -np.inf)
    ids = np.full((height, width), -1)
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    for mesh, points in zip(meshes, projected):
        fid = index.get(mesh["id"], -2)
        rgb = np.asarray(_rgb(_color(features[fid]) if fid >= 0 else "#BCC9D4"))
        points -= (low+high)/2
        points *= scale
        points[:, :2] += [width/2, height/2]
        for a, b, c in points[np.asarray(mesh["triangles"], dtype=int).reshape(-1, 3)]:
            left, top = np.floor(np.minimum(np.minimum(a, b), c)[:2]).astype(int)
            right, bottom = np.ceil(np.maximum(np.maximum(a, b), c)[:2]).astype(int)
            dx, dy, dz = b-a
            ex, ey, ez = c-a
            det = dx*ey - dy*ex
            if abs(det) < 1e-8:
                continue
            xs = np.arange(left, right)[None, :] + .5 - a[0]
            ys = np.arange(top, bottom)[:, None] + .5 - a[1]
            u = (xs*ey - ys*ex) / det
            v = (ys*dx - xs*dy) / det
            z = a[2] + u*dz + v*ez
            region = np.s_[top:bottom, left:right]
            keep = (u >= -1e-7) & (v >= -1e-7) & (u+v <= 1.0000001) & (z > depth[region])
            if keep.any():
                depth[region][keep] = z[keep]
                ids[region][keep] = fid
                shade = np.clip(.94+.13*(dx*ez-ex*dz)/det, .63, 1.05)
                image[region][keep] = np.clip((rgb*220+35)*shade, 0, 255).astype("uint8")

    border = (ids != np.roll(ids, 1, axis=0)) | (ids != np.roll(ids, 1, axis=1))
    image[border | np.roll(border, 1, axis=0) | np.roll(border, 1, axis=1)] = [27, 52, 72]
    return pdf.Pixmap(pdf.csRGB, width, height, image.tobytes(), False), ids


class _Sheet:
    def __init__(self, doc, data, page, count):
        self.p = doc.new_page(width=420*MM, height=297*MM)
        self.p.insert_font(fontname="Droid", fontbuffer=FONT.buffer)
        self.box(10, 10, 400, 277, stroke=INK, width=.4)
        self.box(16, 15, 2, 9, TEAL)
        self.text(22, 22, "加工審查附頁" if page == 1 else "特徵與加工明細", 6.3)
        self.text(76, 21.5, data.get("name", "STEP"), 4.5, MID, limit=232)
        self.text(403, 21.5, ("示範件   /   " if data.get("demo") else "") +
                  "審查草稿・不得直接投產", 4.2, WARN, right=True)
        self.line(29, INK)
        self.line(271, INK)
        self.text(16, 281, "STEP 原座標 XYZ  /  mm      圖面孔號對應首頁及孔表，請勿混用兩套編號與座標。", 3.7, MID)
        self.text(403, 281, f"STEPDRAFT    /    A3      附頁 {page:02}  /  {count:02}", 3.6, TEAL, right=True)

    def box(self, x, y, w, h, fill=None, stroke=None, width=.2):
        self.p.draw_rect(pdf.Rect(x*MM, y*MM, (x+w)*MM, (y+h)*MM),
                         color=_rgb(stroke) if stroke else None, width=width*MM,
                         fill=_rgb(fill) if fill else None)

    def line(self, y, color=LINE, x=10, end=410):
        self.p.draw_line((x*MM, y*MM), (end*MM, y*MM), color=_rgb(color), width=.22*MM)

    def text(self, x, y, value, size=3.5, color=INK, *, limit=None, right=False):
        value = " ".join(str(value).replace("\0", "").replace("\u2212", "-").split())
        if not value:
            return
        length = FONT.text_length(value, fontsize=size)
        if limit and length > limit:
            size *= limit/length
            length = limit
        if right:
            x -= length
        self.p.insert_text((x*MM, y*MM), value, fontsize=size*MM, fontname="Droid",
                           color=_rgb(color))

    def view(self, x, meshes, features, sign):
        if not meshes:
            self.text(x+10, 95, "無可用網格，請核對原始模型。", 4, WARN)
            return
        pixmap, ids = _oblique(meshes, features, sign)
        w, h = 145, 145*ids.shape[0]/ids.shape[1]
        self.p.insert_image(pdf.Rect(x*MM, 47*MM, (x+w)*MM, (47+h)*MM),
                            stream=pixmap.tobytes("png"))
        # Only annotate IDs that can fit inside a visible region of their face.
        # The ledger below retains small, hidden and unclassified features.
        for i, f in [(i, f) for i, f in enumerate(features)
                     if f.get("process") == "grind" or
                     (f.get("process") != "unknown" and f["kind"] != "hole")][:12]:
            mask = ids == i
            iw, ih = 92, 49
            if mask.sum() < iw*ih:
                continue
            s = np.pad(mask.cumsum(0, dtype=np.int32).cumsum(1), ((1, 0), (1, 0)))
            counts = s[ih:, iw:]-s[ih:, :-iw]-s[:-ih, iw:]+s[:-ih, :-iw]
            rows, cols = np.where(counts >= iw*ih*.995)
            if not len(rows):
                continue
            anchor = len(rows)//2
            px = x+(cols[anchor]+1)*w/ids.shape[1]
            py = 47+(rows[anchor]+1)*h/ids.shape[0]
            self.box(px, py, 9.8, 5.1, "#FFFFFF")
            self.text(px+1.5, py+3.8, f["id"], 3.3, limit=7.4)


def _summary(page, data):
    features = data["features"]
    faces = [f for f in features if f["kind"] != "hole"]
    holes = [f for f in features if f["kind"] == "hole"]
    grind = [f["id"] for f in features if f.get("process") == "grind"]
    pending = sum(f.get("process") == "unknown" for f in features)
    for x, sign, label in ((16, 1, "01   上方等角視圖   /   +X、-Y、+Z"),
                           (166, -1, "02   下方等角視圖   /   -X、+Y、-Z")):
        page.text(x, 40, label, 4.2, TEAL)
        page.view(x, data.get("meshes"), features, sign)
    page.text(321, 40, "03   加工核對", 4.2, TEAL)
    page.text(321, 51, f"孔段 {len(holes)}     面 {len(faces)}     待確認 {pending}", 3.8)
    page.text(321, 62, f"建議研磨   {len(grind)} 項", 4.1, WARN)
    page.text(321, 70, "、".join(grind[:5]) + (" 等" if len(grind)>5 else "") if grind else
              "未指定研磨面，請核對原圖。", 3.6, limit=82)
    for j, text in enumerate(("核對研磨基準、留量與熱處理順序。", "確認粗糙度、形位公差及最終尺寸。",
                              "盲孔須核對鑽尖、孔底及剩餘壁厚。", "孔徑不代表螺紋或配合等級。")):
        page.text(321, 81+7*j, text, 3.6)
    page.text(321, 115, "座標轉換    /    STEP 至圖面", 3.9, TEAL)
    turns = data.get("rotations_deg", [])
    page.text(321, 124, "依序旋轉    " + ("，".join(f"{a} {_fmt(n)}°" for a,n in turns) or "無"), 3.5, limit=82)
    origin = data.get("origin_after_rotation")
    page.text(321, 132, "旋轉後減去    " + (_xyz(origin) if origin is not None else "外接框最小座標"), 3.5, limit=82)
    page.text(321, 140, "圖面以旋轉後外接框最小座標為原點。", 3.5)
    page.text(321, 148, "本頁色彩代表建議工法，視圖無比例。", 3.5)

    page.line(155)
    faces.sort(key=lambda f: (f.get("process") != "grind", f.get("process") == "unknown",
                              not f.get("color"), -f.get("area", 0)))
    for x, title, cols, labels, entries in (
        (16, "04   圖面孔號對照", [6, 25, 46, 89, 126, 145, 191],
         ["特徵", "圖面", "孔型及直徑 × 段長", "原始面色", "工法", "依據"], holes),
        (217, "05   加工面及研磨建議", [6, 25, 46, 89, 126, 145, 187],
         ["特徵", "類型", "中心 X / Y / Z", "原始面色", "工法", "依據"], faces),
    ):
        page.text(x, 165, title, 4.3, TEAL)
        page.text(x+cols[-1], 165, f"共 {len(entries)} 項", 3.6, MID, right=True)
        page.box(x, 169, cols[-1], 8, PALE)
        for col, label in zip(cols, labels):
            page.text(x+col, 174.4, label, 3.35, MID)
        for i, f in enumerate(entries[:8]):
            y = 184+i*9
            if f["kind"] == "hole":
                item = f"{HOLE[f['hole_type']]}  Ø{_fmt(f['diameter'])} × {_fmt(f['depth'])}"
                tag = f.get("drawing_id") or "未配對"
            else:
                item, tag = _xyz(f["center"]), KIND[f["kind"]]
            values = (f["id"], tag, item, f.get("color") or "無面色", _label(f), f.get("basis", ""))
            page.box(x+1, y-3.5, 3, 4.2, _color(f))
            for col, end, v in zip(cols, cols[1:], values):
                page.text(x+col, y, v, 3.7, limit=end-col-1)
            page.line(y+2.6, LINE, x, x+cols[-1])
        if not entries:
            page.text(x+6, 187, "無可列特徵，請核對原圖。", 3.5, WARN)
    page.text(16, 264, "各表最多列出八項。完整特徵、座標及警示見後續明細。相同圖面孔號可能包含多段同軸孔壁。", 3.6, MID)


def _rows(data):
    """Wrap every warning and note, keeping each feature's ID on every page."""
    records = [(None, text) for text in data.get("warnings", [])]
    for feature in data["features"]:
        checks = [feature.get("note"), *feature.get("warnings", []), *feature.get("checks", [])]
        records.append((feature, "  ｜  ".join(dict.fromkeys(c for c in checks if c))))
    pages, y = [[]], 50
    for feature, text in records:
        line, width, lines = "", 0, []
        for char in " ".join(str(text or "—").split()):
            length = FONT.text_length(char, fontsize=3.35)
            if width+length > 152:
                lines.append(line)
                line, width = "", 0
            line += char
            width += length
        lines.append(line)
        while lines:
            available = int((268-y-2.1)/5.1)
            if available < min(3, len(lines)):
                pages.append([])
                y, available = 50, 42
            block, lines = lines[:available], lines[available:]
            height = 2.1 + len(block)*5.1
            pages[-1].append((y, height, feature, block))
            y += height
    return [rows for rows in pages if rows]


def _details(page, rows):
    page.text(16, 36.5, "孔位為圓柱軸段中點，長度不含鑽尖，盲孔軸指向入口。面的位置為面積形心。"
              "座標採 STEP 原始方向，數值顯示至多三位小數。", 3.6, MID)
    cols = [19, 35, 52, 95, 146, 179, 205, 222, 251]
    labels = ["特徵", "圖面孔", "類型及尺寸", "中心 X / Y / Z", "孔軸或外法向", "原始面色", "工法", "判斷依據", "加工註記與警示"]
    page.box(11, 40, 398, 9, PALE)
    for x, name in zip(cols, labels):
        page.text(x, 45.9, name, 3.5, TEAL)
    for y, h, f, lines in rows:
        page.line(y+h-.4, LINE, 14, 406)
        if f:
            if f["kind"] == "hole":
                desc = f"{HOLE[f['hole_type']]}  Ø{_fmt(f['diameter'])} × {_fmt(f['depth'])}"
                tag = f.get("drawing_id") or "未配對"
            else:
                desc = f"{KIND[f['kind']]}  {_fmt(f['area'])} mm²"
                tag = "—"
            values = (f["id"], tag, desc, _xyz(f["center"]), _axis(f), f.get("color") or "—",
                      _label(f), f.get("basis", ""))
            page.box(14, y+1.25, 2.8, 3.9, _color(f))
            for x, end, value in zip(cols, cols[1:], values):
                page.text(x, y+4.55, value, 3.35, limit=end-x-1.5)
        else:
            page.text(19, y+4.55, "全件警示", 3.35, WARN)
        for i, line in enumerate(lines):
            page.text(251, y+4.55+i*5.1, line, 3.35, INK if f else WARN)


def append_review(pdf_path, data):
    """Append to a temporary copy, preserving all existing pages and OCGs."""
    path = Path(pdf_path)
    with TemporaryDirectory(dir=path.parent) as td, pdf.open() as appendix:
        rows = _rows(data)
        count = len(rows)+1
        _summary(_Sheet(appendix, data, 1, count), data)
        for number, entries in enumerate(rows, 2):
            _details(_Sheet(appendix, data, number, count), entries)
        # Only subset the new appendix. Never rewrite fonts in a supplied frame.
        appendix.subset_fonts()
        new = Path(td) / "review.pdf"
        new.write_bytes(path.read_bytes())
        with pdf.open(new) as target:
            original_pages = len(target)
            original_layers = target.get_ocgs()
            # saveIncr preserves the exact drawing bytes, but does not compress
            # new streams. Compress the appendix before inserting its pages.
            packed = appendix.tobytes(garbage=3, deflate=True)
            with pdf.open(stream=packed, filetype="pdf") as compressed:
                target.insert_pdf(compressed)
            target.saveIncr()
        with pdf.open(new) as check:
            if len(check) != original_pages+count or check.get_ocgs() != original_layers:
                raise ValueError("加工附頁驗證失敗，已保留原始 PDF。")
        new.replace(path)
