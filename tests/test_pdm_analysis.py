"""Pair analysis, ambiguous dimensions and privacy at the PDM boundary."""
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import ezdxf

from libredwg_tools import locate
import pdm_analysis


ROOT = Path(__file__).resolve().parents[1] / "examples"
MP = (ROOT / "MP-120.step").read_bytes()
CB = (ROOT / "CB-240.step").read_bytes()


def drawing(name, ext=".dxf"):
    return (ROOT / name / (name + ext)).read_bytes()


def analyze_synthetic(doc):
    """Reuse fixed geometry statistics to exercise the real DXF worker."""
    stream = io.StringIO()
    doc.write(stream)
    stub = {"family": "plate", "size": [120, 80, 16], "features": {},
            "stats": {"through": 0, "blind": 0, "holes": 0, "other": 0}}
    with patch.object(pdm_analysis, "_inspect_step", return_value=stub):
        return pdm_analysis.prepare(MP, stream.getvalue().encode(), ".dxf")


def dimension(layout, length, *, height=2.5, layer="0", text="<>", factor=1.0):
    layout.add_linear_dim((0, 40), (0, 0), (length, 0), text=text,
                          override={"dimtxt": height, "dimlfac": factor},
                          dxfattribs={"layer": layer}).render()


class PairAnalysisTests(unittest.TestCase):
    def test_single_solid_and_extracted_profile(self):
        data = pdm_analysis.prepare(MP, drawing("MP-120"), ".DXF")
        self.assertEqual(set(data), {"family", "size", "features", "stats", "reference",
                                     "warnings", "matched_extents", "suggested"})
        self.assertEqual(data["family"], "plate")
        self.assertEqual(data["size"], [120, 80, 16])
        self.assertEqual(set(data["features"]), {"thickness", "elongation", "fill", "flat",
                                                "rim", "length_diameter"})
        self.assertEqual(data["features"]["thickness"], .2)
        self.assertEqual(data["stats"], {"holes": 7, "through": 5, "blind": 2, "other": 0,
                                         "layers": 11, "dimensions": 8})
        self.assertEqual(data["reference"], {"unit": "mm", "layer_count": 11, "dimensions": 8,
                                             "format": "DXF", "aci": 150, "dim_text_height": 3.5})
        self.assertEqual(data["suggested"], {"height": 3.5, "aci": 150})
        self.assertEqual(data["matched_extents"], 3)
        self.assertIn("版次", "".join(data["warnings"]))
        self.assertNotRegex(json.dumps(data, allow_nan=False), "MP-120|PROFILE|CENTER|/tmp")

    def test_counterbore_positions_and_scaled_annotation(self):
        ext = ".dwg" if locate("dwg2dxf") else ".dxf"
        data = pdm_analysis.prepare(CB, drawing("CB-240", ext), ext)
        self.assertEqual(data["matched_extents"], 3)
        self.assertEqual(data["size"], [240, 160, 32])
        self.assertEqual(data["stats"], {"holes": 4, "through": 0, "blind": 0, "other": 8,
                                         "dimensions": 6, "layers": 11})
        self.assertEqual(data["suggested"], {"height": 3.5, "aci": 150})

    def test_cross_pair_without_matching_dimensions(self):
        data = pdm_analysis.prepare(MP, drawing("CB-240"), ".dxf")
        self.assertEqual(data["matched_extents"], 0)
        self.assertIn("版本", "".join(data["warnings"]))

    def test_paper_space_overrides_and_dimlfac_excluded(self):
        doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        doc.layers.add("PRIVATE_LAYER", color=170)
        dimension(doc.modelspace(), 120, layer="PRIVATE_LAYER", text="PRIVATE_LABEL")
        dimension(doc.modelspace(), 16, layer="PRIVATE_LAYER", factor=2)
        dimension(doc.layout(), 80, layer="PRIVATE_LAYER")
        data = analyze_synthetic(doc)
        self.assertIsNone(data["matched_extents"])
        self.assertEqual(data["suggested"], {"height": 2.5, "aci": 170})
        self.assertNotIn("PRIVATE", json.dumps(data))
        for reason in ("配置空間", "覆寫", "DIMLFAC"):
            self.assertIn(reason, "".join(data["warnings"]))

    def test_one_to_one_and_tolerance(self):
        self.assertEqual(pdm_analysis._matches([10, 10, 10], [10]), 1)
        self.assertEqual(pdm_analysis._matches([120, 80, 16], [120.05, 79.95, 16.051]), 2)
        self.assertEqual(pdm_analysis._matches([10, 10.04, 10.09], [10, 10.01, 10.06]), 3)

    def test_only_supported_styles_and_units(self):
        doc = ezdxf.new("R2010", units=ezdxf.units.IN)
        dimension(doc.modelspace(), 120)
        data = analyze_synthetic(doc)
        self.assertIsNone(data["matched_extents"])
        self.assertIsNone(data["suggested"])
        doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        dimension(doc.modelspace(), 120, height=5)
        self.assertIsNone(analyze_synthetic(doc)["suggested"])
        doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        doc.modelspace().add_text("120")
        data = analyze_synthetic(doc)
        self.assertIsNone(data["matched_extents"])
        self.assertIsNone(data["suggested"])
        self.assertIsNone(data["reference"]["aci"])

    def test_majority_color_includes_layers_outside_display_limit(self):
        doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        for i in range(25):
            doc.layers.add(f"Other{i}")
            for _ in range(3):
                doc.modelspace().add_text("SECRET", dxfattribs={"layer": f"Other{i}"})
        for layer, color in (("A", 10), ("B", 20)):
            doc.layers.add(layer, color=color)
            dimension(doc.modelspace(), 120, layer=layer)
        data = analyze_synthetic(doc)
        self.assertIsNone(data["reference"]["aci"])
        self.assertIsNone(data["suggested"])
        dimension(doc.modelspace(), 80, layer="B")
        self.assertEqual(analyze_synthetic(doc)["suggested"], {"height": 2.5, "aci": 20})

    def test_invalid_inputs_cleanup_and_sanitization(self):
        with self.assertRaisesRegex(ValueError, "檔頭"):
            pdm_analysis.prepare(b"SECRET", b"fake", ".dwg")
        with patch.dict(os.environ, OPENAI_API_KEY="secret"), patch.object(
                pdm_analysis.subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 90)) as run:
            with self.assertRaisesRegex(ValueError, "逾時"):
                pdm_analysis.prepare(MP, b"fake", ".dwg")
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])
        self.assertFalse(run.call_args.kwargs["cwd"].exists())


if __name__ == "__main__":
    unittest.main()
