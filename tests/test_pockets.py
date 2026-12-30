"""Validate location, depth and radius against real STEP and constructed solids."""
import json
from pathlib import Path
import unittest

import cadquery as cq

from model import analyze, read_solid
from pockets import detect_pockets


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def blank():
    return cq.Workplane("XY").box(80, 60, 20, centered=(True, True, False))


def cutter(x=0, y=0, z=14, width=24, length=16, height=8):
    return (cq.Workplane("XY", origin=(x, y, z))
            .box(width, length, height, centered=(True, True, False)))


class PocketTests(unittest.TestCase):
    def test_rounded_step_pockets_with_central_bore(self):
        for name, x, y, top, depth in [("sample", 34, 20, 18, 4), ("variant", 44, 25, 20, 5)]:
            with self.subTest(name=name):
                solid, _ = analyze(read_solid(EXAMPLES / "machining" / (name + ".step")))
                pockets = detect_pockets(solid)
                json.dumps(pockets, allow_nan=False)
                self.assertEqual(pockets, [dict(xmin=x, xmax=x+52, ymin=y, ymax=y+40,
                                                top=top, floor=top-depth, depth=depth,
                                                width=52, length=40, radius=6)])

    def test_non_pocket_examples(self):
        for name in ["MP-120", "CB-240"]:
            with self.subTest(name=name):
                solid, _ = analyze(read_solid(EXAMPLES / (name + ".step")))
                self.assertEqual(detect_pockets(solid), [])

    def test_sharp_and_rounded_at_different_positions(self):
        piece = (blank().cut(cutter(x=18, y=-10, z=12, height=9))
                 .cut(cutter(x=-18, y=11).edges("|Z").fillet(3))
                 .translate((40, 30, 0)))
        self.assertEqual(detect_pockets(piece.val()), [
            dict(xmin=46, xmax=70, ymin=12, ymax=28, width=24, length=16,
                 top=20, floor=12, depth=8, radius=0),
            dict(xmin=10, xmax=34, ymin=33, ymax=49, width=24, length=16,
                 top=20, floor=14, depth=6, radius=3),
        ])

    def test_reject_boss_through_cut_side_opening_and_nonrectangles(self):
        for name, part in {
            "boss": blank().union(cutter(z=19)),
            "through": blank().cut(cutter(z=-1, height=22)),
            "edge": blank().cut(cutter(x=36)),
            "bottom": blank().cut(cutter(z=-1)),
            "bore": blank().faces(">Z").workplane().hole(14, 6),
            "slot": blank().faces(">Z").workplane().slot2D(24, 8).cutBlind(-8),
            "chamfered corners": blank().cut(cutter().edges("|Z").chamfer(2)),
            "in plane angle": blank().cut(cutter().rotate((0, 0, 0), (0, 0, 1), 15)),
        }.items():
            with self.subTest(shape=name):
                self.assertEqual(detect_pockets(part.val()), [])

    def test_reject_nonvertical_walls_steps_and_islands(self):
        pocket = blank().cut(cutter())
        lower = cutter(z=10, width=16, length=10)
        for name, part in {
            "step": pocket.cut(lower),
            "undercut": pocket.cut(cutter(z=10, width=28, length=20, height=6)),
            "draft": blank().faces(">Z").workplane().rect(24, 16).cutBlind(-5, taper=5),
            "floor fillet": blank().cut(cutter().edges("<Z").fillet(1)),
            "inner boss": pocket.union(cq.Workplane("XY").circle(4).extrude(18)),
            "floor step": pocket.cut(cq.Workplane("XY", origin=(0, 0, 10)).circle(4).extrude(8)),
            "wall cutout": pocket.cut(cq.Workplane("YZ", origin=(0, 0, 17)).circle(1).extrude(50)),
        }.items():
            with self.subTest(shape=name):
                self.assertEqual(detect_pockets(part.val()), [])


if __name__ == "__main__":
    unittest.main()
