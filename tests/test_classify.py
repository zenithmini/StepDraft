"""Smoke tests on geometries separate from the synthetic training set."""
import tempfile
import unittest
from pathlib import Path

import cadquery as cq

from classify import predict


class FormTest(unittest.TestCase):
    def test_held_out_examples(self):
        plate = (cq.Workplane("XY").box(120, 80, 16).faces(">Z").workplane()
                 .rect(96, 56).vertices().hole(9).faces(">Z").workplane().hole(32))
        flange = (cq.Workplane("XY").circle(55).circle(19).extrude(16)
                  .faces(">Z").workplane().polarArray(40, 0, 360, 6).hole(10))
        shaft = (cq.Workplane("XY").circle(15).extrude(30)
                 .faces(">Z").workplane().circle(23).extrude(65)
                 .faces(">Z").workplane().circle(12).extrude(35))
        cube = cq.Workplane("XY").box(50, 50, 50)
        ball = cq.Workplane("XY").sphere(31)
        for model, label in [(plate, "plate"), (flange, "flange"), (shaft, "shaft"),
                             (cube, "block"), (ball, "other")]:
            with tempfile.TemporaryDirectory() as tmp:
                file = str(Path(tmp, "held-out.step"))
                cq.exporters.export(model, file)
                part = cq.importers.importStep(file).solids().val()
            for direction, degrees, axis in [((0, 1, 0), 90, "X"), ((1, 0, 0), 90, "Y"),
                                             ((1, 0, 0), 0, "Z")]:
                with self.subTest(family=label, axis=axis):
                    shape = part.rotate((0, 0, 0), direction, degrees).translate((8, -17, 25))
                    result = predict(shape)
                    expected = axis if label in {"plate", "shaft", "flange"} else None
                    self.assertEqual(result["family"], label)
                    self.assertEqual(result["axis"], expected)
                    self.assertTrue(0 <= result["score"] <= 1)

    def test_in_memory_extrusion(self):
        # Extrusion and imported STEP can use opposite cylindrical UV frames.
        tube = cq.Workplane().circle(25).circle(20).extrude(200)
        result = predict(tube.val())
        self.assertEqual((result["family"], result["axis"]), ("shaft", "Z"))
        oblique = tube.rotate((0, 0, 0), (1, 0, 0), 45)
        self.assertIsNone(predict(oblique.val())["axis"])
