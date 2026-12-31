"""A3 drawing. All annotations are designed in paper mm. Native model geometry
and DIMENSION definition points are stored in drawing mm at full size."""
from collections import defaultdict
from math import cos, sin, pi, dist
from datetime import date
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from model import UV, VIEWS, FAMILIES, drawing_name, number
from projection import project
from placement import Layout, intersects
from callouts import annotate_bores

# Layer -> CAD index, plotted weight (hundredths of mm), print colour.
PENS = {
    "PROFILE":   (7, 50, "#102536"),
    "HIDDEN":    (8, 25, "#5b6d7d"),
    "CENTER":    (4, 25, "#008486"),
    "DIM":     (150, 25, "#174f9b"),
    "HOLE-CALL":(30, 25, "#a9470c"),
    "HOLE-ID":   (3, 25, "#007261"),
    "ISO":       (9, 35, "#324759"),
    "FRAME":   (252, 50, "#1d3649"),
    "TABLE":   (163, 25, "#2a4c66"),
    "TEXT":    (142, 25, "#153b48"),
    "NOTE":     (94, 25, "#3d5c60"),
}
LINE_TYPES = {"HIDDEN": "JIS-HIDDEN", "CENTER":"JIS-CENTER"}
STYLE = "JIS-MM"
# JIS B 0001:2019, table 6. Choose the largest scale within the view cells.
SCALES = (50,20,10,5,2,1,.5,.2,.1,.05,.02,.01,.005,.002,.001,.0005,.0002,.0001)


def choose_scale(size):
    x,y,z = size
    limit = min(210/(x+y),139/(y+z))
    scale = next((s for s in SCALES if s <= limit+1e-10),None)
    if scale is None:
        raise ValueError("尺寸超出 A3 圖框可用的 JIS 建議比例範圍。")
    return scale


def scale_label(s):
    if s >= 1:
        return f"{number(s)}:1"
    return f"1:{number(1/s)}"


def locations(size, scale):
    w, d, h = [s*scale for s in size]
    free = 210 - w - d
    left = 39 + free*.35
    right = left + w + 38 + free*.32
    top = 289 - 29 - d - (139 - d - h)*.38
    front = 36 + 30 + (139 - d - h)*.32
    return dict(top=(left, top, w, d), front=(left, front, w, h),
                right=(right, front, d, h))


class Sheet:
    def __init__(self, size, *, dim_aci=150, dim_height=3.5, rules=None, preferences=None):
        rules = rules or {}
        self.preferences = preferences or {}
        self.quantity_separator = self.preferences.get("separator", "−")
        self.preference_checks = {}
        self.scale = choose_scale(size)
        self.views = locations(size, self.scale)
        self.label_boxes = []
        self.center_reaches = {}
        self.doc = doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        self.m = doc.modelspace()
        doc.header["$MEASUREMENT"] = 1
        doc.header["$LWDISPLAY"] = 1
        doc.header["$LTSCALE"] = 1.0
        doc.linetypes.add("JIS-HIDDEN", pattern=[n/self.scale for n in (3.75,3,-.75)])
        doc.linetypes.add("JIS-CENTER", pattern=[n/self.scale for n in (9,6,-.75,1.5,-.75)])
        for layer, (aci, lw, _) in PENS.items():
            style = LINE_TYPES.get(layer,"Continuous")
            pen = rules.get("layers", {}).get(layer, {})
            doc.layers.add(layer, color=dim_aci if layer=="DIM" else pen.get("aci", aci),
                           linetype=pen.get("line", style), lineweight=pen.get("weight", lw))
        doc.styles.add("Regular", font="arial.ttf")
        doc.styles.add("Bold", font="arialbd.ttf")
        attrs = dict(
            dimlfac=1, dimscale=1/self.scale, dimtxt=dim_height, dimdsep=46, dimdec=3, dimzin=8,
            dimexe=.5, dimexo=.5, dimasz=3.5, dimgap=1, dimtad=1, dimtxsty="Regular",
            dimlunit=2, dimtmove=1, dimtofl=0, dimcen=0, dimclrd=256, dimclre=256, dimclrt=256,
        )
        attrs.update(rules.get("dimensions", {}))
        # Local PDF preferences override only the two paper-space style fields.
        for key, attr in (("gap", "dimexo"), ("overrun", "dimexe")):
            if key in self.preferences:
                attrs[attr] = self.preferences[key]
        doc.dimstyles.new(STYLE, dxfattribs=attrs)
        doc.header["$DIMSTYLE"] = STYLE
        doc.set_modelspace_vport(height=309/self.scale, center=self.pt(210, 148.5))
        self.m.dxf.extmin = (*self.pt(10, 10), 0)
        self.m.dxf.extmax = (*self.pt(410, 287), 0)

    def pt(self, x, y):
        return x / self.scale, y / self.scale

    def check_preferences(self, doc, data):
        """Report only applicable rules, using DXF read-back and placement decisions."""
        pen = doc.dimstyles.get(STYLE).dxf
        self.preference_checks["gap"] = pen.dimexo == self.preferences.get("gap")
        self.preference_checks["overrun"] = pen.dimexe == self.preferences.get("overrun")
        space = doc.modelspace()
        if "separator" in self.preferences:
            labels = {e.plain_text() for e in space.query("TEXT")
                      if e.dxf.layer == data["layers"]["HOLE-CALL"]["name"]}
            matches = []
            for group in data["callouts"]:
                count = len(group["ids"])
                if count > 1:
                    text = group["text"].split()[0].replace("⌀", "Ø")
                    matches.append(text.startswith(f"{count}{self.quantity_separator}Ø") and text in labels)
            matches.extend(d.dxf.text == "4"+self.quantity_separator+"<>"
                           for d in space.query("DIMENSION") if d.dimtype == 4)
            if matches:
                self.preference_checks["separator"] = all(matches)
        if "center" in self.preferences:
            self.check_center_starts(space, data["holes"])
        if self.preferences.get("pockets") and data.get("pockets"):
            complete = all(r["placed"] for r in data["dimension_plan"] if r["kind"].startswith("pocket_"))
            self.preference_checks["pockets"] = complete and not any(w.startswith("凹槽內圓角") for w in data["warnings"])
        keys = self.preference_checks.keys() & self.preferences.keys()
        return {"applied": sorted(k for k in keys if self.preference_checks[k]),
                "review": sorted(k for k in keys if not self.preference_checks[k])}

    def check_center_starts(self, space, holes):
        # Shared extensions may belong to either dimension in a chain.
        starts = set()
        expected = set()
        centres = {}
        for hole in holes:
            x, y = self.views[VIEWS[hole["axis"]]][:2]
            p = tuple(round(v/self.scale + round(k, 5), 5)
                      for v, k in ((x, hole["u"]), (y, hole["v"])))
            centres[p] = self.center_reaches[hole["id"]]/self.scale
        for dim in space.query("DIMENSION"):
            if dim.dimtype != 0:
                continue
            j = 0 if dim.dxf.angle == 90 else 1
            starts.update((j, *tuple(e.dxf.start.round(5))[:2])
                          for e in dim.virtual_entities() if e.dxftype() == "LINE"
                          and abs(e.dxf.start[1-j] - e.dxf.end[1-j]) < 1e-6)
            for pt in (dim.dxf.defpoint2, dim.dxf.defpoint3):
                reach = centres.get(tuple(pt.round(5))[:2])
                if reach is not None:
                    p = [pt.x, pt.y]
                    if self.preferences["center"] == "mark":
                        p[j] += reach if dim.dxf.defpoint[j] > pt[j] else -reach
                    expected.add((j, round(p[0], 5), round(p[1], 5)))
        if expected:
            self.preference_checks["center"] = expected <= starts

    def line(self, a, b, layer="TABLE"):
        self.m.add_line(self.pt(*a), self.pt(*b), dxfattribs={"layer": layer})

    def text(self, x, y, text, h=2.5, pen="TEXT", align="L", bold=False, max_width=None):
        if pen in ("HOLE-ID", "HOLE-CALL", "TEXT", "ISO"):
            width = len(str(text).replace("%%c","Ø"))*h*.91
            left = x - {"L": 0, "R": width, "C": width/2}[align]
            self.label_boxes.append((left, y-h*.7, left+width, y+h*.7))
        align = {"L": TextEntityAlignment.MIDDLE_LEFT, "R": TextEntityAlignment.MIDDLE_RIGHT,
                 "C": TextEntityAlignment.MIDDLE_CENTER}[align]
        attrs = {"layer": pen, "style": "Bold" if bold else "Regular"}
        if max_width:
            estimate = sum(.5 if ch in "1. :ilI" else 1.02 for ch in str(text))*h
            attrs["width"] = min(1., max_width / max(estimate, .01))
        self.m.add_text(str(text), height=h/self.scale, dxfattribs=attrs).set_placement(
            self.pt(x, y), align=align)

    def dim(self, a, b, base, vertical=False, pattern="<>", *, location=None, offsets=None):
        if dist(a, b) < 1e-6:
            return
        obj = self.m.add_linear_dim(base=self.pt(*base), p1=self.pt(*a), p2=self.pt(*b),
                                    angle=90 if vertical else 0, dimstyle=STYLE, text=pattern,
                                    location=self.pt(*location) if location else None,
                                    dxfattribs={"layer":"DIM"})
        if offsets is not None:
            # DIMEXO applies to both witnesses. Shared extensions are drawn once.
            offset = min((v for v in offsets if v is not None), default=0)
            if offset != obj.get("dimexo"):
                obj["dimexo"] = offset
            for k, value in enumerate(offsets, 1):
                if value is None:
                    obj[f"dimse{k}"] = 1
        obj.render()
        if offsets is not None:
            for point, value in zip((a, b), offsets):
                if value is not None and value > offset:
                    self.trim_extension(obj, point, vertical, value-offset)
        self.finish_dim(obj)

    def trim_extension(self, obj, point, vertical, extra):
        # Unequal centre marks need individual starts in the rendered block.
        # Keep both DXF definition points intact for measurement and matching.
        i = int(vertical)
        along = point[i]/self.scale
        for line in self.doc.blocks.get(obj.dimension.dxf.geometry).query("LINE"):
            a, b = line.dxf.start, line.dxf.end
            if abs(a[i]-along) < 1e-6 and abs(b[i]-along) < 1e-6:
                line.dxf.start = a+(b-a).normalize(extra/self.scale)
                return

    def curve(self, c, offset, factor, pen):
        def point(p):
            return self.pt(offset[0]+factor*p[0], offset[1]+factor*p[1])
        pts = [point(p) for p in c.points]
        attrs = {"layer":pen}
        radius = c.radius * factor / self.scale
        if c.kind == "CIRCLE":
            self.m.add_circle(pts[0], radius, dxfattribs=attrs)
        elif c.kind == "ARC":
            self.m.add_arc(pts[0], radius, c.start, c.end, dxfattribs=attrs)
        elif c.kind == "LINE":
            self.m.add_line(*pts, dxfattribs=attrs)
        else:
            self.m.add_lwpolyline(pts, dxfattribs=attrs)

    def finish_dim(self, obj):
        # Make the complete rendered dimension follow its own layer on export.
        for e in self.doc.blocks.get(obj.dimension.dxf.geometry):
            if e.dxf.layer == "0":
                e.dxf.layer = "DIM"

    def projection_symbol(self, x, y):
        # JIS B 0001 Fig.14. Small end facing the concentric end view, at left.
        for radius in (3,5):
            self.m.add_circle(self.pt(x,y),radius/self.scale,dxfattribs={"layer":"TEXT"})
        points = [(x+8,y-3),(x+20,y-5),(x+20,y+5),(x+8,y+3)]
        for a,b in zip(points,points[1:]+points[:1]):
            self.line(a,b,"TEXT")
        for a,b in [((x-7,y),(x+22,y)), ((x,y-7),(x,y+7))]:
            self.m.add_line(self.pt(*a),self.pt(*b),
                            dxfattribs={"layer":"TEXT","linetype":"JIS-CENTER"})

    def frame(self, data, frame="standard"):
        if frame != "standard":
            if frame != "none":
                import frame_template
                frame_template.apply(self, data, frame, scale_label(self.scale))
            self.hole_table(data, separator=False)
            return
        # 10 mm unbound margin on all sides, A3 landscape.
        t = self.text
        for a,b in [((10,10),(410,10)), ((410,10),(410,287)),
                    ((410,287),(10,287)), ((10,287),(10,10)),
                    ((10,38),(410,38)), ((302,10),(302,287))]:
            self.line(a,b,"FRAME")
        for x in (107,157,207,254,353):
            self.line((x,10),(x,38),"TEXT")
        cells = [
            (10,107,"DRAWING NO.",drawing_name(data["name"])),
            (107,157,"PART",FAMILIES[data["family"]]),
            (207,254,"A3   /   mm",scale_label(self.scale)),
            (254,302,"SHEET","01 / 01"),
            (302,353,"DATE",date.today().isoformat()),
            (353,410,"STATUS","REVIEW"),
        ]
        for x,end,label,value in cells:
            t(x+5,30,label,2.5,"TEXT")
            t(x+5,19,value,5 if x==10 else 3.5,"TEXT",bold=True,max_width=end-x-10)
        t(162,32,"3RD ANGLE",2.5,"TEXT")
        self.projection_symbol(175,21)
        self.hole_table(data)

    def hole_table(self, data, separator=True):
        def t(x,y,text,h=2.5,align="L",bold=False,cap=97):
            self.text(x,y,text,h,"TABLE",align,bold,cap)
        rows = data["holes"]
        t(307,277,"HOLE COORDINATES",3.5,bold=True,cap=82)
        t(405,277,"mm",2.5,"R")
        self.line((302,268),(410,268))
        cols = [311,326,343,360,378,398]
        axes = set(r["axis"] for r in rows)
        u,v = {"Z":"XY","X":"YZ","Y":"XZ"}.get(next(iter(axes)) if len(axes)==1 else "","UV")
        for x,name in zip(cols,["ID","SIDE",u,v,"DIA","DEPTH"]):
            t(x,262,name,2.5,"C",True)
        self.line((302,256),(410,256))
        called = {k for g in data["callouts"] for k in g["ids"]}
        for i,r in enumerate(rows[:14]):
            y = 251-i*9.4
            side = {"both":"", "+":"+", "-":"-", "?":"?"}[r["side"]] + r["axis"]
            dia = number(r["diameter"])
            wall = {"THRU":"THRU","BLIND":number(r["depth"]),"CHECK":"CHECK",
                    "BORE":"S "+number(r["depth"])}[r["kind"]]
            if r["id"] in called:
                dia = "("+dia+")"
                if r["kind"]=="BORE":
                    wall = "THRU" if r["side"]=="both" else "("+number(r["depth"])+")"
                elif r["kind"]=="BLIND":
                    wall = "("+wall+")"
            for j,(x,val) in enumerate(zip(cols,[r["id"],side,number(r["u"]),number(r["v"]),dia,wall])):
                t(x,y,val,2.5,"C",j==0,20 if j==5 else 14)
            self.line((307,y-4.6),(405,y-4.6))
        if not rows:
            t(308,245,"No complete axial bores identified.")
        if len(rows)>14:
            t(307,119,"More rows in the accompanying CSV.")
        y = max(113,237-min(len(rows),14)*9.4)
        self.line((302,y),(410,y))
        t(307,y-8,"COORDINATE ORIGIN",3.5,bold=True)
        t(307,y-17,"Minimum X, Y, Z of part extents.")
        t(307,y-25,"U / V     Z: X / Y      Y: X / Z      X: Y / Z")
        t(307,y-33,"SIDE indicates opening. S = stepped wall.")
        t(307,y-41,"(   )   Reference dimensions only.")
        if data["outer_sections"] and y >= 157:
            self.line((302,y-50),(410,y-50))
            t(307,y-60,"OUTER DIA   /   "+data["turning_axis"]+" RANGE",3.5,bold=True)
            for i,step in enumerate(data["outer_sections"]):
                line = y-71-9*i
                if line < 78:
                    break
                t(307,line,"DIA "+number(step["diameter"]),2.5,bold=True,cap=37)
                t(350,line,number(step["low"])+"   -   "+number(step["high"]),2.5,cap=55)
        elif y >= 159:
            self.line((302,y-50),(410,y-50))
            t(307,y-60,"ENVELOPE   /   X, Y, Z",3.5,bold=True)
            t(307,y-73,"("+" × ".join(number(v) for v in data["size"])+")",3.5,bold=True)
        if separator:
            self.line((302,67),(410,67),"FRAME")
        self.text(307,60,"JIS B 0001:2019   /   DRAFT",3.5,"NOTE",bold=True,max_width=98)
        self.text(307,52,"Check tolerances, material, threads and finish.",2.5,"NOTE",max_width=98)
        self.text(307,44,"ORG.  __________    APPROVED  __________",2.5,"NOTE",max_width=98)

    def add_views(self, shape, data):
        projected = {}
        for view, (x,y,w,h) in self.views.items():
            projected[view] = project(shape, view)
            for c in projected[view]:
                self.curve(c, (x,y), self.scale, "HIDDEN" if c.hidden else "PROFILE")
        iso = [c for c in project(shape, "iso") if not c.hidden]
        self.isometric(iso)
        taken = self.centers(data, projected)
        annotate_bores(self, data, projected, taken)
        self.dimensions(projected, data)
        return projected

    def label(self, x, y, text):
        self.text(x, y, text, 2.5, "TEXT", "C", True)

    def isometric(self, curves):
        # Fit an illustrative axonometric view independently. Bounded extents
        # include complete arc bounding circles to keep the frame clear.
        points = [(x+c.radius*sign, y+c.radius*sign)
                  for c in curves for x,y in c.points for sign in (-1, 1)]
        x, y, w, h = self.views["top"]
        xmin, ymin = map(min, zip(*points))
        xmax, ymax = map(max, zip(*points))
        left = x+w+26
        right = 291
        low, high = y-6, 272
        factor = min((right-left)/(xmax-xmin), (high-low)/(ymax-ymin), 1.85*self.scale)
        offset = ((left+right-factor*(xmin+xmax))/2, (low+high-factor*(ymin+ymax))/2)
        for c in curves:
            self.curve(c, offset, factor, "ISO")
        self.text((left+right)/2, y-29, "ISOMETRIC   /   REF", 2.5, "ISO", "C", True)

    def dimensions(self, projected, data):
        x, y, w, d = self.views["top"]
        a, b, _, h = self.views["front"]
        e, f, _, _ = self.views["right"]
        self.label(x+w/2, y-29, "TOP   /   X Y")
        self.label(a+w/2, b-19, "FRONT   /   X Z")
        self.label(e+d/2, f-19, "RIGHT   /   Y Z")
        sections = data["outer_sections"]
        axis = data["turning_axis"]
        od = max((step["diameter"]*self.scale for step in sections),default=0)
        def pattern(axis_name, length):
            return "%%c<>" if axis==axis_name and abs(od-length)<1e-5 else "<>"
        ref = axis in ("X","Z") and abs(od-d)<1e-5
        self.round_corners = self.corner_radius(projected["top"])
        pocket_notes = []
        for pocket in data.get("pockets", []):
            if pocket["radius"]:
                note = self.pocket_corner(pocket, projected["top"])
                if note:
                    pocket_notes.append(note)
                else:
                    data["warnings"].append("凹槽內圓角標註空間不足，請核對 R"+number(pocket["radius"])+"。")
        Layout(self, data).arrange(projected, (pattern("Z", w), "(<>)" if ref else "<>", pattern("X", h)))
        if self.round_corners:
            p, r = self.round_corners
            self.corner_note(p, r, (x+w+9, y+d+9))
        for note in pocket_notes:
            self.corner_note(*note)
        self.turned_dimensions(data)

    def pocket_corner(self, pocket, top):
        """Find room beside a visible pocket arc, clear of hole labels and rims."""
        x, y, w, h = self.views["top"]
        r, scale = pocket["radius"], self.scale
        pen = self.doc.dimstyles.get(STYLE).dxf
        half = pen.dimtxt * len("4"+self.quantity_separator+"R"+number(r)) / 2
        rings = [(x+c.points[0][0]*scale, y+c.points[0][1]*scale, c.radius*scale)
                 for c in top if c.kind == "CIRCLE" and not c.hidden]
        avoid = list(self.label_boxes)
        for u,v,rad in rings:
            reach = rad+2
            avoid.append((u-reach, v-reach, u+reach, v+reach))
        for line in self.m.query('LINE[layer=="HOLE-CALL"]'):
            a, b = line.dxf.start*scale, line.dxf.end*scale
            avoid.append((min(a.x,b.x), min(a.y,b.y), max(a.x,b.x), max(a.y,b.y)))
        # Prefer an internal leader. At small scales allow the text to sit above
        # the view and reserve it before the linear dimension layout is solved.
        for outside, angles in ((False, (45, 55, 35, 65, 25)), (True, (70, 60, 80))):
            for sx,sy in ((-1,1), (1,1), (-1,-1), (1,-1)):
                if outside and sy < 0:
                    continue
                u = pocket["xmin" if sx < 0 else "xmax"] - sx*r
                v = pocket["ymin" if sy < 0 else "ymax"] - sy*r
                cx,cy = x+u*scale, y+v*scale
                for angle in angles:
                    dx,dy = sx*cos(angle*pi/180), sy*sin(angle*pi/180)
                    offset = r*scale + pen.dimasz + half
                    if outside:
                        offset = max(offset, (y+h+2-cy)/dy + half)
                    px,py = cx+dx*offset, cy+dy*offset
                    # Dimension text sits on the upright side of the leader.
                    points = [(cx+dx*r*scale,cy+dy*r*scale)]
                    for along in (-half, half):
                        for above in (0, pen.dimtxt+pen.dimgap):
                            points.append((px+dx*along-sx*dy*above, py+dy*along+sx*dx*above))
                    xs,ys = zip(*points)
                    bounds = min(xs),min(ys),max(xs),max(ys)
                    if (min(xs) < x+1 or max(xs) > x+w-1 or min(ys) < y+1 or
                            max(ys) > (min(283,y+h+21) if outside else y+h-1)):
                        continue
                    if not any(intersects(bounds, box, .9) for box in avoid):
                        self.label_boxes.append(bounds)
                        return (cx,cy), r, (px,py)

    def corner_note(self, center, radius, location):
        obj = self.m.add_radius_dim(center=self.pt(*center), radius=radius,
                                    location=self.pt(*location), text="4"+self.quantity_separator+"<>",
                                    dimstyle=STYLE, dxfattribs={"layer":"DIM"})
        obj.render()
        self.finish_dim(obj)

    def corner_radius(self, top):
        x, y, w, d = self.views["top"]
        # Identify four equal quarter-rounds tangent to the bounding rectangle.
        matches = {}
        for c in top:
            if c.kind != "ARC" or c.hidden or abs((c.end-c.start)%360-90) > .001:
                continue
            u,v = [v*self.scale for v in c.points[0]]
            r = self.scale*c.radius
            for i, pos in enumerate([(w-r,d-r),(r,d-r),(r,r),(w-r,r)]):
                if dist((u,v),pos)<1e-4 and abs((c.start-i*90+180)%360-180)<.001:
                    matches[i] = c
        if len(matches)==4 and max(c.radius for c in matches.values())-min(c.radius for c in matches.values())<1e-5:
            r = matches[0].radius
            p = x+w-r*self.scale, y+d-r*self.scale
            return p, r

    def turned_dimensions(self, data):
        axis = data["turning_axis"]
        steps = data["outer_sections"]
        if not steps or not axis:
            return
        # Show the axis in each view even on unbored shafts.
        if not any(h["axis"]==axis and abs(h["u"]*2-data["size"][UV[axis][0]])<1e-5
                   and abs(h["v"]*2-data["size"][UV[axis][1]])<1e-5 for h in data["holes"]):
            for view,(xx,yy,ww,hh) in self.views.items():
                along = "XYZ".index(axis)
                i,j = UV[next(k for k,v in VIEWS.items() if v==view)]
                if along!=j:
                    self.line((xx-2,yy+hh/2),(xx+ww+2,yy+hh/2),"CENTER")
                if along!=i:
                    self.line((xx+ww/2,yy-2),(xx+ww/2,yy+hh+2),"CENTER")
        if axis!="X" or len(steps)<2:
            return
        x, y, w, h = self.views["front"]
        for step in steps:
            a = x+step["low"]*self.scale
            b = x+step["high"]*self.scale
            size = step["diameter"]*self.scale
            top = y+(h+size)/2
            if b-a > 17:
                self.dim((a,top), (b,top), (x,y+h+12), pattern="(<>)" if step == steps[-1] else "<>")
            if abs(b-x-w)<1e-5 and size<h-1e-5:
                self.dim((b,top-size), (b,top), (b+13,top), True, "%%c<>")

    def pocket_edges(self, pockets):
        """Paper bounds for keeping hole IDs off the pocket sides and corners."""
        x,y,_,_ = self.views["top"]
        for p in pockets:
            xs = [x + p[k]*self.scale for k in ("xmin","xmax")]
            ys = [y + p[k]*self.scale for k in ("ymin","ymax")]
            r = p["radius"]*self.scale
            for u in xs:
                yield u,ys[0],u,ys[1]
            for v in ys:
                yield xs[0],v,xs[1],v
            if r:
                for u in (xs[0]+r, xs[1]-r):
                    for v in (ys[0]+r, ys[1]-r):
                        yield u-r,v-r,u+r,v+r

    def centers(self, data, projected):
        # A coordinated table uses a common ID for concentric bore stages.
        groups = defaultdict(list)
        for row in data["holes"]:
            groups[row["id"]].append(row)
        taken = []
        pocket_edges = list(self.pocket_edges(data.get("pockets", [])))
        other_views = set()
        for tag, rows in groups.items():
            r = rows[0]
            view = VIEWS[r["axis"]]
            x,y,w,h = self.views[view]
            px,py = x+r["u"]*self.scale, y+r["v"]*self.scale
            radius = r["diameter"]*self.scale/2
            length = radius+3
            self.center_reaches[tag] = length
            for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
                self.line((px,py),(px+dx*length,py+dy*length),"CENTER")
            for other,(a,b,ww,hh) in self.views.items():
                if other==view:
                    continue
                u,v = UV[next(k for k,n in VIEWS.items() if n==other)]
                axis = "XYZ".index(r["axis"])
                low,high = min(s["low"] for s in rows)*self.scale-3, max(s["high"] for s in rows)*self.scale+3
                z = a+r["center"][u]*self.scale if u!=axis else b+r["center"][v]*self.scale
                segment = ((a+low,z),(a+high,z)) if axis==u else ((z,b+low),(z,b+high))
                other_views.add(tuple(tuple(round(k,5) for k in p) for p in segment))
            if tag in {s["id"] for s in data["holes"][:14]}:
                self.tag(px,py,radius,(x,y,w,h),tag,taken,groups,view,projected[view],
                         pocket_edges if view == "top" else ())
        for p,q in sorted(other_views):
            self.line(p,q,"CENTER")
        return taken

    def tag(self, x,y,r,box,tag,taken,groups,view,curves,edges):
        a,b,w,h = box
        # Prefer tags inside the view and away from other holes or labels.
        avoid = [(a+row["u"]*self.scale,b+row["v"]*self.scale,row["diameter"]*self.scale/2)
                 for rows in groups.values() for row in rows[:1] if VIEWS[row["axis"]]==view]
        rings = [(a+c.points[0][0]*self.scale,b+c.points[0][1]*self.scale,c.radius*self.scale)
                 for c in curves if c.kind=="CIRCLE" and not c.hidden]
        for angle, gap in [(a,g) for g in (8,6,12) for a in (45,135,315,225,65,115,295,245)]:
            dx,dy = cos(angle*pi/180), sin(angle*pi/180)
            q = x+dx*(r+gap), y+dy*(r+gap)
            if not (a+5<q[0]<a+w-5 and b+3<q[1]<b+h-3):
                continue
            if any(intersects((q[0]-3.5,q[1]-1.6,q[0]+3.5,q[1]+1.6), line) for line in edges):
                continue
            if any(dist(q,(u,v))<rad+5.5 for u,v,rad in avoid):
                continue
            if any(abs(dist(q,(u,v))-rad)<4.5 for u,v,rad in rings):
                continue
            if any(abs(u-q[0])<11 and abs(v-q[1])<5.5 for u,v in taken):
                continue
            self.line((x+r*dx,y+r*dy),(x+(r+gap-3.9)*dx,y+(r+gap-3.9)*dy),"HOLE-ID")
            self.text(*q,tag,2.5,"HOLE-ID","C",True)
            taken.append(q)
            return


def make_sheet(shape, data, path: Path, frame="standard"):
    preferences = data.pop("_preferences", {})
    data.pop("preference_checks", None)
    style = data.get("dimension_style", {"aci":150, "height":3.5})
    rules = data.get("standards", {})
    sheet = Sheet(data["size"], dim_aci=style["aci"], dim_height=style["height"],
                  rules=rules, preferences=preferences)
    sheet.add_views(shape, data)
    sheet.frame(data, frame)
    data["frame"] = frame if frame in ("standard","none") else "custom"
    data["drafting_reference"] = "JIS B 0001:2019"
    data["drawing_status"] = "REVIEW"
    data["layers"] = {}
    for role, (_, _, color) in PENS.items():
        layer = sheet.doc.layers.get(role)
        name = rules.get("layers", {}).get(role, {}).get("name", role)
        if name != role:
            if name.casefold() == role.casefold():
                # ezdxf rejects case-only renames.
                temporary = "_StepDraft"
                while temporary in sheet.doc.layers:
                    temporary += "_"
                layer.rename(temporary)
            layer.rename(name)
        d = layer.dxf
        data["layers"][role] = dict(name=d.name, aci=d.color, lineweight_mm=d.lineweight/100,
                                    linetype=d.linetype, print_color=color)
    if rules.get("dimensions") or rules.get("layers"):
        data["warnings"].append("已套用本機公司規範，請核對尺寸小數位、文字間距及圖層。")
    data["plot_scale"] = sheet.scale
    data["sheet_mm"] = [420,297]
    sheet.doc.saveas(path)
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    if audit.errors or audit.fixes or doc.units!=ezdxf.units.MM:
        raise ValueError("DXF 回讀檢查失敗。")
    measures = [d.get_measurement() for d in doc.modelspace().query("DIMENSION")]
    if len(measures)<3 or any(abs(n-m)>.0001 for n,m in zip(measures,data["size"])):
        raise ValueError("圖面尺寸與實體外形不一致。")
    if preferences:
        data["preference_checks"] = sheet.check_preferences(doc, data)
    return doc
