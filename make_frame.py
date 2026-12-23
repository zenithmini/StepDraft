"""Create an editable example without using any company content."""
import io
import sys
import ezdxf
from ezdxf.enums import TextEntityAlignment



def example():
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    doc.layers.add("FRAME",color=7)
    m=doc.modelspace()
    def line(a,b):
        m.add_line(a,b,dxfattribs={"layer":"FRAME"})
    def text(x,y,value,h):
        m.add_text(value,height=h,dxfattribs={"layer":"FRAME"}).set_placement(
            (x,y),align=TextEntityAlignment.MIDDLE_LEFT)
    for y in (10,38,287):
        line((10,y),(410,y))
    for x in (10,302,410):
        line((x,10),(x,287))
    for x in (85,192,243,353):
        line((x,10),(x,38))
    text(16,26,"WORKSHOP",5)
    text(16,17,"ENGINEERING",2.5)
    for x,title,value in [(90,"DRAWING NO.","{PART}"), (197,"SCALE","{SCALE}"),
                          (248,"A3  /  mm","3RD ANGLE"),(307,"DATE","{DATE}"),(358,"STATUS","{STATUS}")]:
        text(x,30,title,2.5)
        text(x,19,value,3.5)
    doc.set_modelspace_vport(height=309,center=(210,148.5))
    return doc


if __name__ == "__main__":
    stream = io.StringIO()
    example().write(stream)
    sys.stdout.buffer.write(stream.getvalue().encode("utf-8"))
