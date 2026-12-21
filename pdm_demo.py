"""A tiny cp-pdm-shaped catalogue using only bundled public test parts."""
from copy import deepcopy
from pathlib import Path
from hashlib import sha256

ROOT=Path(__file__).resolve().parent/"examples"


class DemoClient:
    origin="demo://stepdraft"

    def __init__(self):
        self.files={}
        self.rows={}
        for number,base,part,rev3,rev2 in (
            (1,"MP-120","MP-120","01","01"),
            (3,"CB-240","CB-240","02","02"),
            (5,"DEMO-REV","MP-120","03","02"),
            (7,"DEMO-3D","CB-240","01",None)):
            for i,ext,kind,rev in ((number,".step","model_3d",rev3),(number+1,".dxf","drawing_2d",rev2)):
                if rev is None:
                    continue
                self.files[i]=ROOT/(part+ext) if ext==".step" else ROOT/part/(part+ext)
                raw=self.files[i].read_bytes()
                version=dict(id=i+100,full_number=base+rev,revision=rev,filename=base+ext,
                             released_at="2026-01-01T09:00:00Z",watermark_state="released",
                             size=len(raw),sha256=sha256(raw).hexdigest(),renditions=[])
                self.rows[i]=dict(id=i,base_number=base,doc_type=kind,state="released",
                                  project=self.projects()[0],latest_released_version=version,
                                  latest_version=version)
        # Make one fresh unpublished draft to check that the release is still used.
        self.rows[1].update(state="in_work",revision="02",
                            latest_version=dict(id=501,revision="02",released_at=None,filename="draft.step"))

    def projects(self):
        return [dict(id=1,code="DEMO",name="試驗板件")]

    def me(self):
        return dict(id=1,role="engineer",is_active=True)

    def documents(self,kind,project_id,q):
        return (deepcopy(doc) for doc in self.rows.values() if doc["doc_type"]==kind
                and project_id in (1,None) and q.casefold() in doc["base_number"].casefold())

    def document(self,doc_id):
        return deepcopy(self.rows[doc_id])

    def download(self,doc_id,version,*,rendition=False):
        raw=self.files[doc_id].read_bytes()
        if rendition or sha256(raw).hexdigest()!=version["sha256"]:
            raise ValueError("範例內容與掃描時不符。")
        return raw
