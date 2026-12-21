"""Advisory form recognition for a single STEP solid in drawing coordinates.

The model is trained on synthetic mechanical parts. 'flange' includes disks,
'shaft' includes rods, and 'plate' need not be sheet stock. Votes are neither
calibrated probabilities nor machining instructions. Dimensions and tolerances
must never come from this model. Oblique axes and freeform parts are outside
its scope.
"""
from functools import lru_cache
import json
from math import prod
from pathlib import Path

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopAbs import TopAbs_FORWARD


def descriptors(shape):
    """Scale-free features, invariant under translations and axis permutations."""
    box = shape.BoundingBox()
    span = (box.xlen, box.ylen, box.zlen)
    small, middle, large = sorted(span)
    if small <= 0:
        raise ValueError("A 3-D solid with nonzero extents is required.")
    center = box.center.toTuple()
    flat_area = 0.0
    coverage, aspect, turning = 0.0, 0.0, None
    for f in shape.Faces():
        kind = f.geomType()
        if kind == "PLANE" and max(map(abs, f.normalAt().toTuple())) > 1 - 1e-8:
            flat_area += f.Area()
        if kind != "CYLINDER":
            continue
        cylinder = BRepAdaptor_Surface(f.wrapped).Cylinder()
        # Both the UV frame and the face orientation can reverse the normal.
        if (f.wrapped.Orientation() == TopAbs_FORWARD) != cylinder.Position().Direct():
            continue
        d = tuple(map(abs, cylinder.Axis().Direction().Coord()))
        if max(d) < 1 - 1e-8:
            continue
        axis = d.index(max(d))
        pos = cylinder.Location().Coord()
        diameter = 2 * cylinder.Radius()
        # A centered outer rim fits BOTH transverse bounds. This penalizes
        # fillets, off-center bosses and the semicircular ends of long slots.
        fit = min(
            1 - (abs(span[k] - diameter) + 2 * abs(pos[k] - center[k])) / span[k]
            for k in range(3) if k != axis
        )
        if fit > coverage:
            coverage, aspect, turning = fit, span[axis] / diameter, axis
    features = {
        "thickness": small / middle,
        "elongation": middle / large,
        "fill": shape.Volume() / prod(span),
        "flat": flat_area / (2 * (small * middle + large * (small + middle))),
        "rim": coverage,
        "length_diameter": aspect,
    }
    return features, span.index(small), turning


@lru_cache(maxsize=2)
def _forest(path):
    return json.loads(path.read_text(encoding="utf-8"))


def predict(shape: cq.Shape, *, model_path=None) -> dict:
    """Return a family, its optional principal axis, and winning vote fraction."""
    features, thin, turning = descriptors(shape)
    votes = []
    path = Path(model_path) if model_path else Path(__file__).with_name("model.json")
    for tree in _forest(path):
        node = tree
        while isinstance(node, list):
            key, cut, left, right = node
            node = left if features[key] <= cut else right
        votes.append(node)
    family = max(sorted(set(votes)), key=votes.count)
    score = votes.count(family) / len(votes)
    axis = thin if family == "plate" else turning if family in ("shaft", "flange") else None
    if score < 0.6 or (family in ("shaft", "flange") and axis is None):
        family, axis = "other", None
    return {"family": family, "axis": None if axis is None else "XYZ"[axis],
            "score": round(score, 3)}
