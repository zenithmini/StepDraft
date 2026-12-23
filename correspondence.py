"""Register independent 1:1 model-space views, then verify DIMENSION witnesses."""
from collections import defaultdict, Counter
from math import atan2, degrees, dist, isfinite
import re

from dimensioning import AXES, KIND, NORMAL, SIDES, VIEW, candidates, descriptor, view_size

EPS = .05


def _line(p, q):
    a, b = sorted(((p[0], p[1]), (q[0], q[1])), key=lambda v: (round(v[0], 4), v[1]))
    return ("L", a[0], a[1], b[0]-a[0], b[1]-a[1])


def landmarks(curves):
    result = []
    for c in curves:
        if c.hidden:
            continue
        if c.kind == "LINE":
            result.append(_line(*c.points))
        elif c.kind in ("ARC", "CIRCLE"):
            result.append((c.kind[0], *c.points[0], c.radius, 0))
    return result


def geometry(shape, data):
    from projection import project
    result = {"size": data["size"], "holes": [
        {k: h[k] for k in ("axis", "u", "v", "id", "diameter", "kind")} for h in data["holes"][:160]]}
    result["arcs"] = {}
    for view in AXES:
        curves = project(shape, view)
        marks = landmarks(curves)
        if len(marks) <= 400:
            result["arcs"][view] = [[c.start, c.end] for c in curves if c.kind == "ARC" and not c.hidden]
        result[view] = marks if len(marks) <= 400 and len(data["holes"]) <= 160 else []
    return result


def _drawing_marks(space):
    for e in space:
        d = e.dxf
        t = e.dxftype()
        if t == "LINE":
            yield _line(d.start, d.end)
        elif t in ("ARC", "CIRCLE"):
            yield (t[0], d.center.x, d.center.y, d.radius, 0)
        elif t == "LWPOLYLINE":
            points = list(e.get_points("xyb"))
            for a, b in zip(points, points[1:] + (points[:1] if e.closed else [])):
                if a[2] == 0:
                    yield _line(a, b)


def _locate(marks, index):
    """Vote on translation from equal-length vectors / circles, verify unique support."""
    if len(marks) < 2:
        return None
    votes = Counter()
    pairs = []
    for i, (t, x, y, u, v) in enumerate(marks):
        nearby = []
        for bucket in range(round(u*10)-1, round(u*10)+2):
            for j, (_, a, b, s, r) in index.get((t, bucket), ()):
                if abs(u-s) <= EPS and abs(v-r) <= EPS:
                    nearby.append((i, j, a-x, b-y))
        if len(nearby) > 300:
            continue
        for pair in nearby:
            votes[tuple(round(x, 1) for x in pair[2:])] += 1
            pairs.append(pair)
    solutions = []
    for (x, y), _ in votes.most_common(16):
        src, target, offsets = set(), set(), []
        for i, j, dx, dy in pairs:
            if i not in src and j not in target and abs(dx-x) <= EPS+1e-8 and abs(dy-y) <= EPS+1e-8:
                src.add(i)
                target.add(j)
                offsets.append((dx, dy))
        count = len(src)
        if count < min(3, len(marks)) or count/len(marks) < .72:
            continue
        if any(m[0] == "C" and i not in src for i, m in enumerate(marks)):
            continue
        shift = tuple(sum(z)/count for z in zip(*offsets))
        if all(dist(p, shift) <= EPS for p in offsets):
            solutions.append((count, shift))
    solutions.sort(reverse=True)
    if not solutions or any(n == solutions[0][0] and dist(p, solutions[0][1]) > EPS
                            for n, p in solutions[1:]):
        return None
    return solutions[0]


def _tolerance(style, text):
    """DXF DIMTM is the amount subtracted from nominal. Store signed deviations."""
    if style.get("dimtol", 0) or style.get("dimlim", 0):
        upper, lower = float(style.get("dimtp", 0)), -float(style.get("dimtm", 0))
        if -100 <= lower <= upper <= 100 and (lower or upper):
            return dict(upper=round(upper, 7), lower=round(lower, 7),
                        origin="DIMLIM" if style.get("dimlim", 0) else "DIMTOL")
    fit = re.fullmatch(r"\s*(?:%%[cC]|[⌀Ø])?<>\s*([A-Za-z]{1,2}(?:[0-9]|1[0-8]))\s*", text)
    if fit:
        return dict(fit=fit[1], origin="fit")
    both = re.fullmatch(r"\s*<>\s*(?:±|%%[pP])\s*(\d{1,2}(?:\.\d{1,7})?)\s*", text)
    if both:
        return dict(upper=float(both[1]), lower=-float(both[1]), origin="±")
    return None


def _linear(e, candidate, shift, size, scale):
    d = e.dxf
    i = candidate["i"]
    j = 1-i
    pts = sorted((d.defpoint2, d.defpoint3), key=lambda p: p[i])
    angle = d.angle if e.dimtype == 0 else degrees(atan2(pts[1].y-pts[0].y, pts[1].x-pts[0].x))
    if abs((angle-i*90+90) % 180-90) > .01:
        return None
    tags = []
    for pt, coord, anchors in zip(pts, (candidate["a"],candidate["b"]), (candidate["first"],candidate["second"])):
        if abs(pt[i]-shift[i]-coord) > EPS or not -EPS <= pt[j]-shift[j] <= size[j]+EPS:
            return None
        if anchors:
            hits = [p for p in anchors if abs(pt[j]-shift[j]-p[j]) <= EPS]
            if not hits:
                return None
            if len(hits[0]) == 3:
                tags.append(hits[0][2])
    base = d.defpoint[j]-shift[j]
    high = base >= size[j]
    gap = (base-size[j] if high else -base)/scale
    side = SIDES[i][high] if gap > 0 else None
    witness = [[round(p[k]-shift[k], 5) for k in (0, 1)] for p in pts]
    return dict(witness=witness, side=side, gap=round(gap, 2) if 5 <= gap <= 40 else None, holes=tags)


def _round(e, model, registered):
    d = e.dxf
    diameter = e.dimtype == 3
    a, b = d.defpoint, d.defpoint4
    center = (a+b)*.5 if diameter else a
    radius = a.distance(b)/2 if diameter else a.distance(b)
    for view, (_, shift) in registered.items():
        p = (center.x-shift[0], center.y-shift[1])
        for t, x, y, r, _ in model[view]:
            if t != ("C" if diameter else "A") or dist(p, (x, y)) > EPS or abs(r-radius) > EPS:
                continue
            tags = sorted({h["id"] for h in model["holes"] if h["axis"] == NORMAL[view]
                           and abs(h["diameter"]/2-r) <= EPS and dist(p, (h["u"], h["v"])) <= EPS})
            if diameter and not tags:
                continue
            kind = "diameter" if diameter else "radius"
            yield dict(view=view, axis=NORMAL[view], label=VIEW[view]+" · "+KIND[kind],
                       kind=kind, vector=[], holes=tags, witness=[p], value=round(r*(2 if diameter else 1), 5),
                       side=None, gap=None)


def match(doc, model):
    space = doc.modelspace()
    result = {"views": {}, "items": [], "unmatched": 0, "missing": []}
    if doc.units != 4 or not model:
        return result
    index = defaultdict(list)
    for j, mark in enumerate(_drawing_marks(space)):
        if j >= 30000:
            return result
        if all(isfinite(x) for x in mark[1:]):
            index[mark[0], round(mark[3]*10)].append((j, mark))
    found = {v: _locate(model[v], index) for v in AXES}
    registered = {v: pair for v, pair in found.items() if pair and not any(
        w != v and other and dist(other[1], pair[1]) <= EPS for w, other in found.items())}
    options = []
    result["sketch"] = {}
    for v, (n, shift) in registered.items():
        edges = [((x, y), (x+u, y+w)) for t, x, y, u, w in model[v] if t == "L"]
        result["views"][v] = [n, len(model[v])]
        result["sketch"][v] = dict(size=view_size(model, v), marks=model[v],
                                   arcs=model.get("arcs", {}).get(v, []))
        options.extend(candidates(model, v, edges))
    used = set()
    for number, e in enumerate(space.query("DIMENSION"), 1):
        if number > 800:
            result["truncated"] = True
            break
        result["unmatched"] += 1
        try:
            text = e.dxf.text or ""
            style = e.override()
            scale = float(style.get("dimscale", 1))
            if (text and "<>" not in text) or style.get("dimlfac", 1) != 1 or not 0 < scale <= 10000:
                continue
            matches = []
            if e.dimtype in (0, 1):
                value = float(e.get_measurement())
                for idx, c in enumerate(options):
                    if not isfinite(value) or abs(c["value"]-value) > EPS:
                        continue
                    placement = _linear(e, c, registered[c["view"]][1], view_size(model, c["view"]), scale)
                    if placement is not None:
                        matches.append((idx, dict(descriptor(c), **placement)))
            elif e.dimtype in (3, 4):
                matches = [(None, item) for item in _round(e, model, registered)]
            if len(matches) != 1:
                continue
            idx, item = matches[0]
            if idx is not None and idx in used:
                continue
            item.update(number=number, tolerance=_tolerance(style, text))
            result["items"].append(item)
            used.add(idx)
            result["unmatched"] -= 1
        except (AttributeError, LookupError, ArithmeticError, TypeError, ValueError):
            continue
    # Absence is not a negative training label. A reviewer can explicitly mark omissions.
    if not result.get("truncated"):
        result["missing"] = [dict(descriptor(c), range=[round(c["a"], 4), round(c["b"], 4)])
                             for i, c in enumerate(options)
                             if i not in used and c["kind"] not in ("overall", "step")]
    return result
