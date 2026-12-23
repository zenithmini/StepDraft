"""Geometric correspondence, review boundaries, local kNN and CAD placement."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

from correspondence import geometry, match
from dimensioning import Neighbors, candidates
from model import analyze, read_solid
from sheet import make_sheet
from convert import convert
import engineering
import learning
import pdm
from pdm_demo import DemoClient

ROOT = Path(__file__).resolve().parents[1] / "examples"


def reference(name):
    return ezdxf.readfile(ROOT / name / (name+".dxf"))


class Correspondence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shape, cls.report = analyze(read_solid(ROOT / "MP-120.step"))
        cls.geometry = geometry(cls.shape, cls.report)

    def test_translation_same_value_different_axis_and_radius(self):
        doc = reference("MP-120")
        for e in doc.modelspace():
            e.translate(26.25, -87.125, 0)
        result = match(doc, self.geometry)
        self.assertEqual(set(result["views"]), {"front", "top", "right"})
        self.assertEqual(result["unmatched"], 0)
        dims = result["items"]
        self.assertEqual([(r["axis"], r["holes"]) for r in dims if r["value"] == 12],
                         [("X", ["H01"]), ("Y", ["H02"])])
        self.assertEqual((dims[-1]["kind"], dims[-1]["value"]), ("radius", 8))
        self.assertEqual(dims[0]["gap"], 14)

    def test_wrong_witness_and_overrides_are_not_examples(self):
        doc = reference("MP-120")
        dims = doc.modelspace().query("DIMENSION")
        dims[3].dxf.defpoint2 += (0, 1, 0)  # unchanged X measurement, no longer a hole centre
        dims[1].dxf.text = "SECRET"
        override = dims[2].override()
        override["dimlfac"] = 2
        override.commit()
        result = match(doc, self.geometry)
        self.assertEqual(result["unmatched"], 3)
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertEqual([r["number"] for r in result["items"]], [1, 5, 6, 7, 8])
        doc.units = 1
        self.assertFalse(match(doc, self.geometry)["items"])

    def test_wrong_part_and_duplicate_projection(self):
        self.assertFalse(match(reference("CB-240"), self.geometry)["items"])
        doc = reference("MP-120")
        msp = doc.modelspace()
        for entity in list(msp.query('*[layer=="PROFILE"]')):
            msp.add_entity(entity.copy().translate(500, 0, 0))
        self.assertFalse(match(doc, self.geometry)["views"])

    def test_native_tolerance_fit_and_diameter(self):
        doc = reference("MP-120")
        space = doc.modelspace()
        dims = space.query("DIMENSION")
        style = dims[0].override()
        style.update(dict(dimtol=1, dimtp=.03, dimtm=.01))
        style.commit()
        space.add_diameter_dim(center=(54.5, 175.66), radius=4.5, angle=0, text="%%c<>H7").render()
        items = match(doc, self.geometry)["items"]
        self.assertEqual(items[0]["tolerance"], dict(origin="DIMTOL", lower=-.01, upper=.03))
        self.assertEqual(items[-1]["kind"], "diameter")
        self.assertEqual(items[-1]["holes"], ["H01"])
        self.assertEqual(items[-1]["tolerance"]["fit"], "H7")

    def test_placements_use_new_geometry_and_alternate_lanes(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = dict(self.report, name="A.step", warnings=[])
            # Place the X span on the upper side, where the overall dimension and
            # corner radius already occupy a lane. Only the requested side is learned.
            sample = match(reference("MP-120"), self.geometry)["items"][3]
            data["_training"] = [(7, dict(sample, side="top", gap=22, use=True))]
            doc = make_sheet(self.shape, data, Path(tmp)/"result.dxf")
        span = next(r for r in data["dimension_plan"] if r["kind"] == "span" and r["axis"] == "X")
        self.assertTrue(span["clear"] and span["moved"])
        self.assertNotEqual((span["side"], span["gap"]), ("top", 22))
        self.assertEqual(span["votes"], 1)
        self.assertIn(96, [round(d.get_measurement(), 4) for d in doc.modelspace().query("DIMENSION")])
        self.assertNotIn("_training", data)

    def test_added_hole_dimension_does_not_spread_to_adjacent_holes(self):
        doc = reference("MP-120")
        doc.modelspace().add_linear_dim(base=(42.5, 145.66), p1=(42.5, 163.66),
                                        p2=(74.5, 203.66)).render()
        item = match(doc, self.geometry)["items"][-1]
        self.assertEqual(item["holes"], ["H03"])
        with tempfile.TemporaryDirectory() as tmp:
            data = dict(self.report, name="test.step", warnings=[],
                        _training=[(9, dict(item, use=True))])
            generated = make_sheet(self.shape, data, Path(tmp)/"test.dxf")
        learned = [r for r in data["dimension_plan"] if r["votes"]]
        self.assertEqual([(r["value"], r["side"], r["gap"]) for r in learned], [(32, "bottom", 18)])
        actual = [round(d.get_measurement(), 3) for d in generated.modelspace().query("DIMENSION")]
        self.assertEqual(actual.count(32), 1)
        self.assertNotIn(60, actual)

    def test_nearest_independent_neighbours_and_tie(self):
        c = next(c for c in candidates(self.report, "top", []) if c["kind"] == "span")
        a, b = dict(c, use=True, side="top", gap=12), dict(c, use=False)
        self.assertFalse(Neighbors([(1, a), (2, b)]).predict(c, False)["selected"])
        farther = dict(b, vector=[v+.06 for v in b["vector"]])
        decision = Neighbors([(1, a), (1, farther), (2, farther)]).predict(c, False)
        self.assertTrue(decision["selected"])
        self.assertEqual((decision["votes"], decision["side"], decision["gap"]), (2, "top", 12))
        self.assertEqual(Neighbors([(1, a)]).predict(dict(c, view="front"), False)["votes"], 0)

    def test_review_persistence_removal_and_transfer_to_different_part(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STEPDRAFT_DATA=tmp):
            portal = pdm.Portal(DemoClient(), tmp)
            row = portal.run("scan", {"q": "CB-240"})["rows"][0]
            analysis = portal.run("analyze", row)["alignment"]
            self.assertEqual(len(analysis["items"]), 6)
            self.assertEqual(analysis["items"][0]["gap"], 14)  # DIMSCALE 2
            missing = next(i for i, c in enumerate(analysis["missing"])
                           if c["kind"] == "low" and c["axis"] == "Y" and c["value"] == 16)
            payload = dict(id=row["id"], confirmed=True, height=3.5, aci=150)
            for bad in [dict(index=-1, use=True), dict(index=0, use=False),
                        dict(index=0, use=True, datum="H99"), dict(index=0, use=True, tolerance="native"),
                        dict(index=0, use=True, tolerance=dict(lower=.5, upper=-.5)),
                        dict(index=0, use=True, tolerance=dict(lower=0, upper=float("nan")))]:
                with self.assertRaises(ValueError):
                    portal.run("approve", dict(payload, annotations=[bad]))
            self.assertFalse(portal.export()["samples"])
            choices = [dict(index=4, use=True, datum="H01", letter="A",
                            tolerance=dict(lower=-.01, upper=.02)),
                       dict(index=missing+6, use=False)]
            portal.run("approve", dict(payload, annotations=choices))
            stats = engineering.overview(tmp, "plate")
            self.assertEqual((stats["matched"], stats["omitted"]), (1, 1))
            self.assertEqual(stats["specs"][0]["datum"], "H01")
            self.assertEqual(stats["specs"][0]["lower_mm"], -.01)
            self.assertNotIn("H01", json.dumps(portal.export()))
            with learning.database() as db:
                labels = list(engineering.examples(db, "plate"))
                self.assertNotIn("witness", json.dumps(labels))
                self.assertFalse(list(engineering.examples(db, "shaft")))
            output = Path(tmp)/"result"
            data = convert(ROOT / "MP-120.step", output, use_library=True, dwg=False)
            plan = [r for r in data["dimension_plan"] if r["kind"] == "low" and r["votes"]]
            self.assertEqual({(r["axis"], r["value"], r["placed"]) for r in plan},
                             {("X", 12, True), ("Y", 12, False)})
            dims = ezdxf.readfile(output / "MP-120.dxf").modelspace().query("DIMENSION")
            self.assertEqual(sum(abs(d.get_measurement()-12)<.001 for d in dims), 1)
            self.assertFalse(any(d.override().get("dimtol") for d in dims))
            self.assertNotIn("lower_mm", json.dumps(data))
            learning.update("remove", dict(id=labels[0][0], family="plate"))
            self.assertEqual(engineering.overview(tmp, "plate"), dict(parts=0, matched=0, omitted=0, specs=[]))


class LearningCheck(unittest.TestCase):
    def test_exclude_latest_and_count_only_decisive_predictions(self):
        from dimensioning import check_latest
        row = dict(kind="low",axis="X",view="top",use=True,vector=[0.1],side="bottom",gap=10)
        old = [(12,row), (12,dict(row,axis="Y",use=False,side=None)),
               (12,dict(row,kind="overall")), (11,dict(row,kind="high")),
               (12,dict(row,kind="high",use=False,side=None))]
        latest = [(19,dict(row,gap=12)), (19,dict(row,axis="Y")),
                  (19,dict(row,kind="span",use=False,side=None)),
                  (19,dict(row,kind="overall",side="top")), (19,dict(row,kind="high")),
                  (19,dict(row,kind="radius",vector=[]))]
        self.assertIsNone(check_latest(latest))
        result=check_latest(latest+old)
        self.assertEqual(result, dict(example=19, training=2, optional=4, decisions=2, agreed=1,
                                      split=1, unknown=1, positions=4, sides=2, same_side=1,
                                      gaps=1, gap_error=2))

    def test_approved_pairs_from_different_parts_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,STEPDRAFT_DATA=tmp):
            portal=pdm.Portal(DemoClient(),tmp)
            rows=portal.run("scan",{"q":""})["rows"]
            for row in [r for r in rows if not r["reason"]]:
                result=portal.run("analyze",row)
                items=result["alignment"]["items"]
                portal.run("approve",dict(id=row["id"],confirmed=True,height=3.5,aci=150,
                    annotations=[dict(index=i,use=True) for i in range(len(items))]))
            stats=engineering.overview(tmp,"plate")
            self.assertEqual(stats["parts"],2)
            self.assertEqual(stats["validation"]["training"],1)
            self.assertGreater(stats["validation"]["sides"],0)
            learning.update("remove",dict(id=stats["validation"]["example"],family="plate"))
            self.assertIsNone(engineering.overview(tmp,"plate").get("validation"))
