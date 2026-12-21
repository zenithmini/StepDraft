"""Orthographic B-rep projections in model space, in mm and CCW degrees."""
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, degrees, dist, isfinite

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepLib import BRepLib
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape

# Eye direction (towards observer), paper X direction. Paper Y = eye cross X.
_VIEWS = {
    "front": ((0, -1, 0), (1, 0, 0)),
    "top": ((0, 0, 1), (1, 0, 0)),
    "right": ((1, 0, 0), (0, 1, 0)),
    "iso": ((1, -1, 1), (1, 1, 0)),
}
# Suppress microscopic HLR fragments at tangent crossings (millimetres).
_EPS = 1e-5
Point = tuple[float, float]


@dataclass
class Curve:
    kind: str
    hidden: bool
    points: list[Point]  # endpoints, center for ARC/CIRCLE, or ordered polyline
    radius: float = 0.0
    start: float = 0.0
    end: float = 0.0


def _edges(shape, view):
    eye, right = _VIEWS[view]
    axes = gp_Ax2(gp_Pnt(), gp_Dir(*eye), gp_Dir(*right))
    algo = HLRBRep_Algo()
    algo.Add(shape.wrapped)
    algo.Projector(HLRAlgo_Projector(axes))
    algo.Update()
    algo.Hide()
    result = HLRBRep_HLRToShape(algo)
    # Sharp boundaries and silhouettes only. Rg1 and RgN include tangencies
    # and artificial seams of periodic surfaces.
    for hidden, get_edges in (
        (False, result.VCompound), (False, result.OutLineVCompound),
        (True, result.HCompound), (True, result.OutLineHCompound),
    ):
        raw = get_edges()
        if raw.IsNull():
            continue
        if not BRepLib.BuildCurves3d_s(raw, 1e-7):
            raise ValueError(f"Cannot recover projected {view} geometry")
        for edge in cq.Shape.cast(raw).Edges():
            yield hidden, edge


def _spans(intervals, eps):
    """Sweep one line or circle, preferring solid over coincident hidden lines."""
    events = []
    for a, b, hidden in intervals:
        events.extend(((a, hidden, 1), (b, hidden, -1)))
    counts = [0, 0]
    spans = []
    prev = 0.0
    for pos, hidden, delta in sorted(events):
        if pos - prev > eps and any(counts):
            dashed = counts[0] == 0
            if spans and spans[-1][2] == dashed and prev - spans[-1][1] <= eps:
                spans[-1] = (spans[-1][0], pos, dashed)
            else:
                spans.append((prev, pos, dashed))
        counts[hidden] += delta
        prev = pos
    return spans


def _round_edges(center, radius, intervals):
    eps = degrees(_EPS / radius)
    spans = _spans(intervals, eps)
    if len(spans) > 1:
        first, last = spans[0], spans[-1]
        if first[0] + 360 - last[1] <= eps and first[2] == last[2]:
            # A CCW DXF arc may cross 0 degrees.
            spans = spans[1:-1] + [(last[0], first[1] + 360, first[2])]
    for a, b, hidden in spans:
        if b - a >= 360 - eps:
            yield Curve("CIRCLE", hidden, [center], radius)
        else:
            yield Curve("ARC", hidden, [center], radius, a % 360, b % 360)


def _xy(point):
    return point.X(), point.Y()


def _sample(curve, tol):
    # Include both endpoints even for closed splines and ellipses.
    sampler = GCPnts_QuasiUniformDeflection(curve, tol)
    if not sampler.IsDone() or sampler.NbPoints() < 2:
        raise ValueError("Failed to sample projected curve")
    pts = [_xy(sampler.Value(i)) for i in range(1, sampler.NbPoints() + 1)]
    if dist(pts[0], pts[-1]) <= _EPS:
        pts[-1] = pts[0]
    # OCCT frequently returns an edge-on circular rim as a straight B-spline.
    # Reduce it to its extrema before filtering overlapping lines.
    a = max(pts, key=lambda p: dist(pts[0], p))
    b = max(pts, key=lambda p: dist(a, p))
    dx, dy = b[0] - a[0], b[1] - a[1]
    limit = _EPS * dist(a, b)
    if all(abs((x - a[0]) * dy - (y - a[1]) * dx) <= limit for x, y in pts):
        return [a, b]
    return pts


def project(shape: cq.Shape, view: str, tol: float = 0.01) -> list[Curve]:
    """Project to XY (top), XZ (front), YZ (right) or isometric (iso).

    The global origin is preserved. Only non-circular curved geometry is
    discretized, using the given chord deflection in mm.
    """
    if view not in _VIEWS or not isfinite(tol) or tol <= 0:
        raise ValueError("Expected front/top/right/iso and positive tolerance")
    lines, circles = defaultdict(list), defaultdict(list)
    carriers = {}
    polys = {}
    for hidden, edge in _edges(shape, view):
        curve = BRepAdaptor_Curve(edge.wrapped)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        kind = edge.geomType()
        if kind == "CIRCLE":
            circle = curve.Circle()
            center, r = _xy(circle.Location()), circle.Radius()
            if r <= _EPS:
                continue
            key = tuple(round(v, 6) for v in (*center, r))
            carriers["circle", key] = center, r
            if circle.Axis().Direction().Z() < 0:
                t0, t1 = t1, t0
            x, y = _xy(curve.Value(t0))
            a = degrees(atan2(y - center[1], x - center[0])) % 360
            b = a + degrees(abs(t1 - t0))
            circles[key].append((a, min(b, 360), hidden))
            if b > 360:
                circles[key].append((0, b - 360, hidden))
            continue

        if kind == "LINE":
            pts = [_xy(curve.Value(t0)), _xy(curve.Value(t1))]
        else:
            pts = _sample(curve, float(tol))
        if len(pts) > 2:
            sequence = tuple((round(x, 6), round(y, 6)) for x, y in pts)
            key = min(sequence, sequence[::-1])
            # Visible edges are yielded first.
            polys.setdefault(key, Curve("POLYLINE", hidden, pts))
            continue

        (x, y), (xx, yy) = pts
        length = dist(*pts)
        if length <= _EPS:
            continue
        u, v = (xx - x) / length, (yy - y) / length
        if u < -1e-10 or (abs(u) <= 1e-10 and v < 0):
            u, v = -u, -v
        offset = -v * x + u * y
        key = (round(u, 10), round(v, 10), round(offset, 6))
        # Round only for grouping. Reconstruct from the original carrier.
        u, v, offset = carriers.setdefault(("line", key), (u, v, offset))
        a, b = sorted((x * u + y * v, xx * u + yy * v))
        lines[key].append((a, b, hidden))

    output = []
    for key, intervals in lines.items():
        u, v, offset = carriers["line", key]
        for a, b, hidden in _spans(intervals, _EPS):
            pts = [(u * s - v * offset, v * s + u * offset) for s in (a, b)]
            output.append(Curve("LINE", hidden, pts))
    for key, intervals in circles.items():
        output.extend(_round_edges(*carriers["circle", key], intervals))
    output.extend(polys.values())
    if not output:
        raise ValueError(f"No geometry in {view} projection")
    return output
