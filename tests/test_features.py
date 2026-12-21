"""Run from StepDraft with python -m unittest discover -s tests."""
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

import cadquery as cq

from features import Hole, detect_holes


def block():
    return cq.Workplane("XY").box(22, 18, 10)


def top():
    return block().faces(">Z").workplane()


class FeatureTests(unittest.TestCase):
    def test_world_position_and_json(self):
        part = top().pushPoints([(-5, 3), (5, 3)]).hole(4).translate((10, 20, 30))
        expected = [Hole("Z", (x, 23, 30), 4, 10, "THRU", "both") for x in (5, 15)]
        holes = detect_holes(part.val())
        self.assertEqual(holes, expected)
        json.dumps([asdict(h) for h in holes], allow_nan=False)

    def test_opposite_blind_holes_not_merged(self):
        part = top().hole(5, 3).faces("<Z").workplane().hole(5, 4)
        self.assertEqual(detect_holes(part.val()), [
            Hole("Z", (0, 0, -3), 5, 4, "BLIND", "-"),
            Hole("Z", (0, 0, 3.5), 5, 3, "BLIND", "+"),
        ])

    def test_reversed_extrusion_and_small_diameter(self):
        part = cq.Workplane("XY").circle(2).circle(0.0555555).extrude(-3)
        holes = detect_holes(part.val())
        self.assertEqual(len(holes), 1)
        self.assertAlmostEqual(holes[0].diameter, 0.111111, places=8)
        self.assertEqual(holes[0].kind, "THRU")

    def test_other_axes(self):
        part = (block().faces(">X").workplane().hole(4, 5)
                .faces("<Y").workplane(centerOption="CenterOfBoundBox").hole(4, 5))
        self.assertEqual(detect_holes(part.val()), [
            Hole("X", (8.5, 0, 0), 4, 5, "BLIND", "+"),
            Hole("Y", (0, -6.5, 0), 4, 5, "BLIND", "-"),
        ])

    def test_stepped_bore_section_lengths(self):
        part = top().cboreHole(4, 8, 4)
        self.assertEqual(detect_holes(part.val()), [
            Hole("Z", (0, 0, -2), 4, 6, "BORE", "both"),
            Hole("Z", (0, 0, 3), 8, 4, "BORE", "+"),
        ])

    def test_countersink_needs_review(self):
        part = top().cskHole(4, 8, 90)
        self.assertEqual(detect_holes(part.val()), [
            Hole("Z", (0, 0, -1), 4, 8, "CHECK", "both")
        ])

    def test_exclusions(self):
        parts = {
            "boss": top().circle(2).extrude(4),
            "fillet": block().edges("|Z").fillet(2),
            "slot": top().slot2D(10, 4).cutThruAll(),
            "internal void": block().cut(cq.Workplane("XY").cylinder(4, 2)),
            "annular recess": top().circle(4).circle(2).cutBlind(-3),
            "nonaxial": top().hole(3).rotate((0, 0, 0), (1, 0, 0), 30),
        }
        for name, part in parts.items():
            with self.subTest(name=name):
                self.assertEqual(detect_holes(part.val()), [])

    def test_split_angular_and_axial_faces_survive_step(self):
        cutter = (cq.Workplane("XY").moveTo(-2, 0)
                  .threePointArc((0, 2), (2, 0)).threePointArc((0, -2), (-2, 0))
                  .close().extrude(10, both=True, clean=False))
        part = block().cut(cutter, clean=False)
        self.assertEqual(part.faces("%CYLINDER").size(), 4)
        expected = [Hole("Z", (0, 0, 0), 4, 10, "THRU", "both")]
        self.assertEqual(detect_holes(part.val()), expected)
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / "split.step")
            cq.exporters.export(part, path)
            self.assertEqual(detect_holes(cq.importers.importStep(path).val()), expected)


if __name__ == "__main__":
    unittest.main()
