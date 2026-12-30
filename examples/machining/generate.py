"""Create two synthetic, single-solid fixture plates with per-face STEP colors.

Run with 'python examples/machining/generate.py'. All dimensions are in mm. Colors describe
only these examples, and are set on individual faces, never the entire solid.
"""

import csv
import math
from pathlib import Path

import cadquery as cq
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

HERE = Path(__file__).resolve().parent


def generate(name, width, height, thickness, recess, opening):
    """Build a plate with a rounded pocket, four fixing holes and two blind bores."""
    mid_x, mid_y = width / 2, height / 2
    blank = cq.Workplane("XY").box(width, height, thickness, centered=False).edges("|Z").fillet(6)
    floor = thickness - recess
    pocket = (
        cq.Workplane("XY", origin=(mid_x, mid_y, floor))
        .box(52, 40, recess + 1, centered=(True, True, False))
        .edges("|Z")
        .fillet(6)
    )
    plate = blank.cut(pocket)
    # (x, y, diameter, z of cut start, process). Through cuts overrun both ends.
    bores = [(x, y, 9, -1, "drill") for x in (13, width - 13) for y in (13, height - 13)]
    bores += [
        (mid_x, mid_y, opening, -1, "mill"),
        (20, mid_y, 8, thickness - 10, "ream"),
        (width - 20, mid_y, 6, thickness - 8, "drill"),
    ]
    for x, y, diameter, start, _ in bores:
        tool = cq.Workplane("XY", origin=(x, y, start)).circle(diameter / 2).extrude(thickness + 2)
        plate = plate.cut(tool)

    with (HERE / "legend.csv").open(encoding="utf-8-sig", newline="") as src:
        palette = {(row["kind"], row["process"]): row["color"] for row in csv.DictReader(src)}

    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    (solid,) = plate.solids().vals()
    root = shapes.AddShape(solid.wrapped, False)

    def paint(face, kind, process):
        channels = bytes.fromhex(palette[kind, process][1:])
        color = Quantity_Color(*(v / 255 for v in channels), Quantity_TOC_sRGB)
        label = shapes.AddSubShape(root, face.wrapped)
        colors.SetColor(label, color, XCAFDoc_ColorSurf)

    horizontal = plate.faces("+Z")
    for level, process in [(thickness, "grind"), (floor, "mill")]:
        (surface,) = [f for f in horizontal.vals() if math.isclose(f.Center().z, level)]
        paint(surface, "plane", process)
    # Find the bore walls by cylinder axis, excluding the corner and pocket fillets.
    cylinders = plate.faces("%CYLINDER").vals()
    for x, y, _, _, process in bores:
        (wall,) = [
            f
            for f in cylinders
            if math.dist(f._geomAdaptor().Cylinder().Location().Coord()[:2], (x, y)) < 1e-5
        ]
        paint(wall, "hole", process)

    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    if not writer.Transfer(doc) or writer.Write(str(HERE / name)) != IFSelect_RetDone:
        raise RuntimeError(f"STEP export failed for {name}")


if __name__ == "__main__":
    generate("sample.step", 120, 80, 18, 4, 24)
    generate("variant.step", 140, 90, 20, 5, 28)
