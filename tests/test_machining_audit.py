"""Evidence and cross-checks are generated from local, real STEP and DXF files."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import ezdxf
import pymupdf as pdf

from convert import convert
from machining.audit import FACT_LIMIT, FINDING_LIMIT, inspect_drawing
from machining.drawing import APP

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


class ManufacturingAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        td = tempfile.TemporaryDirectory()
        cls.addClassCleanup(td.cleanup)
        cls.root = Path(td.name)
        cls.name = 'PrivateDrawingNo'
        cls.report = convert(EXAMPLES/'machining'/'sample.step', cls.root/'result',
                             name=cls.name+'.step', dwg=False, machining='demo',
                             review_ui=cls.root/'review.json')
        cls.dxf = cls.root/'result'/(cls.name+'.dxf')

    def test_visual_evidence_and_measurements_stay_outside_downloads(self):
        evidence = (self.root/'audit.json').read_text(encoding='utf-8')
        packet = json.loads(evidence)
        self.assertNotIn(self.name, evidence)
        facts = packet['facts']
        self.assertEqual(facts['pockets'], [['P01',34,20,52,40,4,6]])
        self.assertEqual(facts['dxf_linear_mm'][:8], [120,80,18,52,34,40,20,4])
        self.assertEqual(facts['dxf_radius_mm'], [6,6])
        self.assertEqual(facts['holes'][4], ['H05','Z','+',100,40,6,8,'BLIND','H01'])
        self.assertEqual(facts['omitted'], {})
        self.assertEqual(facts['processes']['grind'], 1)
        self.assertFalse(any(f['level']=='error' for f in packet['findings']))
        self.assertTrue(any(f['kind']=='GRIND' and f['target']=='F01' for f in packet['findings']))
        self.assertTrue(any(f['target']=='H05' and '盲孔' in f['detail'] for f in packet['findings']))
        self.assertEqual(packet['images'], ['audit-1.png','audit-2.png','audit-3.png'])
        with ZipFile(self.dxf.with_suffix('.zip')) as archive:
            self.assertFalse(any('audit' in entry for entry in archive.namelist()))
        hashes = set()
        for name in packet['images']:
            data = (self.root/name).read_bytes()
            self.assertLessEqual(len(data), 3*1024**2)
            pix = pdf.Pixmap(data)
            self.assertLessEqual(max(pix.width, pix.height), 2000)
            self.assertGreater(min(pix.width, pix.height), 600)
            hashes.add(pix.digest)
        self.assertEqual(len(hashes), 3)

    def test_measurement_tampering_checks_real_dxf_and_inner_radius(self):
        doc = ezdxf.readfile(self.dxf)
        space = doc.modelspace()
        dims = space.query('DIMENSION')
        dims[0].dxf.text = '121'
        dims[3].dxf.defpoint2 += (1, 0, 0)
        space.delete_entity(dims[-1])  # remove only the inner R6
        issues = inspect_drawing(self.report, doc)['findings']
        errors = [f for f in issues if f['kind']=='DIM' and f['level']=='error']
        self.assertEqual([f['target'] for f in errors], ['X','P01','P01'])
        self.assertIn('52', errors[1]['detail'])
        self.assertIn('R6', errors[2]['detail'])

    def test_omitted_pocket_requires_review_until_cad_dimension_is_restored(self):
        report = deepcopy(self.report)
        report['dimension_plan'][3]['placed'] = False
        doc = ezdxf.readfile(self.dxf)
        space = doc.modelspace()
        hidden = space.query('DIMENSION')[3]
        hidden.dxf.invisible = 1
        def pocket_findings():
            return [r for r in inspect_drawing(report, doc)['findings'] if r['target']=='P01']
        issue, = pocket_findings()
        self.assertEqual(issue['level'], 'check')
        self.assertIn('52', issue['detail'])
        hidden.dxf.invisible = 0
        self.assertEqual(pocket_findings(), [])

    def test_hole_coordinates_missing_callout_and_ledger_mismatch(self):
        doc = ezdxf.readfile(self.dxf)
        space = doc.modelspace()
        for text in space.query('TEXT[layer=="TABLE"]'):
            if text.dxf.insert.isclose((343,251,0)):
                text.dxf.text = "14"  # first bore U should be 13
        space.delete_entity(space.query('TEXT[layer=="HOLE-CALL"]')[0])
        doc.rootdict[APP].remove('F01')
        report = deepcopy(self.report)
        f = report['machining']['features'][0]
        f['center'][0] += 1
        f['note'] = 'privateNote012'
        f['basis'] = 'customerDrawing234'
        out = inspect_drawing(report, doc)
        self.assertNotIn('privateNote012', str(out))
        self.assertNotIn('customerDrawing234', str(out))
        errors = [r for r in out['findings'] if r['level']=='error']
        self.assertTrue(any(r['target']=='H01' and '引線' in r['detail'] for r in errors))
        self.assertTrue(any(r['target']=='H01' and 'U' in r['detail'] for r in errors))
        self.assertTrue(any(r['target']=='H05' and '中心' in r['detail'] for r in errors))
        self.assertTrue(any(r['target']=='F01' and r['kind']=='GRIND' for r in errors))

    def test_swapped_hole_ids_and_missing_outer_radius(self):
        doc = ezdxf.readfile(self.dxf)
        space = doc.modelspace()
        labels = space.query('TEXT[layer=="HOLE-ID"]')
        labels[0].dxf.text, labels[1].dxf.text = labels[1].dxf.text, labels[0].dxf.text
        space.delete_entity(space.query('DIMENSION')[-2])
        issues = inspect_drawing(self.report, doc)['findings']
        self.assertTrue(any('外圓角' in r['detail'] for r in issues))
        self.assertEqual([r['target'] for r in issues if r['level']=='error'], ['H01','H02'])

    def test_large_input_has_explicit_counts_and_bounded_evidence(self):
        report = deepcopy(self.report)
        report['machining']['features'] *= 120
        packet = inspect_drawing(report, ezdxf.readfile(self.dxf))
        facts = packet['facts']
        self.assertEqual(len(facts['features'])+facts['omitted']['features'],
                         len(report['machining']['features']))
        self.assertLessEqual(len(json.dumps(facts, ensure_ascii=False, separators=(',',':'))), FACT_LIMIT)
        self.assertLessEqual(len(packet['findings']), FINDING_LIMIT)

    def test_scaled_counterbores_no_spurious_flags_and_no_implicit_grinding(self):
        path = self.root/'counterbore'
        report = convert(EXAMPLES/'CB-240.step', path, dwg=False, machining=True, machining_rules=[])
        checks = inspect_drawing(report, ezdxf.readfile(next(path.glob('*.dxf'))))['findings']
        self.assertEqual(report['plot_scale'], .5)
        self.assertFalse([r for r in checks if r['level']=='error'])
        self.assertTrue(any(r['kind']=='GRIND' and '尚無' in r['detail'] for r in checks))
        self.assertEqual(len(checks), len({tuple(r.values()) for r in checks}))
