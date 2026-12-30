"""Confirmed face-colour rules, per-part corrections and reference import."""
import csv
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

import ezdxf
import pymupdf

import learning
import dwg
from machining import session, store
from machining.geometry import analyze
from machining.learning import classify, sheet_csv
from machining.reference import extract

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "machining"
SAMPLE = EXAMPLES / "sample.step"
VARIANT = EXAMPLES / "variant.step"
KEY = sha256(SAMPLE.read_bytes()).hexdigest()
SECOND = sha256(VARIANT.read_bytes()).hexdigest()
GROUND = dict(kind="plane", color="#F18B36", process="grind", origin="sample")
FACE = dict(id="F01", kind="plane", color="#F18B36")
RAW = dict(key=KEY, features=[FACE])
MANUAL = {"F01": dict(process="mill", note="本件例外")}


class LocalLibrary(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())

    def load(self, key=KEY):
        return store.load(key, self.directory)

    def save(self, revision, **changes):
        return store.update(KEY, dict(approved=True, revision=revision, **changes), RAW, self.directory)

    def test_scope_approval_and_removal(self):
        first = self.save(0, add=[GROUND, GROUND], edits=MANUAL)
        self.assertEqual(first, self.load(KEY.upper()))
        rule, = first["rules"]
        self.assertEqual(rule["model_key"], KEY)
        self.assertEqual(first["edits"], MANUAL)
        self.assertEqual(self.load(SECOND), dict(first, edits={}))
        second = self.save(1, add=[dict(GROUND, process="mill")])
        raw = {"features": [FACE, dict(FACE, id="F02", color_scope="part"),
                            dict(FACE, id="F03", color="#F18B37")]}
        result = classify(raw, "part.step", rules=second["rules"])["features"]
        self.assertEqual([f["source"] for f in result], ["conflict", "unknown", "unknown"])
        edited, = classify(RAW, "part.step", rules=second["rules"], edits=second["edits"])["features"]
        self.assertEqual((edited["source"], edited["process"]), ("manual", "mill"))
        self.assertNotIn("process", FACE)
        self.assertEqual(len(self.save(2, remove=[rule["id"]])["rules"]), 1)
        self.assertEqual(self.save(3, clear=True), dict(revision=4, rules=[], edits=MANUAL))
        self.assertEqual(self.save(4, edits={}), dict(revision=5, rules=[], edits={}))
        with learning.database(self.directory) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM examples").fetchone()[0], 0)

    def test_bad_payloads_and_rollback(self):
        for key in [KEY[:-1], "g"*64, None, [], True]:
            with self.assertRaises(ValueError):
                self.load(key)
        base = dict(approved=True, revision=0, add=[GROUND])
        for bad in [dict(approved=1), dict(approved="yes"), dict(revision=False), dict(clear=1),
                    dict(add=[dict(GROUND, approved=False)]), dict(add=[dict(GROUND, process="tap")]),
                    dict(add=[dict(GROUND, note=["bad"])]), dict(add=[dict(GROUND, origin="x"*91)]),
                    dict(edits={"F02": {"process": "mill"}}), dict(edits={"F01": {"process": "ream"}}),
                    dict(edits={"F01": {"process": []}}), dict(remove=[True]), dict(features=[])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                store.update(KEY, dict(base, **bad), RAW, self.directory)
        for raw in [dict(RAW, key=SECOND), dict(RAW, demo=True)]:
            with self.assertRaises(ValueError):
                store.update(KEY, base, raw, self.directory)
        saved = self.save(0, add=[GROUND])
        with self.assertRaises(ValueError):
            self.save(1, remove=[saved["rules"][0]["id"], 999], edits=MANUAL)
        self.assertEqual(saved, self.load())

    def test_two_approvals_do_not_overwrite_each_other(self):
        revision = self.load()["revision"]
        barrier = Barrier(2)

        def submit(process):
            barrier.wait(timeout=5)
            try:
                return self.save(revision, add=[dict(GROUND, process=process)])
            except store.ConflictError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, ["mill", "grind"]))
        self.assertCountEqual(results, [None, self.load()])
        self.assertEqual(self.load()["revision"], 1)


class References(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = analyze(SAMPLE)
        cls.variant = analyze(VARIANT)

    def test_pdf_candidates_wait_for_approval_before_transfer(self):
        folder = self.enterContext(TemporaryDirectory())
        candidates = extract(EXAMPLES / "reference.pdf", "reference.pdf", self.raw)
        self.assertEqual(len(candidates), 5)
        self.assertEqual(sum(r["count"] for r in candidates), 9)
        self.assertEqual(sum(len(r["evidence"]) for r in candidates), 12)
        self.assertFalse(store.load(KEY, folder)["rules"])
        store.update(KEY, dict(approved=True, revision=0, add=candidates), self.raw, folder)
        rules = store.load(SECOND, folder)["rules"]
        self.assertTrue(all(r["origin"] == "reference.pdf" and "evidence" not in r for r in rules))
        features = classify(self.variant, VARIANT.name, rules=rules)["features"]
        learned = [f for f in features if f["source"] == "learned"]
        self.assertCountEqual([f["process"] for f in learned], ["drill"]*5 + ["mill"]*2 + ["ream", "grind"])
        center, = [f for f in learned if f.get("diameter") == 28]
        self.assertEqual((center["process"], center["depth"]), ("mill", 15))
        ground, = [f for f in learned if f["process"] == "grind"]
        self.assertIn("平面度", ground["note"])
        self.assertTrue(ground["checks"])

    def test_csv_drawing_number_round_trip_and_approval(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "rules.csv"
        data = classify(self.raw, SAMPLE.name, demo=True, rules=[dict(GROUND, process="mill")])
        data["features"][0]["drawing_id"] = "H99"
        path.write_bytes(sheet_csv(data))
        with path.open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual(next(csv.DictReader(f))["drawing_id"], "H99")
        self.assertEqual(len(extract(path, path.name, self.raw)), 5)
        with self.assertRaises(ValueError):
            extract(path, path.name, self.variant)
        path.write_text("kind,color,process,origin,approved\nplane,#F18B36,mill,A,no\n"
                        "plane,#F18B36,grind,B,yes\n", encoding="utf-8")
        rule, = extract(path, path.name, self.raw)
        self.assertEqual((rule["process"], rule["origin"]), ("grind", "B"))

    def test_swatch_dxf_true_color_and_ambiguous_notes(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        pdf = folder / "swatch.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((55, 55), "平面 研磨", fontname="china-t", fontsize=12)
            page.draw_rect((36, 44, 48, 56), color=None, fill=[v/255 for v in (241, 139, 54)])
            doc.save(pdf)
        ground, = extract(pdf, pdf.name, self.raw)
        self.assertEqual((ground["color"], ground["process"]), ("#F18B36", "grind"))
        dxf = folder / "notes.dxf"
        doc = ezdxf.new("R2013")
        model = doc.modelspace()
        model.add_text("孔 鉸孔").rgb = (130, 83, 200)
        model.add_mtext("上表面 研磨")
        for note in ("孔 #2476D5 不鑽孔", "X13 Y13 Ø9 鑽孔或攻牙", "X13 Y13 Ø10 鑽孔"):
            model.add_text(note)
        doc.saveas(dxf)
        rows = extract(dxf, dxf.name, self.raw)
        self.assertCountEqual([(r["color"], r["process"]) for r in rows],
                              [("#8253C8", "ream"), ("#F18B36", "grind")])

    def test_legacy_dxf_unicode_legend(self):
        # R2000 files store CJK labels as escaped Unicode in legacy code pages.
        dxf = Path(self.enterContext(TemporaryDirectory())) / "notes.dxf"
        doc = ezdxf.new("R2000", units=4)
        doc.modelspace().add_text("平面 #F18B36 研磨", height=3).set_placement((10, 10))
        doc.modelspace().add_text("孔 #2476D5 禁止鑽孔", height=3).set_placement((10, 15))
        doc.saveas(dxf)
        row, = extract(dxf, dxf.name, self.raw)
        self.assertEqual((row["color"], row["process"], row["count"]), ("#F18B36", "grind", 1))

    @unittest.skipUnless(dwg.available(), "Requires LibreDWG")
    def test_dwg_reference_worker(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "legend.dxf"
        doc = ezdxf.new("R2000", units=4)
        doc.modelspace().add_text("平面 #F18B36 研磨", height=3).set_placement((10, 10))
        doc.saveas(path)
        src = dwg.export_dwg(path)
        row, = session.extract_file(src.read_bytes(), src.name, self.raw)
        self.assertEqual((row["color"], row["process"], row["count"]), ("#F18B36", "grind", 1))
