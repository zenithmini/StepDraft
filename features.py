"""Conservative recognition of straight, axis-aligned bores in solid STEP parts.

All dimensions are in world millimetres. A result describes one uninterrupted
cylindrical wall. In particular, depth excludes countersinks and drill points.
"""
from collections import defaultdict
from dataclasses import dataclass
from math import isclose, pi, tau

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

_TOL = 1e-5  # mm


@dataclass(frozen=True)
class Hole:
    axis: str
    center: tuple[float, float, float]  # midpoint of this cylindrical section
    diameter: float
    depth: float
    kind: str  # THRU, BLIND (flat bottom), BORE (stepped), CHECK (uncertain)
    side: str  # +, -, both, or ? according to axial access at full diameter


@dataclass
class _Wall:
    axis: int
    start: tuple[float, float, float]  # low end of axis interval
    radius: float
    length: float
    planar_rims: bool
    flat_caps: tuple[bool, bool]  # disk closing a low or high end

    @property
    def end(self):
        return self.start[self.axis] + self.length


def _walls(solid):
    # In a valid solid, patches of the same cylinder cannot overlap. Their
    # combined area must cover 360 degrees over the complete axial interval.
    # This also handles split STEP faces and rejects open slots or fillets.
    planar = {}
    groups = defaultdict(list)
    for face in solid.Faces():
        if face.geomType() == "PLANE":
            for edge in face.Edges():
                if edge.geomType() == "CIRCLE":
                    planar[edge] = face
        elif face.geomType() == "CYLINDER":
            cylinder = BRepAdaptor_Surface(face.wrapped).Cylinder()
            direction = cylinder.Axis().Direction().Coord()
            i = max(range(3), key=lambda k: abs(direction[k]))
            if any(abs(direction[k]) > 1e-8 for k in range(3) if k != i):
                continue
            u0, u1, v0, v1 = face.uvBounds()
            normal, point = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            origin = cylinder.Location().Coord()
            if normal.dot(point - cq.Vector(origin)) >= 0:  # outer boss
                continue
            low, high = sorted(origin[i] + direction[i] * v for v in (v0, v1))
            center = tuple(round(x, 6) if k != i else 0.0 for k, x in enumerate(origin))
            radius = cylinder.Radius()
            if radius > _TOL and high - low > _TOL:
                groups[i, center, round(radius, 6)].append((low, high, face, radius))

    for (i, center, _), parts in groups.items():
        parts.sort(key=lambda part: part[0])
        index = 0
        while index < len(parts):
            low = high = parts[index][0]
            radius = parts[index][3]  # measured, not the rounded grouping key
            faces = []
            while index < len(parts) and parts[index][0] <= high + _TOL:
                _, limit, face, _ = parts[index]
                high = max(high, limit)
                faces.append(face)
                index += 1
            area = sum(f.Area() for f in faces)
            if not isclose(area, tau * radius * (high - low), rel_tol=1e-6):
                continue

            # Chamfers, roundovers and drill points lack a flat annular rim.
            rims = [e for f in faces for e in f.Edges() if e in planar]
            both_planar = isclose(sum(e.Length() for e in rims), 2 * tau * radius, rel_tol=1e-6)
            caps = [False, False]
            for e in rims:
                if isclose(planar[e].Area(), pi * radius**2, rel_tol=1e-6):
                    caps[int(abs(e.arcCenter().toTuple()[i] - high) < _TOL)] = True

            start = list(center)
            start[i] = low
            yield _Wall(i, tuple(start), radius, high - low, both_planar, tuple(caps))


def _classify(wall, stepped, probe, reach):
    # A clear axis alone is inconclusive for a counterbore. Probe near the
    # circumference as well and stop at any material, even beyond local faces.
    i = wall.axis
    mid = list(wall.start)
    mid[i] += wall.length / 2
    direction = gp_Dir(*(float(k == i) for k in range(3)))
    clear = [True, True]
    for dx, dy in ((0, 0), (.98, 0), (-.98, 0), (0, .98), (0, -.98)):
        point = mid.copy()
        point[(i + 1) % 3] += dx * wall.radius
        point[(i + 2) % 3] += dy * wall.radius
        probe.Perform(gp_Lin(gp_Pnt(*point), direction), -reach, reach)
        if not probe.IsDone():
            return None
        for j in range(1, probe.NbPnt() + 1):
            distance = probe.WParameter(j)
            if abs(distance) < wall.length / 2 - _TOL:
                return None  # obstruction inside nominal bore
            clear[int(distance > 0)] = False
        if dx == dy == 0 and not any(clear):
            return None  # enclosed void or blocked from both sides

    minus, plus = clear
    side = "both" if all(clear) else "+" if plus else "-" if minus else "?"
    kind = "CHECK"
    if stepped:
        kind = "BORE"
    elif wall.planar_rims:
        if minus and plus:
            kind = "THRU"
        elif (plus and wall.flat_caps[0]) or (minus and wall.flat_caps[1]):
            kind = "BLIND"
    return Hole("XYZ"[i], tuple(mid), 2 * wall.radius, wall.length, kind, side)


def detect_holes(shape: cq.Shape) -> list[Hole]:
    """Return recognized cylindrical sections, classified per individual solid."""
    holes = []
    for solid in shape.Solids():
        by_axis = defaultdict(list)
        for wall in _walls(solid):
            xy = tuple(x for k, x in enumerate(wall.start) if k != wall.axis)
            by_axis[wall.axis, xy].append(wall)
        if not by_axis:
            continue
        probe = IntCurvesFace_ShapeIntersector()
        probe.Load(solid.wrapped, 1e-7)
        reach = solid.BoundingBox().DiagonalLength + 1
        for chain in by_axis.values():
            chain.sort(key=lambda w: w.start[w.axis])
            for j, wall in enumerate(chain):
                stepped = (
                    (j > 0 and abs(chain[j - 1].end - wall.start[wall.axis]) < _TOL)
                    or (j + 1 < len(chain) and abs(wall.end - chain[j + 1].start[wall.axis]) < _TOL)
                )
                hole = _classify(wall, stepped, probe, reach)
                if hole is not None:
                    holes.append(hole)
    return sorted(holes, key=lambda h: (h.axis, h.center, h.diameter))
