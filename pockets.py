"""Conservative B-rep recognition of +Z rectangular pockets in drawing axes."""
from collections import defaultdict
from math import pi, tau

from OCP.BRepAdaptor import BRepAdaptor_Surface

_TOL = 1e-5  # mm


def _rectangle(wire):
    """Four axis-aligned sides joined directly or by equal tangent quarter arcs."""
    edges = wire.Edges()
    if len(edges) not in (4, 8):
        return None
    lines = [e for e in edges if e.geomType() == "LINE"]
    arcs = [e for e in edges if e.geomType() == "CIRCLE"]
    if len(lines) != 4 or len(edges) != 4 + len(arcs):
        return None
    b = wire.BoundingBox()
    r = arcs[0].radius() if arcs else 0.0
    if min(b.xlen, b.ylen) - 2*r <= _TOL:
        return None  # slot or circle
    # Side midpoints and lengths specify all eight tangency points.
    expected = [(x, b.center.y, b.ylen - 2*r, 0) for x in (b.xmin, b.xmax)]
    expected += [(b.center.x, y, b.xlen - 2*r, 1) for y in (b.ymin, b.ymax)]
    for edge in lines:
        mid = edge.Center()
        delta = (edge.endPoint() - edge.startPoint()).toTuple()
        span = edge.Length()
        for side in expected:
            x, y, length, fixed = side
            if max(abs(mid.x-x), abs(mid.y-y), abs(span-length), abs(delta[fixed])) <= _TOL:
                expected.remove(side)
                break
        else:
            return None
    for arc in arcs:
        c = arc.arcCenter()
        if max(abs(arc.radius()-r), abs(arc.Length()-pi*r/2),
               abs(abs(c.x-b.center.x) - (b.xlen/2-r)),
               abs(abs(c.y-b.center.y) - (b.ylen/2-r))) > _TOL:
            return None  # e.g. scalloped corners
    return dict(xmin=b.xmin, xmax=b.xmax, ymin=b.ymin, ymax=b.ymax,
                width=b.xlen, length=b.ylen, radius=r)


def _neighbor(owners, edge, face):
    others = owners[edge] - {face}
    return next(iter(others)) if len(others) == 1 else None


def _upward(face):
    if face is None or face.geomType() != "PLANE":
        return False
    normal = face.normalAt()
    return normal.z > 0 and max(abs(normal.x), abs(normal.y)) < 1e-8


def _upright(face):
    if face is None:
        return False
    if face.geomType() == "PLANE":
        return abs(face.normalAt().z) < 1e-8
    if face.geomType() == "CYLINDER":
        axis = BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction()
        return abs(axis.X()) < 1e-8 and abs(axis.Y()) < 1e-8
    return False


def _through(wire, floor, owners, base):
    """Allow round holes in the floor only if the wall continues to the underside."""
    edges = wire.Edges()
    if not edges or any(e.geomType() != "CIRCLE" for e in edges):
        return False
    center, radius = edges[0].arcCenter(), edges[0].radius()
    walls = set()
    for edge in edges:
        if (edge.arcCenter()-center).Length > _TOL or abs(edge.radius()-radius) > _TOL:
            return False
        wall = _neighbor(owners, edge, floor)
        if not _upright(wall) or wall.geomType() != "CYLINDER":
            return False
        box = wall.BoundingBox()
        if abs(box.zmin-base) > _TOL or abs(box.zmax-center.z) > _TOL:
            return False
        walls.add(wall)
    # Check the full 360° wall, including split cylinders and interrupted holes.
    expected = tau * radius * (center.z - base)
    return (abs(wire.Length() - tau * radius) <= _TOL
            and abs(sum(w.Area() for w in walls) - expected) <= expected * 1e-6)


def _floor_z(mouth, top, owners, base):
    """Every wall must run uninterrupted to the same upward-facing floor."""
    bottom_edges, floors = set(), set()
    for edge in mouth.Edges():
        wall = _neighbor(owners, edge, top)
        if not _upright(wall):
            return None
        sides = set(wall.Edges()) - {edge}
        vertical = {e for e in sides if e.geomType() == "LINE"
                    and abs(e.tangentAt().z) > 1-1e-10}
        if len(sides) != 3 or len(vertical) != 2:
            return None  # interrupted wall, cutout or step
        bottom, = sides - vertical
        bottom_edges.add(bottom)
        floors.add(_neighbor(owners, bottom, wall))
    if len(floors) != 1:
        return None
    floor, = floors
    if not _upward(floor) or set(floor.outerWire().Edges()) != bottom_edges:
        return None
    if not all(_through(w, floor, owners, base) for w in floor.innerWires()):
        return None
    return floor.Center().z


def detect_pockets(shape):
    """Return enclosed, constant-section pockets opening on the highest +Z face."""
    if len(shape.Solids()) != 1:
        return []
    box = shape.BoundingBox()
    faces = shape.Faces()
    mouths = []
    for face in faces:
        if _upward(face) and abs(face.Center().z-box.zmax) <= _TOL:
            for wire in face.innerWires():
                if rect := _rectangle(wire):
                    mouths.append((face, wire, rect))
    if not mouths:
        return []
    owners = defaultdict(set)
    for face in faces:
        for edge in face.Edges():
            owners[edge].add(face)
    result = []
    for top, mouth, rect in mouths:
        z = _floor_z(mouth, top, owners, box.zmin)
        if z is not None and box.zmin + _TOL < z < box.zmax - _TOL:
            rect.update(top=box.zmax, floor=z, depth=box.zmax-z)
            result.append({k: round(v, 6) for k, v in rect.items()})
    return sorted(result, key=lambda p: (p["ymin"], p["xmin"]))
