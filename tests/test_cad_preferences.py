"""Read native CAD back after applying local PDF dimension preferences."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from dimensioning import candidates
from model import analyze, read_solid
from sheet import make_sheet

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PREFS = dict(center="mark", gap=.5, overrun=.5, compact=True, align=True,
             separator="−", pockets=True)


class CadPreferences(TestCase):
    def draw(self, source, preferences, **options):
        if isinstance(source, str):
            shape, report = analyze(read_solid(EXAMPLES / source))
        else:
            shape, report = analyze(source.val(), "original")
        report.update(name="case.step", _preferences=preferences, **options)
        with TemporaryDirectory() as tmp:
            doc = make_sheet(shape, report, Path(tmp) / "case.dxf")
        self.assertNotIn("_preferences", report)
        return doc, report

    def test_preferences_survive_relayout_and_preserve_native_measurements(self):
        original, base = self.draw("machining/sample.step", {})
        self.assertNotIn("preference_checks", base)
        native = list(original.modelspace().query("DIMENSION"))
        rules = dict(dimensions=dict(dimexo=2, dimexe=3))
        for layout in ("BASE", "LINES"):
            with self.subTest(layout=layout):
                doc, report = self.draw("machining/sample.step", PREFS, _layout=layout, standards=rules)
                self.assertEqual(report["preference_checks"], dict(applied=sorted(PREFS), review=[]))
                self.assertEqual(rules["dimensions"], dict(dimexo=2, dimexe=3))
                dims = list(doc.modelspace().query("DIMENSION"))
                self.assertEqual([d.get_measurement() for d in native], [d.get_measurement() for d in dims])
                self.assertTrue(all(r["gap"] <= 10 for r in report["dimension_plan"] if r["placed"]))
                span, offset = dims[8:10]
                self.assertAlmostEqual(span.dxf.defpoint.y, offset.dxf.defpoint.y)
                line = next(e for e in span.virtual_entities() if e.dxftype() == "LINE")
                self.assertAlmostEqual(span.dxf.defpoint2.y - line.dxf.start.y, 7.5)
                self.assertAlmostEqual(span.dxf.defpoint.y - line.dxf.end.y, .5)
                self.assertEqual(doc.dimstyles.get("JIS-MM").dxf.dimexo, .5)

    def test_explicit_zero_offsets_and_alternate_quantity_separator(self):
        preferences = dict(center="center", gap=0, overrun=0, separator="×")
        doc, report = self.draw("machining/sample.step", preferences)
        self.assertEqual(report["preference_checks"], dict(applied=sorted(preferences), review=[]))
        dims = doc.modelspace().query("DIMENSION")
        self.assertEqual([d.dxf.text for d in dims if d.dimtype == 4], ["4×<>", "4×<>"])
        self.assertIn("4×⌀9", [r["text"] for r in report["callouts"]])
        for dim in [dims[0], dims[8]]:
            line = next(e for e in dim.virtual_entities() if e.dxftype() == "LINE")
            self.assertTrue(line.dxf.start.isclose(dim.dxf.defpoint2))
            self.assertAlmostEqual(line.dxf.end.y, dim.dxf.defpoint.y)

    def test_alignment_can_follow_an_approved_span_without_moving_it(self):
        _, part = analyze(read_solid(EXAMPLES / "MP-120.step"))
        span = next(c for c in candidates(part, "top", []) if c["kind"] == "span" and c["i"] == 0)
        learned = [(1, dict(span, use=True, side="bottom", gap=18))]
        _, report = self.draw("MP-120.step", PREFS, _training=learned)
        rows = [r for r in report["dimension_plan"] if r["placed"] and r["side"] == "bottom"]
        self.assertEqual([(r["value"], r["gap"]) for r in rows], [(96, 18), (12, 18)])
        self.assertEqual(report["preference_checks"]["review"], ["compact"])
        self.assertIn("align", report["preference_checks"]["applied"])
        self.assertNotIn("pockets", report["preference_checks"]["applied"])

    def test_retry_short_pocket_offsets_before_review_and_flag_unsafe_values(self):
        blank = cq.Workplane("XY").box(120, 80, 18, centered=(False, False, False))
        for x in (1, .2):
            with self.subTest(x=x):
                tool = cq.Workplane("XY", origin=(x, 2, 14)).box(52, 40, 6, centered=(False, False, False))
                doc, report = self.draw(blank.cut(tool), {"pockets": True})
                values = [round(d.get_measurement(), 5) for d in doc.modelspace().query("DIMENSION")]
                self.assertIn(2, values)
                self.assertEqual(x in values, x == 1)
                status = "applied" if x == 1 else "review"
                self.assertEqual(report["preference_checks"][status], ["pockets"])
                self.assertNotIn("recovered_dimensions", report)
