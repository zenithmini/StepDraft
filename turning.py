"""Measure complete outer cylindrical lands and flag omitted inner surfaces."""
from collections import defaultdict
from math import isclose, tau

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

from features import Hole

_TOL = 1e-5  # mm


def _cylinders(shape, exterior):
    """Yield one record per cylindrical patch, including oblique patches."""
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
        origin = cylinder.Location().Coord()
        direction = cylinder.Axis().Direction().Coord()
        u0, u1, v0, v1 = face.uvBounds()
        normal, point = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        if (normal.dot(point - cq.Vector(origin)) > 0) != exterior:
            continue
        i = max(range(3), key=lambda k: abs(direction[k]))
        low, high = sorted(origin[i] + direction[i] * v for v in (v0, v1))
        oblique = any(abs(direction[k]) > 1e-8 for k in range(3) if k != i)
        yield None if oblique else i, origin, cylinder.Radius(), low, high, face.Area()


def _visible_outside(probe, center, i, radius, mid, reach):
    # Outward normals also occur on the core of an annular pocket. Reject
    # cores surrounded by another wall, testing two perpendicular diameters.
    p = list(center)
    p[i] = mid
    for a, b in ((3, 4), (-4, 3)):
        d = [0, 0, 0]
        d[(i + 1) % 3], d[(i + 2) % 3] = a, b
        probe.Perform(gp_Lin(gp_Pnt(*p), gp_Dir(*d)), -reach, reach)
        if not probe.IsDone() or any(
            abs(probe.WParameter(j)) > radius + _TOL for j in range(1, probe.NbPnt() + 1)
        ):
            return False
    return True


def turned_steps(shape: cq.Shape, axis: str) -> list[dict]:
    """Return complete OD sections centered on the bounding-box axis, in mm."""
    if axis not in ("X", "Y", "Z"):
        raise ValueError("Expected X, Y or Z as the turning axis.")
    i = "XYZ".index(axis)
    box = shape.BoundingBox()
    center = box.center.toTuple()
    groups = defaultdict(list)
    for k, origin, radius, low, high, area in _cylinders(shape, exterior=True):
        if k != i or any(abs(origin[j] - center[j]) > _TOL for j in range(3) if j != i):
            continue
        groups[round(radius, 6)].append((low, high, radius, area))

    result = []
    probe = IntCurvesFace_ShapeIntersector()
    probe.Load(shape.wrapped, 1e-7)
    for patches in groups.values():
        patches.sort()
        j = 0
        while j < len(patches):
            low, high, radius, area = patches[j]
            j += 1
            while j < len(patches) and patches[j][0] <= high + _TOL:
                high = max(high, patches[j][1])
                area += patches[j][3]
                j += 1
            # Split faces may meet along either an axial or a circumferential
            # edge. Their total area must still cover the full cylindrical band.
            expected = tau * radius * (high - low)
            if high - low <= _TOL or not isclose(area, expected, rel_tol=1e-7):
                continue
            if _visible_outside(probe, center, i, radius, (low + high) / 2, box.DiagonalLength):
                result.append(dict(diameter=2 * radius, low=low, high=high))
    return sorted(result, key=lambda band: band["low"])


def has_unresolved_bores(shape: cq.Shape, holes: list[Hole]) -> bool:
    """Flag unmatched inward cylindrical faces, including slot ends and blends."""
    # Match each individual patch to an interval so split cylinders are not
    # counted twice. A partial wall must never pass as a complete bore.
    covered = [0.0] * len(holes)
    for i, origin, r, low, high, area in _cylinders(shape, exterior=False):
        if i is None:
            return True
        for j, hole in enumerate(holes):
            if hole.axis != "XYZ"[i] or abs(hole.diameter - 2 * r) > _TOL:
                continue
            if any(abs(origin[k] - hole.center[k]) > _TOL for k in range(3) if k != i):
                continue
            if max(hole.center[i] - low, high - hole.center[i]) <= hole.depth / 2 + _TOL:
                covered[j] += area
                break
        else:
            return True
    return any(not isclose(area, tau * h.diameter / 2 * h.depth, rel_tol=1e-6)
               for h, area in zip(holes, covered))
