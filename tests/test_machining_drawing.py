"""The optional machining review must leave native drawing geometry intact."""
import json
from pathlib import Path
import tempfile
import unittest

import ezdxf
import pymupdf as pdf

from machining.drawing import APP, append_review, tag_dxf
from machining.geometry import analyze_solid, link_holes
from machining.learning import classify
from model import analyze
from render import plot
from sheet import make_sheet


SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "machining" / "sample.step"


def read_record(doc, key):
    tags = doc.rootdict[APP][key].tags
    return json.loads("".join(t.value for t in tags if t.code == 1))


class MachiningOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.base = Path(work.name) / "加工件 甲"
        solid, raw = analyze_solid(SAMPLE)
        shape, report = analyze(solid)
        report["name"] = cls.base.name + ".step"
        native = make_sheet(shape, report, cls.base.with_suffix(".dxf"))
        plot(native, report["plot_scale"], cls.base, report["layers"])
        link_holes(raw, report)
        cls.data = classify(raw, report["name"], demo=True)
        for field in ("layers", "rotations_deg", "origin_after_rotation"):
            cls.data[field] = report[field]

    def test_pdf_preserves_layered_sheet_and_includes_all_rows(self):
        path = self.base.with_suffix(".pdf")
        original = path.read_bytes()
        with pdf.open(path) as doc:
            layers = doc.get_ocgs()
            first = doc[0].get_pixmap().digest
        self.assertTrue(layers)
        append_review(path, self.data)
        self.assertTrue(path.read_bytes().startswith(original))
        with pdf.open(path) as doc:
            self.assertEqual(doc.get_ocgs(), layers)
            self.assertEqual(doc[0].get_pixmap().digest, first)
            self.assertGreaterEqual(len(doc), 3)
            self.assertEqual(len(doc[1].get_images()), 2)
            self.assertAlmostEqual(doc[1].rect.width*25.4/72, 420, places=3)
            self.assertAlmostEqual(doc[1].rect.height*25.4/72, 297, places=3)
            overview = doc[1].get_text()
            for phrase in ("建議研磨", "F01", "STEP", "旋轉後減去", "不得直接投產", "加工件 甲"):
                self.assertIn(phrase, overview)
            details = "".join(doc[i].get_text() for i in range(2, len(doc)))
            self.assertNotIn("\0", overview+details)
            for f in self.data["features"]:
                self.assertIn(f["id"], details)
                if f.get("color"):
                    self.assertIn(f["color"], details)
            for phrase in ("-Z", "粗糙度", "示範圖例", "剩餘壁厚", "Ø24", "mm²"):
                self.assertIn(phrase, details)

    def test_dxf_records_round_trip_without_moving_a_dimension(self):
        path = self.base.with_suffix(".dxf")

        def drawing(doc):
            space = doc.modelspace()
            return ([e.dxf.handle for e in space], [l.dxf.name for l in doc.layers],
                    [e.get_measurement() for e in space.query("DIMENSION")])

        before = drawing(ezdxf.readfile(path))
        self.assertEqual([round(n, 4) for n in before[-1][:3]], [120, 80, 18])
        tag_dxf(path, self.data)
        doc = ezdxf.readfile(path)
        self.assertFalse(doc.audit().has_errors)
        self.assertEqual(drawing(doc), before)
        self.assertEqual(read_record(doc, "INFO")["units"], "mm")
        hole = read_record(doc, "H01")
        self.assertEqual(hole["center"], [100, 40, 14])
        self.assertEqual(hole["drawing_id"], "H05")
        self.assertEqual(read_record(doc, "F01")["process"], "grind")
        self.assertIn("研磨", read_record(doc, "F01")["note"])
        labels = [e for e in doc.modelspace().query('TEXT[layer=="HOLE-ID"]')
                  if e.dxf.text == hole["drawing_id"]]
        self.assertTrue(labels)
        self.assertIn("feature_id=H01", [tag.value for tag in labels[0].get_xdata(APP)])

    def test_r2000_codepage_chinese_path_and_custom_layer(self):
        path = self.base.with_name("舊版 圖檔.dxf")
        doc = ezdxf.new("R2000", units=ezdxf.units.MM)
        doc.layers.add("WORK_TABLE")
        doc.modelspace().add_text("H05", dxfattribs={"layer": "WORK_TABLE"})
        doc.saveas(path)
        tag_dxf(path, dict(self.data, layers={"TABLE": {"name": "WORK_TABLE"}}))
        doc = ezdxf.readfile(path)
        self.assertEqual(doc.dxfversion, "AC1015")
        self.assertFalse(doc.audit().has_errors)
        self.assertEqual(read_record(doc, "INFO")["name"], "加工件 甲.step")
        self.assertTrue(doc.modelspace()[0].has_xdata(APP))
        self.assertIn("研磨", read_record(doc, "F01")["note"])
        self.assertNotIn("研磨".encode("utf-8"), path.read_bytes())

    def test_multiline_alerts_paginate_without_losing_end_of_note(self):
        path = self.base.with_name("多頁警示.pdf")
        with pdf.open() as doc:
            doc.new_page()
            doc.save(path)
        features = [dict(f, note="長註記" * 38 + "末段" + f["id"]) for f in self.data["features"]]
        data = dict(self.data, features=features, warnings=["全件警告範例"], meshes=[])
        append_review(path, data)
        with pdf.open(path) as doc:
            self.assertGreater(len(doc), 3)
            text = "".join(doc[i].get_text() for i in range(2, len(doc))).replace("\n", "")
        self.assertIn("全件警告範例", text)
        for f in features:
            self.assertIn("末段"+f["id"], text)
