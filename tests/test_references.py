"""Local reference import, privacy bounds, and optional LibreDWG handling."""
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import ezdxf
from libredwg_tools import locate
import references


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def sample(name, ext):
    return (EXAMPLES / name / (name + ext)).read_bytes()


def encoded(doc):
    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode()


class ReferenceTests(unittest.TestCase):
    def test_dxf_stats_dont_include_annotation_text(self):
        data = references.summarize(sample("MP-120", ".dxf"), ".DXF")
        self.assertEqual(data["format"], "DXF")
        self.assertEqual(data["entities"], 267)
        self.assertEqual(data["dimensions"], 8)
        self.assertEqual(data["layer_count"], 11)
        self.assertEqual(data["unit"], "mm")
        self.assertEqual(data["dim_text_height"], 3.5)
        dim = next(row for row in data["layers"] if row["name"] == "DIM")
        self.assertEqual(dim, {"name": "DIM", "aci": 150, "lineweight_mm": .25,
                               "entities": 8, "dimensions": 8})
        self.assertNotIn("MP-120", json.dumps(data, allow_nan=False))

    @unittest.skipUnless(locate("dwg2dxf"), "Optional DWG importer not installed")
    def test_dwg_import_matches_dxf(self):
        for name in ("CB-240", "MP-120"):
            with self.subTest(name=name):
                dwg = references.summarize(sample(name, ".dwg"), ".dwg")
                dxf = references.summarize(sample(name, ".dxf"), ".dxf")
                self.assertEqual(dwg.pop("format"), "DWG")
                self.assertEqual(dxf.pop("format"), "DXF")
                self.assertEqual(dwg, dxf)
                self.assertEqual(dwg["dim_text_height"], 3.5)

    def test_layer_limit_and_privacy(self):
        doc = ezdxf.new("R2010", units=ezdxf.units.IN)
        for i in range(30):
            name = f"Detail {i}"
            doc.layers.add(name)
            doc.modelspace().add_text("CONFIDENTIAL", dxfattribs={"layer": name})
        doc.layout().add_mtext("PRIVATE", dxfattribs={"layer": "detail 1"})
        doc.blocks.new("TITLE_BLOCK_PRIVATE").add_text("SECRET")
        doc.modelspace().add_blockref("TITLE_BLOCK_PRIVATE", (0, 0),
                                      dxfattribs={"layer": "DETAIL 1"})
        data = references.summarize(encoded(doc), ".dxf")
        self.assertEqual(data["entities"], 32)
        self.assertEqual(data["dimensions"], 0)
        self.assertIsNone(data["dim_text_height"])
        self.assertEqual(data["layer_count"], 30)
        self.assertEqual(data["unit"], "in")
        self.assertEqual(len(data["layers"]), 24)
        self.assertEqual(data["layers"][0]["name"], "Detail 1")
        self.assertEqual(data["layers"][0]["entities"], 3)
        self.assertNotRegex(json.dumps(data), "PRIVATE|SECRET|CONFIDENTIAL")

    def test_override_height_per_dimension(self):
        doc = ezdxf.new("R2010")
        doc.dimstyles.get("Standard").dxf.dimtxt = 2.5
        for i, h in enumerate((3.5, 3.5, 5)):
            doc.modelspace().add_linear_dim(base=(0, 30 + i * 10), p1=(0, 0),
                                            p2=(20, 0), override={"dimtxt": h}).render()
        data = references.summarize(encoded(doc), ".dxf")
        self.assertEqual(data["dim_text_height"], 3.5)
        self.assertEqual(data["dimensions"], 3)

    def test_bad_reference(self):
        for payload, ext, why in [(b"", ".dxf", "非空"), (b"bad", ".dwg", "檔頭"),
                                  (b"bad", ".step", "DWG 或 DXF"),
                                  (b"not dxf", ".dxf", "無法讀取"),
                                  (encoded(ezdxf.new()), ".dxf", "沒有可統計")]:
            with self.subTest(ext=ext, why=why), self.assertRaisesRegex(ValueError, why):
                references.summarize(payload, ext)
        with patch.object(references, "MAX_INPUT", 10), self.assertRaisesRegex(ValueError, "40 MiB"):
            references.summarize(b"x" * 11, ".dxf")

    def test_missing_converter(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LIBREDWG_BIN=folder):
            with self.assertRaisesRegex(ValueError, "dwg2dxf"):
                references.summarize(sample("MP-120", ".dwg"), ".dwg")

    def test_timeout_filters_credentials_and_removes_temporary_file(self):
        with patch.dict(os.environ, OPENAI_API_KEY="not-a-real-secret"), patch.object(
                references.subprocess, "run", side_effect=subprocess.TimeoutExpired("cad", 1)) as run:
            with self.assertRaisesRegex(ValueError, "逾時"):
                references.summarize(sample("MP-120", ".dxf"), ".dxf")
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
        self.assertFalse(run.call_args.kwargs["cwd"].exists())


if __name__ == "__main__":
    unittest.main()
