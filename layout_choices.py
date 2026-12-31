"""Evaluate alternative linear dimension lanes in paper mm, entirely in the CAD worker."""
from itertools import combinations
from math import hypot

STRATEGIES = ("SPACE", "LINES", "BALANCE")


def _distance(a, b):
    return hypot(max(0, a[0]-b[2], b[0]-a[2]), max(0, a[1]-b[3], b[1]-a[3]))


def _vertical(r):
    return r[2]-r[0] < r[3]-r[1]


def _overlap(a, b):
    if _vertical(a) != _vertical(b):
        return False
    i = int(_vertical(a))
    j = 1-i
    return (min(a[i+2], b[i+2]) - max(a[i], b[i]) > 0 and
            min(a[j+2], b[j+2]) - max(a[j], b[j]) > 0)


def _cross(a, b):
    # Interior, perpendicular crossings only. Exclude shared chain endpoints.
    if _vertical(a) == _vertical(b):
        return False
    if _vertical(a):
        a, b = b, a
    x, y = (b[0]+b[2])/2, (a[1]+a[3])/2
    return a[0]+.3 < x < a[2]-.3 and b[1]+.3 < y < b[3]-.3


def _length(plan):
    # Adjacent dimensions share one extension, including in the plotted output.
    extensions = {r for p in plan for r in p["lines"][1:]}
    return sum(max(r[2]-r[0], r[3]-r[1]) for r in extensions)


def _clearance(p, obstacles):
    x, y, right, top = p["bounds"]
    return max(0, min(x-11, y-39, 301-right, 286-top,
                      min((_distance(p["bounds"], r) for r in obstacles), default=300)))


def _space(p, plan, fixed):
    return _clearance(p, fixed + [r for q in plan if q is not p
                                  for r in [q["bounds"], *q["lines"]]])


def _metrics(plan, fixed):
    crossings = {frozenset((a, b)) for left, right in combinations(plan, 2)
                 for a in left["lines"] for b in right["lines"] if _cross(a, b)}
    space = min(_space(p, plan, fixed) for p in plan)
    return dict(space=round(space, 2), crossings=len(crossings), length=round(_length(plan), 2))


def _chains(placed):
    """Group touching dimensions on the same original baseline, in axis order."""
    def key(i):
        c, _, _, p = placed[i]
        return c["view"], p["side"], p["gap"], c["a"]

    groups = []
    for i in sorted(range(len(placed)), key=key):
        if groups:
            last = groups[-1][-1]
            if key(last)[:3] == key(i)[:3] and placed[last][0]["b"] == placed[i][0]["a"]:
                groups[-1].append(i)
                continue
        groups.append([i])
    return groups


def _optimize(layout, fixed, mode, original):
    plan = list(original)
    compact = layout.sheet.preferences.get("compact")
    spaces = [_space(p, original, fixed) for p in original]
    for group in sorted(_chains(layout.placed), key=lambda g: min(spaces[i] for i in g)):
        rows = [layout.placed[i] for i in group]
        # A learned position fixes the baseline for the entire chain.
        if any(entry["votes"] and not entry["moved"] for _, entry, *_ in rows):
            continue
        others = [p for i, p in enumerate(plan) if i not in group]
        layout.labels = list(layout.sheet.label_boxes) + [q["bounds"] for q in others]
        layout.lines = list({r for q in others for r in q["lines"]})
        walls = layout.blocked + layout.labels + layout.lines

        def rank(chain):
            lines = {r for p in chain for r in p["lines"]}
            crosses = sum(_cross(a, b) for a in lines for b in layout.lines)
            space = min(9, round(min(_clearance(p, walls) for p in chain), 2))
            space = min(space, min((round(_distance(q["bounds"], r), 2)
                                    for q in others for r in lines), default=9))
            length = _length(chain)
            if mode == "SPACE":
                return crosses, -space, length
            if mode == "LINES":
                return crosses, -min(space, 1.5 if compact else 2), length
            return crosses, length - 4*min(space, 5), -space

        def candidates():
            yield [original[i] for i in group]
            c, _, _, initial = rows[0]
            # Respect the requested short baselines in every redesign. A
            # wider lane is retained where the first pass needed clearance.
            limit = max(10, initial["gap"]) if compact else 30
            for gap in range(9, int(limit)+1):
                # Keep nested dimensions in their existing order.
                if any(c["view"] == other["view"] and initial["side"] == q["side"] and
                       (initial["gap"]-q["gap"])*(gap-q["gap"]) < 0
                       for j, ((other, *_), q) in enumerate(zip(layout.placed, plan)) if j not in group):
                    continue
                chain = [layout.proposal(item, initial["side"], gap, pattern)
                         for item, _, pattern, _ in rows]
                if all(p["clear"] for p in chain) and not any(
                        _overlap(p["lines"][0], q["lines"][0]) for p in chain for q in others):
                    yield chain
        for i, p in zip(group, min(candidates(), key=rank)):
            plan[i] = p
    return plan


def render(layout):
    """Only move lanes, never reselect dimensions or change witness points."""
    data = layout.data
    mode = data.pop("_layout", "BASE")
    original = [row[3] for row in layout.placed]
    chosen = original
    if 0 < len(original) <= 40 and all(p["clear"] for p in original):
        fixed = layout.blocked + layout.sheet.label_boxes
        base = _metrics(original, fixed)
        choices = data["layout_options"] = {"BASE": base}
        for key in STRATEGIES:
            plan = _optimize(layout, fixed, key, original)
            m = choices[key] = _metrics(plan, fixed)
            if key == mode and eligible(base, m):
                chosen = plan
    if mode != "BASE" and chosen is original:
        raise ValueError("排版未通過本機檢查，請保留原圖。")
    data["layout"] = mode
    # Prefer the span's native DIMEXO when an adjacent offset shares its centre line.
    owners = {}
    for p in sorted(chosen, key=lambda p: p["offsets"][0] != p["offsets"][1]):
        for line in p["lines"][1:]:
            owners.setdefault(line, p)
    for (c, entry, pattern, initial), p in zip(layout.placed, chosen):
        if p["gap"] != initial["gap"]:
            entry.update(gap=p["gap"], moved=True)
        offsets = [v if owners[line] is p else None for v, line in zip(p["offsets"], p["lines"][1:])]
        layout.sheet.dim(*p["points"], p["base"], bool(c["i"]), pattern,
                         location=p["location"], offsets=offsets)


def eligible(base, m):
    return (m["crossings"] <= base["crossings"] and m["space"] >= base["space"]
            and (m["crossings"] < base["crossings"] or m["space"] > base["space"]
                 or m["length"] < base["length"]))


def grades(options):
    """Only directions and ties for best, never distances, counts or names."""
    if not options:
        return {}
    base = options["BASE"]
    eligible_options = {k: options[k] for k in STRATEGIES if eligible(base, options[k])}

    def grade(m, field, best):
        if m[field] == base[field]:
            return "="
        if best(m[field], base[field]) == base[field]:
            return "-"
        return "+" if m[field] == best(v[field] for v in eligible_options.values()) else ">"

    return {k: grade(m, "space", max) + grade(m, "crossings", min) + grade(m, "length", min)
            for k, m in eligible_options.items()}
