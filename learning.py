"""A local, reversible record of engineer-approved styles and review notes."""
from collections import Counter
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import sys

import standards
import engineering

FAMILIES = ("plate", "block", "shaft", "flange", "other")
DEFAULT = {"height": 3.5, "aci": 150}
LABELS = dict(zip(FAMILIES, ("板件", "塊件", "軸件", "法蘭", "其他")))


def case_text(family, stats):
    """Only accept validated counts. Never store raw file metadata or model prompts."""
    if not isinstance(stats, dict):
        raise ValueError("請先完成零件分析。")
    counts = [stats.get(key) for key in ("holes", "through", "blind", "other")]
    if any(type(n) is not int or not 0 <= n <= 10**7 for n in counts):
        raise ValueError("請確認孔位及孔段統計。")
    text = (f"第三角法 {LABELS[family]}，孔位 {counts[0]} 個，通孔段 {counts[1]}，"
            f"盲孔段 {counts[2]}，其他孔段 {counts[3]}。")
    layers, dims = stats.get("layers"), stats.get("dimensions")
    if all(type(n) is int and 0 <= n <= 10**7 for n in (layers, dims)):
        text += f"參考圖含 {layers} 個使用中的圖層和 {dims} 個原生尺寸。"
    return text


def data_root():
    """Per-user storage shared by the local library and PDM account scopes."""
    override = os.getenv("STEPDRAFT_DATA")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA")
        local = Path(base) if base else Path.home() / "AppData" / "Local"
        return local / "StepDraft"
    return Path.home() / "Library" / "Application Support" / "StepDraft"


@contextmanager
def database(directory=None):
    directory = Path(directory or data_root()).expanduser().resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "examples.sqlite3"
    conn = sqlite3.connect(path, timeout=4)
    try:
        # Windows uses the local user profile ACL, chmod only toggles read-only.
        if sys.platform != "win32":
            path.chmod(0o600)
        conn.row_factory = sqlite3.Row
        with conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS examples(
                id INTEGER PRIMARY KEY AUTOINCREMENT, family TEXT NOT NULL,
                height REAL, aci INTEGER, note TEXT NOT NULL, example TEXT NOT NULL DEFAULT '')""")
            if "example" not in {row[1] for row in conn.execute("PRAGMA table_info(examples)")}:
                conn.execute("ALTER TABLE examples ADD COLUMN example TEXT NOT NULL DEFAULT ''")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS pdm_approved(
                part TEXT PRIMARY KEY, release_key TEXT NOT NULL, content_id TEXT UNIQUE NOT NULL,
                example_id INTEGER NOT NULL UNIQUE REFERENCES examples(id) ON DELETE CASCADE,
                payload TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS conventions(
                example_id INTEGER PRIMARY KEY REFERENCES examples(id) ON DELETE CASCADE,
                source TEXT NOT NULL, rules TEXT NOT NULL)""")
            engineering.schema(conn)
            yield conn
    finally:
        conn.close()


def family_name(family):
    if family not in FAMILIES:
        raise ValueError("請先載入有效的單一零件。")
    return family


def update(action, data, directory=None):
    family = family_name(data.get("family"))
    with database(directory) as conn:
        if action == "save":
            note = data.get("note", "")
            height, aci = data.get("height"), data.get("aci")
            if not isinstance(note, str) or len(note) > 600:
                raise ValueError("請將複核筆記縮短至 600 字以內。")
            if aci is not None or height is not None:
                if type(aci) is not int or not 1 <= aci <= 255 or height not in (2.5, 3.5):
                    raise ValueError("請確認尺寸圖層色號 1–255 與字高 2.5 或 3.5 mm。")
            elif not note.strip():
                raise ValueError("請先填寫複核筆記或選擇尺寸樣式。")
            example = case_text(family, data.get("stats"))
            conn.execute("INSERT INTO examples(family,height,aci,note,example) VALUES (?,?,?,?,?)",
                         (family, height, aci, note.strip(), example))
        elif action == "remove":
            row_id = data.get("id")
            if type(row_id) is not int or not 0 < row_id < 2**63:
                raise ValueError("無效的範例編號。")
            if conn.execute("DELETE FROM examples WHERE id=? AND family=?", (row_id, family)).rowcount != 1:
                raise ValueError("此範例已移除，請重開學習面板。")
        elif action != "list":
            raise ValueError("無效的操作。")
        rows = [dict(r) for r in conn.execute(
            """SELECT id, height, aci, note, example, source, rules FROM examples
               LEFT JOIN conventions ON example_id=id WHERE family=? ORDER BY id DESC""", (family,))]
    rules = standards.consensus(r["rules"] for r in rows if r["rules"])
    for r in rows:
        del r["rules"]
    # One vote per explicitly approved pair. First seen wins a tie (newest first).
    votes = Counter((r["height"], r["aci"]) for r in rows if r["aci"] is not None)
    pair, count = votes.most_common(1)[0] if votes else ((DEFAULT["height"], DEFAULT["aci"]), 0)
    if "DIM" in rules["layers"]:
        rules["layers"]["DIM"]["aci"] = pair[1]
    return dict(family=family, records=rows, style=dict(height=pair[0], aci=pair[1]), rules=rules,
                votes=count, total=votes.total())


def overview(directory=None):
    result = []
    for family in FAMILIES:
        item = update("list", {"family": family}, directory)
        records = item.pop("records")
        item["sources"] = dict(Counter(r["source"] or "manual" for r in records if r["aci"] is not None))
        item["engineering"] = engineering.overview(directory, family)
        result.append(item)
    return {"profiles": result}


def profile(family):
    return update("list", {"family": family})["style"]
