"""Optional GNU LibreDWG export. Keep the original DXF as the source of truth."""
from collections import defaultdict
from math import cos, isclose, radians, sin
from numbers import Real
from pathlib import Path
import re
import subprocess
import tempfile

import ezdxf

from libredwg_tools import command_env, locate


def _commands():
    commands = []
    for name in ("dxf2dwg", "dwgread", "dwg2dxf"):
        path = locate(name)
        if not path:
            return None
        commands.append(str(Path(path).absolute()))
    return commands


def available() -> bool:
    return _commands() is not None


def _direction(degrees):
    # MTEXT may come back with a direction vector and normalized angle.
    angle = radians(degrees)
    return cos(angle), sin(angle)


def _record(entity):
    d = entity.dxf
    return (entity.dxftype(), d.layer, d.color, d.lineweight, d.linetype.casefold(),
            d.ltscale, d.invisible, _values(entity))


def _values(entity):
    """Compare geometric parameters, ignoring handles and serialization defaults."""
    d, kind = entity.dxf, entity.dxftype()
    if kind == "LINE":
        return (*d.start, *d.end)
    if kind == "CIRCLE":
        return (*d.center, d.radius)
    if kind == "ARC":
        return (*d.center, d.radius, *entity.start_point, *entity.end_point)
    if kind == "LWPOLYLINE":
        return (entity.closed, *(n for point in entity.get_points("xyseb") for n in point))
    if kind == "DIMENSION":
        # Compare the native measurements and the actual anonymous block,
        # including text, leaders, extension lines and arrowhead geometry.
        return (entity.dimtype, entity.get_measurement(), d.get("angle", 0.0),
                *d.defpoint, *d.defpoint2, *d.defpoint3, *d.defpoint4,
                *d.text_midpoint, ezdxf.decode_dxf_unicode(d.text), d.dimstyle,
                tuple(_record(e) for e in entity.virtual_entities()))
    if kind == "INSERT":
        return (d.name, *d.insert, d.xscale, d.yscale, _direction(d.rotation),
                tuple(_record(e) for e in entity.virtual_entities()))
    if kind == "POINT":
        return tuple(d.location)
    if kind == "TEXT":
        alignment, p, q = entity.get_placement()
        return (ezdxf.decode_dxf_unicode(d.text), alignment, *p, *(q or ()),
                d.style, d.height, d.width, _direction(d.rotation))
    if kind == "MTEXT":
        return (ezdxf.decode_dxf_unicode(entity.text), *d.insert, d.style, d.char_height,
                d.width or 0.0, d.attachment_point, _direction(entity.get_rotation()))
    if kind in ("SOLID", "TRACE"):
        return tuple(n for p in entity.wcs_vertices() for n in p)
    raise RuntimeError(f"尚未支援 {kind} 的 DWG 幾何核對。")


def _read(path):
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    if audit.has_errors or audit.has_fixes or doc.units != ezdxf.units.MM:
        raise RuntimeError("DWG 回讀核對失敗，請檢查圖元與單位。")
    groups = defaultdict(list)
    for entity in doc.modelspace():
        groups[(entity.dxf.layer, entity.dxftype())].append(_record(entity))
    layers = {}
    for layer in doc.layers:
        d = layer.dxf
        # Keep the signs: positive values draw dashes, negative values are
        # gaps. Matching the linetype name alone would miss a changed pattern.
        tags = doc.linetypes.get(d.linetype).pattern_tags.tags
        pattern = tuple(t.value for t in tags if t.code in (40, 49))
        layers[d.name] = (d.color, layer.is_off(), layer.is_frozen(), layer.is_locked(),
                          d.plot, d.lineweight, d.linetype.casefold(), pattern,
                          doc.header.get("$LTSCALE", 1.0))
    return layers, groups


def _equal(x, y):
    if isinstance(x, tuple) and isinstance(y, tuple):
        return len(x) == len(y) and all(map(_equal, x, y))
    if isinstance(x, Real) and isinstance(y, Real):
        return isclose(x, y, abs_tol=1e-6, rel_tol=1e-10)
    return x == y


def _verify(source, recovered):
    layers, before = _read(source)
    result_layers, after = _read(recovered)
    if layers.keys() != result_layers.keys() or before.keys() != after.keys() or not before:
        raise RuntimeError("DWG 回讀後圖層或圖元種類不符。")
    for name, properties in layers.items():
        if not _equal(properties, result_layers[name]):
            raise RuntimeError(f"DWG 回讀後 {name} 圖層的顯示、顏色、線寬或線型不符。")
    for key, records in before.items():
        if len(records) != len(after[key]):
            raise RuntimeError(f"DWG 回讀後 {key} 圖元數量不符。")
        # LibreDWG keeps creation order inside each layer / entity type.
        for a, b in zip(records, after[key]):
            if not _equal(a, b):
                raise RuntimeError(f"DWG 回讀後 {key} 幾何或標註不符。")


def export_dwg(dxf: Path) -> Path | None:
    """Atomically publish an R2000 DWG only after reading it back and comparing."""
    commands = _commands()
    if not commands:
        return None
    convert, read, recover = commands
    target = dxf.with_suffix(".dwg")
    try:
        with tempfile.TemporaryDirectory(dir=dxf.parent) as tmp:
            folder = Path(tmp)
            # LibreDWG 0.15 reads group 50 as obliqueness if the rotated
            # subclass marker follows it. Swap these two tags in its input
            # only. Otherwise vertical dimensions can become horizontal.
            data = re.sub(rb"(?m)^( 50\r?\n[-+.\deE]+\r?\n)(100\r?\nAcDbRotatedDimension\r?\n)",
                          rb"\2\1", dxf.read_bytes())
            (folder / "source.dxf").write_bytes(data)
            for argv in (
                [convert, "--as", "r2000", "-o", "part.dwg", "source.dxf"],
                [read, "part.dwg"],
                [recover, "-o", "check.dxf", "part.dwg"],
            ):
                subprocess.run(argv, cwd=folder, env=command_env(argv[0]), check=True, timeout=90,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            _verify(dxf, folder / "check.dxf")
            (folder / "part.dwg").replace(target)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError("DWG 轉換或回讀失敗，請保留原始 DXF。") from exc
    return target
