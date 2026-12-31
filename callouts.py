"""Hole leaders following JIS B 0001 §11.7. Distances here are paper mm."""
from collections import defaultdict
from math import cos, sin, radians, dist, hypot

from model import VIEWS, number

LAYER = "HOLE-CALL"


def _pattern(points):
    """Do the same-size holes lie on a line or a common pitch circle?"""
    if len(points) <= 2:
        return True
    (ax,ay),(bx,by) = points[:2]
    bx,by = bx-ax,by-ay
    cx,cy = max(((x-ax,y-ay) for x,y in points[2:]),key=lambda p:abs(bx*p[1]-by*p[0]))
    det = 2*(bx*cy-by*cx)
    if abs(det)<2e-5*hypot(bx,by):
        return True
    xx = ((bx*bx+by*by)*cy-(cx*cx+cy*cy)*by)/det
    yy = ((cx*cx+cy*cy)*bx-(bx*bx+by*by)*cx)/det
    return all(abs(hypot(x-ax-xx,y-ay-yy)-hypot(xx,yy))<1e-5 for x,y in points)


def _groups(rows):
    by_id = defaultdict(list)
    for r in rows:
        by_id[r["id"]].append(r)
    groups = defaultdict(list)
    for stages in by_id.values():
        r = stages[0]
        # Only identify a counterbore when a larger, accessible cylinder
        # meets a smaller, open through section without an axial gap.
        pilot = None
        if len(stages)==2 and all(s["kind"]=="BORE" for s in stages):
            small = stages[1]
            if (r["side"] not in ("+","-") or small["side"]!="both"
                    or r["diameter"]<=small["diameter"]
                    or abs((r["low"]-small["high"]) if r["side"]=="+"
                           else (r["high"]-small["low"]))>1e-5):
                continue
            pilot = small["diameter"]
        elif len(stages)>1 or r["kind"] not in ("THRU","BLIND"):
            continue
        if r["side"] not in ("both", "-" if r["axis"]=="Y" else "+"):
            continue
        key = (r["axis"],r["side"],r["diameter"],round(r["low"],5),round(r["high"],5),pilot)
        groups[key].append(dict(r,pilot=pilot))
    for items in groups.values():
        if _pattern([(r["u"],r["v"]) for r in items]):
            yield items
        else:
            for item in items:
                yield [item]


def _gap(p, a, b):
    dx,dy = b[0]-a[0],b[1]-a[1]
    k = ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/max(1e-9,dx*dx+dy*dy)
    k = max(0,min(k,1))
    return dist(p,(a[0]+dx*k,a[1]+dy*k))


def _layout(sheet, rows, projected, avoid, used, length):
    view = VIEWS[rows[0]["axis"]]
    x,y,w,h = sheet.views[view]
    scale = sheet.scale
    def point(p):
        return (x+p[0]*scale,y+p[1]*scale)
    circles = [(point(c.points[0]),c.radius*scale) for c in projected[view]
               if c.kind=="CIRCLE"]
    segments = [(point(c.points[0]),point(c.points[1])) for c in projected[view] if c.kind=="LINE"]
    r = rows[0]["diameter"]*scale/2
    # Never let a long callout overrun a dimension or collide with another
    # hole. A small or crowded view can fall back to its coordinate table.
    if length+6>w or h<13 or len(circles)>100 or len(segments)>300:
        return
    for gap in (9,13,17,21,25,27,29,31):
        for row in reversed(rows):
            center = point((row["u"],row["v"]))
            if not any(not c.hidden and c.kind=="CIRCLE" and
                       dist(point(c.points[0]),center)<1e-4 and abs(c.radius*scale-r)<1e-4
                       for c in projected[view]):
                continue
            for angle in (45,135,315,225,60,120,300,240,30,150,330,210):
                dx,dy = cos(radians(angle)),sin(radians(angle))
                tip = center[0]+r*dx,center[1]+r*dy
                a,b = center[0]+(r+gap)*dx,center[1]+(r+gap)*dy
                left = a if dx>0 else a-length
                right = left+length
                if not (x+2<left<right<x+w-2 and y+2<b<y+h-7):
                    continue
                rect = (left-1,b-1,right+1,b+6)
                if any(u<right+1 and v>left-1 and z<b+6 and t>b-1 for u,z,v,t in used):
                    continue
                # Distance to the closest and farthest point of the text box:
                # an annular area may safely contain a complete label.
                def crosses(p,rad):
                    u,v = p
                    near = dist(p,(min(max(u,left),right),min(max(v,b),b+5)))
                    far = hypot(max(abs(u-left),abs(u-right)),max(abs(v-b),abs(v-b-5)))
                    return near-3.7 < rad < far+1.5
                if any(crosses(p,rad) for p,rad in circles):
                    continue
                if any(_gap(p,tip,(a,b))<rad+1 and dist(p,center)>1e-4
                       and dist(p,center)>rad for p,rad in circles):
                    continue
                if any((left-5<p[0]<right+5 and b-3<p[1]<b+8)
                       or _gap(p,tip,(a,b))<4.8 for p in avoid):
                    continue
                checks = [(left+(right-left)*i/10,b+j) for i in range(11) for j in (0,2,4)]
                if any(_gap(p,u,v)<1.65 for u,v in segments for p in checks):
                    continue
                used.append(rect)
                return tip,(a,b),dx,dy,left,right


def _write(sheet, place, label, depth, pilot):
    tip,elbow,dx,dy,left,right = place
    y = elbow[1]
    # Filled arrow at the visible rim, matching the closed dimension arrows.
    xb,yb = tip[0]+3.5*dx,tip[1]+3.5*dy
    sheet.m.add_solid([sheet.pt(*tip), sheet.pt(xb-.58*dy,yb+.58*dx),
                       sheet.pt(xb+.58*dy,yb-.58*dx)],dxfattribs={"layer":LAYER})
    sheet.line((xb,yb),elbow,LAYER)
    sheet.line((left,y),(right,y),LAYER)
    if depth is None:
        sheet.text((left+right)/2,y+3.15,label,3.5,LAYER,"C")
    else:
        # Draw the depth symbol explicitly: many CAD fonts omit U+21A7.
        xx = right-3.6-3.1*len(depth)
        if pilot:
            # JIS B 0001 Fig. 167: pilot diameter, counterbore symbol,
            # larger diameter, depth symbol, then counterbore depth.
            cx = xx-7-3.1*(len(label)-2)
            sheet.text(cx-3.6,y+3.15,pilot,3.5,LAYER,"R")
            for p,q in [((-2.2,4.6),(-2.2,1.5)),((-2.2,1.5),(2.2,1.5)),
                        ((2.2,1.5),(2.2,4.6))]:
                sheet.line((cx+p[0],y+p[1]),(cx+q[0],y+q[1]),LAYER)
        sheet.text(xx-3.2,y+3.15,label,3.5,LAYER,"R")
        sheet.text(xx+3.2,y+3.15,depth,3.5,LAYER)
        for p,q in [((-1.9,5),(1.9,5)),((0,5),(0,1.4)),
                    ((-1.6,3.7),(0,1.4)),((0,1.4),(1.6,3.7))]:
            sheet.line((xx+p[0],y+p[1]),(xx+q[0],y+q[1]),LAYER)


def annotate_bores(sheet, data, projected, avoid):
    used = []
    data["callouts"] = []
    for rows in _groups(data["holes"]):
        row = rows[0]
        count = f"{len(rows)}{sheet.quantity_separator}" if len(rows)>1 else ""
        diameter = number(row["diameter"])
        depth = number(row["depth"]) if row["kind"] in ("BLIND","BORE") else None
        pilot = number(row["pilot"]) if row["pilot"] else None
        width = 4+3.1*(len(count)+len(diameter)+1)
        if depth:
            width += 6+3.1*len(depth)
        if pilot:
            width += 8+3.1*(len(pilot)+1)
        if len(used)>=14:
            break
        place = _layout(sheet,rows,projected,avoid,used,width)
        if place:
            _write(sheet,place,("" if pilot else count)+"%%c"+diameter,depth,
                   count+"%%c"+pilot if pilot else None)
            text = count+("⌀"+pilot+" ⌴" if pilot else "")+"⌀"+diameter+(" ↧"+depth if depth else "")
            data["callouts"].append({"ids":[r["id"] for r in rows],"text":text})
