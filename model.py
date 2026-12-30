"""STEP import, orientation and datums. Geometry is always measured in mm."""
from dataclasses import asdict
from pathlib import Path
from math import isfinite
import re
import shutil
import sys
import tempfile

import cadquery as cq

from classify import predict
from features import detect_holes
from pockets import detect_pockets
from turning import turned_steps, has_unresolved_bores

VIEWS = {"Z": "top", "Y": "front", "X": "right"}
UV = {"Z": (0, 1), "Y": (0, 2), "X": (1, 2)}
FAMILIES = {"plate": "PLATE", "block": "BLOCK", "shaft": "SHAFT",
            "flange": "FLANGE", "other": "PART"}


def read_solid(path):
    path = Path(path)
    if path.suffix.lower() not in (".step", ".stp"):
        raise ValueError("請選取 .step 或 .stp 檔。")
    with path.open("rb") as f:
        if b"ISO-10303-21" not in f.read(4096).upper():
            raise ValueError("找不到 STEP 檔頭，請確認檔案格式。")
    try:
        if sys.platform == "win32":
            # A Windows user profile, including TEMP, can have non-ASCII
            # characters. Pass OCCT a byte stream instead of an ANSI path.
            from io import BytesIO
            from OCP.IFSelect import IFSelect_RetDone
            from OCP.STEPControl import STEPControl_Reader
            reader = STEPControl_Reader()
            if reader.ReadStream("part.step", BytesIO(path.read_bytes())) != IFSelect_RetDone:
                raise ValueError("STEP input failed")
            reader.TransferRoots()
            roots = [cq.Shape.cast(reader.Shape(i + 1)) for i in range(reader.NbShapes())]
        else:
            with tempfile.TemporaryDirectory() as td:
                source = Path(td) / "part.step"
                shutil.copyfile(path, source)
                roots = cq.importers.importStep(str(source)).vals()
        solids = [s for root in roots for s in root.Solids()]
    except Exception as exc:
        raise ValueError("無法解析 STEP，請檢查模型是否損毀或缺少外部零件。") from exc
    if len(solids) != 1:
        raise ValueError(f"讀到 {len(solids)} 個實體。請將單一實體零件匯出為 STEP 後再試。")
    shape = solids[0]
    if not shape.isValid() or shape.Volume() <= 0:
        raise ValueError("模型不是有效的封閉實體，請先修補再出圖。")
    if any(len(root.Faces()) != len(shape.Faces()) for root in roots) or len(roots) != 1:
        raise ValueError("模型包含其他曲面或物件，請單獨匯出要出圖的實體。")
    return shape


def uv(h):
    return tuple(h.center[k] for k in UV[h.axis])


def number(value):
    return f"{value:.3f}".rstrip("0").rstrip(".") if abs(value) >= .0005 else "0"


def analyze(shape, orientation="auto"):
    """Return a normalized shape in drawing axes and an auditable feature list."""
    if orientation not in ("original", "auto"):
        raise ValueError("未知的視角設定。")
    prediction = predict(shape)
    family, axis = prediction["family"], prediction["axis"]
    rotations = []
    def rotate(letter, angle):
        nonlocal shape
        vector = tuple(int(letter == a) for a in "XYZ")
        shape = shape.rotate((0, 0, 0), vector, angle)
        rotations.append([letter, angle])

    if orientation == "auto":
        if family in ("plate", "flange"):
            if axis == "X":
                rotate("Y", -90)
            elif axis == "Y":
                rotate("X", 90)
            box = shape.BoundingBox()
            if box.xlen + 1e-5 < box.ylen:
                rotate("Z", 90)
            # Prefer showing the face with more accessible blind holes on top.
            access = sum({"+": 1, "-": -1}.get(h.side, 0) for h in detect_holes(shape) if h.axis == "Z")
            if access < 0:
                rotate("X", 180)
        elif family == "shaft":
            if axis == "Y":
                rotate("Z", -90)
            elif axis == "Z":
                rotate("Y", 90)
    bb = shape.BoundingBox()
    size = [bb.xlen, bb.ylen, bb.zlen]
    if not all(isfinite(n) and .001 <= n < 1e6 for n in size):
        raise ValueError("外形尺寸超出可處理範圍，請檢查模型單位。")
    origin = [bb.xmin, bb.ymin, bb.zmin]
    shape = shape.translate(tuple(-n for n in origin))
    holes = sorted(detect_holes(shape),
                   key=lambda h: ("ZYX".index(h.axis), *uv(h)[::-1], -h.diameter))
    labels = {}
    rows = []
    for h in holes:
        u, v = uv(h)
        identity = (h.axis, round(u, 5), round(v, 5))
        tag = labels.setdefault(identity, f"H{len(labels)+1:02d}")
        k = "XYZ".index(h.axis)
        row = asdict(h)
        row.update(id=tag, u=u, v=v, low=h.center[k]-h.depth/2, high=h.center[k]+h.depth/2)
        rows.append(row)
    warnings = []
    turned_axis = None
    if family in ("shaft","flange"):
        turned_axis = axis if orientation=="original" else ("X" if family=="shaft" else "Z")
    steps = turned_steps(shape, turned_axis) if turned_axis else []
    if has_unresolved_bores(shape, holes):
        warnings.append("有內圓柱面未列入孔表。請檢查交叉孔、斜孔、槽或內圓角。")
    if any(h.kind in ("BORE", "CHECK") for h in holes):
        warnings.append("階梯孔或特殊孔口按圓柱段列出。請核對階深、錐面與孔底。")
    if len(rows) > 14:
        warnings.append("圖面列出前 14 段孔壁，完整孔表請見 ZIP 內的 CSV。")
    if family == "other":
        warnings.append("外形分類不明確，保留原始軸向。請核對視圖與加工基準。")
    warnings.append("加工前請確認尺寸、公差、螺紋、材質與表面要求。")
    report = dict(units="mm", projection="third-angle",
                  size=[round(n, 6) for n in size], orientation=orientation,
                  rotations_deg=rotations, origin_after_rotation=origin,
                  family=family, score=prediction["score"], predicted_source_axis=axis,
                  hole_count=len(labels), holes=rows, pockets=detect_pockets(shape), turning_axis=turned_axis,
                  outer_sections=steps, warnings=warnings)
    return shape, report


def drawing_name(name):
    # Keep the R2000 drawing portable across code pages. Original name stays in JSON.
    title = re.sub(r"[^a-zA-Z0-9 ._()-]", "", Path(name).stem).strip(" ._-")
    return title[:26] if title else "STEP PART"
