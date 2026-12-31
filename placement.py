"""Dimension selection and constrained paper-space layout for orthographic views."""
from collections import defaultdict

import layout_choices
from dimensioning import AXES, SIDES, VIEW, Neighbors, candidates


def intersects(a, b, margin=.6):
    return all(a[k] < b[k+2]+margin and b[k] < a[k+2]+margin for k in (0, 1))


def rectangle(i, start, end, low, high):
    return (start, low, end, high) if not i else (low, start, high, end)


def _connected(graph, a, b):
    # Do not close a redundant linear dimension chain.
    visited, stack = set(), [a]
    while stack:
        p = stack.pop()
        if p == b:
            return True
        if p not in visited:
            visited.add(p)
            stack.extend(graph[p])
    return False


class Layout:
    def __init__(self, sheet, data):
        self.sheet = sheet
        self.data = data
        self.scale = sheet.scale
        self.pen = sheet.doc.dimstyles.get("JIS-MM").dxf
        self.blocked = [(x-2, y-2, x+w+2, y+h+2) for x, y, w, h in sheet.views.values()]
        self.labels = list(sheet.label_boxes)
        x, y, w, h = sheet.views["top"]
        self.blocked.append((x+w+26, y-6, 292, 273))
        if sheet.round_corners:
            # At the right edge only the near end of the 45° radius note
            # overlaps the top dimension. Leave room for the rotated text.
            rise = 2 + 2**.5 * (self.pen.dimtxt + self.pen.dimgap)
            self.blocked.extend([(x+w-1, y+h+2, x+w+2, y+h+rise),
                                 (x+w+2, y+h+2, x+w+21, y+h+18)])
        if data["turning_axis"] == "X" and len(data["outer_sections"]) > 1:
            x, y, w, h = sheet.views["front"]
            self.blocked.extend([(x-3, y+h+7, x+w+4, y+h+19), (x+w+5, y-2, x+w+20, y+h+2)])
        self.lines = []
        self.placed = []
        self.retry_pockets = []
        self.chains = defaultdict(lambda: defaultdict(set))
        self.log = data["dimension_plan"] = []
        self.model = Neighbors(data.pop("_training", []))

    def proposal(self, c, side, gap, pattern, *, outside=0):
        i, j = c["i"], 1-c["i"]
        x, y, w, h = self.sheet.views[c["view"]]
        high = side == SIDES[i][1]
        sign = 1 if high else -1
        edge = (x, y)[j]+((w, h)[j] if high else 0)
        base = edge+gap*sign
        points, spans, extensions, offsets = [], [], [], []
        for v, anchors in [(c["a"], c["first"]), (c["b"], c["second"])]:
            along = (x, y)[i]+v*self.scale
            cross = edge
            offset = self.pen.dimexo
            if anchors:
                pick = max if high else min
                anchor = pick(anchors, key=lambda p: p[j])
                cross = (x, y)[j]+anchor[j]*self.scale
                if len(anchor) == 3:
                    # Retain the hole centre as the native measurement point.
                    offset = (0 if self.sheet.preferences.get("center") == "center"
                              else self.sheet.center_reaches[anchor[2]])
            elif c["view"] == "top" and self.sheet.round_corners and (
                    v == 0 or abs(v*self.scale-(w, h)[i]) < 1e-5):
                # The outer edge ends at the fillet tangent, before the virtual corner.
                radius = self.sheet.round_corners[1]*self.scale
                cross -= sign*radius
                if high and v > 0:
                    # The 45° radius arrow passes through the upper-right corner.
                    # Resume beyond its width so the extension cannot cut the head.
                    offset += radius+self.pen.dimasz/6
            points.append((along, cross) if not i else (cross, along))
            offsets.append(offset)
            spans.append(along)
            start, end = cross+sign*offset, base+sign*self.pen.dimexe
            extensions.append(rectangle(i, along-.15, along+.15, min(end,start), max(end,start)))
        a, b = spans
        center = (a+b)/2
        text = f'{c["value"]:.{self.pen.dimdec}f}'
        if self.pen.dimzin & 8 and "." in text:
            text = text.rstrip("0").rstrip(".")
        text = pattern.replace("<>", text).replace("%%c","Ø")
        width = self.pen.dimtxt * sum(.5 if ch in "()." else .88 for ch in text)
        height = self.pen.dimtxt
        # Reserve the text and baseline separately so adjacent chains can share an endpoint.
        short = b-a < width+2
        location = None
        if short and outside and not i:
            # A narrow pocket can fit an external value above an extended arrow.
            center = (b if outside > 0 else a) + outside*(self.pen.dimgap+1.5+width/2)
            location = (center, base+height/2+self.pen.dimgap)
            short = False
        if short and c["kind"] == "pocket_depth":
            # The arrows for shallow cuts sit outside the witnesses. Move the
            # value above the top witness, alongside the outside arrow.
            center = b + 2.5 + width/2
            location = (base-height/2-1, center)
            short = False
        bounds = rectangle(i, center-width/2-.7, center+width/2+.7, base-height-2, base+height+2)
        line = rectangle(i, a+.5, b-.5, base-.4, base+.4)
        if location:
            tail = 2*self.pen.dimasz
            line = rectangle(i, a-tail, b+tail, base-.4, base+.4)
        # An identical witness is drawn only once. It already cleared the
        # surrounding labels and the short-text test covers its own value.
        shared = set()
        if self.sheet.preferences.get("align") and not location:
            shared = set(extensions).intersection(self.lines)
        clear = (not short and all(r[0] >= 11 and r[2] <= 301 and r[1] >= 39 and r[3] <= 286
                 and not any(intersects(r, obstacle) for obstacle in self.blocked+self.labels)
                 for r in [line, bounds]) and
                 not any(intersects(r, bounds) for r in self.lines if r not in shared) and
                 not any(intersects(r, label) for r in extensions if r not in shared for label in self.labels))
        return dict(points=points, location=location, base=(a, base) if not i else (base, a), bounds=bounds,
                    lines=[line, *extensions], offsets=offsets, clear=clear, short=short, side=side, gap=gap)

    def adjacent(self, c, side):
        for other, entry, _, _ in self.placed:
            if (other["view"] == c["view"] and entry["side"] == side and
                    (other["b"] == c["a"] or c["b"] == other["a"])):
                yield entry["gap"]

    def place(self, c, prediction, pattern, default_side, default_gap):
        i = c["i"]
        mandatory = c["kind"] == "overall"
        entry = {k:c[k] for k in ("label", "view", "axis", "kind", "value")}
        entry.update(votes=prediction["votes"], score=prediction["score"], reason=prediction["reason"],
                     placed=False, preferred=prediction["side"], preferred_gap=prediction["gap"])
        self.log.append(entry)
        if not prediction["selected"]:
            return
        graph = self.chains[c["view"], i]
        if _connected(graph, c["a"], c["b"]):
            entry.update(reason="避免封閉尺寸鏈")
            return
        side = prediction["side"] or default_side
        # Keep approved per-feature positions. New neighbours can join a
        # learned baseline, but only when the usual clearance tests pass.
        preferred = 10 if self.sheet.preferences.get("compact") else default_gap
        if self.sheet.preferences.get("align"):
            preferred = next(self.adjacent(c, side), preferred)
        gap = min(24, max(9, prediction["gap"] or preferred))
        options = []
        for s in dict.fromkeys((side, *SIDES[i])):
            for g in dict.fromkeys((gap, default_gap, 10, 18, 22, 26, 30)):
                options.append(self.proposal(c, s, g, pattern))
                if options[-1]["clear"]:
                    break
            if options[-1]["clear"]:
                break
        result = options[-1]
        if not result["clear"]:
            if not mandatory:
                if c["kind"] in ("pocket_offset", "pocket_span"):
                    self.retry_pockets.append((c, entry))
                entry.update(reason="文字空間不足" if result["short"] else "避讓後空間不足")
                return
            # Never silently drop an overall dimension. Use the established view lane.
            result = self.proposal(c, default_side, default_gap, pattern)
            self.data["warnings"].append(c["label"]+" 的標註空間有限，請複核。")
        self.placed.append((c, entry, pattern, result))
        self.lines.extend(result["lines"])
        self.labels.append(result["bounds"])
        graph[c["a"]].add(c["b"])
        graph[c["b"]].add(c["a"])
        entry.update(placed=True, side=result["side"], gap=result["gap"],
                     moved=result["side"] != side or gap != result["gap"], clear=result["clear"])

    def pockets(self):
        """Dimension the mouth from two orthogonal views and the depth just once."""
        seen = set()
        def dimension(view, kind, name, a, b, first=(), second=()):
            vertical = kind == "pocket_depth"
            i = int(vertical)
            axis = AXES[view][i]
            key = (view, axis, a, b)
            if key in seen:
                return
            seen.add(key)
            c = dict(view=view, i=i, axis=axis, kind=kind, label=f"{VIEW[view]} {axis} · 凹槽{name}",
                     a=a, b=b, value=round(b-a, 6), first=first, second=second)
            prediction = dict(selected=True, votes=0, score=None, side=None, gap=None, reason="凹槽實測")
            self.place(c, prediction, "<>", "right" if vertical else "top", 13)

        pockets = self.data.get("pockets", [])
        for pocket in pockets:
            for view, axis, name in (("front", "x", "長度"), ("right", "y", "寬度")):
                lo, hi = pocket[axis+"min"], pocket[axis+"max"]
                # At the mouth these extension lines continue the two walls in
                # the hidden-line projection, independent of the corner radius.
                dimension(view, "pocket_span", name, lo, hi)
                dimension(view, "pocket_offset", "定位", 0, lo)
            floor = pocket["floor"]
            anchors = [(pocket[k], floor) for k in ("xmin", "xmax")]
            dimension("front", "pocket_depth", "深度", floor, pocket["top"], anchors)
        if len(pockets) > 1:
            self.data["warnings"].append("多處凹槽可能共用投影位置，請核對各槽定位、深度及剖面。")

    def recover_pockets(self):
        """Retry omitted spans after existing lanes have been chosen and frozen."""
        self.labels = list(self.sheet.label_boxes)
        self.lines = []
        baselines = []
        for c, entry, pattern, _ in self.placed:
            p = self.proposal(c, entry["side"], entry["gap"], pattern)
            self.labels.append(p["bounds"])
            self.lines.extend(p["lines"])
            baselines.append(p["lines"][0])
        for c, entry in self.retry_pockets:
            graph = self.chains[c["view"], c["i"]]
            if (_connected(graph, c["a"], c["b"]) or c["value"]*self.scale < .8
                    or round(c["value"], self.pen.dimdec) == 0):
                continue
            # Keep the two witnesses at the pocket mouth. Never move the value
            # into the view, another label, or an existing dimension baseline.
            for gap in range(9, 31):
                for direction in (-1, 1):
                    p = self.proposal(c, "top", gap, "<>", outside=direction)
                    if not p["clear"] or any(intersects(p["lines"][0], b, 2) for b in baselines):
                        continue
                    self.sheet.dim(*p["points"], p["base"], location=p["location"])
                    self.lines.extend(p["lines"])
                    self.labels.append(p["bounds"])
                    baselines.append(p["lines"][0])
                    graph[c["a"]].add(c["b"])
                    graph[c["b"]].add(c["a"])
                    automatic = self.sheet.preferences.get("pockets")
                    entry.update(reason="依批註補標" if automatic else "重畫補標",
                                 placed=True, side="top", gap=gap, moved=True, clear=True)
                    if not automatic:
                        self.data.setdefault("recovered_dimensions", []).append(entry["label"])
                    break
                if entry["placed"]:
                    break

    def arrange(self, projected, patterns):
        # Always keep X, Y, Z in this order for DXF round-trip checks.
        required = {}
        optional = []
        for view in AXES:
            edges = [c.points for c in projected[view] if not c.hidden and c.kind == "LINE"]
            choices = list(candidates(self.data, view, edges))
            for c in choices:
                i, kind, axis = c["i"], c["kind"], c["axis"]
                default = view == "top" and (kind == "span" and c["value"]*self.scale >= 17 or
                    kind == "low" and c["value"]*self.scale >= 11 and
                    not any(o["i"] == i and o["kind"] == "low" and o["b"] < c["b"] for o in choices))
                p = self.model.predict(c, default, choices)
                if kind == "overall":
                    preferred = view == ("front" if axis == "Z" else "top")
                    if self.data["turning_axis"] and not preferred:
                        continue
                    rank = (p["votes"], preferred)
                    if axis not in required or required[axis][0] < rank:
                        required[axis] = (rank, c, p)
                elif default or p["votes"]:
                    if self.data["turning_axis"] and kind == "step":
                        continue
                    optional.append((c, p))
        for axis, pattern in zip("XYZ", patterns):
            _, c, prediction = required[axis]
            self.place(c, prediction, pattern, "left" if c["i"] else "top", 15 if c["i"] else 14)
        self.pockets()
        # Reviewed choices have priority over heuristic references in the same lane.
        for c, prediction in sorted(optional, key=lambda cp: -int(bool(cp[1]["votes"]))):
            self.place(c, prediction, "(<>)", "right" if c["i"] else "bottom", 13)
        layout_choices.render(self)
        prefs = self.sheet.preferences
        if (self.data.pop("_recover_pockets", False) or prefs.get("pockets")) and self.retry_pockets:
            self.recover_pockets()
        if prefs.get("compact"):
            self.sheet.preference_checks["compact"] = all(
                r["gap"] <= 10 and r["clear"] for r in self.log if r["placed"])
        if prefs.get("align"):
            pairs = [gap == entry["gap"] for c, entry, _, _ in self.placed
                     for gap in self.adjacent(c, entry["side"])]
            if pairs:
                self.sheet.preference_checks["align"] = all(pairs)
        if any(not r["placed"] and "空間不足" in r["reason"] for r in self.log):
            self.data["warnings"].append("部分尺寸無足夠空間，請核對標註決策與原始模型。")
