"""Local, reversible dimension preferences. Only typed values cross the AI boundary."""
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import tempfile

from cad_runtime import cad_python
import learning
from references import _worker_env

LIMIT = 16 * 1024**2
STARTER = Path(__file__).resolve().with_name("drawing-preferences.local.json")
STALE = "尺寸標註偏好已變更，請重新出圖並核對傳送內容。"
LABELS = {
    "center": {"mark": "孔位界線從中心線末端接出，量測仍以圓心為準", "center": "孔位界線從圓心接出"},
    "gap": "外形界線離輪廓 {value:g} mm",
    "overrun": "界線超出尺寸線 {value:g} mm",
    "align": {True: "相鄰共線尺寸保持對齊，共用界線只畫一次"},
    "compact": {True: "在不重疊的前提下讓尺寸線靠近標註位置"},
    "separator": {"−": "孔數及圓角數量用減號 − 分隔", "×": "孔數及圓角數量用乘號 × 分隔"},
    "pockets": {True: "核對凹槽長、寬、深及定位，安全時補標缺漏"},
}


def validate(rules):
    """Reject unrecognised fields, booleans as numbers, and arbitrary strings."""
    if not isinstance(rules, dict) or not rules.keys() <= LABELS.keys():
        raise ValueError("尺寸偏好欄位無效。")
    result = {}
    for key, spec in LABELS.items():
        if key not in rules:
            continue
        v = rules[key]
        if isinstance(spec, str):
            if type(v) in (int, float) and 0 <= v <= (3 if key == "gap" else 4):
                result[key] = float(v)
                continue
        elif any(type(v) is type(option) and v == option for option in spec):
            result[key] = v
            continue
        raise ValueError("尺寸偏好的單位、範圍或格式無效。")
    return result


def label(key, value):
    spec = LABELS[key]
    return spec.format(value=value) if isinstance(spec, str) else spec[value]


def instructions(rules):
    """Rebuild every sentence from the fixed vocabulary, never a PDF string."""
    items = [label(k, v) for k, v in validate(rules).items()]
    if not items:
        return ""
    return ("\n本機尺寸標註偏好（間距為紙面毫米）：" + "。".join(items) +
            "。審圖及排版請依這些偏好核對。遇到衝突以幾何、可讀性和安全為先，保留量測值與公差。\n")


def version(rules):
    data = json.dumps(validate(rules), sort_keys=True, allow_nan=False)
    return sha256(data.encode()).hexdigest()


def _extract(payload):
    """PyMuPDF runs in the isolated CAD interpreter, without library or account access."""
    if not isinstance(payload, bytes) or not 0 < len(payload) <= LIMIT:
        raise ValueError("請選擇 16 MiB 以內的 PDF 或貼上圖面批註。")
    with tempfile.TemporaryDirectory(prefix="stepdraft-notes-") as tmp:
        path = Path(__file__).resolve().with_name("pdf_notes.py")
        try:
            proc = subprocess.run([cad_python(), "-I", "-X", "utf8", str(path)], input=payload,
                                  cwd=tmp, env=_worker_env(), timeout=35,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ValueError("讀取批註逾時，請減少頁數後再匯入。") from None
        if proc.returncode or len(proc.stdout) > 512 * 1024:
            raise ValueError("無法讀取 PDF 批註，請確認檔案及本機 CAD 環境。")
        result = json.loads(proc.stdout)
        if "error" in result:
            raise ValueError(result["error"])
        return result["notes"]


def _normalize(rows):
    if not isinstance(rows, list) or not 0 < len(rows) <= 200:
        raise ValueError("每次請匯入 1 至 200 則批註。")
    notes = []
    values = {k: set() for k in LABELS}
    for row in rows:
        page, rect = row["page"], row["rect"]
        if (type(page) is not int or page < 1 or not isinstance(rect, list) or len(rect) != 4
                or not all(type(n) in (int, float) and math.isfinite(n) for n in rect)):
            raise ValueError("批註位置無效。")
        rules = validate(row["rules"])
        for key, value in rules.items():
            values[key].add(value)
        notes.append(dict(page=page, rect=rect, rules=rules,
                          status="" if rules else row["status"]))
    # A contradictory batch cannot silently win by annotation enumeration order.
    for note in notes:
        rules = note["rules"]
        skipped = [key for key in rules if len(values[key]) > 1]
        for key in skipped:
            del rules[key]
        parts = [label(k, v) for k, v in rules.items()]
        if skipped:
            parts.append("同批偏好互相矛盾，已略過衝突項目")
        if parts:
            note["status"] = "。".join(parts)
    return notes


def _state(db):
    records = []
    sources, counts = {}, Counter()
    for row in db.execute("SELECT id,notes FROM pdf_imports ORDER BY id DESC"):
        notes = json.loads(row["notes"])
        keys = set()
        for note in notes:
            for key, value in validate(note["rules"]).items():
                sources.setdefault(key, (value, row["id"]))
                if note["page"] is not None:
                    counts[key, value] += 1
                keys.add(key)
        records.append(dict(id=row["id"], notes=notes, count=len(notes), starter=notes[0]["page"] is None,
                            active=sum(sources[k][1] == row["id"] for k in keys)))
    active = {k: sources[k][0] for k in LABELS if k in sources}
    rules = [dict(key=k, value=v, source=sources[k][1], count=counts[k, v], label=label(k, v))
             for k, v in active.items()]
    return dict(rules=rules, imports=records, version=version(active))


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS pdf_imports(
        id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT UNIQUE NOT NULL, notes TEXT NOT NULL)""")


def start_desktop():
    """Install an optional local profile once. Never overwrite a past import or undo."""
    if not STARTER.is_file() or STARTER.stat().st_size > 2048:
        return
    try:
        profile = validate(json.loads(STARTER.read_text(encoding="utf-8")))
    except (ValueError, OSError, RecursionError):
        return
    if not profile:
        return
    with learning.database() as db:
        db.execute("BEGIN IMMEDIATE")
        _schema(db)
        # AUTOINCREMENT keeps this marker even when the last record was removed.
        if not db.execute("SELECT 1 FROM sqlite_sequence WHERE name='pdf_imports'").fetchone():
            notes = [dict(page=None, rect=[], rules=profile, status="已帶入個人版的尺寸偏好，可移除或用新批註更新。")]
            db.execute("INSERT INTO pdf_imports(digest,notes) VALUES(?,?)",
                       ("starter", json.dumps(notes, ensure_ascii=False)))


def overview():
    with learning.database() as db:
        _schema(db)
        return _state(db)


def active():
    if not (learning.data_root() / "examples.sqlite3").is_file():
        return {}
    return {r["key"]: r["value"] for r in overview()["rules"]}


def update(action, data):
    if action == "list" and data == {}:
        return overview()
    if action == "import":
        notes = _normalize(_extract(data))
        digest = sha256(data).hexdigest()
    elif not (action == "remove" and isinstance(data, dict) and set(data) == {"id"}
              and type(data["id"]) is int and 0 < data["id"] < 2**63):
        raise ValueError("無效的批註學習操作。")
    with learning.database() as db:
        db.execute("BEGIN IMMEDIATE")
        _schema(db)
        before = _state(db)
        if action == "remove":
            if not db.execute("DELETE FROM pdf_imports WHERE id=?", (data["id"],)).rowcount:
                raise ValueError("這筆批註已移除，請重新開啟批註學習。")
            message = "已移除這批紀錄，其他批次的偏好仍保留。"
        else:
            if db.execute("SELECT 1 FROM pdf_imports WHERE digest=?", (digest,)).fetchone():
                return dict(before, changed=False, message="這份批註已匯入，沒有重複計入。")
            if sum(r["count"] for r in before["imports"]) + len(notes) > 5000:
                raise ValueError("批註庫已達 5,000 則上限，請先移除舊紀錄。")
            db.execute("INSERT INTO pdf_imports(digest,notes) VALUES(?,?)",
                       (digest, json.dumps(notes, ensure_ascii=False, allow_nan=False)))
            n = sum(bool(row["rules"]) for row in notes)
            message = f"已套用 {n} 則，略過 {len(notes)-n} 則。"
        result = _state(db)
        return dict(result, changed=before["version"] != result["version"], message=message)
