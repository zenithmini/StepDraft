"""Augment the native StepDraft drawing, without running a second projection."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from . import store
from .drawing import append_review, tag_dxf
from .geometry import link_holes
from .learning import classify, sheet_csv

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples' / 'machining'


def prepare(source, raw, report, *, mode, ui_path=None, rules=None):
    """Use source coordinates for review and link them to normalized drawing IDs."""
    demo = mode == 'demo'
    key = hashlib.sha256(source.read_bytes()).hexdigest()
    if demo and key != hashlib.sha256((EXAMPLES / 'sample.step').read_bytes()).hexdigest():
        raise ValueError('示範色碼僅適用於內建的彩色練習件。')
    link_holes(raw, report)
    state = ({'rules': rules or [], 'edits': {}, 'revision': 0}
             if demo or rules is not None else store.load(key))
    data = classify(raw, report['name'], demo=demo, rules=state['rules'], edits=state['edits'])
    for field in ('layers', 'rotations_deg', 'origin_after_rotation'):
        data[field] = report[field]
    # No browsing history, source paths, unrelated rule evidence, or model mesh
    # belongs in a drawing package. Keep the UI handoff outside the output folder.
    for feature in data['features']:
        feature.pop('evidence', None)
    counts = Counter(f['process'] for f in data['features'])
    review = {
        'demo': demo, 'coordinates': 'STEP mm', 'counts': dict(counts),
        'features': data['features'], 'warnings': data['warnings'],
    }
    report['machining'] = review
    if ui_path:
        snapshot = dict(key=key, raw=raw, demo=demo, name=report['name'], revision=state['revision'])
        ui_path.write_text(json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(',', ':')),
                           encoding='utf-8')
    return data


def attach(dxf, data):
    append_review(dxf.with_suffix('.pdf'), data)
    tag_dxf(dxf, data)
    dxf.with_suffix('.machining.csv').write_bytes(sheet_csv(data))
