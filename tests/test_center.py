"""End-to-end local learning from synthetic machining drawings."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

from convert import convert
import dwg
from folder_pairs import Folder, MAX_BYTES
import learning
import pdm
import standards
from pdm_demo import DemoClient
from libredwg_tools import locate

ROOT = Path(__file__).resolve().parents[1] / "examples"
MODEL = ROOT / "MP-120.step"
DXF = ROOT / "MP-120" / "MP-120.dxf"


def manifest(*paths):
    return [dict(path=p, size=1) for p in paths]


class Center(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA=str(self.tmp)))
        self.folder = Folder()

    def test_folder_scope_and_conflicts(self):
        files = manifest("P/STEP/A_rev-A_3D.STP", "P/DWG/a_revA_2D.dwg",
                         "P/B.stp", "P/B.dxf", "P/B.dwg", "P/C_revA.step", "P/C_revB.dwg",
                         "P/1/D.step", "P/2/D.dwg", "P/._A.stp", "P/.old/A.dwg", "P/test.pdf",
                         "P/E.step", "P/E.dwg")
        files[-1]["size"] = MAX_BYTES + 1
        rows = self.folder.scan(files)["rows"]
        self.assertEqual(len(rows), 6)
        self.assertEqual([r["base"] for r in rows if not r["reason"]], ["A"])
        self.assertEqual(rows[0]["indices"], [0, 1])
        reasons = {r["base"]: r["reason"] for r in rows}
        self.assertIn("多個", reasons["B"])
        self.assertIn("版次", reasons["C"])
        self.assertIn("40 MiB", reasons["E"])
        with self.assertRaises(ValueError):
            self.folder.run("analyze", rows[0], b"x")
        with self.assertRaises(ValueError):
            self.folder.scan(manifest("P/../A.dwg"))
        with self.assertRaises(ValueError):
            self.folder.run("analyze", rows[0], b"XX")
        with self.assertRaises(ValueError):
            self.folder.scan([{}] * 10001)

    def analyze(self, drawing):
        model = MODEL.read_bytes()
        files = [dict(path="專案/STEP/MP.step", size=len(model)),
                 dict(path="專案/DWG/MP" + drawing.suffix, size=drawing.stat().st_size)]
        row = self.folder.scan(files)["rows"][0]
        result = self.folder.run("analyze", row, model + drawing.read_bytes())
        return dict(id=row["id"], confirmed=True, snapshot=result["snapshot"],
                    dimensions=list(result["rules"]["dimensions"]), layers=list(result["rules"]["layers"]),
                    **result["suggested"]), result

    def test_company_rules_reach_new_drawing_and_removal(self):
        ref = ezdxf.readfile(DXF)
        visible = ref.layers.get("PROFILE")
        visible.rename("公司-外形線")
        visible.dxf.lineweight = 70
        visible.dxf.color = 2
        ref.layers.get("TEXT").rename("L-030")
        ref.layers.get("DIM").rename("公司-尺寸")
        attrs = ref.dimstyles.get("JIS-MM").dxf
        attrs.dimasz, attrs.dimdec, attrs.dimgap, attrs.dimexe = 2.5, 2, .7, 1.5
        drawing = self.tmp / "reference.dxf"
        ref.saveas(drawing)
        approval, result = self.analyze(drawing)
        self.assertEqual(result["matched_extents"], 3)
        self.assertEqual(result["rules"]["unmapped"][0]["name"], "L-030")
        self.assertFalse(learning.overview()["profiles"][0]["total"])
        for change in (dict(snapshot="stale"), dict(confirmed=False), dict(layers=["injected"]),
                       dict(assignments={"0": "PROFILE"}), dict(assignments={"1": "TEXT"})):
            with self.assertRaises(ValueError):
                self.folder.run("approve", dict(approval, **change))
        approval["assignments"] = {"0": "TEXT"}
        approval["dimensions"].remove("dimexe")
        self.folder.run("approve", approval)
        with self.assertRaises(ValueError):
            self.folder.run("approve", approval)
        output = self.tmp / "out"
        meta = convert(ROOT / "CB-240.step", output, use_library=True, dwg=False)
        doc = ezdxf.readfile(output / "CB-240.dxf")
        self.assertFalse(doc.audit().has_errors)
        self.assertEqual(doc.layers.get("公司-外形線").dxf.color, 2)
        self.assertEqual(doc.layers.get("公司-外形線").dxf.lineweight, 70)
        self.assertIn("L-030", doc.layers)
        self.assertEqual(meta["layers"]["DIM"]["name"], "公司-尺寸")
        self.assertEqual({e.dxf.layer for e in doc.modelspace().query("DIMENSION")}, {"公司-尺寸"})
        dim = doc.dimstyles.get("JIS-MM").dxf
        self.assertEqual((dim.dimasz, dim.dimdec, dim.dimgap, dim.dimexe), (2.5, 2, .7, .5))
        self.assertEqual(dim.dimscale, 2)
        self.assertIn('data-layer="PROFILE"', (output / "CB-240.svg").read_text(encoding="utf-8"))
        row = learning.update("list", {"family": "plate"})["records"][0]
        self.assertEqual(row["source"], "folder")
        learning.update("remove", dict(id=row["id"], family="plate"))
        self.assertFalse(learning.overview()["profiles"][0]["rules"]["layers"])
        with learning.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pdm_approved").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM conventions").fetchone()[0], 0)

    def test_pdm_observations_stay_local_and_deduplicate(self):
        client = DemoClient()
        portal = pdm.Portal(client, self.tmp)
        row = portal.run("scan", {"q": "MP-120"})["rows"][0]
        result = portal.run("analyze", row)
        portal.run("approve", dict(id=row["id"], confirmed=True, layers=["CENTER"], dimensions=["dimdec"],
                                   **result["suggested"]))
        profile = learning.overview()["profiles"][0]
        self.assertEqual(profile["sources"], {"pdm": 1})
        self.assertEqual(profile["rules"]["layers"]["CENTER"]["line"], "JIS-CENTER")
        self.assertNotIn("CENTER", json.dumps(portal.export()))
        _, again = self.analyze(DXF)
        self.assertTrue(again["saved"])

    @unittest.skipUnless(locate("dwg2dxf"), "LibreDWG not installed")
    def test_real_dwg_in_and_cad_out(self):
        approval, result = self.analyze(DXF.with_suffix(".dwg"))
        self.assertEqual(result["rules"]["dimensions"]["dimasz"], 3.5)
        self.assertEqual(len(result["alignment"]["items"]), 8)
        self.assertEqual(result["alignment"]["unmatched"], 0)
        self.assertEqual(result["rules"]["layers"]["PROFILE"]["weight"], 50)
        self.folder.run("approve", dict(approval, aci=6))
        meta = convert(MODEL, self.tmp / "out", use_library=True)
        self.assertEqual(meta["dwg_verified"], dwg.available())
        self.assertEqual(meta["layers"]["DIM"]["aci"], 6)

    def test_layer_names_cannot_replace_another_default_or_each_other(self):
        rules = {"layers": {"DIM": {"name": "Profile"}, "CENTER": {"name": "Foo"},
                            "TEXT": {"name": "foo"}}}
        result = standards.consensus([json.dumps(rules)])
        self.assertFalse(result["layers"])
        self.assertFalse(result["support"])
        self.assertEqual(set(result["conflicts"]), set(rules["layers"]))

    def test_competing_rules(self):
        a, b = [json.dumps({"dimensions": {"dimdec": n}}) for n in (2, 3)]
        self.assertEqual(standards.consensus([a, b])["conflicts"], ["dimdec"])
        result = standards.consensus([a, b, b])
        self.assertEqual(result["dimensions"], {"dimdec": 3})
        self.assertEqual(result["support"]["dimdec"], [2, 3])
