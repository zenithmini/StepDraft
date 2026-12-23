"""Plot the re-opened DXF with the same pen table to A3 PDF and SVG."""
from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, pymupdf, svg
from ezdxf.math import BoundingBox2d
from ezdxf.fonts import fonts
import pymupdf as pdf
from sheet import PENS
from xml.etree import ElementTree as ET


class LayerPlot(svg.SVGRenderBackend):
    """One SVG group per CAD layer, selectable without another CAD pass."""
    def __init__(self,page,settings):
        super().__init__(page,settings)
        self.container = self.entities
        self.groups = {}

    def select(self,props):
        name = props.layer.upper()
        if name not in self.groups:
            attrs = {"data-layer":name, "data-color":PENS[name][2], "id":"layer-"+name}
            self.groups[name] = ET.SubElement(self.container,"g",attrib=attrs)
        self.entities = self.groups[name]

    def add_filling(self,d,properties):
        self.select(properties)
        super().add_filling(d,properties)

    def add_strokes(self,d,properties):
        self.select(properties)
        super().add_strokes(d,properties)


class LayerSVG(svg.SVGBackend):
    make_backend = staticmethod(LayerPlot)


def _a3(content):
    """Restore the fraction of a point truncated by ezdxf's PDF backend."""
    width, height = (mm*72/25.4 for mm in (420,297))
    with pdf.open(stream=content, filetype="pdf") as doc:
        page = doc[0]
        for xref,layer in doc.get_ocgs().items():
            doc.xref_set_key(xref, "Name", pdf.get_pdf_str(layer["name"].upper()))
        k = width/page.rect.width
        # The renderer positions paths relative to the top left of the page.
        offset = height-page.rect.height*k
        page.set_mediabox(pdf.Rect(0,0,width,height))
        page.clean_contents()
        stream = page.get_contents()[0]
        matrix = f"q {k:.10f} 0 0 {k:.10f} 0 {offset:.8f} cm\n".encode()
        doc.update_stream(stream, matrix + doc.xref_stream(stream) + b"\nQ")
        return doc.tobytes(garbage=3, deflate=True)


def plot(doc, scale, path, layers=None):
    layers = layers or {}
    roles = {v["name"].casefold(): k for k, v in layers.items()}
    context = RenderContext(doc)
    for style, font, fallback in (("regular","arial.ttf","LiberationSans-Regular.ttf"),
                                  ("bold","arialbd.ttf","LiberationSans-Bold.ttf")):
        face = fonts.find_font_face(font)
        if "arial" not in face.family.lower():
            face = fonts.find_font_face(fallback)
        context.fonts[style] = face
    def theme(entity, props):
        # Arrow block geometry on layer zero inherits its parent dimension.
        if props.layer=="0":
            props.layer = "DIM"
        else:
            props.layer = roles.get(props.layer.casefold(), props.layer)
        pen = PENS.get(props.layer)
        if pen:
            props.color = pen[2]
            props.lineweight = layers.get(props.layer, {}).get("lineweight_mm", pen[1]/100)
    settings = layout.Settings(fit_page=False, scale=scale)
    box = BoundingBox2d([(0,0),(420/scale,297/scale)])
    page = layout.Page(420,297)
    cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE)
    for backend in (LayerSVG(),pymupdf.PyMuPdfBackend()):
        front = Frontend(context,backend,config=cfg)
        front.push_property_override_function(theme)
        front.draw_layout(doc.modelspace())
        if isinstance(backend,svg.SVGBackend):
            path.with_suffix(".svg").write_text(backend.get_string(page,settings=settings,render_box=box),
                                                 encoding="utf-8")
        else:
            content = backend.get_pdf_bytes(page,settings=settings,render_box=box)
            path.with_suffix(".pdf").write_bytes(_a3(content))
