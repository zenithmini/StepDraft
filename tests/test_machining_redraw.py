"""The local CAD worker may add measured review rows but never take cloud values."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
import ezdxf
import pymupdf

from convert import convert
from machining.redraw import apply_redraw
from model import analyze
from sheet import Sheet, locations, make_sheet


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "machining" / "sample.step"


def table(n=16):
    sheet = Sheet([220, 80, 18])
    holes = [dict(id=f"H{i:02}", axis="Z", side="both", u=10*i, v=30, diameter=3,
                  kind="THRU", depth=18) for i in range(1, n + 1)]
    report = dict(holes=holes, size=[220, 80, 18], plot_scale=sheet.scale, outer_sections=[],
                  callouts=[], layers={"TABLE": dict(name="TABLE"), "NOTE": dict(name="PART-NOTES")},
                  machining={"features": []}, dimension_plan=[])
    # Build the same origin block and hole table as an unframed export.
    sheet.hole_table(report, separator=False)
    sheet.doc.layers.get("NOTE").rename("PART-NOTES")
    return sheet.doc, report


class RedrawTests(unittest.TestCase):
    def test_model_to_layered_drawing_and_machining_appendix(self):
        plan = dict(actions=["GRIND", "DIM", "HOLE", "NOTE"], targets=["F01", "P01", "H05"])
        with TemporaryDirectory() as tmp:
            result = Path(tmp) / "result"
            data = convert(EXAMPLE, result, dwg=False, machining="demo", redraw=plan)
            self.assertNotIn("_targets", data)
            self.assertEqual(data["redraw"]["actions"], plan["actions"])
            self.assertFalse(data["redraw"]["unresolved"])
            doc = ezdxf.readfile(result / "sample.dxf")
            self.assertFalse(doc.audit().has_errors)
            self.assertIn("STEPDRAFT_MACHINING", doc.rootdict)
            space = doc.modelspace()
            self.assertEqual([round(d.get_measurement(), 5) for d in space.query("DIMENSION")],
                             [120, 80, 18, 52, 34, 40, 20, 4, 94, 13, 54, 13, 6, 6])
            notes = [t.plain_text() for t in space.query('TEXT[layer=="NOTE"]')]
            rows = data["redraw"]["rows"]
            for row in rows:
                self.assertIn(row["text"], notes)
            self.assertIn("F01 / DEMO", rows[0]["text"])
            self.assertIn("X34 Y20   52 × 40  DEPTH 4 R6", rows[1]["text"])
            self.assertIn("H05  +Z  X100 Y40  Ø6 DEPTH 8", rows[2]["text"])
            # Original STEP hole H02 is drawing H03. The drawing uses the latter.
            self.assertIn("H03   Verify fit and reaming depth", notes)
            with pymupdf.open(result / "sample.pdf") as pdf:
                self.assertEqual(len(pdf), 3)
                self.assertEqual(len(pdf.get_ocgs()), 11)
                self.assertIn("F01", pdf[1].get_text())

    def test_recover_short_native_offsets_without_moving_placed_dimensions(self):
        blank = cq.Workplane("XY").box(120, 80, 18, centered=(False, False, False))
        cutter = cq.Workplane("XY", origin=(1, 2, 14)).box(52, 40, 6, centered=(False, False, False))
        shape, report = analyze(blank.cut(cutter).val(), "original")
        report["name"] = "short.step"
        after = dict(report, warnings=[], _recover_pockets=True)
        with TemporaryDirectory() as tmp:
            baseline = make_sheet(shape, report, Path(tmp) / "before.dxf")
            redraw = make_sheet(shape, after, Path(tmp) / "after.dxf")
        self.assertEqual(len(after["recovered_dimensions"]), 2)
        self.assertNotIn("_recover_pockets", after)
        self.assertEqual(report["layout_options"], after["layout_options"])
        self.assertEqual([c["value"] for c in report["dimension_plan"] if not c["placed"]], [1, 2])
        self.assertTrue(all(c["placed"] and c["clear"] for c in after["dimension_plan"]))
        original = list(baseline.modelspace().query("DIMENSION"))
        result = list(redraw.modelspace().query("DIMENSION"))
        self.assertEqual(len(result), len(original) + 2)
        for a, b in zip(original, result):
            for key in ("defpoint", "defpoint2", "defpoint3", "text_midpoint", "text"):
                self.assertEqual(a.dxf.get(key), b.dxf.get(key))
        views = locations(after["size"], after["plot_scale"])
        for d, view, offset in zip(result[-2:], ("front", "right"), (1, 2)):
            x, y, _, h = views[view]
            self.assertEqual(d.dxf.text, "<>")
            self.assertAlmostEqual(d.get_measurement(), offset)
            self.assertAlmostEqual(d.dxf.defpoint2.x, x)
            self.assertAlmostEqual(d.dxf.defpoint3.x, x + offset)
            self.assertAlmostEqual(d.dxf.defpoint2.y, y + h)
            self.assertAlmostEqual(d.dxf.defpoint3.y, y + h)
            self.assertLess(d.dxf.text_midpoint.x, x)
            self.assertGreater(d.dxf.text_midpoint.y, y + h)
        changes = apply_redraw(redraw, after, ["DIM"])["changes"]
        self.assertEqual(sum("原生尺寸" in item for item in changes), 2)

    def test_dense_table_keeps_rows_and_prioritises_omitted_values(self):
        doc, report = table()
        scale = report["plot_scale"]
        self.assertEqual(scale, .5)
        report["pockets"] = [dict(xmin=x, ymin=2, width=34, length=14, depth=5, radius=0)
                             for x in (3, 50)]
        report["dimension_plan"] = [dict(kind="pocket_offset", placed=False)]
        targets = ["P02", "H16", "F99", "arbitrary text"]
        actions = ["HOLE", "DIM", "NOTE", "GRIND"]
        result = apply_redraw(doc, report, actions, targets=targets)
        self.assertEqual([r["kind"] for r in result["rows"]], actions)
        self.assertIn("H16  Z  X160 Y30  Ø3 THRU", result["rows"][0]["text"])
        self.assertIn("P02  X50 Y2", result["rows"][1]["text"])
        self.assertIn("Not assigned", result["rows"][-1]["text"])
        self.assertTrue(any("原生尺寸" in s for s in result["unresolved"]))
        self.assertTrue(any("空間有限" in s for s in result["unresolved"]))
        self.assertNotIn("arbitrary text", str(result))
        self.assertNotIn("F99", str(result))
        levels = set()
        fixed = {}
        for text in doc.modelspace().query("TEXT"):
            value = text.plain_text()
            y = text.get_placement()[1].y * scale
            if value.startswith("H") and value[1:].isdigit():
                fixed[value] = round(y, 5)
            if text.dxf.layer == "PART-NOTES" and y > 67:
                self.assertLess(y, 95)
            if 67 < y <= 119:
                levels.add(round(y, 5))
        self.assertEqual(fixed, {f"H{i+1:02}": round(251-i*9.4, 5) for i in range(14)})
        levels = sorted(levels)
        self.assertTrue(all(b-a > 5.2 for a, b in zip(levels, levels[1:])))

    def test_no_holes_and_rejected_untrusted_actions(self):
        doc, report = table(0)
        count = len(doc.modelspace())
        for invalid in ([], ["REMOVE"], ["NOTE", "NOTE"], ["DIM", "X10"]):
            with self.assertRaises(ValueError):
                apply_redraw(doc, report, invalid)
            self.assertEqual(count, len(doc.modelspace()))
        report["machining"]["features"] = [dict(kind="plane", id="F01", process="unknown",
                                                  note="Do not insert into CAD")]
        result = apply_redraw(doc, report, ["HOLE", "NOTE", "DIM", "GRIND"])
        self.assertIn("X220  Y80  Z18", str(result))
        self.assertNotIn("Do not insert", str(result))
        self.assertTrue(result["unresolved"])
