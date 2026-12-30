"""STEP round trips and matching between the STEP and StepDraft coordinate frames."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cadquery as cq

from machining.geometry import analyze, analyze_solid, link_holes
import model


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
COLOR = EXAMPLES / "machining"


def holes(raw):
    return [f for f in raw["features"] if f["kind"] == "hole"]


def split_bore():
    # Two cuts with cleaning disabled preserve a seam between two half-cylinders.
    blank = cq.Workplane("XY").box(30, 30, 10)
    for sign in (1, -1):
        half = (cq.Workplane("XY", origin=(0, 0, -8)).moveTo(-4, 0)
                .threePointArc((0, 4 * sign), (4, 0)).close().extrude(16))
        blank = blank.cut(half, clean=False)
    return blank


class MachiningGeometryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def export(self, shape):
        path = self.tmp / "part.stp"
        cq.exporters.export(shape, str(path), exportType="STEP")
        return path

    def test_colored_examples(self):
        for name, size, diameter in [("sample.step", [120, 80, 18], 24),
                                     ("variant.step", [140, 90, 20], 28)]:
            with self.subTest(name=name):
                raw = analyze(COLOR / name)
                json.dumps(raw, allow_nan=False)
                self.assertEqual(raw["min"], [0, 0, 0])
                self.assertEqual(raw["max"], size)
                bores = holes(raw)
                self.assertEqual(len(bores), 7)
                self.assertEqual([h["diameter"] for h in bores if h["hole_type"] == "through"],
                                 [9] * 4 + [diameter])
                self.assertEqual(sorted((h["diameter"], h["depth"], h["color"]) for h in bores
                                        if h["hole_type"] == "blind"),
                                 [(6, 8, "#2476D5"), (8, 10, "#8253C8")])
                self.assertTrue(all(h["color_scope"] == "face" for h in bores))
                self.assertEqual([f["kind"] for f in raw["features"] if f["color"] == "#129589"],
                                 ["hole", "plane"])
                ground, = [f for f in raw["features"] if f["color"] == "#F18B36"]
                self.assertEqual(ground["normal"], [0, 0, 1])
                self.assertEqual(ground["max"], size)
                self.assertEqual(ground["min"], [0, 0, size[-1]])
                by_id = {f["id"]: f for f in raw["features"]}
                self.assertEqual(len(by_id), len(raw["features"]))
                self.assertEqual(set(by_id), {m["id"] for m in raw["meshes"]})
                for m in raw["meshes"]:
                    self.assertEqual(m["color"], by_id[m["id"]]["color"])
                    self.assertEqual(len(m["vertices"]) % 3, 0)
                    self.assertEqual(len(m["triangles"]) % 3, 0)
                    self.assertGreaterEqual(min(m["triangles"]), 0)
                    self.assertLess(max(m["triangles"]), len(m["vertices"]) // 3)
                    self.assertTrue(m["edges"] and all(len(e) % 3 == 0 and len(e) >= 6
                                                        for e in m["edges"]))

    def test_stream_read_and_mesh_free_worker(self):
        source = self.tmp / "繁體 零件.STP"
        source.write_bytes((COLOR / "sample.step").read_bytes())
        original, full = analyze_solid(source)
        with patch("machining.geometry._mesh", side_effect=AssertionError("unexpected mesh")):
            solid, raw = analyze_solid(source, meshes=False)
        self.assertEqual(raw, dict(full, meshes=[]))
        report = model.analyze(solid)[1]
        self.assertEqual(report["hole_count"], 7)
        self.assertEqual(report["size"], [120, 80, 18])
        self.assertEqual(model.analyze(original)[1], report)

    def test_uncolored_slot_and_outer_cylinder(self):
        shape = (cq.Workplane("XY").circle(20).extrude(5)
                 .faces(">Z").workplane().slot2D(20, 6).cutThruAll())
        raw = analyze(self.export(shape))
        self.assertFalse(holes(raw))
        self.assertTrue(all(f["color"] is None for f in raw["features"]))
        self.assertTrue(raw["warnings"])
        self.assertTrue(any(f["warnings"] for f in raw["features"] if f["kind"] == "other"))

    def test_cavities_and_annular_grooves_are_not_holes(self):
        block = cq.Workplane("XY").box(22, 18, 10)
        for part in [block.cut(cq.Workplane("XY").cylinder(4, 2)),
                     block.faces(">Z").workplane().circle(4).circle(2).cutBlind(-3)]:
            raw = analyze(self.export(part))
            self.assertFalse(holes(raw))
            self.assertTrue(any(f["warnings"] for f in raw["features"]))

    def test_blind_entry_axis_and_position(self):
        for axis in ["<X", ">Y", "<Z"]:
            with self.subTest(axis=axis):
                part = cq.Workplane("XY").box(30, 30, 30).faces(axis).workplane().hole(6, 8)
                offset = [40, -17, 12]
                bore, = holes(analyze(self.export(part.translate(offset))))
                direction = [0] * 3
                direction["XYZ".index(axis[1])] = -1 if axis[0] == "<" else 1
                self.assertEqual((bore["hole_type"], bore["depth"]), ("blind", 8))
                self.assertEqual(bore["axis"], direction)
                self.assertEqual(bore["center"], [o + 11 * d for o, d in zip(offset, direction)])
                self.assertTrue(bore["warnings"])

    def test_split_bore_is_one_feature(self):
        raw = analyze(self.export(split_bore()))
        bore, = holes(raw)
        self.assertEqual((bore["diameter"], bore["hole_type"]), (8, "through"))
        self.assertEqual(sum(m["id"] == bore["id"] for m in raw["meshes"]), 2)

    def test_conflicting_split_bore_colors_are_not_learnable(self):
        part = split_bore()
        fixture = cq.Assembly(part)
        a, b = part.faces("%CYLINDER").vals()
        fixture.addSubshape(a, color=cq.Color("red"))
        fixture.addSubshape(b, color=cq.Color("blue"))
        path = self.tmp / "split.step"
        fixture.export(str(path))
        raw = analyze(path)
        bore, = holes(raw)
        self.assertIsNone(bore["color"])
        self.assertTrue(bore["color_conflict"] and bore["warnings"])
        self.assertEqual({m["color"] for m in raw["meshes"] if m["id"] == bore["id"]},
                         {"#FF0000", "#0000FF"})

    def test_inherited_color_and_placement(self):
        shape = cq.Workplane("XY").box(30, 20, 10).faces(">Z").workplane().hole(7)
        fixture = cq.Assembly()
        fixture.add(shape, loc=cq.Location(cq.Vector(60, 20, 5)), color=cq.Color("red"))
        path = self.tmp / "fixture.step"
        fixture.export(str(path))
        raw = analyze(path)
        self.assertEqual(raw["min"], [45, 10, 0])
        bore, = holes(raw)
        self.assertEqual(bore["center"], [60, 20, 5])
        self.assertEqual(bore["color"], "#FF0000")
        self.assertTrue(all(f["color_scope"] == "part" for f in raw["features"]))
        self.assertTrue(raw["warnings"])

    def test_drill_tip_and_countersink_are_different(self):
        blank = cq.Workplane("XY").box(20, 20, 10)
        cyl = cq.Solid.makeCylinder(3, 6, (0, 0, 0), (0, 0, 1))
        tip = cq.Solid.makeCone(3, 0, 1.8, (0, 0, 0), (0, 0, -1))
        bore, = holes(analyze(self.export(blank.val().cut(cyl.fuse(tip)))))
        self.assertEqual((bore["hole_type"], bore["axis"]), ("blind", [0, 0, 1]))
        self.assertEqual(bore["depth"], 5)
        self.assertAlmostEqual(bore["tip_depth"], 1.8)
        self.assertIn("1.8", bore["warnings"][0])
        countersunk = blank.faces(">Z").workplane().cskHole(6, 12, 90)
        bore, = holes(analyze(self.export(countersunk)))
        self.assertEqual(bore["hole_type"], "unknown")
        self.assertNotIn("tip_depth", bore)

    def test_step_length_units_normalized_to_mm(self):
        path = self.export(cq.Workplane("XY").box(4, 5, 1).faces(">Z").workplane().hole(0.6))
        path.write_bytes(path.read_bytes().replace(b"SI_UNIT(.MILLI.,.METRE.)",
                                                   b"SI_UNIT(.CENTI.,.METRE.)"))
        raw = analyze(path)
        self.assertEqual(raw["max"], [20, 25, 5])
        bore, = holes(raw)
        self.assertEqual((bore["diameter"], bore["depth"]), (6, 10))

    def test_reject_invalid_input_or_external_references(self):
        for name, content, message in [
                ("part.igs", b"ISO-10303-21;", "step"),
                ("bad.step", b"invalid", "STEP"),
                ("link.step", b"ISO-10303-21; DATA; #1 = DOCUMENT_FILE ('a');", "外部參照"),
                ("link.stp", b"ISO-10303-21; REFERENCE; #1=<part.stp>;", "外部參照")]:
            path = self.tmp / name
            path.write_bytes(content)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                analyze(path)
        body = cq.Workplane("XY").box(10, 10, 10).val()
        second = body.translate((20, 0, 0))
        for shape, message in [(second, "2 個實體"), (second.Faces()[0], "其他曲面")]:
            path = self.export(cq.Compound.makeCompound([body, shape]))
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                analyze(path)

    def test_complex_holes_retain_each_segment_and_shared_drawing_label(self):
        solid, raw = analyze_solid(EXAMPLES / "CB-240.step", meshes=False)
        self.assertEqual(len(holes(raw)), 8)
        self.assertTrue(all(h["warnings"] and h["hole_type"] == "unknown" for h in holes(raw)))
        for orientation in ["auto", "original"]:
            report = model.analyze(solid, orientation)[1]
            if orientation == "auto":
                self.assertTrue(report["rotations_deg"])
            link_holes(raw, report)
            by_id = {f["id"]: f for f in holes(raw)}
            self.assertEqual(len({h["drawing_id"] for h in holes(raw)}), 4)
            self.assertEqual(set(by_id), {row["feature_id"] for row in report["holes"]})
            for row in report["holes"]:
                segment = by_id[row["feature_id"]]
                self.assertEqual(segment["drawing_id"], row["id"])
                self.assertAlmostEqual(segment["diameter"], row["diameter"])
                self.assertAlmostEqual(segment["depth"], row["depth"])

    def test_rotation_and_translation_do_not_relabel_3d_geometry(self):
        part = (model.read_solid(EXAMPLES / "MP-120.step")
                .rotate((0, 0, 0), (0, 1, 0), 90).translate((81, 35, -17)))
        solid, raw = analyze_solid(self.export(part), meshes=False)
        centers = [f["center"][:] for f in holes(raw)]
        for orientation, axis in [("auto", "Z"), ("original", "X")]:
            report = model.analyze(solid, orientation)[1]
            link_holes(raw, report)
            self.assertEqual([f["center"] for f in holes(raw)], centers)
            self.assertEqual({row["axis"] for row in report["holes"]}, {axis})
            self.assertEqual({row["feature_id"] for row in report["holes"]},
                             {f["id"] for f in holes(raw)})
            self.assertEqual({f["drawing_id"] for f in holes(raw)},
                             {row["id"] for row in report["holes"]})

    def test_opposed_identical_blind_holes_use_full_3d_midpoints(self):
        part = cq.Workplane("XY").box(20, 20, 20)
        for z in [">Z", "<Z"]:
            part = part.faces(z).workplane().hole(4, 6)
        solid, raw = analyze_solid(self.export(part))
        report = model.analyze(solid, "original")[1]
        link_holes(raw, report)
        self.assertEqual(len(holes(raw)), 2)
        self.assertEqual(len({f["drawing_id"] for f in holes(raw)}), 1)
        for row in report["holes"]:
            f, = [h for h in holes(raw) if h["id"] == row["feature_id"]]
            self.assertEqual(f["axis"][2], 1 if row["side"] == "+" else -1)
            self.assertEqual(f["hole_type"], "blind")

    def test_angled_hole_excluded_from_axial_links(self):
        part = (cq.Workplane("XY").box(22, 28, 9).faces(">Z").workplane().hole(6)
                .rotate((0, 0, 0), (0, 1, 0), 30))
        solid, raw = analyze_solid(self.export(part))
        report = model.analyze(solid, "original")[1]
        link_holes(raw, report)
        bore, = holes(raw)
        self.assertAlmostEqual(bore["axis"][0], 0.5)
        self.assertAlmostEqual(bore["axis"][2], math.sqrt(0.75))
        self.assertEqual(bore["depth"], 9)
        self.assertTrue(bore["warnings"])
        self.assertNotIn("drawing_id", bore)

    def test_ambiguous_links_and_stale_ids_are_discarded(self):
        shape, raw = analyze_solid(COLOR / "sample.step", meshes=False)
        report = model.analyze(shape)[1]
        link_holes(raw, report)
        row = report["holes"][0]
        f, = [h for h in holes(raw) if h["id"] == row["feature_id"]]
        report["holes"].append(dict(row, id="H99"))
        link_holes(raw, report)
        self.assertNotIn("drawing_id", f)
        self.assertNotIn("feature_id", row)
        report["holes"].pop()
        raw["features"].append(dict(f, id="H98"))
        link_holes(raw, report)
        self.assertNotIn("drawing_id", f)
        self.assertNotIn("feature_id", row)


if __name__ == "__main__":
    unittest.main()
