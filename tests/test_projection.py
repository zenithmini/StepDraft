"""Geometry regressions. Run from the project root with unittest discover."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq

from projection import Curve, project


class TestProjection(unittest.TestCase):
    def test_third_angle_world_coordinates(self):
        part = cq.Workplane().box(12, 8, 6).translate((15, 10, 30)).val()
        for view, xs, ys in (
            ("top", {9, 21}, {6, 14}),
            ("front", {9, 21}, {27, 33}),
            ("right", {6, 14}, {27, 33}),
        ):
            with self.subTest(view=view):
                curves = project(part, view)
                self.assertEqual(len(curves), 4)
                self.assertTrue(all(c.kind == "LINE" and not c.hidden for c in curves))
                self.assertEqual({p for c in curves for p in c.points},
                                 {(x, y) for x in xs for y in ys})
        corners = {p for c in project(part, "iso") for p in c.points}
        for vertex in part.Vertices():
            x, y, z = vertex.toTuple()
            screen = ((x + y) / math.sqrt(2), (-x + y + 2 * z) / math.sqrt(6))
            self.assertLess(min(math.dist(screen, p) for p in corners), 1e-6)

    def test_step_fillets_and_through_hole(self):
        plate = (cq.Workplane().box(24, 12, 3).edges("|Z").fillet(1)
                 .faces(">Z").workplane().pushPoints([(3, 1)]).hole(4))
        with TemporaryDirectory() as folder:
            file = str(Path(folder) / "plate.step")
            plate.val().exportStep(file)
            part = cq.importers.importStep(file).val()
        top = project(part, "top")
        self.assertEqual(len(top), 9)
        self.assertFalse(any(c.hidden for c in top))
        arcs = [c for c in top if c.kind == "ARC"]
        self.assertEqual(len(arcs), 4)
        for arc in arcs:
            self.assertAlmostEqual(arc.radius, 1)
            self.assertAlmostEqual((arc.end - arc.start) % 360, 90)
        hole, = [c for c in top if c.kind == "CIRCLE"]
        self.assertAlmostEqual(hole.radius, 2)
        self.assertLess(math.dist(hole.points[0], (3, 1)), 1e-7)
        for view, expected in (("front", [1, 5]), ("right", [-1, 3])):
            curves = project(part, view)
            self.assertEqual(len(curves), 6)
            hidden = [c for c in curves if c.hidden]
            self.assertEqual(len(hidden), 2)
            self.assertEqual(sorted(round(c.points[0][0], 6) for c in hidden), expected)
            self.assertTrue(all(abs(math.dist(*c.points) - 3) < 1e-6 for c in hidden))

    def test_cylindrical_seams_and_wraparound_arcs(self):
        cylinder = cq.Workplane().cylinder(10, 6).val()
        self.assertEqual(project(cylinder, "top"), [Curve("CIRCLE", False, [(0, 0)], 6)])
        for view in ("front", "right"):
            curves = project(cylinder, view)
            self.assertEqual(len(curves), 4)
            self.assertTrue(all(c.kind == "LINE" and not c.hidden for c in curves))
        slot = cq.Workplane().slot2D(20, 6).extrude(5).val()
        arcs = sorted((c.points[0], c.start, c.end) for c in project(slot, "top")
                      if c.kind == "ARC")
        self.assertEqual(arcs, [((-7, 0), 90, 270), ((7, 0), 270, 90)])

    def test_coincident_counterbore_rims(self):
        part = cq.Workplane().box(10, 10, 10).faces(">Z").workplane().cboreHole(4, 6, 2).val()
        for view in ("front", "right"):
            hidden = [c for c in project(part, view) if c.hidden]
            self.assertEqual(len(hidden), 5)
            shoulder, = [c for c in hidden if abs(c.points[0][1] - c.points[1][1]) < 1e-6]
            self.assertAlmostEqual(math.dist(*shoulder.points), 6)
            self.assertAlmostEqual(shoulder.points[0][1], 3)

    def test_reverse_blind_hole(self):
        part = (cq.Workplane().box(24, 12, 6).faces("<Z").workplane()
                .pushPoints([(3, 1)]).hole(4, 3).val())
        hole, = [c for c in project(part, "top") if c.kind == "CIRCLE"]
        self.assertTrue(hole.hidden)
        self.assertLess(math.dist(hole.points[0], (3, -1)), 1e-6)
        lines = [c for c in project(part, "front") if c.hidden]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(-3 <= y <= 1e-6 for c in lines for x, y in c.points))

    def test_closed_ellipse_sampling(self):
        part = cq.Workplane().ellipse(10, 5).extrude(5).val()
        curve, = project(part, "top")
        self.assertEqual(curve.kind, "POLYLINE")
        self.assertFalse(curve.hidden)
        self.assertLess(math.dist(curve.points[0], curve.points[-1]), 1e-6)
        coarse, = project(part, "top", tol=0.2)
        self.assertGreater(len(curve.points), len(coarse.points))

    def test_invalid_request(self):
        part = cq.Workplane().box(4, 6, 8).val()
        with self.assertRaises(ValueError):
            project(part, "side")
        with self.assertRaises(ValueError):
            project(part, "top", tol=0)


if __name__ == "__main__":
    unittest.main()
