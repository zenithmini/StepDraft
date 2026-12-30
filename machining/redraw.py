"""Reflow the A3 reference panel without moving geometry or dimension witnesses.

Only local B-rep values, drawing IDs and classified processes become CAD text.
The cloud can select categories and prioritise existing IDs, never supply a value.
"""
from collections import defaultdict

from ezdxf.enums import TextEntityAlignment

from model import number


def _dimensions(report, targets):
    pockets = [(f"P{i:02}", p) for i, p in enumerate(report.get("pockets", []), 1)]
    for tag, p in sorted(pockets, key=lambda row: row[0] not in targets):
        x, y, w, h, d, r = (number(p[k]) for k in ("xmin", "ymin", "width", "length", "depth", "radius"))
        radius = f" R{r}" if p["radius"] else ""
        yield (f"({tag}  X{x} Y{y}   {w} × {h}  DEPTH {d}{radius})",
               f"凹槽 {tag} 的左下角、長寬與深度參考值")
    if not pockets or targets.intersection("XYZ"):
        x, y, z = map(number, report["size"])
        yield f"(X{x}  Y{y}  Z{z})   Verify overall size", "外形 XYZ 實測值與複核提示"


def _holes(report, targets):
    # Prioritise unlisted bore stages and those without a view callout.
    called = {tag for group in report["callouts"] for tag in group["ids"]}

    def priority(item):
        index, h = item
        return (h["id"] not in targets, index < 14, h["id"] in called, h["kind"] == "THRU")

    holes = report["holes"]
    candidates = [(i, h) for i, h in enumerate(holes)
                  if i >= 14 or h["id"] not in called or h["id"] in targets or h["kind"] != "THRU"]
    if not holes:
        yield "Verify openings against the STEP model", "孔口與模型的人工複核提示"
    elif not candidates:
        yield f"{len(holes)} through bores   Verify exit edges", "通孔數量與出口毛刺檢查"
    for _, h in sorted(candidates, key=priority):
        side = ("" if h["side"] == "both" else h["side"]) + h["axis"]
        u, v = {"Z": "XY", "Y": "XZ", "X": "YZ"}[h["axis"]]
        coords = f"{u}{number(h['u'])} {v}{number(h['v'])}"
        tail = {"THRU": "THRU", "BLIND": "DEPTH " + number(h["depth"]),
                "BORE": "SEG " + number(h["depth"]), "CHECK": "CHECK"}[h["kind"]]
        yield (f"({h['id']}  {side}  {coords}  Ø{number(h['diameter'])} {tail})",
               f"圖面孔 {h['id']} 的方向、座標與孔徑參考值")


def _tag(feature):
    # An H number in a drawing is never a feature ID in STEP coordinates.
    return feature.get("drawing_id") if feature["kind"] == "hole" else feature["id"]


def _grinding(report, targets):
    features = report["machining"]["features"]
    tagged = [f for f in features if f["process"] == "grind"
              or (f["kind"] != "hole" and f["id"] in targets)]
    if not tagged:
        yield "Not assigned. Confirm surface finish.", "未指定研磨工法，待確認表面要求"
    for f in sorted(tagged, key=lambda f: _tag(f) not in targets):
        tag = _tag(f)
        if f["process"] != "grind":
            yield f"{tag}   Not assigned. Check original.", f"{tag} 並未指定研磨，須核對原圖"
            continue
        if not tag:
            yield "Unlinked bore. Check 3D feature list.", "未配對的研磨孔段須由 3D 明細確認"
            continue
        suffix = " / DEMO" if report["machining"].get("demo") else ""
        yield f"{tag}{suffix}   Verify datum, stock and finish", f"{tag} 研磨基準、餘量與表面要求檢查"


def _notes(report, targets):
    features = sorted(report["machining"]["features"], key=lambda f: _tag(f) not in targets)
    for f in features:
        tag = _tag(f)
        if not tag:
            continue
        if f["process"] == "tap":
            yield f"{tag}   Confirm thread and tap depth", f"{tag} 螺紋規格與有效牙深檢查"
        elif f["process"] == "ream":
            yield f"{tag}   Verify fit and reaming depth", f"{tag} 配合公差與有效鉸深檢查"
        elif f.get("hole_type") == "blind":
            yield f"{tag}   Check drill point and wall stock", f"{tag} 孔底形狀與剩餘壁厚檢查"
        elif f["process"] == "grind":
            yield f"{tag}   Verify heat treatment sequence", f"{tag} 熱處理順序檢查"
        elif f["process"] == "unknown" and tag in targets:
            yield f"{tag}   Confirm process before cutting", f"{tag} 工法待確認"
    if any(f["process"] == "unknown" for f in features):
        yield "Check unassigned features in 3D list", "提示核對尚未指定工法的特徵"
    yield "Confirm datums and tolerances", "基準與公差複核提示"


_GROUPS = {"DIM": _dimensions, "HOLE": _holes, "GRIND": _grinding, "NOTE": _notes}


def _panel(space, scale, layer):
    """Measure actual table entities. Keep all bore rows and header positions fixed."""
    texts, rules = defaultdict(list), []
    for entity in space:
        if entity.dxf.layer != layer:
            continue
        if entity.dxftype() == "TEXT":
            y = round(entity.get_placement()[1].y * scale, 5)
            texts[y].append(entity)
        elif entity.dxftype() == "LINE":
            rules.append((round(entity.dxf.start.y * scale, 5), entity))
    origin = next((y for y, group in texts.items()
                   if any(e.dxf.text == "COORDINATE ORIGIN" for e in group)), None)
    if origin is None:
        raise ValueError("圖面缺少孔表原點，無法安全加入重畫註記。")
    # The original separator sits between the bore table and the coordinate key.
    divider = min(y for y, _ in rules if y > origin)
    fixed = [y for y in texts if y > divider] + [y for y, _ in rules if y > divider]
    ceiling = min(fixed) - 3.5
    levels = sorted((y for y in texts if y <= origin), reverse=True)
    return ceiling, [texts[y] for y in levels], [
        (sum(level > y for level in levels), line) for y, line in rules if y <= divider]


def apply_redraw(doc, report, actions, *, focus=None, targets=()):
    """Append a reference schedule in Grok order. Preserve a row for each action."""
    if not actions or len(set(actions)) != len(actions) or not set(actions) <= _GROUPS.keys():
        raise ValueError("重畫項目無效，請重新審圖。")
    focus = focus or {}
    space, scale = doc.modelspace(), report["plot_scale"]
    layers = report["layers"]
    ceiling, existing, rules = _panel(space, scale, layers["TABLE"]["name"])
    height = ceiling - 67  # paper mm above the built-in approval and status area
    capacity = max(len(actions), int(height / 6.6) - len(existing))
    heading = capacity > len(actions)
    capacity -= int(heading)
    changes = [f"補上原生尺寸「{label}」" for label in report.get("recovered_dimensions", [])]
    unresolved, selected = [], []
    for i, kind in enumerate(actions):
        available = capacity - len(selected) - (len(actions) - i - 1)
        selected_ids = set(focus.get(kind, targets))
        for j, (label, summary) in enumerate(_GROUPS[kind](report, selected_ids)):
            if j == available:
                if kind in ("DIM", "HOLE", "GRIND"):
                    unresolved.append(f"{kind} 核對欄空間有限，請併查模型、孔表與工法明細。")
                break
            selected.append((kind, label))
            changes.append("補列 " + summary)
    if "DIM" in actions and any(not c["placed"] and c["kind"].startswith("pocket_")
                                for c in report["dimension_plan"]):
        unresolved.append("凹槽參考值不取代缺少的原生尺寸，請補畫剖面或詳圖。")
    if "GRIND" in actions:
        features = report["machining"]["features"]
        if not any(f["process"] == "grind" for f in features):
            unresolved.append("未指定研磨工法，請先核對圖例與表面要求。")
        elif any(f["kind"] != "hole" and f["id"] in focus.get("GRIND", targets) and f["process"] != "grind"
                 for f in features):
            unresolved.append("部分關注面未指定研磨，請依核准圖例逐面確認。")

    pitch = min(10, height / (len(existing) + len(selected) + int(heading)))
    if pitch < 5.25:
        raise ValueError("核對欄空間不足，請另補詳圖。")
    # Move only the coordinate key and any existing envelope or turning schedule.
    for i, group in enumerate(existing):
        y = ceiling - (i + .5) * pitch
        for entity in group:
            entity.translate(0, y / scale - entity.get_placement()[1].y, 0)
    for i, line in rules:
        line.translate(0, (ceiling - i * pitch) / scale - line.dxf.start.y, 0)

    layer = layers["NOTE"]["name"]

    def text(x, y, value, bold=False, width=79):
        size = 2.5
        estimate = sum(.53 if c in " .il/1" else 1.05 for c in value) * size
        attrs = dict(layer=layer, style="Bold" if bold else "Regular",
                     height=size / scale, width=min(1., width / estimate))
        space.add_text(value, dxfattribs=attrs).set_placement(
            (x / scale, y / scale), align=TextEntityAlignment.MIDDLE_LEFT)

    top = ceiling - len(existing) * pitch
    space.add_line((302 / scale, top / scale), (410 / scale, top / scale),
                   dxfattribs={"layer": layer})
    y = top - pitch * .5
    if heading:
        text(307, y, "MACHINING REVIEW   /   REF", True, 98)
        y -= pitch
    for kind, label in selected:
        text(307, y, kind, True, 15)
        text(325, y, label)
        y -= pitch
    return dict(actions=list(actions), changes=changes, unresolved=unresolved,
                rows=[dict(kind=kind, text=label) for kind, label in selected])
