"""Check the plotted extension lines as well as native DXF definition points."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cadquery as cq

from model import analyze, read_solid
from sheet import locations, make_sheet


SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "machining" / "sample.step"


def extensions(dim):
    axis = int(dim.dxf.angle == 90)
    return [e.dxf for e in dim.virtual_entities() if e.dxftype() == "LINE"
            and abs(e.dxf.start[axis]-e.dxf.end[axis]) < 1e-6]


class DimensionWitnesses(TestCase):
    def drawing(self, shape, data):
        with TemporaryDirectory() as tmp:
            data["name"] = "check.step"
            doc = make_sheet(shape, data, Path(tmp)/"check.dxf")
        return {(round(d.get_measurement(), 5), int(d.dxf.angle == 90)): d
                for d in doc.modelspace().query("DIMENSION") if d.dimtype == 0}

    def test_sample_chains_and_fillet_tangents(self):
        shape, report = analyze(read_solid(SAMPLE))
        x, y, w, h = locations(report["size"], 1)["top"]
        for layout in ("BASE", "LINES", "BALANCE"):
            with self.subTest(layout=layout):
                dims = self.drawing(shape, dict(report, _layout=layout, warnings=[]))
                for i, length in enumerate((94, 54)):
                    j = 1-i
                    span, offset = dims[length, i], dims[13, i]
                    self.assertAlmostEqual(offset.dxf.defpoint[j], span.dxf.defpoint[j])
                    self.assertTrue(offset.dxf.defpoint3.isclose(span.dxf.defpoint2))
                    self.assertAlmostEqual(span.dxf.defpoint2.x, x+(107 if i else 13))
                    self.assertAlmostEqual(span.dxf.defpoint2.y, y+13)
                    # One common extension per pair. Both bore centres remain measurable.
                    self.assertEqual(len(extensions(offset)), 1)
                    self.assertEqual(len(extensions(span)), 2)
                    for line, point in zip(extensions(span), (span.dxf.defpoint2, span.dxf.defpoint3)):
                        sign = 1 if i else -1
                        self.assertAlmostEqual(line.start[i], point[i])
                        self.assertAlmostEqual(line.start[j]-point[j], sign*(9/2+3))
                        self.assertAlmostEqual(line.end[j]-span.dxf.defpoint[j], sign*.5)
                top, left = dims[w, 0], dims[h, 1]
                self.assertAlmostEqual(extensions(top)[0].start.y, y+h-6+.5)
                self.assertAlmostEqual(extensions(left)[1].start.x, x+6-.5)
                # Only the far end must clear the outer radius arrowhead.
                self.assertGreater(extensions(top)[1].start.y, y+h+1)
                self.assertLess(extensions(top)[1].start.y, y+h+2)
                if layout == "LINES":
                    self.assertLessEqual(top.dxf.defpoint.y-(y+h), 11)

    def test_different_bores_and_approved_style_at_half_scale(self):
        blank = cq.Workplane("XY").box(240, 160, 32, centered=(False, False, False))
        for x, y, r in [(34, 40, 5), (190, 90, 11)]:
            blank = blank.cut(cq.Workplane("XY").center(x, y).circle(r).extrude(40))
        shape, data = analyze(blank.val(), "original")
        data["standards"] = {"dimensions": {"dimexo": .8, "dimexe": 1.2}}
        dims = self.drawing(shape, data)
        scale = data["plot_scale"]
        self.assertEqual(scale, .5)
        for i, length in enumerate((156, 50)):
            span = dims[length, i]
            first, second = extensions(span)
            for radius, line, point in [(5, first, span.dxf.defpoint2), (11, second, span.dxf.defpoint3)]:
                self.assertAlmostEqual(line.start.distance(point), radius+3/scale)
                self.assertAlmostEqual(abs(line.end[1-i]-span.dxf.defpoint[1-i]), 1.2/scale)
        outer = dims[240, 0]
        self.assertAlmostEqual(extensions(outer)[0].start.distance(outer.dxf.defpoint2), .8/scale)
