"""Local CAD conventions. Only bounded, supported properties become candidates."""
from collections import Counter, defaultdict
import json
import re

# Keep CAD imports in the disposable worker, never in the web process.
ALIASES = {
    "PROFILE": ("OUTLINE", "VISIBLE", "OBJECT", "外形", "輪廓", "外形線", "輪廓線", "實線"),
    "CENTER": ("CENTRE", "CENTERLINE", "中心", "中心線", "軸線"),
    "HIDDEN": ("HIDE", "HIDDENLINE", "隱藏線", "隠れ線", "隱線", "虛線"),
    "DIM": ("DIMENSION", "DIMS", "尺寸", "標註", "寸法", "尺寸線"),
    "TEXT": ("文字", "文字註記"), "FRAME": ("BORDER", "圖框", "圖枠", "図枠"),
    "TABLE": ("表格", "表"), "NOTE": ("NOTES", "註記", "備註"),
    "HOLE-CALL": ("孔註",), "HOLE-ID": ("孔號",), "ISO": ("等角圖",),
}
RANGES = {"dimasz": (1, 5), "dimgap": (0, 2), "dimexo": (0, 3), "dimexe": (0, 4)}
OPTIONS = {"dimdec": range(7), "dimzin": (0, 4, 8, 12), "dimtad": (0, 1)}


def majority(counts):
    if counts:
        value, n = counts.most_common(1)[0]
        if n * 2 > counts.total():
            return value


def _role(name, line):
    tokens = re.split(r"[-_ .]+", name.upper())
    for role, aliases in ALIASES.items():
        if name.upper() == role or tokens[-1] in (role, *aliases):
            return role
    if line in ("JIS-CENTER", "JIS-HIDDEN"):
        return line[4:]


def extract(doc):
    """Use native entities only. No source text, blocks or measured values."""
    from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS
    from ezdxf.lldxf.validator import is_valid_layer_name
    from ezdxf import decode_dxf_unicode

    counts = Counter()
    dim_layers = Counter()
    settings = defaultdict(Counter)
    for layout in doc.layouts:
        for e in layout:
            key = e.dxf.layer.casefold()
            counts[key] += 1
            if e.dxftype() != "DIMENSION":
                continue
            dim_layers[key] += 1
            if doc.units != 4 or e.dimtype not in (0, 1):
                continue
            try:
                style = e.override()
                if style.get("dimlunit", 2) != 2:
                    continue
                for k, (low, high) in RANGES.items():
                    value = style.get(k)
                    if isinstance(value, (int, float)) and low <= value <= high:
                        settings[k][round(value, 3)] += 1
                for k, options in OPTIONS.items():
                    value = style.get(k)
                    if value in options:
                        settings[k][int(value)] += 1
            except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError):
                continue

    candidates = defaultdict(list)
    unmapped = []
    dim = majority(dim_layers)
    for key, _ in counts.most_common():
        if key not in doc.layers or key in ("0", "defpoints"):
            continue
        layer = doc.layers.get(key)
        d = layer.dxf
        name = decode_dxf_unicode(d.name)
        if (not name or len(name) > 80 or not name.isprintable() or name.strip() != name
                or not is_valid_layer_name(name) or "|" in name or name.upper() in ("0", "DEFPOINTS")
                or layer.is_off() or layer.is_frozen() or not d.plot or not 1 <= d.color <= 255):
            continue
        line = d.linetype.upper()
        if re.fullmatch(r"CENT(?:ER|RE)(?:2|X2)?", line):
            line = "JIS-CENTER"
        elif re.fullmatch(r"(?:DASHED|HIDDEN)(?:2|X2)?", line):
            line = "JIS-HIDDEN"
        elif line == "CONTINUOUS":
            line = "Continuous"
        role = "DIM" if key == dim else _role(name, line)
        if (role == "DIM" and key != dim) or (name.upper() in ALIASES and name.upper() != role):
            continue
        item = dict(name=name, aci=d.color)
        if d.lineweight in VALID_DXF_LINEWEIGHTS and d.lineweight >= 0:
            item["weight"] = d.lineweight
        if line in ("JIS-CENTER", "JIS-HIDDEN", "Continuous"):
            item["line"] = line
        if role:
            candidates[role].append(item)
        else:
            unmapped.append(item)
    for items in candidates.values():
        if len(items) > 1:
            unmapped.extend(items)
    return {"dimensions": {k: majority(v) for k, v in settings.items() if majority(v) is not None},
            "unmapped": unmapped[:24],
            "layers": {k: v[0] for k, v in candidates.items() if len(v) == 1}}


def consensus(rows):
    """One vote per approved example per observed property or whole layer."""
    votes = defaultdict(Counter)
    for row in rows:
        rules = json.loads(row)
        for group in ("dimensions", "layers"):
            for key, value in rules.get(group, {}).items():
                votes[group, key][json.dumps(value, sort_keys=True)] += 1
    result = {"dimensions": {}, "layers": {}, "support": {}, "conflicts": []}
    for (group, key), counts in votes.items():
        winner = majority(counts)
        if winner is None:
            result["conflicts"].append(key)
            continue
        result[group][key] = json.loads(winner)
        result["support"][key] = [counts[winner], counts.total()]
    names = Counter(v["name"].casefold() for v in result["layers"].values())
    for role, v in list(result["layers"].items()):
        reserved = v["name"].upper()
        if names[v["name"].casefold()] > 1 or (reserved in ALIASES and reserved != role):
            del result["layers"][role]
            del result["support"][role]
            result["conflicts"].append(role)
    return result
