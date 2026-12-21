"""Generate an original, fully specified verification model in millimetres."""
from pathlib import Path

import cadquery as cq


def make():
    # Centred on XY with its underside at Z=0.
    plate = cq.Workplane("XY").box(120, 80, 16, centered=(True, True, False))
    plate = plate.edges("|Z").fillet(8)
    plate = plate.faces(">Z").workplane().rect(96, 56).vertices().hole(9)
    plate = plate.faces(">Z").workplane().hole(32)
    plate = plate.faces(">Z").workplane().pushPoints([(-28, 0), (28, 0)]).hole(6, 10)
    return plate.val()


if __name__ == "__main__":
    make().exportStep(str(Path(__file__).parent / "examples" / "MP-120.step"))
    # Test automatic reorientation and through counterbore annotation.
    cb = (cq.Workplane("XY").box(240,160,32).faces(">Z").workplane()
          .rect(184,128).vertices().cboreHole(9,14,6)
          .rotate((0,0,0),(1,0,0),90))
    cb.val().exportStep(str(Path(__file__).parent / "examples" / "CB-240.step"))
