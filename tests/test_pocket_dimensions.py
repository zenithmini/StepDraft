"""Check model-space witness points and paper-space placement after DXF reload."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ezdxf import bbox

from model import analyze, read_solid
from sheet import locations, make_sheet


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "machining"


class PocketDimensions(unittest.TestCase):
    def test_annotated_views_and_quantity_marks(self):
        cases = [("sample", 1, 34, 20, 4), ("variant", .5, 44, 25, 5)]
        for name, scale, x, y, depth in cases:
            with self.subTest(name=name), TemporaryDirectory() as folder:
                shape, data = analyze(read_solid(EXAMPLES / (name+".step")))
                data["name"] = name+".step"
                doc = make_sheet(shape, data, Path(folder) / "test.dxf")
                self.assertEqual(data["plot_scale"], scale)
                self.assertEqual(data["pockets"][0]["depth"], depth)
                views = locations(data["size"], scale)
                plan = [c for c in data["dimension_plan"] if c["kind"].startswith("pocket_")]
                self.assertTrue(all(c["clear"] and c["placed"] for c in plan))
                self.assertCountEqual([(c["view"], c["axis"], c["value"]) for c in plan],
                                      [("front","X",x), ("front","X",52), ("right","Y",y),
                                       ("right","Y",40), ("front","Z",depth)])
                space = doc.modelspace()
                dims = list(space.query('DIMENSION[layer=="DIM"]'))
                spans = [d for d in dims if d.dimtype == 0 and d.dxf.text == "<>"]
                for view, start, length in [("front",x,52), ("right",y,40)]:
                    left, bottom, _, height = views[view]
                    top = (bottom+height)/scale
                    for a, b in ((0, start), (start, start+length)):
                        dim, = [d for d in spans if abs(d.get_measurement()-(b-a)) < 1e-5
                                and abs(d.dxf.defpoint2.x-left/scale-a) < 1e-5]
                        self.assertAlmostEqual(dim.dxf.defpoint3.x, left/scale+b)
                        self.assertAlmostEqual(dim.dxf.defpoint2.y, top)
                        self.assertAlmostEqual(dim.dxf.defpoint3.y, top)
                        self.assertGreater(dim.dxf.defpoint.y, top)
                cut, = [d for d in spans if abs(d.get_measurement()-depth) < 1e-5]
                left, bottom, width, height = views["front"]
                self.assertAlmostEqual(cut.dxf.defpoint2.y, (bottom+height)/scale-depth)
                self.assertAlmostEqual(cut.dxf.defpoint2.x, left/scale+x+52)
                self.assertAlmostEqual(cut.dxf.defpoint3.y, (bottom+height)/scale)
                self.assertGreater(cut.dxf.defpoint.x, (left+width)/scale)
                radii = [d for d in dims if d.dimtype == 4]
                self.assertEqual(len(radii), 2)
                self.assertNotEqual(radii[0].dxf.defpoint, radii[1].dxf.defpoint)
                labels = [bbox.extents([e]) for e in space.query("TEXT")
                          if e.dxf.layer in ("HOLE-ID","HOLE-CALL")]
                for d in radii:
                    self.assertAlmostEqual(d.get_measurement(), 6)
                    text, = [e for e in d.virtual_entities() if e.dxftype() == "MTEXT"]
                    self.assertEqual(text.text, "4−R6")
                    self.assertFalse(any(bbox.extents([text]).has_overlap(box) for box in labels))
                if name == "sample":
                    self.assertIn("4−Ø9", [e.plain_text() for e in space.query('TEXT[layer=="HOLE-CALL"]')])
