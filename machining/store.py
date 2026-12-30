"""Local machining library. Only an explicitly approved change set writes records.

Rules retain their source part and transfer by feature type and exact face colour.
Individual edits never transfer. A revision covers both so the state shown during
approval cannot change silently, even when two processes share the same library.
"""
import re

from learning import database

from .learning import allowed, clean, observation


class ConflictError(ValueError):
    """Another reviewer has already changed the displayed library."""


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("請使用目前 STEP 的 SHA-256 識別碼。")
    return value.lower()


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS machining_version(
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS machining_rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT, model_key TEXT NOT NULL,
        kind TEXT NOT NULL, color TEXT NOT NULL, process TEXT NOT NULL,
        note TEXT NOT NULL, origin TEXT NOT NULL,
        UNIQUE(model_key, kind, color, process, note, origin))""")
    db.execute("""CREATE TABLE IF NOT EXISTS machining_edits(
        model_key TEXT NOT NULL, feature_id TEXT NOT NULL, process TEXT NOT NULL,
        note TEXT NOT NULL, PRIMARY KEY(model_key, feature_id))""")


def _revision(db):
    row = db.execute("SELECT revision FROM machining_version WHERE id=1").fetchone()
    return row[0] if row else 0


def _snapshot(db, key):
    rules = [dict(row) for row in db.execute("SELECT * FROM machining_rules ORDER BY id DESC")]
    edits = {fid: dict(process=p, note=n) for fid, p, n in db.execute(
        "SELECT feature_id, process, note FROM machining_edits WHERE model_key=?", (key,))}
    return dict(revision=_revision(db), rules=rules, edits=edits)


def load(key, directory=None):
    """Read shared observations and this model's overrides in a single snapshot."""
    key = _key(key)
    with database(directory) as db:
        _schema(db)
        db.execute("BEGIN")
        return _snapshot(db, key)


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit or re.search(r"[\x00\ud800-\udfff]", value):
        raise ValueError(f"請確認加工欄位為有效文字，且不超過 {limit} 字。")
    return clean(value, limit)


def _rule(row):
    if not isinstance(row, dict) or ("approved" in row and row["approved"] is not True
                                     and row["approved"] != "yes"):
        raise ValueError("僅可加入已核准的色碼圖例。")
    fields = {name: _text(row.get(name, ""), size) for name, size in
              (("kind", 10), ("color", 7), ("process", 12), ("note", 120), ("origin", 90))}
    return observation(fields)


def _edits(key, values, raw):
    if not isinstance(values, dict) or len(values) > 12000:
        raise ValueError("請確認本件特徵標註，最多 12,000 筆。")
    if not values:
        return []
    if not raw or not isinstance(raw.get("features"), list):
        raise ValueError("標註前請重新載入同一版本的零件。")
    # The caller supplies the server-side feature list, never features in a client request.
    kinds = {f["id"]: f["kind"] for f in raw["features"]}
    rows = []
    for fid, choice in values.items():
        if fid not in kinds or not isinstance(choice, dict) or set(choice) - {"process", "note"}:
            raise ValueError("標註欄位或特徵編號不符，請重新載入模型。")
        process = _text(choice.get("process"), 12)
        if not allowed(kinds[fid], process):
            raise ValueError("工法與特徵種類不符。")
        rows.append((key, fid, process, _text(choice.get("note", ""), 120)))
    return rows


def update(key, data, raw=None, directory=None):
    """Approve add/remove/clear on shared rules and optionally replace this part's edits."""
    key = _key(key)
    if raw is not None and (
        not isinstance(raw, dict) or raw.get("demo") or _key(raw.get("key", key)) != key
    ):
        raise ValueError("請確認目前的模型版次，示範模式無法更新私人規則。")
    fields = {"approved", "revision", "add", "remove", "clear", "edits"}
    if not isinstance(data, dict) or set(data) - fields or data.get("approved") is not True:
        raise ValueError("請先逐項確認要儲存的加工資料。")
    revision, clear = data.get("revision"), data.get("clear", False)
    add, remove = data.get("add", []), data.get("remove", [])
    if type(revision) is not int or revision < 0 or type(clear) is not bool:
        raise ValueError("請確認規則庫版次與操作。")
    if any(not isinstance(v, list) or len(v) > 2000 for v in (add, remove)):
        raise ValueError("每次最多異動 2,000 筆色碼圖例。")
    if (clear and remove) or any(type(i) is not int or not 0 < i < 2**63 for i in remove):
        raise ValueError("請確認要移除的規則編號。")
    if not (add or remove or clear or "edits" in data):
        raise ValueError("請指定要儲存的圖例或標註。")
    rules = [dict(_rule(row), model_key=key) for row in add]
    edits = _edits(key, data["edits"], raw) if "edits" in data else None
    with database(directory) as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        if revision != _revision(db):
            raise ConflictError("規則庫或標註已更新，請重新載入後再確認。")
        if clear:
            db.execute("DELETE FROM machining_rules")
        for row_id in remove:
            if not db.execute("DELETE FROM machining_rules WHERE id=?", (row_id,)).rowcount:
                raise ValueError("規則編號不存在或重複。")
        db.executemany("""INSERT INTO machining_rules(model_key,kind,color,process,note,origin)
                       VALUES(:model_key,:kind,:color,:process,:note,:origin)
                       ON CONFLICT DO NOTHING""", rules)
        if db.execute("SELECT count(*) FROM machining_rules").fetchone()[0] > 2000:
            raise ValueError("單一規則庫最多 2,000 筆，請先整理既有圖例。")
        if edits is not None:
            db.execute("DELETE FROM machining_edits WHERE model_key=?", (key,))
            db.executemany("INSERT INTO machining_edits VALUES(?,?,?,?)", edits)
        db.execute("INSERT OR REPLACE INTO machining_version VALUES(1,?)", (revision + 1,))
        return _snapshot(db, key)
