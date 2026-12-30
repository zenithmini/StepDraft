"""Read-back checks and bounded review evidence from the CAD worker only.

Compare the measured STEP features to the actual modelspace entities. The
machine-readable evidence never includes the STEP file, arbitrary note text,
library paths, the drawing number, or text copied from a custom title block.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import json
from math import dist
from pathlib import Path

import ezdxf
import pymupdf as pdf

from dimensioning import AXES
from model import UV, VIEWS, number
from sheet import locations
from .drawing import APP, MM
from .geometry import _rotate
from .learning import NOTE, PALETTE

TOL = 1e-4  # mm, same as the DXF read-back tolerance
FACT_LIMIT = 10_000
FINDING_LIMIT = 40


def _rounded(vector):
    return [round(v, 6) for v in vector]


def _check_outer_radius(report, views, profile, radii, add):
    """Differentiate a perimeter radius from a same-sized pocket radius."""
    scale = report['plot_scale']
    x, y = [v/scale for v in views['top'][:2]]
    w, h = report['size'][:2]
    corners = {}
    for e in profile:
        if e.dxftype() != 'ARC':
            continue
        arc = e.dxf
        if abs((arc.end_angle-arc.start_angle) % 360 - 90) > .001:
            continue
        r = arc.radius
        center = tuple(arc.center)[:2]
        for i, (u,v) in enumerate(((w-r,h-r), (r,h-r), (r,r), (w-r,r))):
            if dist(center, (x+u,y+v)) < TOL and abs((arc.start_angle-90*i+180) % 360-180) < .001:
                corners[i] = center, r
    values = [r for _,r in corners.values()]
    if len(corners) == 4 and max(values)-min(values) < TOL:
        if not any(abs(v-r) < TOL and dist(c, point) < TOL
                   for c,v in radii for point,r in corners.values()):
            add('DIM', 'ALL', f'四處相等的外圓角 R{number(values[0])} 缺少引線尺寸。', 'check')


def _dimensions(report, views, layers, add):
    """Test witness coordinates as well as values (equal dimensions may recur)."""
    scale = report['plot_scale']
    linear, radii = [], []
    for d in layers['DIM']:
        if d.dxftype() != 'DIMENSION':
            continue
        # Do not treat a hidden or manually overridden value as a dimension.
        if '<>' not in d.dxf.text or not any(e.dxftype() == 'MTEXT' and e.text.strip()
                                            for e in d.virtual_entities()):
            continue
        if d.dimtype == 4:
            radii.append((tuple(d.dxf.defpoint)[:2], d.get_measurement()))
        if d.dimtype == 0:
            linear.append(d)
    _check_outer_radius(report, views, layers['PROFILE'], radii, add)

    plan = report['dimension_plan']

    def span(view, axis, start, end, title, target, *, overall=False):
        i = AXES[view].index(axis)
        x, y, w, h = views[view]
        a, b = (x, y)[i]/scale + start, (x, y)[i]/scale + end
        lo, hi = (x, y)[1-i]/scale, (x+w, y+h)[1-i]/scale
        for d in linear:
            if not overall and d.dxf.text != '<>':
                continue  # e.g. a parenthesised reference to bore spacing
            if abs(d.dxf.get('angle', 0) - i*90) > TOL:
                continue
            p, q = d.dxf.defpoint2, d.dxf.defpoint3
            if (abs(d.get_measurement()-(end-start)) < TOL and abs(p[i]-a) < TOL
                    and abs(q[i]-b) < TOL and lo-TOL <= p[1-i] <= hi+TOL
                    and lo-TOL <= q[1-i] <= hi+TOL):
                return True
        # A deliberately omitted annotation needs a human check or detail
        # view. A dimension reported as present but inconsistent is an error.
        omitted = not overall and any(
            not r['placed'] and r['kind'].startswith('pocket_') and r['axis'] == axis
            and r['view'] == view and abs(r['value']-(end-start)) < TOL for r in plan)
        if omitted:
            add('DIM', target, f'{title} {number(end-start)} mm 未放入圖面，請補標或另繪詳圖。', missing=True)
        else:
            add('DIM', target, f'{title} {number(end-start)} mm 缺少對應的 DXF 尺寸或界線位置不符。', 'error')
        return False

    for axis, size in zip('XYZ', report['size']):
        overall = next((r for r in plan if r['kind'] == 'overall' and r['axis'] == axis), None)
        if not overall or not overall['placed']:
            add('DIM', axis, f'外形 {axis} {number(size)} mm 未列入標註。', 'error')
        else:
            span(overall['view'], axis, 0, size, '外形 '+axis, axis, overall=True)
    for i, p in enumerate(report.get('pockets', ()), 1):
        target = f'P{i:02d}'
        for view, axis, name in [('front', 'X', '長'), ('right', 'Y', '寬')]:
            start, end = p[axis.lower()+'min'], p[axis.lower()+'max']
            span(view, axis, start, end, '槽'+name, target)
            span(view, axis, 0, start, '槽定位 '+axis, target)
        span('front', 'Z', p['floor'], p['top'], '槽深', target)
        r = p['radius']
        if r:
            x, y = views['top'][:2]
            centers = [(x/scale+u, y/scale+v) for u in (p['xmin']+r, p['xmax']-r)
                       for v in (p['ymin']+r, p['ymax']-r)]
            if not any(abs(v-r)<TOL and dist(c, point)<TOL for c, v in radii for point in centers):
                omitted = any(w.startswith('凹槽內圓角標註空間不足') for w in report['warnings'])
                add('DIM', target, f'缺少槽內角 R{number(r)} 尺寸，請核對四角。', 'check' if omitted else 'error')
    if len(report.get('pockets', ())) > 1:
        add('DIM', 'ALL', '多槽可能共用投影尺寸，請核對各槽位置、深度和剖面。')
    if any(r['placed'] and not r.get('clear', True) for r in plan):
        add('DIM', 'ALL', '有標註未通過留白檢查，請檢視重疊與界線。')
    return [round(d.get_measurement(), 6) for d in linear], [round(r, 6) for _, r in radii]


def _table_fields(hole, called):
    side = {'both':'', '+':'+', '-':'-', '?':'?'}[hole['side']] + hole['axis']
    dia, depth = number(hole['diameter']), number(hole['depth'])
    if called:
        dia = f'({dia})'
    if hole['kind'] == 'THRU' or (called and hole['kind'] == 'BORE' and hole['side'] == 'both'):
        depth = 'THRU'
    elif hole['kind'] == 'CHECK':
        depth = 'CHECK'
    elif called:
        depth = f'({depth})'
    elif hole['kind'] == 'BORE':
        depth = 'S ' + depth
    return [hole['id'], side, number(hole['u']), number(hole['v']), dia, depth]


def _holes(report, views, layers, add):
    scale = report['plot_scale']
    ids, leaders = defaultdict(list), []
    for e in layers['HOLE-ID']:
        if e.dxftype() == 'TEXT':
            ids[e.dxf.text].append(tuple(e.dxf.insert)[:2])
        if e.dxftype() == 'LINE':
            leaders.append((tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]))

    def points_to(center, radius, label):
        # A hole marker's leader runs radially from the rim towards its ID.
        return any(abs(dist(center, a)-radius) < TOL and
                   abs(radius + dist(a,b) + dist(b,label) - dist(center,label)) < TOL
                   for a,b in leaders)

    cells = defaultdict(list)
    for e in layers['TABLE']:
        if e.dxftype() == 'TEXT':
            cells[tuple(round(n*scale, 3) for n in tuple(e.dxf.insert)[:2])].append(e.dxf.text)
    calls = report['callouts']
    called = {tag for group in calls for tag in group['ids']}
    # Counterbores and depth symbols are strokes. Count the adjacent text
    # tokens separately, consuming each once even for repeated diameters.
    tokens = Counter(e.plain_text() for e in layers['HOLE-CALL'] if e.dxftype() == 'TEXT')
    for group in calls:
        parts = group['text'].replace('⌀', 'Ø').replace('⌴', ' ').replace('↧', ' ').split()
        if Counter(parts) - tokens:
            add('HOLE', group['ids'][0], '孔徑、數量或深度引線文字缺失或與孔表不符。', 'error')
        tokens -= Counter(parts)
    if any(n > 0 for n in tokens.values()):
        add('HOLE', 'ALL', '有未對應的孔註文字，請核對引線。')
    rims = [(tuple(e.dxf.center)[:2], e.dxf.radius) for layer in ('PROFILE', 'HIDDEN')
            for e in layers[layer] if e.dxftype() in ('CIRCLE', 'ARC')]
    features = {f['id']: f for f in report['machining']['features'] if f['kind'] == 'hole'}
    seen = set()
    for i, h in enumerate(report['holes']):
        tag, axis = h['id'], h['axis']
        x, y = views[VIEWS[axis]][:2]
        center = x/scale+h['u'], y/scale+h['v']
        if i < 14:
            actual = [cells[x, round(251-i*9.4, 3)] for x in (311,326,343,360,378,398)]
            expected = _table_fields(h, tag in called)
            errors = [label for label, a, b in zip(('孔號','軸向','U','V','孔徑','深度'), actual, expected)
                      if a != [b]]
            if errors:
                add('HOLE', tag, '孔表第 '+str(i+1)+' 列缺漏或不符，請核對'+'、'.join(errors)+'。', 'error')
            if not ids[tag] and tag not in seen:
                add('HOLE', tag, '圖面未放入孔號，請依孔表核對投影中心。')
            elif tag not in seen and (len(ids[tag]) != 1 or not points_to(center, h['diameter']/2, ids[tag][0])):
                add('HOLE', tag, '孔號重複或引線未指向對應孔口，請依孔表核對位置。', 'error')
        seen.add(tag)
        if not any(abs(r*2-h['diameter']) < TOL and dist(c, center) < TOL for c,r in rims):
            add('HOLE', tag, '投影未找到對應孔口圓或圓弧，請核對遮蔽、中心及孔徑。')
        f = features.pop(h.get('feature_id'), None)
        if not f:
            add('HOLE', tag, '未唯一配對至原始 STEP 孔段，請核對同軸段與剖面。')
            continue
        rotations = report['rotations_deg']
        direction = _rotate(f['axis'], rotations)
        xyz = [c-o for c,o in zip(_rotate(f['center'], rotations), report['origin_after_rotation'])]
        u,v = UV[axis]
        if (f.get('drawing_id') != tag or abs(abs(direction['XYZ'.index(axis)])-1) > TOL
                or dist(xyz, h['center']) > TOL or dist((xyz[u],xyz[v]), (h['u'],h['v'])) > TOL
                or any(abs(h[k]-f[k]) > TOL for k in ('diameter','depth'))):
            add('HOLE', tag, 'STEP 孔段與圖面孔號、中心、軸向、孔徑或深度不一致。', 'error')
        if h['kind'] in ('BORE','CHECK') or f['hole_type'] == 'unknown':
            add('HOLE', tag, '階梯或特殊孔口需另核對階深、錐面及孔底。')
        elif (h['kind'] == 'BLIND') != (f['hole_type'] == 'blind'):
            add('HOLE', tag, '模型與圖面通盲判定不一致，請核對孔底。', 'error')
        if f['hole_type'] == 'blind':
            add('NOTE', tag, '盲孔深度僅為圓柱段，請核對鑽尖、孔底及剩餘壁厚。')
        if f['depth'] > 5*f['diameter']:
            add('NOTE', tag, '孔段長徑比大於 5，請核對排屑及刀具可達性。')
    for f in features.values():
        add('HOLE', 'ALL', f'原始 STEP 孔段 {f["id"]} 未配對圖面孔號，請核對斜孔、孔軸或交叉孔。')
    if len(report['holes']) > 14:
        add('HOLE', 'ALL', '孔表只顯示前 14 段，請核對 CSV 其餘孔段。')
    if any(w.startswith('有內圓柱面') for w in report['warnings']):
        add('HOLE', 'ALL', '另有內圓柱面未列孔表，可能為槽角或交叉孔，請核對。')


def _processes(report, doc, add):
    features = report['machining']['features']
    ledger = doc.rootdict.get(APP)
    counts = Counter()
    for f in features:
        target = (f.get('drawing_id') or 'ALL') if f['kind'] == 'hole' else f['id']
        process = f['process']
        counts[process] += 1
        kind = 'GRIND' if process == 'grind' else 'NOTE'
        record = ledger.get(f['id']) if ledger else None
        try:
            stored = json.loads(''.join(t.value for t in record.tags if t.code == 1)) if record else {}
        except (ValueError, TypeError):
            stored = {}
        if not isinstance(stored, dict) or any(stored.get(k) != f.get(k)
                                                for k in ('process', 'drawing_id', 'note', 'checks')):
            add(kind, target, 'DXF 工法、孔號或加工注意事項未記錄或與模型清單不一致。', 'error')
        if f['source'] == 'conflict' or f.get('color_conflict'):
            add('GRIND', target, '面色或規則衝突，請依核准圖例逐面確認，不可直接推定研磨。')
        if not f.get('note', '').strip():
            add(kind, target, '缺少加工注意事項，請補充核准圖面要求。')
        if process == 'grind':
            add('GRIND', target, '研磨標示請核對基準、留量與熱處理順序，完工核對粗糙度、尺寸及形位公差。')
        elif process in ('tap', 'ream'):
            add('NOTE', target, NOTE[process]+'。')
    if not counts['grind']:
        add('GRIND', 'ALL', '尚無指定研磨面，請核對原圖、粗糙度及色碼，無法單憑外形判定。')
    if counts['unknown']:
        add('NOTE', 'ALL', f'尚有 {counts["unknown"]} 個特徵工法待確認，請核對面色與圖例。')
    if counts['drill']:
        add('NOTE', 'ALL', '鑽孔請確認孔徑公差及進出口毛刺要求。', 'info')
    return dict(counts)


def _bounded_facts(report, measures, radii, counts):
    """All features are checked locally. Preserve totals when evidence is sampled."""
    facts = dict(size=report['size'], units='mm', rotations=report['rotations_deg'],
                 subtract_after_rotation=_rounded(report['origin_after_rotation']),
                 processes=counts, view_colors={k: PALETTE[k] for k in counts}, omitted={})
    facts['columns'] = {
        'holes': 'drawing ID,axis,side,U,V,diameter,length,kind,STEP ID (Z→XY,Y→XZ,X→YZ)',
        'features': 'STEP ID,kind,center XYZ STEP,axis/normal STEP,source RGB,process,source,has_note',
        'pockets': 'ID,X min,Y min,X span,Y span,depth,corner radius (drawing axes)',
        'dimensions': 'view,axis,kind,mm,placed',
    }
    features = sorted(report['machining']['features'],
                      key=lambda f: (f['process'] != 'grind', f['source'] != 'conflict',
                                     f['process'] == 'unknown', f['kind'] != 'hole'))
    rows = dict(
        pockets=[[f'P{i:02d}', *[p[k] for k in ('xmin','ymin','width','length','depth','radius')]]
                 for i,p in enumerate(report.get('pockets', ()), 1)],
        holes=[[h['id'], h['axis'], h['side'], *_rounded([h['u'],h['v'],h['diameter'],h['depth']]),
                h['kind'], h.get('feature_id')] for h in report['holes']],
        features=[[f['id'], f['kind'], _rounded(f['center']), _rounded(f.get('axis', f.get('normal') or [])),
                   f.get('color'), f['process'], f['source'], bool(f.get('note'))] for f in features],
        dimensions=[[d['view'], d['axis'], d['kind'], d['value'], d['placed']] for d in report['dimension_plan']],
        dxf_linear_mm=measures, dxf_radius_mm=radii,
    )
    def size():
        return len(json.dumps(facts, ensure_ascii=False, separators=(',',':')))
    # Limit allocation first, then shrink the largest contributor until it fits.
    for key, items in rows.items():
        facts[key] = items[:100]
    while True:
        facts['omitted'] = {k: len(v)-len(facts[k]) for k,v in rows.items() if len(v) > len(facts[k])}
        if size() <= FACT_LIMIT:
            return facts
        key = max(rows, key=lambda k: len(json.dumps(facts[k], ensure_ascii=False)))
        del facts[key][-max(1,len(facts[key])//4):]


def inspect_drawing(report, doc):
    """Keep comparisons local. Findings contain controlled strings only."""
    findings, seen = [], set()

    def add(kind, target, detail, level='check', *, missing=False):
        key = (kind, target, detail, level)
        if key in seen:
            return
        seen.add(key)
        row = dict(kind=kind, target=target, detail=detail, level=level)
        if missing:
            row['missing'] = True
        findings.append(row)

    roles = {v['name'].casefold(): k for k,v in report['layers'].items()}
    layers = defaultdict(list)
    for entity in doc.modelspace():
        if not entity.dxf.get('invisible', 0):
            layers[roles.get(entity.dxf.layer.casefold())].append(entity)
    views = locations(report['size'], report['plot_scale'])
    measures, radii = _dimensions(report, views, layers, add)
    _holes(report, views, layers, add)
    counts = _processes(report, doc, add)
    facts = _bounded_facts(report, measures, radii, counts)
    if facts['omitted']:
        add('NOTE', 'ALL', '本機已檢查完整清單。雲端摘要僅列部分資料，省略筆數見 omitted，請另核對完整圖面。')
    findings.sort(key=lambda f: ('error','check','info').index(f['level']))
    if len(findings) > FINDING_LIMIT:
        omitted = findings[FINDING_LIMIT-1:]
        facts['omitted']['findings'] = len(omitted)
        findings = findings[:FINDING_LIMIT-1]
        add('NOTE', 'ALL', f'另有 {len(omitted)} 項未顯示，請逐項核對完整模型與圖面。', omitted[0]['level'])
    return dict(facts=facts, findings=findings)


def _images(path, folder):
    # Crop the title block and all frame margins. Include the annotated 3D
    # views, excluding the original filename, raw notes and company metadata.
    crops = [(0, (10.25, 10.25, 409.75, 258.75), 1996),
             (1, (15, 32, 162, 151), 1320), (1, (165, 32, 312, 151), 1320)]
    names = []
    with pdf.open(path) as doc:
        if len(doc) < 2 or len(doc[1].get_image_info()) < 2:
            raise ValueError('缺少加工圖或兩個 3D 等角視圖，請重新出圖。')
        for i, (page, rect, pixels) in enumerate(crops, 1):
            clip = pdf.Rect(*(n*MM for n in rect))
            zoom = pixels/clip.width
            while True:
                image = doc[page].get_pixmap(matrix=pdf.Matrix(zoom, zoom), clip=clip, alpha=False)
                content = image.tobytes('png')
                if len(content) <= 3*1024*1024:
                    break
                zoom *= .8
                if zoom*clip.width < 700:
                    raise ValueError('審圖圖片超出大小限制，請簡化模型後再試。')
            name = f'audit-{i}.png'
            (folder/name).write_bytes(content)
            names.append(name)
    return names


def build_audit(report, dxf, folder):
    """Write only in the private worker folder. Never alter the download bundle."""
    dxf, folder = Path(dxf), Path(folder)
    data = inspect_drawing(report, ezdxf.readfile(dxf))
    data['images'] = _images(dxf.with_suffix('.pdf'), folder)
    (folder/'audit.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',',':'),
                                               allow_nan=False), encoding='utf-8')
