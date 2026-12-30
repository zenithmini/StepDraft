"""Read one STEP solid. All dimensions come from the B-rep, never the display mesh."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from io import BytesIO
from itertools import product
from math import floor, hypot, isclose, isfinite, pi, tau
from pathlib import Path
import re

import cadquery as cq
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_TOC_sRGB
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPConstruct import STEPConstruct_ExternRefs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.XCAFPrs import XCAFPrs, XCAFPrs_IndexedDataMapOfShapeStyle


_EXTERNAL = re.compile(
    rb"\b(?:EXTERNALLY_DEFINED_ITEM|EXTERNAL_SOURCE|DOCUMENT_FILE|EXTERNAL_REFERENCE)\s*\("
    rb"|\bREFERENCE\s*;", re.I
)


def _read(path):
    path = Path(path)
    if path.suffix.lower() not in (".step", ".stp"):
        raise ValueError("請選取 .step 或 .stp 檔。")
    content = path.read_bytes()
    if b"ISO-10303-21" not in content[:4096].upper():
        raise ValueError("找不到 STEP 檔頭，請確認檔案格式。")
    if _EXTERNAL.search(content):
        raise ValueError("檔案含外部參照，請匯出獨立的單件實體。")
    # Keep Windows TEMP and non-ASCII paths out of OCCT. Check the parsed STEP
    # graph for linked parts before XCAF can resolve them during Transfer.
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    if reader.ReadStream("part.step", BytesIO(content)) != IFSelect_RetDone:
        raise ValueError("無法讀取 STEP，請確認檔案內容與格式。")
    refs = STEPConstruct_ExternRefs(reader.Reader().WS())
    refs.LoadExternRefs()
    if refs.NbExternRefs():
        raise ValueError("檔案含外部參照，請匯出獨立的單件實體。")
    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    if not reader.Transfer(doc):
        raise ValueError("STEP 缺少可解析的幾何，請匯出實體模型。")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    shapes = []
    styles = XCAFPrs_IndexedDataMapOfShapeStyle()
    for i in range(1, roots.Length() + 1):
        label = roots.Value(i)
        root = cq.Shape.cast(tool.GetShape_s(label))
        shapes.append(root)
        XCAFPrs.CollectStyleSettings_s(label, TopLoc_Location(), styles)
    solids = [solid for root in shapes for solid in root.Solids()]
    if len(solids) != 1:
        raise ValueError(f"讀到 {len(solids)} 個實體。請將單一實體零件匯出為 STEP 後再試。")
    solid = solids[0]
    if not solid.isValid() or solid.Volume() <= 0:
        raise ValueError("模型不是有效的封閉實體，請先修補再出圖。")
    if len(shapes) != 1 or len(shapes[0].Faces()) != len(solid.Faces()):
        raise ValueError("模型包含其他曲面或物件，請單獨匯出要出圖的實體。")
    # XCAF supplies linear RGB internally. Export sRGB to match a CAD color picker.
    face_colors, inherited = {}, {}
    for idx in range(1, styles.Extent() + 1):
        style = styles.FindFromIndex(idx)
        if style.IsSetColorSurf():
            obj = cq.Shape.cast(styles.FindKey(idx))
            rgb = style.GetColorSurf().Values(Quantity_TOC_sRGB)
            color = "#" + "".join(f"{round(c * 255):02X}" for c in rgb)
            if isinstance(obj, cq.Face):
                face_colors[obj] = (color, "face")
            else:
                for face in obj.Faces():
                    inherited[face] = (color, "part")
    colors = {f: face_colors.get(f, inherited.get(f, (None, None))) for f in solid.Faces()}
    if len({color for color, _ in colors.values()}) == 1:
        colors = {f: (c, "part" if c else None) for f, (c, _) in colors.items()}
    return solid, colors


def _num(n):
    if not isfinite(n):
        raise ValueError("幾何含無效數值，請檢查模型。")
    return round(n, 7) or 0.0


def _xyz(v):
    return [_num(n) for n in v.toTuple()]


def _bounds(obj):
    box = obj.BoundingBox()
    return {
        "min": [_num(n) for n in (box.xmin, box.ymin, box.zmin)],
        "max": [_num(n) for n in (box.xmax, box.ymax, box.zmax)],
    }


@dataclass
class Cylinder:
    origin: cq.Vector
    axis: cq.Vector
    radius: float
    ends: tuple[cq.Vector, cq.Vector]

    def same_support(self, other):
        return (
            abs(self.radius - other.radius) < 1e-6
            and self.axis.cross(other.axis).Length < 1e-7
            and self.axis.cross(self.origin - other.origin).Length < 1e-6
        )


def _inner_cylinder(face):
    if face.geomType() != "CYLINDER":
        return None
    surface = BRepAdaptor_Surface(face.wrapped).Cylinder()
    origin = cq.Vector(surface.Location())
    axis = cq.Vector(surface.Axis().Direction())
    u0, u1, v0, v1 = face.uvBounds()
    normal, point = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    if normal.dot(point - origin) >= 0:  # outer cylinder, including bosses
        return None
    ends = (origin + axis * v0, origin + axis * v1)
    if max(axis.toTuple(), key=abs) < 0:
        axis = -axis
    return Cylinder(origin, axis, surface.Radius(), ends)


def _groups(cylinders, owners):
    """Join adjacent patches only, so separate coaxial bores stay separate."""
    seen = set()
    for first, cyl in cylinders.items():
        if first in seen:
            continue
        group = [first]
        seen.add(first)
        for face in group:
            for edge in face.Edges():
                for neighbor in owners[edge]:
                    if (
                        neighbor in cylinders
                        and neighbor not in seen
                        and cyl.same_support(cylinders[neighbor])
                    ):
                        seen.add(neighbor)
                        group.append(neighbor)
        yield group, cyl


def _plane_rings(face):
    """Indexed once per plane even when hundreds of bores share that plane."""
    return (frozenset(face.outerWire().Edges()), {frozenset(w.Edges()) for w in face.innerWires()})


def _cone_tip(face, cyl, end, direction):
    """Axial length only for a complete cone ending at its apex, not countersinks."""
    cone = BRepAdaptor_Surface(face.wrapped).Cone()
    offset = cq.Vector(cone.Apex()) - end
    length = offset.dot(direction)
    if (
        length > 1e-6
        and offset.cross(direction).Length < 1e-6
        and face.normalAt().dot(direction) < 0
        and isclose(face.Area(), pi * cyl.radius * hypot(cyl.radius, length), rel_tol=1e-6)
    ):
        return length
    return None


def _end_kind(rim, direction, cyl, end, owners, cylinders, rings):
    """A mouth borders an inner wire of a plane. A flat bottom spans the disk."""
    faces = {face for _, face in rim}
    if len(faces) != 1:
        return "unknown", None
    face = next(iter(faces))
    if face.geomType() == "CONE":
        tip = _cone_tip(face, cyl, end, direction)
        return ("closed" if tip else "unknown"), tip
    if face.geomType() != "PLANE":
        return "unknown", None
    alignment = face.normalAt().dot(direction)
    edges = frozenset(edge for edge, _ in rim)
    outer, inner = rings(face)
    if alignment > 1 - 1e-7 and edges in inner:
        # A counterbore shoulder looks like a mouth of the smaller cylinder.
        # Check its outer wire for a second concentric bore before calling it open.
        for edge in outer:
            for neighbor in owners[edge]:
                larger = cylinders.get(neighbor)
                if (
                    larger
                    and larger.radius > cyl.radius
                    and larger.axis.cross(cyl.axis).Length < 1e-7
                    and cyl.axis.cross(cyl.origin - larger.origin).Length < 1e-6
                ):
                    return "unknown", None
        return "open", None
    if alignment < -1 + 1e-7 and not inner and outer == edges:
        return "closed", None
    return "unknown", None


def _bore(group, cyl, cylinders, owners, rings):
    """Require a complete cylindrical wall and two rims; reject slots and fillets."""
    axis = cyl.axis
    heights = [(p - cyl.origin).dot(axis) for f in group for p in cylinders[f].ends]
    lo, hi = min(heights), max(heights)
    length = hi - lo
    circumference = tau * cyl.radius
    area = sum(f.Area() for f in group)
    if length < 1e-6 or not isclose(area, circumference * length, rel_tol=1e-6):
        return None

    rims = [[], []]
    edges = {edge for f in group for edge in f.Edges()}
    for edge in edges:
        outside = owners[edge].difference(group)
        if not outside:  # shared edge or seam of a periodic surface
            continue
        if len(outside) != 1 or edge.geomType() != "CIRCLE":
            return None
        h = (edge.startPoint() - cyl.origin).dot(axis)
        if abs(h - lo) < 1e-6:
            i = 0
        elif abs(h - hi) < 1e-6:
            i = 1
        else:
            return None
        rims[i].append((edge, next(iter(outside))))
    if not all(isclose(sum(e.Length() for e, _ in rim), circumference, rel_tol=1e-6) for rim in rims):
        return None

    statuses = [
        _end_kind(rim, direction, cyl, cyl.origin + axis * h, owners, cylinders, rings)
        for rim, direction, h in zip(rims, [-axis, axis], [lo, hi])
    ]
    ends = [kind for kind, _ in statuses]
    if ends == ["closed", "closed"]:
        return None  # fully enclosed cavity
    extra = {}
    warnings = []
    if ends == ["open", "open"]:
        kind = "through"
    elif sorted(ends) == ["closed", "open"]:
        kind = "blind"
        if ends[0] == "open":
            axis = -axis
        tip = statuses[ends.index("closed")][1]
        if tip:
            extra["tip_depth"] = _num(tip)
            warnings.append(f"盲孔深度未含錐底軸向長 {tip:.4g} mm，請核對剩餘壁厚。")
        else:
            warnings.append("盲孔深度取圓柱段長，請核對孔底形狀與剩餘壁厚。")
    else:
        kind = "unknown"
        warnings.append("孔端可能有階差、錐面或相連特徵，僅列圓柱段，請核對孔型及總深。")
    if abs(axis.z) < 1 - 1e-7:
        warnings.append("側孔或斜孔，請依孔軸確認進刀方向與裝夾。")
    if length > 5 * 2 * cyl.radius:
        warnings.append("圓柱段長徑比超過 5，請核對排屑與刀具可達性。")
    return {
        **extra,
        "kind": "hole",
        "hole_type": kind,
        "depth": _num(length),
        "axis": _xyz(axis),
        "center": _xyz(cyl.origin + cyl.axis * ((lo + hi) / 2)),
        "diameter": _num(cyl.radius * 2),
        "area": _num(area),
        "warnings": warnings,
    }


def _mesh(face, fid, color):
    vertices, triangles = face.tessellate(0.01, 0.12)
    if not triangles:
        raise ValueError("部分面無法建立顯示網格，請修復模型後重新匯入。")
    points = [_xyz(v) for v in vertices]
    loc = TopLoc_Location()
    tri = BRep_Tool.Triangulation_s(face.wrapped, loc)
    edges = []
    for edge in face.Edges():
        if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):  # cylindrical seam
            continue
        poly = BRep_Tool.PolygonOnTriangulation_s(edge.wrapped, tri, loc)
        if poly and poly.NbNodes() > 1:
            edges.append([n for i in range(1, poly.NbNodes() + 1) for n in points[poly.Node(i) - 1]])
    return {
        "id": fid,
        "vertices": [n for p in points for n in p],
        "triangles": [n for t in triangles for n in t],
        "color": color,
        "edges": edges,
    }


def _analyze(path, meshes):
    solid, colors = _read(path)
    if len(colors) > 5000:
        raise ValueError("零件超過 5000 個面，請簡化模型後重新匯入。")
    result = {**_bounds(solid), "features": [], "meshes": [], "warnings": []}
    if all(c is None for c, _ in colors.values()):
        result["warnings"].append("未讀到 STEP 面色，請手動標記或從 CAD 匯出保留面色的 STEP。")
    elif any(scope == "part" for _, scope in colors.values()):
        result["warnings"].append("整件或繼承的顏色僅供顯示，無法據此判定加工方式。")

    owners = defaultdict(set)
    cylinders = {}
    for face in colors:
        for edge in face.Edges():
            owners[edge].add(face)
        if cyl := _inner_cylinder(face):
            cylinders[face] = cyl

    groups = []
    recognized = set()
    rings = cache(_plane_rings)
    for group, cyl in _groups(cylinders, owners):
        hole = _bore(group, cyl, cylinders, owners, rings)
        if hole and hole["hole_type"] == "unknown" and solid.isInside(tuple(hole["center"])):
            continue  # an annular recess around a boss, not an empty bore
        if hole:
            recognized.update(group)
            groups.append((hole, group))
    for face in colors:
        if face in recognized:
            continue
        feat = {
            "kind": "other",
            "center": _xyz(face.Center()),
            "area": _num(face.Area()),
            "warnings": [],
            "surface": face.geomType(),
        }
        if face.geomType() == "PLANE":
            feat.update(kind="plane", normal=_xyz(face.normalAt()))
        elif face in cylinders:
            feat["warnings"].append("未確認為獨立孔，可能是圓角、槽、內腔或相交孔，請人工核對。")
        groups.append((feat, [face]))

    # Stable spatial order makes IDs easy to locate in the table and views.
    def order(item):
        feat = item[0]
        x, y, z = feat["center"]
        return {"hole": 0, "plane": 1, "other": 2}[feat["kind"]], -z, y, x

    counts = defaultdict(int)
    ids = {}
    for feat, group in sorted(groups, key=order):
        prefix = {"hole": "H", "plane": "F", "other": "S"}[feat["kind"]]
        counts[prefix] += 1
        fid = f"{prefix}{counts[prefix]:02d}"
        for face in group:
            ids[face] = fid
        palette = {colors[f] for f in group}
        if len(palette) == 1:
            color, scope = next(iter(palette))
        else:
            color, scope = None, None
            feat["color_conflict"] = True
            feat["warnings"].append("同一孔壁的分割面顏色或來源不一致，請人工確認。")
        feat.update(id=fid, color=color, color_scope=scope)
        feat.update(_bounds(group[0] if len(group) == 1 else cq.Compound.makeCompound(group)))
        result["features"].append(feat)
    if meshes:
        solid.mesh(0.01, 0.12)
        for f, (color, _) in colors.items():
            result["meshes"].append(_mesh(f, ids[f], color))
        # OCCT may otherwise include triangulation deflection in the next
        # BoundingBox call, shifting the drawing datum and overall dimensions.
        BRepTools.Clean_s(solid.wrapped)
    return solid, result


def analyze_solid(path: Path | str, *, meshes=True) -> tuple[cq.Shape, dict]:
    """Read once for the drawing worker and the color workbench in STEP coordinates."""
    try:
        return _analyze(path, meshes)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("無法解析 STEP 幾何，請檢查是否為有效的單一封閉實體。") from exc


def analyze(path: Path | str) -> dict:
    """Return JSON-compatible geometry, with absolute coordinates normalized to mm."""
    return analyze_solid(path)[1]


def _rotate(vector, rotations):
    """Apply model.analyze's quarter-turns in order without rounding positions."""
    out = list(vector)
    for axis, angle in rotations:
        if angle % 90:
            raise ValueError("孔位對照僅支援 StepDraft 的直角轉向。")
        i, j = {"X": (1, 2), "Y": (2, 0), "Z": (0, 1)}[axis]
        for _ in range(int(angle / 90) % 4):
            out[i], out[j] = -out[j], out[i]
    return out


def link_holes(raw: dict, report: dict) -> None:
    """Cross-reference uniquely matching cylinder segments in place.

    StepDraft shares an ID across coaxial segments; the workbench assigns an
    ID to each segment. Compare all three midpoint coordinates plus axis,
    diameter and length in drawing space, never IDs or projected XY alone.
    """
    tol = 1e-5  # mm, same tolerance as features.detect_holes
    rows = report["holes"]
    rotations = report["rotations_deg"]
    origin = report["origin_after_rotation"]
    bins = defaultdict(list)
    for index, row in enumerate(rows):
        row.pop("feature_id", None)
        cell = tuple(floor(c / tol) for c in row["center"])
        bins[row["axis"], cell].append(index)

    candidates = []
    counts = Counter()
    for feature in raw["features"]:
        if feature["kind"] != "hole":
            continue
        feature.pop("drawing_id", None)
        axis = _rotate(feature["axis"], rotations)
        k = max(range(3), key=lambda i: abs(axis[i]))
        if any(abs(axis[i]) > 1e-8 for i in range(3) if i != k):
            continue  # oblique walls are not in StepDraft's axial hole table
        center = [p-o for p, o in zip(_rotate(feature["center"], rotations), origin)]
        # Include adjacent bins to avoid a missed match across a rounding boundary.
        coordinates = [range(floor(c / tol)-1, floor(c / tol)+2) for c in center]
        matches = []
        for cell in product(*coordinates):
            for index in bins.get(("XYZ"[k], cell), ()):
                row = rows[index]
                if (abs(row["diameter"] - feature["diameter"]) <= tol
                        and abs(row["depth"] - feature["depth"]) <= tol
                        and all(abs(a-b) <= tol for a, b in zip(row["center"], center))):
                    matches.append(index)
        counts.update(matches)
        if len(matches) == 1:
            candidates.append((feature, matches[0]))

    for feature, index in candidates:
        if counts[index] == 1:
            feature["drawing_id"] = rows[index]["id"]
            rows[index]["feature_id"] = feature["id"]
