"""Regression cases for turned diameters and unmeasured cylindrical surfaces."""
import unittest

import cadquery as cq

from features import detect_holes
from turning import has_unresolved_bores, turned_steps


class TurningTests(unittest.TestCase):
    def test_shaft_in_different_axes(self):
        shaft = (cq.Workplane("XY").circle(14).extrude(45)
                 .faces(">Z").workplane().circle(10).extrude(60).val())
        for axis, vector, angle in (("Z", (0, 0, 1), 0), ("X", (0, 1, 0), 90),
                                    ("Y", (1, 0, 0), -90)):
            with self.subTest(axis=axis):
                part = shaft.rotate((0, 0, 0), vector, angle).translate((7, 7, 7))
                steps = turned_steps(part, axis)
                self.assertEqual(len(steps), 2)
                for band, (diameter, low, high) in zip(steps, [(28, 7, 52), (20, 52, 112)]):
                    self.assertAlmostEqual(band["diameter"], diameter)
                    self.assertAlmostEqual(band["low"], low)
                    self.assertAlmostEqual(band["high"], high)
                self.assertFalse(has_unresolved_bores(part, []))

    def test_flange_with_bore(self):
        flange = (cq.Workplane("XY").circle(50).extrude(16)
                  .faces(">Z").workplane().circle(28).extrude(4)
                  .faces(">Z").workplane().hole(35).val())
        self.assertEqual(turned_steps(flange, "Z"), [
            dict(diameter=100, low=0, high=16), dict(diameter=56, low=16, high=20)
        ])
        self.assertFalse(has_unresolved_bores(flange, detect_holes(flange)))
        self.assertTrue(has_unresolved_bores(flange, []))

    def test_exclude_partial_oblique_eccentric_and_interrupted_surfaces(self):
        disc = cq.Workplane("XY").circle(10).extrude(8)
        plate = cq.Workplane("XY").box(40, 30, 4)
        transverse = cq.Workplane("YZ").center(0, 4).circle(1).extrude(20, both=True)
        cases = {
            "partial": plate.edges("|Z").fillet(3),
            "oblique": disc.rotate((0, 0, 0), (1, 0, 0), 10),
            "eccentric": plate.faces(">Z").workplane().center(6, 0).circle(3).extrude(5),
            "interrupted": disc.cut(transverse),
            "recess": plate.faces(">Z").workplane().circle(9).circle(3).cutBlind(-2),
        }
        for name, part in cases.items():
            with self.subTest(name=name):
                self.assertEqual(turned_steps(part.val(), "Z"), [])

    def test_split_walls(self):
        ring = (cq.Workplane("XY").moveTo(-5, 0)
                .threePointArc((0, 5), (5, 0)).threePointArc((0, -5), (-5, 0))
                .close().circle(1).extrude(3, both=True, clean=False).val())
        self.assertEqual(turned_steps(ring, "Z"), [dict(diameter=10, low=-3, high=3)])
        self.assertFalse(has_unresolved_bores(ring, detect_holes(ring)))

    def test_intersecting_and_oblique_bores(self):
        block = cq.Workplane("XY").box(30, 28, 16).faces(">Z").workplane().hole(8)
        tilted = block.rotate((0, 0, 0), (0, 1, 0), 25)
        crossed = block.faces(">X").workplane(centerOption="CenterOfBoundBox").hole(4)
        for part in (tilted.val(), crossed.val()):
            self.assertTrue(has_unresolved_bores(part, detect_holes(part)))


if __name__ == "__main__":
    unittest.main()
