"""Pair a browser-selected directory without opening client-supplied paths."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import re
import secrets
import unicodedata

from pdm import MAX_BYTES, digest, store
import learning
import pdm_analysis

FORMATS = {"step", "stp", "dwg", "dxf"}
REV = re.compile(r"^(.+?)[_ .-]+rev[._ -]*([a-z0-9]+)$", re.I)


@dataclass
class Candidate:
    path: str
    size: int
    ext: str
    revision: str
    index: int


@dataclass
class FolderPair:
    model: Candidate
    drawing: Candidate
    part: str
    release: str = ""
    content_id: str = ""
    analysis: dict | None = None


def _groups(files):
    if not isinstance(files, list) or len(files) > 10000:
        raise ValueError("每次最多掃描 10,000 個 CAD 檔，請改選子資料夾。")
    groups = defaultdict(lambda: ([], []))
    for index, item in enumerate(files):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or type(item.get("size")) != int:
            raise ValueError("無效的檔案清單。")
        path = unicodedata.normalize("NFC", item["path"])
        parts = path.split("/")
        if (len(path) > 1024 or not path.isprintable() or "\\" in path or ":" in path
                or any(p in ("", ".", "..") for p in parts)):
            raise ValueError("請選擇有效的相對檔名。")
        if any(p.startswith((".", "~", "$")) for p in parts):
            continue
        stem, _, ext = parts.pop().rpartition(".")
        ext = ext.lower()
        if not stem or ext not in FORMATS:
            continue
        model = ext in ("step", "stp")
        stem = re.sub(r"[_ .-]+" + ("3D" if model else "2D") + "$", "", stem, flags=re.I)
        match = REV.fullmatch(stem)
        base, rev = match.groups() if match else (stem, "")
        if len(parts) > 1 and parts[-1].lower() in FORMATS | {"2d", "3d"}:
            parts.pop()
        project = "/".join(parts)
        groups[project, base.casefold()][0 if model else 1].append(
            Candidate(path, item["size"], "." + ext, rev.upper(), index))
    return groups


class Folder:
    """One transient scan per local session. Keep no raw CAD between calls."""
    def __init__(self):
        self.pairs = {}

    def scan(self, files):
        self.pairs.clear()
        rows = []
        for (project, base), (models, drawings) in _groups(files).items():
            key = secrets.token_hex(12)
            reason = ""
            revisions = sorted({c.revision for c in models + drawings if c.revision})
            if len(models) > 1 or len(drawings) > 1:
                reason = "有多個同圖號候選，請分開版本或移除多餘副本後重選。"
            elif not models or not drawings:
                reason = "缺少 STEP / STP" if not models else "缺少 DWG / DXF"
            elif models[0].revision != drawings[0].revision:
                reason = "版次不同或單邊未註明版次。"
            elif any(not 0 < c.size <= MAX_BYTES for c in models + drawings):
                reason = "檔案為空或超過 40 MiB。"
            else:
                self.pairs[key] = FolderPair(models[0], drawings[0], digest("folder", project, base))
            rows.append(dict(id=key, project=project, base=base.upper(), revision=" / ".join(revisions),
                             model="、".join(c.path for c in models), drawing="、".join(c.path for c in drawings),
                             indices=[] if reason else [models[0].index, drawings[0].index],
                             saved=False, older=False, reason=reason, can_model=not reason))
        return {"rows": sorted(rows, key=lambda r: (bool(r["reason"]), r["project"], r["base"]))}

    def run(self, action, data, payload=None):
        if action == "scan":
            return self.scan(data.get("files"))
        key = data.get("id")
        pair = self.pairs.get(key) if isinstance(key, str) else None
        if not pair:
            raise ValueError("配對已失效，請重新選擇資料夾。")
        if action == "approve":
            if not pair.analysis or data.get("snapshot") != pair.release:
                raise ValueError("請重新核對分析結果。")
            return store(pair, data, None, "folder")
        if action != "analyze":
            raise ValueError("無效的資料夾操作。")
        pair.analysis = None
        if not payload or len(payload) != pair.model.size + pair.drawing.size:
            raise ValueError("檔案大小已有變動，請重新選取資料夾。")
        step, drawing = payload[:pair.model.size], payload[pair.model.size:]
        pair.content_id = digest(sha256(step).hexdigest(), sha256(drawing).hexdigest())
        pair.release = digest(pair.part, pair.model.revision, pair.content_id)
        pair.analysis = pdm_analysis.prepare(step, drawing, pair.drawing.ext, include_rules=True)
        with learning.database() as db:
            row = db.execute("SELECT release_key FROM pdm_approved WHERE part=?", (pair.part,)).fetchone()
            saved = db.execute("SELECT 1 FROM pdm_approved WHERE content_id=?", (pair.content_id,)).fetchone()
        return dict(pair.analysis, snapshot=pair.release, saved=bool(saved),
                    older=bool(row and row[0] != pair.release))
