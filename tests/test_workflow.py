"""End-to-end STEP import, drawing checks and optional native binary export."""
from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import cadquery as cq
import ezdxf
import pymupdf
import app
from convert import convert
from model import read_solid, analyze
from dwg import available


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT/"examples"/"MP-120.step"


class WorkflowTests(unittest.TestCase):
    def test_worker_handles_chinese_names_and_spaces(self):
        # Use the UI's real subprocess and a disposable, non-ASCII data directory.
        name = "板件 甲.step"
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "製圖 學習"
            with patch.dict(os.environ, STEPDRAFT_DATA=str(library)):
                result = app.process(SAMPLE.read_bytes(), name, "auto")
            self.assertEqual(result["name"], name)
            self.assertEqual(result["hole_count"], 7)
            self.assertTrue((library / "examples.sqlite3").is_file())
            payload = result["files"]["zip"].split(",", 1)[1]
            with ZipFile(BytesIO(b64decode(payload, validate=True))) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertIn("板件_甲.dxf", bundle.namelist())
                self.assertIn("板件_甲.pdf", bundle.namelist())
                self.assertEqual(json.loads(bundle.read("板件_甲.json"))["name"], name)

    def test_step_to_drawing(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"result"
            report = convert(SAMPLE, folder)
            self.assertEqual(report["hole_count"],7)
            self.assertEqual(report["size"],[120,80,16])
            self.assertEqual(report["dwg_verified"],available())
            cuts = [(r["u"],r["v"],r["depth"]) for r in report["holes"] if r["kind"]=="BLIND"]
            self.assertEqual(cuts,[(32,40,10),(88,40,10)])
            dxf = ezdxf.readfile(folder/"MP-120.dxf")
            self.assertEqual(dxf.units,4)
            self.assertFalse(dxf.audit().has_errors)
            self.assertAlmostEqual(dxf.header["$EXTMAX"][0],410)
            space = dxf.modelspace()
            self.assertEqual(sorted(e.dxf.radius for e in space.query('CIRCLE[layer=="PROFILE"]')),
                             [3,3,4.5,4.5,4.5,4.5,16])
            self.assertEqual(len(space.query("ARC")),4)
            self.assertEqual([round(e.get_measurement(),4) for e in space.query("DIMENSION")],
                             [120,80,16,96,12,56,12,8])
            with pymupdf.open(folder/"MP-120.pdf") as pdf:
                self.assertEqual(len(pdf),1)
                page = pdf[0]
                self.assertAlmostEqual(page.rect.width*25.4/72,420,places=3)
                self.assertAlmostEqual(page.rect.height*25.4/72,297,places=3)
                # The plotted 400 mm frame verifies the scale of the content too.
                self.assertTrue(any(abs(d["rect"].width*25.4/72 - 400)<.002
                                    for d in page.get_drawings()))
            with ZipFile(folder/"MP-120.zip") as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertIn('MP-120.csv',bundle.namelist())
                self.assertIn('MP-120.svg',bundle.namelist())
                if available():
                    self.assertEqual(bundle.read('MP-120.dwg')[:6],b'AC1015')

    def test_original_and_auto(self):
        rotated = read_solid(SAMPLE).rotate((0,0,0),(1,0,0),90).translate((81,35,-17))
        a, b = [analyze(rotated,orientation)[1] for orientation in ("auto","original")]
        self.assertEqual(a["size"],[120,80,16])
        self.assertEqual(b["size"],[120,16,80])
        self.assertEqual(set(r["axis"] for r in b["holes"]),{"Y"})
        self.assertEqual(set(r["axis"] for r in a["holes"]),{"Z"})

    def test_multi_body_is_rejected(self):
        a = cq.Workplane("XY").box(1,2,3).val()
        pair = cq.Compound.makeCompound([a,a.translate((10,0,0))])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"pair.stp"
            pair.exportStep(str(p))
            with self.assertRaisesRegex(ValueError,"2 個實體"):
                read_solid(p)

    def test_bad_step_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"fake.step"
            p.write_bytes(b"not STEP")
            with self.assertRaisesRegex(ValueError,"STEP"):
                read_solid(p)
