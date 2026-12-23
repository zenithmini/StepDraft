"""Read released, version-pinned cp-pdm document pairs. No write-back and no AI calls."""
from collections import defaultdict
from dataclasses import dataclass
from getpass import getpass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import threading

import learning
from pdm_client import Client

MAX_BYTES = 40 * 1024 * 1024
KINDS = ("model_3d", "drawing_2d")
CHANGED = "PDM 文件或版次有變動，請重新掃描與分析。"


def digest(*values):
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ident(value):
    if type(value) is not int or value <= 0:
        raise ValueError("PDM 文件識別碼不完整。")
    return value


def short(value):
    if isinstance(value, str):
        return "".join(c for c in value.strip() if c.isprintable())[:180]
    return ""


@dataclass(frozen=True)
class Document:
    """Deliberately discard user details, audit comments, credentials and storage URLs."""
    id: int
    kind: str
    project_id: int | None
    project: str
    base: str
    version: dict
    issue: str

    @property
    def ext(self):
        return Path(self.version.get("filename") or "").suffix.lower()

    @property
    def revision(self):
        return self.version.get("revision", "")

    @property
    def derived(self):
        return self.kind == "model_3d" and self.ext == ".sldprt"

    @classmethod
    def read(cls, row):
        project = row.get("project")
        pid = ident(project["id"]) if isinstance(project, dict) else None
        label = short(project.get("code")) if pid else "未分類"
        base = row.get("base_number")
        if not isinstance(base,str) or not base.strip() or base.strip()!=base:
            raise ValueError("PDM 缺少圖號主體，請檢查版本相容性。")
        kind = row.get("doc_type")
        raw = row.get("latest_released_version") or {}
        # Document.revision / latest_version may already refer to the next draft.
        v = {key:raw.get(key) for key in ("id","revision","full_number","filename","size",
                                          "sha256","released_at","watermark_state")}
        v["renditions"] = ["step"] if "step" in (raw.get("renditions") or []) else []
        tb = raw.get("titleblock") or {}
        ext = Path(v["filename"] or "").suffix.lower()
        issue = ""
        if row.get("state") not in ("released", "in_work", "in_review"):
            issue = "文件已作廢或狀態不明"
        elif not v["released_at"] or v["watermark_state"] != "released":
            issue = "沒有可驗證的發行版"
        elif not short(v["revision"]) or not short(v["full_number"]) or type(v["id"]) != int or v["id"] <= 0:
            issue = "發行版資料不完整"
        elif tb.get("stale") or tb.get("status")=="mismatch":
            issue = "請先核對 PDM 標題欄"
        elif not re.fullmatch(r"[a-fA-F0-9]{64}", v["sha256"] or ""):
            issue = "原檔缺少校驗值"
        elif kind=="model_3d" and ext==".sldasm":
            issue = "組立件須先拆成單件"
        elif kind=="model_3d" and ext==".sldprt":
            if not v["renditions"]:
                issue = "尚無 STEP 衍生檔"
        elif kind=="model_3d" and ext not in (".stp",".step"):
            issue = "需 STEP 或有 STEP 衍生檔的 SLDPRT"
        elif kind=="drawing_2d" and ext not in (".dwg",".dxf"):
            issue = "工程圖須為 DWG 或 DXF"
        elif type(v["size"]) is not int or not 0 < v["size"] <= MAX_BYTES:
            issue = "檔案為空或超過 40 MiB"
        return cls(ident(row.get("id")),kind,pid,label,base,v,issue)


@dataclass
class Pair:
    model: Document
    drawing: Document
    part: str
    release: str
    analysis: dict | None = None
    model_hash: str = ""
    content_id: str = ""

    def validate(self, client):
        for doc in (self.model, self.drawing):
            latest = Document.read(client.document(doc.id))
            if doc != latest or latest.issue:
                self.analysis = None
                raise ValueError(CHANGED)

    def read_model(self, client):
        return client.download(self.model.id, self.model.version, rendition=self.model.derived)


def pair_reason(models, drawings):
    if len(models)>1 or len(drawings)>1:
        return "同圖號有多個候選，請人工核對"
    if not models:
        return "缺少同專案 3D"
    if not drawings:
        return "缺少同專案 2D"
    m,d = models[0],drawings[0]
    if m.issue or d.issue:
        return m.issue or d.issue
    if m.revision != d.revision:
        return "發行版次不同"
    if m.version["full_number"] != d.version["full_number"]:
        return "完整發行圖號不同"
    return ""


class Portal:
    def __init__(self, client=None, directory=None):
        self.demo = client is None
        if self.demo:
            from pdm_demo import DemoClient
            client = DemoClient()
        self.client = client
        self.session = secrets.token_urlsafe(32)
        self.pairs = {}
        self.models = {}
        self.lock = threading.Lock()
        self.directory = directory
        self.temp = None
        if self.demo and directory is None:
            self.temp = tempfile.TemporaryDirectory(prefix="stepdraft-training-demo-")
            self.directory = Path(self.temp.name)
        self.account = None if self.demo else self.check_account()

    def check_account(self):
        user = self.client.me()
        if user.get("must_change_password") or not user.get("is_active"):
            raise ValueError("請先在 PDM 確認帳號可用並完成密碼變更。")
        return ident(user.get("id"))

    def info(self):
        projects = self.client.projects()
        return dict(demo=self.demo, temporary=self.demo and Path(self.directory).resolve() == learning.data_root(),
                    can_download=self.client.me()["role"] in ("admin","engineer"),
                    projects=[dict(id=ident(p["id"]), code=short(p.get("code")), name=short(p.get("name")))
                              for p in projects])

    def records(self):
        with learning.database(self.directory) as db:
            return {r["part"]:r["release_key"] for r in db.execute("SELECT part,release_key FROM pdm_approved")}

    def scan(self, data):
        self.pairs.clear()
        self.models.clear()
        pid, q = data.get("project_id"), data.get("q", "")
        if pid is not None:
            ident(pid)
        if not isinstance(q,str) or len(q)>100:
            raise ValueError("請輸入 100 字內的圖號。")
        groups = defaultdict(lambda:([],[]))
        for index, kind in enumerate(KINDS):
            for row in self.client.documents(kind,pid,q.strip()):
                doc = Document.read(row)
                if doc.kind != kind or (pid is not None and doc.project_id != pid):
                    raise ValueError(CHANGED)
                groups[doc.project_id, doc.base][index].append(doc)
        saved = self.records()
        pairs, sources, rows = {}, {}, []
        for (project,base),(models,drawings) in groups.items():
            m = models[0] if models else None
            d = drawings[0] if drawings else None
            issue = pair_reason(models,drawings)
            key = secrets.token_hex(12)
            if len(models)==1 and not m.issue:
                sources[key]=m
            same = older = False
            if not issue:
                group = digest(self.client.origin,project,base)
                release = digest(group,m.id,m.version,d.id,d.version)
                pairs[key] = Pair(m,d,group,release)
                same, older = saved.get(group)==release, group in saved and saved[group]!=release
            revisions = list(dict.fromkeys(x.revision for x in (m,d) if x and x.revision))
            rows.append(dict(id=key, base=short(base),project=(m or d).project,
                full_number=short(m.version.get("full_number")) if m else "",
                model=(short(m.version.get("filename")) + (" → STEP" if m.derived else "")) if m else "",
                drawing=short(d.version.get("filename")) if d else "",
                revision=" / ".join(revisions),reason=issue,saved=same,older=older,can_model=key in sources))
        self.pairs = pairs
        self.models = sources
        return {"rows": sorted(rows, key=lambda r:(bool(r["reason"]),r["project"],r["base"]))}

    def analyze(self, pair):
        import pdm_analysis
        pair.analysis = None
        pair.validate(self.client)
        step = pair.read_model(self.client)
        drawing = self.client.download(pair.drawing.id, pair.drawing.version)
        result = pdm_analysis.prepare(step, drawing, pair.drawing.ext, include_rules=True)
        pair.model_hash = sha256(step).hexdigest()
        pair.content_id = digest(pair.model_hash,sha256(drawing).hexdigest())
        pair.analysis = result
        key = self.records().get(pair.part)
        return dict(result, saved=key==pair.release, older=key is not None and key!=pair.release)

    def approve(self, pair, data):
        pair.validate(self.client)
        if pair.analysis and pair.model.derived and sha256(pair.read_model(self.client)).hexdigest()!=pair.model_hash:
            pair.analysis=None
            raise ValueError("STEP 衍生檔已更新，請重新分析。")
        return store(pair, data, self.directory, "pdm")

    def export(self):
        scope = {p.part:p.release for p in self.pairs.values()}
        with learning.database(self.directory) as db:
            rows=db.execute("SELECT part,release_key,payload FROM pdm_approved ORDER BY part")
            return {"samples":[json.loads(r["payload"]) for r in rows if scope.get(r["part"])==r["release_key"]]}

    def run(self, action, data):
        if not self.lock.acquire(blocking=False):
            raise ValueError("PDM 正在處理前一個要求。")
        try:
            if action=="info":
                return self.info()
            if action=="scan":
                return self.scan(data)
            if self.client.me().get("role") not in ("engineer","admin"):
                raise ValueError("PDM 帳號只有查詢權限，不能下載工程原檔。")
            if action=="export":
                return self.export()
            key=data.get("id")
            if action=="model":
                model=self.models.get(key) if isinstance(key,str) else None
                if not model or model.issue:
                    raise ValueError("沒有可用的發行模型，請重新掃描。")
                if model != Document.read(self.client.document(model.id)):
                    raise ValueError(CHANGED)
                return self.client.download(model.id, model.version, rendition=model.derived)
            pair=self.pairs.get(key) if isinstance(key,str) else None
            if not pair:
                raise ValueError("請重新掃描，並選擇同版次的可用配對。")
            if action=="analyze":
                return self.analyze(pair)
            if action=="approve":
                return self.approve(pair,data)
            raise ValueError("無效的 PDM 操作。")
        finally:
            self.lock.release()


def store(pair, data, directory, source):
    """Store only server-observed properties explicitly selected for approval."""
    result = pair.analysis
    if not result or data.get("confirmed") is not True:
        raise ValueError("請完成本機分析並核准此配對。")
    height,aci,note = data.get("height"),data.get("aci"),data.get("note","")
    if height not in (2.5,3.5) or type(aci) is not int or not 1<=aci<=255:
        raise ValueError("請核對尺寸字高與圖層色號。")
    if not isinstance(note,str) or len(note)>600:
        raise ValueError("請將筆記縮短到 600 字以內。")
    family = learning.family_name(result["family"])
    stats=result["stats"]
    # Keep private provenance separate. No drawings, full dimensions, project name,
    # document numbers, free-form notes or PDM identifiers go into the JSONL.
    sample = {"schema":"stepdraft.style.v1","group":pair.part[:24],
              "input":{"family":family,"shape":result["features"],
                       "holes":{k:stats[k] for k in ("holes","through","blind","other")}},
              "target":{"dim_text_mm":height,"dim_aci":aci},
              "evidence":{"layers":stats["layers"],"dimensions":stats["dimensions"],
                          "matched_extents":result["matched_extents"]}}
    with learning.database(directory) as db:
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("SELECT * FROM pdm_approved WHERE part=?",(pair.part,)).fetchone()
        if old and old["release_key"] == pair.release:
            raise ValueError("這組發行版已核准，不會重複計票。")
        if old:
            if data.get("replace") is not True:
                raise ValueError("請確認是否要取代同圖號前版的本機紀錄。")
            db.execute("DELETE FROM examples WHERE id=?", (old["example_id"],))
        if db.execute("SELECT 1 FROM pdm_approved WHERE content_id=?", (pair.content_id,)).fetchone():
            raise ValueError("這組 3D 和 2D 檔案的內容已核准，請確認圖號。")
        row=db.execute("INSERT INTO examples(family,height,aci,note,example) VALUES(?,?,?,?,?)",
                       (family,height,aci,note.strip(),learning.case_text(family, stats)))
        db.execute("INSERT INTO pdm_approved VALUES(?,?,?,?,?)",
                   (pair.part,pair.release,pair.content_id,row.lastrowid,
                    json.dumps(sample,ensure_ascii=False,allow_nan=False)))
        rules = result.get("rules", {})
        accepted = {}
        for section in ("dimensions", "layers"):
            observed = rules.get(section, {})
            keys = data.get(section, [])
            if not isinstance(keys, list) or any(not isinstance(k, str) or k not in observed for k in keys):
                raise ValueError("請重新核對提取的規範。")
            accepted[section] = {k: observed[k] for k in keys}
        # For custom CAD naming, the operator may assign a role to an observed
        # layer. Do not accept layer names, colours or line types from the client.
        from standards import ALIASES
        assignments = data.get("assignments", {})
        candidates = rules.get("unmapped", [])
        if not isinstance(assignments, dict):
            raise ValueError("請確認圖層對應。")
        for index, role in assignments.items():
            if (not isinstance(role, str) or role not in ALIASES or role in accepted["layers"]
                    or index not in {str(i) for i in range(len(candidates))}):
                raise ValueError("每種用途只能對應一個圖層，請核對重複的項目。")
            candidate = candidates[int(index)]
            reserved = candidate["name"].upper()
            if reserved in ALIASES and reserved != role:
                raise ValueError("圖層名稱與另一個預設圖層重複，請改選原用途或略過。")
            accepted["layers"][role] = candidate
        if "DIM" in accepted["layers"]:
            accepted["layers"]["DIM"] = dict(accepted["layers"]["DIM"], aci=aci)
        import engineering
        engineering.approve(db, row.lastrowid, result, data)
        db.execute("INSERT INTO conventions VALUES(?,?,?)", (row.lastrowid, source,
                   json.dumps(accepted, allow_nan=False)))
    return {"saved":True}


def connect():
    if not sys.stdin.isatty():
        raise ValueError("請在終端機執行 connect_pdm.bat（Windows）或 connect_pdm.command（Mac）。")
    print("CP-PDM  ·  使用文件讀取和下載權限，不會改版、簽入或回寫圖面。")
    url = input("公司 PDM 網址（https:// 開頭，直接按 Enter 可離線示範）  ").strip()
    if not url:
        portal=Portal()
        os.environ["STEPDRAFT_DATA"]=str(portal.directory)
        print("已使用隔離的示範資料。結束服務後清除。")
        return portal
    ca_file = input("公司 CA 憑證 PEM 路徑（若已信任可留空）  ").strip()
    client=Client(url,ca_file=str(Path(ca_file).expanduser()) if ca_file else None)
    print("請確認以下為公司核准的 PDM 伺服器。",client.origin)
    username=input("PDM 使用者帳號（不使用 ERP 或 AI 金鑰）  ").strip()
    if not username:
        raise ValueError("未輸入帳號，未登入。")
    client.login(username,getpass("PDM 密碼（只在此終端機輸入，輸入時隱藏）  "))
    portal=Portal(client)
    base = learning.data_root()
    scope = digest(client.origin,portal.account)[:24]
    os.environ["STEPDRAFT_DATA"]=str(base.expanduser().resolve()/("pdm-"+scope))
    portal.directory=Path(os.environ["STEPDRAFT_DATA"])
    print("已登入 PDM。此伺服器與帳號使用獨立的本機樣本庫。")
    return portal
