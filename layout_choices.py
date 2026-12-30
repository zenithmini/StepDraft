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


def _length(p):
    return sum(max(r[2]-r[0], r[3]-r[1]) for r in p["lines"][1:])


def _clearance(p, obstacles):
    x, y, right, top = p["bounds"]
    return max(0, min(x-11, y-39, 301-right, 286-top,
                      min((_distance(p["bounds"], r) for r in obstacles), default=300)))


def _space(p, plan, fixed):
    return _clearance(p, fixed + [r for q in plan if q is not p
                                  for r in [q["bounds"], *q["lines"]]])


def _metrics(plan, fixed):
    crossings = sum(_cross(a, b) for left, right in combinations(plan, 2)
                    for a in left["lines"] for b in right["lines"])
    space = min(_space(p, plan, fixed) for p in plan)
    return dict(space=round(space, 2), crossings=crossings,
                length=round(sum(map(_length, plan)), 2))


def _optimize(layout, fixed, mode, original):
    plan = list(original)
    order = sorted(range(len(original)), key=lambda i: _space(original[i], original, fixed))
    for i in order:
        c, entry, pattern, initial = layout.placed[i]
        # Preserve explicitly learned positions and the side of every dimension.
        if entry["votes"] and not entry["moved"]:
            continue
        others = plan[:i] + plan[i+1:]
        layout.labels = list(layout.sheet.label_boxes) + [q["bounds"] for q in others]
        layout.lines = [r for q in others for r in q["lines"]]
        walls = layout.blocked + layout.labels + layout.lines

        def rank(p):
            crosses = sum(_cross(a, b) for a in p["lines"] for b in layout.lines)
            space = min(9, round(_clearance(p, walls), 2))
            space = min(space, min((round(_distance(q["bounds"], r), 2)
                                    for q in others for r in p["lines"]), default=9))
            length = _length(p)
            if mode == "SPACE":
                return crosses, -space, length
            if mode == "LINES":
                return crosses, -min(space, 2), length
            return crosses, length - 4*min(space, 5), -space

        def candidates():
            yield initial
            for gap in range(9, 31):
                # Keep nested dimensions in their existing order.
                if any(c["view"] == other["view"] and initial["side"] == q["side"] and
                       (initial["gap"]-q["gap"])*(gap-q["gap"]) < 0
                       for j, ((other, *_), q) in enumerate(zip(layout.placed, plan)) if j != i):
                    continue
                p = layout.proposal(c, initial["side"], gap, pattern)
                # Avoid collinear baselines. Extension lines can share witness points.
                if p["clear"] and not any(_overlap(p["lines"][0], q["lines"][0]) for q in others):
                    yield p
        plan[i] = min(candidates(), key=rank)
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
    for (c, entry, pattern, initial), p in zip(layout.placed, chosen):
        if p["gap"] != initial["gap"]:
            entry.update(gap=p["gap"], moved=True)
        layout.sheet.dim(*p["points"], p["base"], bool(c["i"]), pattern, location=p["location"])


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
