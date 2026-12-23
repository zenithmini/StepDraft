"""Read a local, blank A3 border as simple entities, without importing document resources."""
from datetime import date
from math import isfinite
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import ezdxf
from libredwg_tools import command_env, locate
from model import drawing_name

MAX_FRAME = 40 * 1024**2
EPS = .05


class FrameError(ValueError):
    """Only controlled diagnostics are safe to return to the local UI."""


def _read(path):
    if not 0 < path.stat().st_size <= MAX_FRAME:
        raise FrameError("圖框須為 40 MB 以內的非空檔案。")
    if path.suffix.lower() == ".dxf":
        return ezdxf.readfile(path)
    if path.suffix.lower() != ".dwg":
        raise FrameError("請選擇空白圖框 DWG 或 DXF。")
    with path.open("rb") as f:
        if not re.fullmatch(rb"AC[0-9]{4}", f.read(6)):
            raise FrameError("圖框沒有有效的 DWG 檔頭。")
    tool = locate("dwg2dxf")
    if not tool:
        raise FrameError("本機缺少 LibreDWG，請先用空白 DXF 圖框。")
    with tempfile.TemporaryDirectory(prefix="stepdraft-frame-") as temp:
        folder = Path(temp)
        shutil.copyfile(path, folder/"frame.dwg")
        subprocess.run([tool, "-o", "frame.dxf", "frame.dwg"], env=command_env(tool),
                       cwd=folder, timeout=30, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dxf = folder / "frame.dxf"
        if not 0 < dxf.stat().st_size <= 128 * 1024**2:
            raise FrameError("圖框轉檔結果過大或空白。")
        return ezdxf.readfile(dxf)


def _entities(doc):
    budget = 12000

    def skipped(*args, **kwargs):
        raise FrameError("無法展開圖框圖塊，請先分解為線段和單行文字。")

    def walk(items, depth=0):
        nonlocal budget
        for item in items:
            budget -= 1
            if budget < 0 or depth > 6:
                raise FrameError("圖框過於複雜，請簡化圖塊與線段。")
            d, kind = item.dxf, item.dxftype()
            if d.get("invisible", 0) or (d.layer in doc.layers and
                    (doc.layers.get(d.layer).is_off() or doc.layers.get(d.layer).is_frozen())):
                raise FrameError("圖框包含隱藏內容，請先移除。")
            if kind == "INSERT":
                block = item.block()
                if (block is None or block.block.dxf.flags & (4|8|16|32|64)
                        or item.mcount > 1 or item.attribs or block.query("ATTDEF")):
                    raise FrameError("請先將外部參考、陣列或屬性圖塊轉成一般線條及文字。")
                yield from walk(item.virtual_entities(skipped_entity_callback=skipped), depth+1)
            elif kind == "LWPOLYLINE":
                if item.has_width or len(item) > budget:
                    raise FrameError("請將多段線簡化為不含線寬的線段。")
                yield from walk(item.virtual_entities(), depth+1)
            elif kind in ("LINE", "CIRCLE", "ARC", "TEXT"):
                if kind != "LINE" and not d.extrusion.isclose((0, 0, 1)):
                    raise FrameError("圖框須位於 XY 平面。")
                yield item
            else:
                raise FrameError("圖框含不支援的圖元 " + kind + "。請選空白圖框，保留線、圓、圓弧和單行文字。")
    return list(walk(doc.modelspace()))


def _draw(sheet, data, doc, label):
    if doc.units != ezdxf.units.MM:
        raise FrameError("圖框單位須設定為毫米，請以 1:1 另存空白圖框。")
    items = _entities(doc)
    lines = [e for e in items if e.dxftype() == "LINE"]
    if not lines:
        raise FrameError("模型空間找不到 A3 圖框，請以線段或多段線建立外框。")
    corners = [(p.x, p.y) for e in lines for p in (e.dxf.start, e.dxf.end)]
    x0, y0 = map(min, zip(*corners))
    x1, y1 = map(max, zip(*corners))
    for w, h, margin in ((400,277,10), (420,297,0)):
        if abs(x1-x0-w) <= EPS and abs(y1-y0-h) <= EPS:
            break
    else:
        raise FrameError("請選 A3 橫式空白圖框，外框 400 × 277 或 420 × 297 mm，模型空間 1:1。")

    def xy(p):
        if not all(map(isfinite, p)) or abs(p.z) > EPS:
            raise FrameError("圖框座標無效，請確認 Z 為 0。")
        return p.x - x0 + margin, p.y - y0 + margin

    def check(x, y, u, v):
        left, right = sorted((x, u))
        bottom, top = sorted((y, v))
        if (left < -EPS or bottom < -EPS or right > 420+EPS or top > 297+EPS or
                (top > 38+EPS and bottom < 287-EPS and right > 10+EPS and left < 410-EPS
                 and not (left >= 302-EPS and right <= 302+EPS))):
            raise FrameError("圖框超出紙張或進入視圖、孔表區。請將標題欄放在距紙張下緣 38 mm 以內。")

    fields = {"{PART}": drawing_name(data["name"]), "{SCALE}": label,
              "{DATE}":date.today().isoformat(), "{STATUS}":"REVIEW"}
    for e in items:
        d, kind = e.dxf, e.dxftype()
        if kind == "LINE":
            a, b = xy(d.start), xy(d.end)
            check(*a, *b)
            sheet.line(a, b, "FRAME")
        elif kind in ("CIRCLE","ARC"):
            x, y = xy(d.center)
            radius = d.radius
            if not radius > 0 or not isfinite(radius):
                raise FrameError("圖框圓弧半徑無效。")
            check(x-radius, y-radius, x+radius, y+radius)
            attrs = {"layer":"FRAME"}
            if kind == "CIRCLE":
                sheet.m.add_circle(sheet.pt(x,y), radius/sheet.scale, dxfattribs=attrs)
            else:
                sheet.m.add_arc(sheet.pt(x,y), radius/sheet.scale, d.start_angle, d.end_angle,
                                dxfattribs=attrs)
        else:
            alignment, p, q = e.get_placement()
            if (q is not None or abs(d.rotation) > .001 or d.text_generation_flag
                    or d.oblique or not 0 < d.height <= 12 or not .1 <= d.width <= 5):
                raise FrameError("圖框限水平單行文字，字高須在 12 mm 以內。")
            x, y = xy(p)
            raw = ezdxf.decode_dxf_unicode(d.text)
            text = fields.get(raw, raw)
            if not text or len(text) > 150 or not text.isprintable() or "%<" in text:
                raise FrameError("請移除圖框欄位物件或過長的文字。")
            width = d.width
            if raw == "{PART}":
                width = min(width, 82 / (len(text) * d.height * 1.05))
            # Conservative text bounds in paper mm. Keep titles outside both view regions.
            length = len(text)*width*d.height*1.05
            left = x - (length if d.halign == 2 else length/2 if d.halign in (1,4) else 0)
            check(left, y-d.height*1.3, left+length, y+d.height*1.3)
            sheet.m.add_text(text, height=d.height/sheet.scale,
                             dxfattribs={"layer":"FRAME","style":"Regular","width":width}
                             ).set_placement(sheet.pt(x,y), align=alignment)


def apply(sheet, data, path, label):
    try:
        doc = _read(Path(path))
        _draw(sheet, data, doc, label)
    except FrameError:
        raise
    except Exception:
        raise FrameError("無法讀取圖框，請確認檔案為有效的空白 A3 橫式 DWG 或 DXF。") from None
