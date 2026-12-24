"""Synthetic A3 frames only. No account or external service is used."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import ezdxf
import app
import frame_template
from sheet import Sheet

from make_frame import example
from dwg import available, export_dwg
from convert import convert

ROOT = Path(__file__).resolve().parents[1]


class LocalFrames(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.path=self.root/"template.dxf"
        example().saveas(self.path)
        self.sheet=Sheet([240,160,32])
        self.data={"name":"ABC-001.step"}

    def test_normalized_title_and_scale(self):
        frame_template.apply(self.sheet, self.data, self.path, "1:2")
        m=self.sheet.m
        self.assertEqual(len(m),22)
        self.assertTrue(all(e.dxf.layer=="FRAME" for e in m))
        self.assertTrue({"ABC-001","1:2","REVIEW"}.issubset({e.dxf.text for e in m.query("TEXT")}))
        self.assertEqual(max(e.dxf.end.x for e in m.query("LINE")),820)

    def test_real_dwg(self):
        if not available():
            self.skipTest("No local LibreDWG")
        frame_template.apply(self.sheet,self.data,export_dwg(self.path),"1:2")
        self.assertEqual(len(self.sheet.m),22)

    def test_translated_block(self):
        doc=ezdxf.new("R2010",units=4)
        b=doc.blocks.new("Example")
        b.add_lwpolyline([(0,0),(400,0),(400,277),(0,277)],close=True)
        b.add_text("{STATUS}",height=3).set_placement((10,10))
        doc.modelspace().add_blockref("Example",(1720,-23))
        frame_template._draw(self.sheet,self.data,doc,"1:2")
        self.assertEqual(len(self.sheet.m),5)
        self.assertEqual(self.sheet.m.query("TEXT").first.dxf.text,"REVIEW")

    def test_reject_hidden_collision_units_and_model(self):
        for reason in ("collision","hidden","units","dimensions","invalid_scale"):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                doc=ezdxf.readfile(self.path)
                m=doc.modelspace()
                if reason=="collision": m.add_line((20,38),(20,120))
                if reason=="hidden": doc.layers.get("FRAME").off()
                if reason=="units": doc.units=1
                if reason=="dimensions": m.add_linear_dim(base=(10,22),p1=(12,14),p2=(35,14))
                if reason=="invalid_scale": m.add_line((0,0),(900,0))
                frame_template._draw(self.sheet,self.data,doc,"1:2")

    def test_frame_request_cannot_open_client_paths(self):
        data=b"ISO-10303-21"
        with patch.object(app,"process") as process:
            for query in ("mode=../bad&size=0","mode=dxf&size=9999","mode=none&size=0",
                          "mode=dxf&size=-1","mode=dwg&size=1&name=test.stp"):
                with self.assertRaises(ValueError): app.framed_drawing(query, b"wrong")
            process.assert_not_called()
            app.framed_drawing(f"mode=none&size={len(data)}&name=folder%2Ftest.STP",data+b"-")
            process.assert_called_once_with(data,"test.STP","auto","none",b"-")

    def test_independent_sheet_modes_keep_geometry_and_decisions(self):
        sample = ROOT / "examples" / "MP-120.step"
        reports = []
        for mode, frame in (("standard", "standard"), ("none", "none"), ("custom", self.path)):
            folder = self.root / mode
            result = convert(sample, folder, dwg=False, frame=frame)
            self.assertEqual(result["frame"], mode)
            self.assertNotIn(str(self.path),str(result))
            doc = ezdxf.readfile(folder / "MP-120.dxf")
            self.assertFalse(doc.audit().errors)
            m = doc.modelspace()
            self.assertEqual(bool(m.query('*[layer=="FRAME"]')), mode != "none")
            self.assertTrue(m.query('*[layer=="TABLE"]'))
            self.assertEqual([round(d.get_measurement(),4) for d in m.query("DIMENSION")],
                             [120,80,16,96,12,56,12,8])
            reports.append((result["holes"],result["dimension_plan"]))
        self.assertEqual(reports[0],reports[1])
        self.assertEqual(reports[1],reports[2])

    def test_relayout_changes_offsets_only_and_keeps_the_review_frame(self):
        sample = ROOT / "examples" / "MP-120.step"
        layouts, reports = [], []
        for layout in ("BASE", "LINES"):
            folder = self.root / layout
            report = convert(sample, folder, dwg=False, frame=self.path, layout=layout)
            result = app.results(folder)
            self.assertIn("LINES", result["grades"])
            self.assertEqual(result["layout"], layout)
            self.assertEqual(report["drawing_status"], "REVIEW")
            self.assertEqual(report["frame"], "custom")
            doc = ezdxf.readfile(folder / "MP-120.dxf")
            self.assertFalse(doc.audit().errors)
            m = doc.modelspace()
            self.assertIn("REVIEW", [t.dxf.text for t in m.query('TEXT[layer=="FRAME"]')])
            dims = list(m.query("DIMENSION"))
            self.assertEqual([round(d.get_measurement(),4) for d in dims], [120,80,16,96,12,56,12,8])
            layouts.append([d.dxf.defpoint for d in dims])
            reports.append((report["holes"], report["layers"], report["layout_options"],
                            [(d.dxf.text, d.dxf.defpoint2, d.dxf.defpoint3) for d in dims[:7]]))
        self.assertEqual(reports[0], reports[1])
        self.assertNotEqual(layouts[0], layouts[1])
        metrics = reports[0][2]
        self.assertLess(metrics["LINES"]["length"], metrics["BASE"]["length"])
        self.assertGreaterEqual(metrics["LINES"]["space"], metrics["BASE"]["space"])
        self.assertLessEqual(metrics["LINES"]["crossings"], metrics["BASE"]["crossings"])

    def test_only_supported_layout_codes_can_reach_the_worker(self):
        with patch.object(app,"process") as process:
            with self.assertRaises(ValueError):
                app.framed_drawing("mode=standard&size=0&layout=unknown", b"-")
            process.assert_not_called()
            app.framed_drawing("mode=standard&size=0&layout=SPACE", b"-")
            self.assertEqual(process.call_args.kwargs, {"layout":"SPACE"})
