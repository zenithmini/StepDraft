"""Local review session. The parent HTTP process uses the standard library only."""
from base64 import b64encode
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
from urllib.parse import parse_qs

from cad_runtime import cad_python
from references import _worker_env

from . import store
from .learning import classify, sheet_csv

LIMIT = 16 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]


def extract_file(payload, filename, raw):
    """Parse reference files in a disposable process without passing library settings."""
    ext = Path(filename).suffix.lower()
    if ext not in ('.pdf', '.dxf', '.csv', '.dwg') or not 0 < len(payload) <= LIMIT:
        raise ValueError('請選擇 16 MiB 以內的 PDF、DXF、DWG 或 CSV。')
    with tempfile.TemporaryDirectory(prefix='stepdraft-colors-') as tmp:
        folder = Path(tmp)
        source = folder / ('reference' + ext)
        source.write_bytes(payload)
        if ext == '.dwg':
            from libredwg_tools import locate, command_env
            tool = locate('dwg2dxf')
            if not tool or not payload.startswith(b'AC10'):
                raise ValueError('請確認 DWG 及 LibreDWG 安裝，亦可先將參考圖轉存 DXF。')
            try:
                subprocess.run([str(Path(tool).absolute()), '-o', 'reference.dxf', 'reference.dwg'],
                               cwd=folder, env=command_env(tool), timeout=30, check=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                source = folder / 'reference.dxf'
                if source.stat().st_size > 128 * 1024 * 1024:
                    raise ValueError('轉換後的 DXF 超過 128 MiB。')
            except (OSError, subprocess.CalledProcessError):
                raise ValueError('無法讀取 DWG，請檢查檔案或轉存 DXF。') from None
        task = dict(name=filename, source=source.name, raw=raw)
        (folder/'task.json').write_text(json.dumps(task, ensure_ascii=False), encoding='utf-8')
        result = subprocess.run([cad_python(), '-I', '-X', 'utf8', str(ROOT/'machining'/'reader.py')],
                                cwd=folder, env=_worker_env(), timeout=45, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise ValueError('無法解析參考圖，請確認是可讀的文字型圖面或 UTF-8 CSV。')
        report = json.loads((folder/'response.json').read_text(encoding='utf-8'))
        if 'error' in report:
            raise ValueError(report['error'])
        return report['rows']


def register(server, data):
    """Cache compact geometry only. Meshes are returned once and never stored in SQLite."""
    snapshot = data.pop('_review', None)
    if snapshot is None:
        return data
    if not hasattr(server, 'machining_jobs'):
        server.machining_jobs = {}
    jobs = server.machining_jobs
    while len(jobs) >= 6:
        jobs.pop(next(iter(jobs)))
    ticket = secrets.token_urlsafe(18)
    raw = snapshot['raw']
    meshes = raw.pop('meshes')
    jobs[ticket] = snapshot
    data['machining'].update(ticket=ticket, meshes=meshes, min=raw['min'], max=raw['max'],
                             revision=snapshot['revision'])
    return data


def handle(server, operation, query, payload):
    """Called with the existing local Origin/session checks and capacity lock held."""
    args = parse_qs(query)
    ticket = args.get('ticket', [''])[0]
    snapshot = getattr(server, 'machining_jobs', {}).get(ticket)
    if not snapshot:
        raise ValueError('這份 3D 資料已過期，請重新載入零件。')
    key, raw = snapshot['key'], snapshot['raw']
    demo = snapshot['demo']
    if operation == 'reference':
        name = args.get('name', [''])[0].replace(chr(92), '/').split('/')[-1]
        if not 0 < len(name) <= 255:
            raise ValueError('參考檔名不符。')
        return extract_file(payload, name, raw)
    if operation == 'update':
        if demo:
            raise ValueError('內建彩色練習件僅供檢視，不會寫入本機規則。')
        state = store.update(key, json.loads(payload), raw=raw)
    elif operation == 'state':
        state = {'rules': [], 'edits': {}, 'revision': 0} if demo else store.load(key)
    else:
        raise ValueError('未知的工法操作。')
    model = classify(raw, snapshot['name'], demo=demo, rules=state['rules'], edits=state['edits'])
    for rule in state['rules']:
        rule.pop('model_key', None)
    # Keep the trace visible without repeating the entire rule library per face.
    by_color = {}
    for feature in model['features']:
        key = (feature['kind'], feature.get('color'), feature['source'])
        evidence = feature.pop('evidence')
        if key not in by_color:
            by_color[key] = list(dict.fromkeys(row['origin'] for row in evidence))[:3]
        feature['origins'] = by_color[key]
    return dict(state=state, features=model['features'], warnings=model['warnings'],
                csv='data:text/csv;base64,' + b64encode(sheet_csv(model)).decode('ascii'))
