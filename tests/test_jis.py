"""Plotting and CAD checks on newly generated geometry and its layer table."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

import cadquery as cq
import pymupdf

from callouts import _pattern
from model import analyze, read_solid
from sheet import choose_scale, make_sheet
from render import plot

ROOT=Path(__file__).resolve().parents[1]
LAYERS = {"PROFILE", "CENTER", "HIDDEN", "DIM", "HOLE-ID", "HOLE-CALL",
          "TABLE", "NOTE", "TEXT", "FRAME", "ISO"}


class JisDraft(unittest.TestCase):
    def test_standard_scales(self):
        for spans,s in [((120,80,16),1),((105,28,28),1),
                        ((240,160,32),0.5),((300,170,60),0.2),
                        ((15,12,4),5),((8,6,3),10)]:
            self.assertEqual(choose_scale(spans),s)

    def test_common_pitch(self):
        self.assertTrue(_pattern([(1,0),(0,1),(-1,0),(0,-1)]))
        self.assertTrue(_pattern([(0,0),(2,0),(4,0),(6,0)]))
        self.assertFalse(_pattern([(1,0),(0,1),(-1,0),(0,-3)]))

    def test_counterbore_and_scale(self):
        shape = (cq.Workplane("XY").box(240,160,32).faces(">Z").workplane()
                 .rect(184,128).vertices().cboreHole(9,14,6).val())
        shape,report = analyze(shape)
        report["name"]="drill.stp"
        with TemporaryDirectory() as tmp:
            doc = make_sheet(shape,report,Path(tmp)/"drawing.dxf")
        self.assertEqual(report["plot_scale"],0.5)
        self.assertEqual(report["callouts"][0]["text"],"4−⌀9 ⌴⌀14 ↧6")
        self.assertCountEqual([e.plain_text() for e in doc.modelspace().query('TEXT[layer=="HOLE-CALL"]')],
                              ["4−Ø9", "Ø14", "6"])
        self.assertEqual(doc.dimstyles.get("JIS-MM").dxf.dimscale,2)
        self.assertEqual(doc.modelspace().query("DIMENSION")[0].get_measurement(),240)

    def test_layers_and_symbols(self):
        shape,data = analyze(read_solid(ROOT/"examples"/"MP-120.step"))
        data["name"]="MP-120.step"
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.dxf"
            doc = make_sheet(shape,data,path)
            plot(doc,data["plot_scale"],path)
            svg = ElementTree.parse(path.with_suffix(".svg"))
            grouped = [g for g in svg.iter() if "data-layer" in g.attrib]
            self.assertEqual({g.get("data-layer") for g in grouped},LAYERS)
            self.assertTrue(all(len(g)>0 and g.get("data-color") for g in grouped))
            with pymupdf.open(path.with_suffix(".pdf")) as pdf:
                self.assertEqual({v["name"] for v in pdf.get_ocgs().values()},LAYERS)
                widths = {(e["layer"],round(e["width"]*25.4/72,2))
                          for e in pdf[0].get_drawings() if e["width"]}
                self.assertTrue({("DIM",.25),("CENTER",.25),("HIDDEN",.25),
                                 ("PROFILE",.5),("FRAME",.5)}.issubset(widths))
        self.assertEqual(set(g["text"] for g in data["callouts"]),
                         {"4−⌀9","2−⌀6 ↧10","⌀32"})
        self.assertCountEqual([e.plain_text() for e in doc.modelspace().query('TEXT[layer=="HOLE-CALL"]')],
                              ["4−Ø9", "2−Ø6", "10", "Ø32"])
        self.assertIn("(120 × 80 × 16)", [e.plain_text() for e in doc.modelspace().query("TEXT")])
        self.assertEqual(set(e.dxf.layer for e in doc.modelspace()),LAYERS)
        self.assertEqual(len({doc.layers.get(k).dxf.color for k in LAYERS}),11)
        self.assertEqual(doc.layers.get("PROFILE").dxf.lineweight,50)
        self.assertEqual(doc.layers.get("DIM").dxf.lineweight,25)
        for name,pattern in [("CENTER",[6,-.75,1.5,-.75]),("HIDDEN",[3,-.75])]:
            ltype=doc.layers.get(name).dxf.linetype
            tags=doc.linetypes.get(ltype).pattern_tags.tags
            self.assertEqual([tag.value for tag in tags if tag.code==49],pattern)
        style = doc.dimstyles.get("JIS-MM").dxf
        self.assertEqual((style.dimtxt,style.dimdsep,style.dimtad),(3.5,46,1))
        self.assertIn("4−R8",[e.text for d in doc.modelspace().query("DIMENSION")
                               for e in d.virtual_entities() if e.dxftype()=="MTEXT"])
        self.assertEqual(len(doc.modelspace().query('SOLID[layer=="HOLE-CALL"]')),3)
        self.assertEqual(len(doc.modelspace().query('CIRCLE[layer=="TEXT"]')),2)
