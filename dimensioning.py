"""STEP landmarks, candidate dimensions and local example-based decisions.

All coordinates here are in oriented model mm. A placement offset is always
paper mm. No native CAD imports at module level (the web host has no CAD).
"""
from collections import defaultdict
from math import dist, log
from statistics import median

AXES = {"top": "XY", "front": "XZ", "right": "YZ"}
NORMAL = {"top": "Z", "front": "Y", "right": "X"}
VIEW = {"top": "俯視", "front": "正視", "right": "右視"}
KIND = {"overall": "外形", "low": "近端至孔", "high": "孔至遠端", "span": "孔群跨距",
        "pitch": "相鄰孔距", "step": "輪廓階差", "diameter": "孔徑", "radius": "圓弧半徑"}
SIDES = (("bottom", "top"), ("left", "right"))


def view_size(data, view):
    return [data["size"]["XYZ".index(a)] for a in AXES[view]]


def _points(data, view):
    holes = {}
    for h in data["holes"]:
        if h["axis"] == NORMAL[view]:
            holes[h["id"]] = (round(h["u"], 5), round(h["v"], 5))
    return holes


def _features(view, size, holes, edges):
    """Group coincident coordinates so a hole pattern gets one dimension per span."""
    for i, axis in enumerate(AXES[view]):
        length = size[i]
        yield i, "overall", 0, length, [], []
        coords = defaultdict(list)
        for tag, p in holes.items():
            if .05 < p[i] < length - .05:
                coords[p[i]].append([*p, tag])
        values = sorted(coords)
        if len(values) > 1:
            a, b = values[0], values[-1]
            yield i, "span", a, b, coords[a], coords[b]
        if values:
            # Prioritize the two outermost holes in large arrays.
            for v in dict.fromkeys([values[0], values[-1], *values[1:-1][:14]]):
                yield i, "low", 0, v, [], coords[v]
                yield i, "high", v, length, coords[v], []
        if len(values) > 2:
            for a, b in list(zip(values, values[1:]))[:16]:
                yield i, "pitch", a, b, coords[a], coords[b]
        # Interior shoulders bounded by a visible perpendicular straight edge.
        shoulders = defaultdict(list)
        for a, b in edges:
            v = round(a[i], 5)
            if .05 < v < length-.05 and abs(v-b[i]) < 1e-5 and dist(a, b) > .2:
                shoulders[v].extend([a, b])
        for v in sorted(shoulders)[:12]:
            yield i, "step", 0, v, [], shoulders[v]
            yield i, "step", v, length, shoulders[v], []


def candidates(data, view, edges):
    size = view_size(data, view)
    holes = _points(data, view)
    bore = {}
    for h in data["holes"]:
        if h["axis"] == NORMAL[view]:
            bore.setdefault(h["id"], h)
    for i, kind, a, b, first, second in _features(view, size, holes, edges):
        axis = AXES[view][i]
        n = len(holes)
        # Position, relative size, aspect, hole density and thickness, independent of translation.
        signature = [a/size[i], b/size[i], log(size[0]/size[1])*.35,
                     log(1+n)*.18, log(data["size"]["XYZ".index(NORMAL[view])]/max(size))*.22]
        if kind in ("low", "high"):
            coords = [p[i] for p in holes.values()]
            # Do not transfer a first-hole offset to an interior hole.
            coordinate = b if kind == "low" else a
            signature.append(0 if coordinate == min(coords) else 1 if coordinate == max(coords) else 2)
        if kind in ("low", "high", "span", "pitch"):
            for group in (first, second):
                ends = [bore[p[2]] for p in group]
                signature.extend([max((h["diameter"]/size[i] for h in ends), default=0),
                                  .12*any(h["kind"] == "BLIND" for h in ends),
                                  .08*any(h["kind"] == "BORE" for h in ends)])
        label = f"{VIEW[view]} {axis} · {KIND[kind]}"
        yield dict(view=view, axis=axis, kind=kind, label=label, i=i, a=a, b=b,
                   value=round(b-a, 5), first=first, second=second,
                   vector=[round(x, 6) for x in signature])


def descriptor(c):
    return {k: c[k] for k in ("view", "axis", "kind", "label", "value", "vector")}


def key(c):
    return c["view"], c["axis"], c["kind"]


class Neighbors:
    """Instance-based classifier. Only one nearest vote per independent part."""
    def __init__(self, records):
        self.index = defaultdict(lambda: defaultdict(list))
        for example, item in records:
            if item["vector"]:
                self.index[key(item)][example].append(item)

    def predict(self, candidate, default, alternatives=()):
        votes = []
        for group in self.index.get(key(candidate), {}).values():
            distances = [(dist(r["vector"], candidate["vector"]), r) for r in group]
            d = min(x for x, _ in distances)
            nearby = [r for x, r in distances if x-d < 1e-6]
            if d <= .32 and len(nearby) == 1:
                # Reciprocal match: never let one label add several different
                # dimensions to the same pattern, even if they all fit the cutoff.
                if any(other is not candidate and key(other) == key(candidate)
                       and dist(nearby[0]["vector"], other["vector"]) <= d+1e-6
                       for other in alternatives):
                    continue
                votes.append((d, nearby[0]))
        votes.sort(key=lambda pair: pair[0])
        # Include equal-distance neighbours on the boundary, irrespective of approval order.
        if len(votes) > 7:
            votes = [(d, r) for d, r in votes if d <= votes[6][0]+1e-6]
        total = positive = 0
        sides = defaultdict(float)
        gaps = defaultdict(list)
        for d, r in votes:
            weight = 1/(.08+d)
            total += weight
            if r["use"]:
                positive += weight
                if r.get("side"):
                    sides[r["side"]] += weight
                    if r.get("gap") is not None:
                        gaps[r["side"]].append(r["gap"])
        score = positive/total if total else None
        mandatory = candidate["kind"] == "overall"
        selected = mandatory or (default if score is None or .4 < score < .6 else score >= .6)
        side = max(sides, key=sides.get) if sides else None
        if side and sides[side] <= positive*.5:
            side = None
        return dict(selected=selected, votes=len(votes), score=round(score, 3) if total else None,
                    side=side, gap=median(gaps[side]) if gaps[side] else None,
                    reason="外形保留" if mandatory else "幾何預設" if score is None else
                    "意見分歧，沿用預設" if .4 < score < .6 else "近鄰建議")


def check_latest(records):
    """Compare reviewed linear labels with predictions using only older examples.

    This evaluates the learned proposal before fallback, chain and layout rules.
    Only reviewed alternatives are retained locally, not full source geometry.
    """
    grouped = defaultdict(list)
    for example, item in records:
        if item["vector"]:
            grouped[example].append(item)
    if len(grouped) < 2:
        return None
    latest = max(grouped)
    labels = grouped.pop(latest)
    model = Neighbors((i, r) for i, group in grouped.items() for r in group)
    counts = dict(example=latest, training=len(grouped), optional=0, decisions=0,
                  agreed=0, unknown=0, split=0, positions=0, sides=0, same_side=0)
    gaps = []
    for item in labels:
        # A None default indicates no decisive vote. Never award points for
        # mandatory outer dimensions or a geometric fallback.
        prediction = model.predict(item, None, labels)
        if item["kind"] != "overall":
            counts["optional"] += 1
            if prediction["selected"] is None:
                counts["split" if prediction["votes"] else "unknown"] += 1
            else:
                counts["decisions"] += 1
                counts["agreed"] += int(prediction["selected"] == item["use"])
        if item["use"] and item.get("side"):
            counts["positions"] += 1
            if prediction["selected"] and prediction["side"]:
                counts["sides"] += 1
                if item["side"] == prediction["side"]:
                    counts["same_side"] += 1
                    if item.get("gap") is not None and prediction["gap"] is not None:
                        gaps.append(abs(item["gap"]-prediction["gap"]))
    return dict(counts, gaps=len(gaps), gap_error=round(sum(gaps)/len(gaps), 2) if gaps else None)
