"""Read local drawing comments, never document text, and emit only typed preferences."""
import math
import re
import sys
import unicodedata

MAX_PDF = 16 * 1024 * 1024
MAX_TEXT = 256 * 1024
MAX_PAGES = 40
MAX_COMMENTS = 200
MAX_COMMENT = 400
MAX_COORD = 100000


class _InputError(ValueError):
    """Only these fixed messages are safe to send back to the UI."""


# Match a whole instruction. A word such as "中心線" inside a question,
# an instruction to a model, or a note about a part dimension is not evidence.
_LINE = r"(?:尺寸線|(?:尺寸|外形)?(?:標註線|標示線|標注線|延伸線|界線))"
_HOLE = r"(?:孔位|孔距|孔心|孔的)?(?:尺寸)?(?:標註線?|標示線?|標注線?|延伸線|界線|線)?"
_AT = r"(?:應該|應|要|會|請|改為|改成)?(?:標註|標示|標注|標|畫|接)?(?:在|從|由|於)"
_WHERE = r"(?:孔的?|圓的?)?(中心線|圓心|孔心)(?:上|的?末端|的?端點|的?外端)?(?:接出|引出|起算|開始|延伸|拉出|起標|標註)?"
_MARK = re.compile(_HOLE + _AT + _WHERE + rf"(?:(?:而)?(?:不是|不要|並非|非)(?:{_AT})?{_WHERE})?")
_LABEL = r"(?:孔位|孔數|孔註|孔徑|圓角|數量|個數|重複尺寸)的?(?:數量|標註|標示|分隔符號?|符號|分隔)?"
_USE = r"(?:請|會|要|統一|改)?(?:用|使用|採用|以|改成|改為|換成)"
_GAP = r"(?:起點(?:間隙|間距|距離|偏移量?)?|間隙|間距|偏移量?|(?:離|距離?|與)(?:外形|輪廓|切點|點位|工件|物件|基準點)(?:的?距離|間隙|間距)?)"
_OVER = r"(?:[突凸禿]出(?:量|長度)?|超出(?:尺寸線)?(?:的?長度|量)?|延伸量)"
_LENGTH = re.compile(
    rf"(?P<line>{_LINE})?(?:的)?(?:(?P<gap>{_GAP})|{_OVER})"
    r"(?:請|要)?(?:改為|改成|設為|設定為|保留|留|為|=|:)?(?P<mm>\d{1,2}(?:\.\d{1,3})?|\.\d{1,3})(?:mm|毫米|公厘)?"
)
_SLOT = r"(?:凹槽|口袋|槽口|槽)(?:的)?(?:尺寸|長寬深(?:度)?|長度|寬度|深度|長|寬|深)?"
_MISSING = r"(?:漏標(?:註|示)?|缺少|缺漏|未標(?:註|示)?|沒(?:有)?標(?:註|示)?|少標(?:註|示)?)"
_ADD = r"(?:請|需|需要|記得|要|應)?(?:補(?:上|標註|標示|標)?|標(?:示|註|注))(?:上|出)?"
_CLOSE = r"(?:輪廓|外形|點位|切點|標註點|基準點|工件|物件)"


def _clause(s):
    s = re.sub(r"^(?:麻煩|請|希望)?(?:我們|我)?(?:習慣|一般|通常|都)?", "", s)
    m = _MARK.fullmatch(s)
    if m:
        value, other = m.groups()
        if other and (value == "中心線") == (other == "中心線"):
            return {}
        return {"center": "mark" if value == "中心線" else "center"}

    m = _LENGTH.fullmatch(s)
    if m:
        # Bare "間距" may be hole pitch. Require an extension-line subject.
        if m["gap"] and not m["line"] and not m["gap"].startswith("起點"):
            return {}
        v = float(m["mm"])
        key, limit = ("gap", 3) if m["gap"] else ("overrun", 4)
        return {key: v} if 0 <= v <= limit else {}

    if re.fullmatch(rf"(?:{_LINE})?(?:我們|我)?(?:不會|不要|不應|別|勿)離{_CLOSE}太遠", s) or re.fullmatch(
        rf"{_LINE}(?:請|要|應)?(?:靠近|接近|貼近){_CLOSE}(?:一點)?", s
    ):
        return {"gap": .5, "compact": True}
    if re.fullmatch(rf"(?:{_LINE})?(?:不要|別|勿)(?:特別|太|過度)?[突凸禿]出(?:太多|太長)?", s):
        return {"overrun": .5, "align": True}
    if re.fullmatch(r"(?:相鄰|連續|同側|兩段)?(?:的)?尺寸(?:線|標註|界線|鏈)?(?:請|要|應|需)?"
                    r"(?:對齊|排齊|共線|同高|共用基線|(?:排)?在同一(?:條)?(?:水平線|基線|直線|線)上?)", s):
        return {"align": True}
    if re.search("尺寸|長|寬|深|標", s) and re.fullmatch(
        rf"(?:{_SLOT}{_MISSING}|(?:{_MISSING}|{_ADD}){_SLOT}|{_SLOT}{_ADD})", s
    ):
        return {"pockets": True}

    s = re.sub("乘號|叉號|x", "×", s)
    s = re.sub("減號|負號|短橫線?|橫槓", "−", s)
    m = re.fullmatch(rf"(?:{_LABEL})?{_USE}([−×])(?:來)?(?:取代|代替|替換)([−×])", s)
    if m and m[1] != m[2]:
        return {"separator": m[1]}
    m = re.fullmatch(rf"(?:{_LABEL})?(?:將|把)?([−×])(?:改為|改成|換成|改用|改|→|−>)([−×])", s)
    if m and m[1] != m[2]:
        return {"separator": m[2]}
    m = re.fullmatch(rf"{_LABEL}{_USE}([−×])", s)
    return {"separator": m[1]} if m else {}


def classify(text: str) -> dict:
    """Never accept a fragment of an ambiguous, contradictory or oversized comment."""
    if not isinstance(text, str) or len(text) > MAX_COMMENT or not text.strip():
        return {}
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[-–—]", "−", text)
    if re.search(r"\d(?:\s*[,;、。]\s*|\s+)\d", text):
        return {}  # Never concatenate separate numbers into a spacing.
    parts = [re.sub(r"\s+", "", s) for s in re.split(r"[,;、。\n]+", text) if s.strip()]
    if not parts:
        return {}
    combined = _clause("".join(parts))
    if combined or len(parts) == 1:
        return combined
    rules = {}
    for part in parts:
        changes = _clause(part)
        if not changes or any(rules.get(k, v) != v for k, v in changes.items()):
            return {}
        rules.update(changes)
    return rules


def _row(page, rect, text):
    if not all(math.isfinite(v) and 0 <= v <= MAX_COORD for v in rect):
        raise _InputError("批註座標超出範圍。")
    rules = classify(text)
    status = "已辨識標註偏好" if rules else "批註語意不明或超出支援範圍，已略過"
    if not text.strip():
        status = "無文字說明，已略過"
    return dict(page=page, rect=[round(v, 2) for v in rect], rules=rules, status=status)


def _pdf(payload):
    import pymupdf

    if __name__ == "__main__":
        pymupdf.set_messages(stream=sys.stderr)
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)

    # Popup text lives in the parent's Contents. Do not inspect attachments,
    # document text, annotation authors, appearance layers, actions or scripts.
    kinds = [pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_FREE_TEXT, pymupdf.PDF_ANNOT_LINE,
             pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE, pymupdf.PDF_ANNOT_POLYGON,
             pymupdf.PDF_ANNOT_POLY_LINE, pymupdf.PDF_ANNOT_HIGHLIGHT, pymupdf.PDF_ANNOT_UNDERLINE,
             pymupdf.PDF_ANNOT_SQUIGGLY, pymupdf.PDF_ANNOT_STRIKE_OUT, pymupdf.PDF_ANNOT_CARET,
             pymupdf.PDF_ANNOT_INK]
    hidden = pymupdf.PDF_ANNOT_IS_INVISIBLE | pymupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.PDF_ANNOT_IS_NO_VIEW
    with pymupdf.open(stream=payload, filetype="pdf") as doc:
        if doc.needs_pass or doc.metadata.get("encryption") or not 1 <= doc.page_count <= MAX_PAGES:
            raise _InputError("請提供未加密、不超過 40 頁的 PDF。")
        count = 0
        for page in doc:
            count += sum(kind in kinds for _, kind, _ in page.annot_xrefs())
            if count > MAX_COMMENTS:
                raise _InputError("批註超過 200 筆，請分批匯入。")
            for annot in page.annots(types=kinds):
                if annot.flags & hidden:
                    continue
                area = (annot.rect * page.rotation_matrix) & page.rect
                if not area.is_empty:
                    yield _row(page.number + 1, area, annot.info.get("content") or "")


_HEADER = re.compile(r"(?mi)^[ \t]*##[ \t]+User Comment[ \t]+\d+[ \t]*$")
_POSITION = re.compile(
    r"(point|region) at top-left\s*\(([\d.]+),\s*([\d.]+)\)"
    r"(?: sized ([\d.]+)\s*x\s*([\d.]+))? on ([\d.]+)\s*x\s*([\d.]+) page(?:;.*)?", re.I
)


def _diff(payload):
    if len(payload) > MAX_TEXT:
        raise _InputError("批註文字超過 256 KiB，請分批匯入。")
    error = "請提供含頁碼、標記座標及 Comment 的 PDF 批註文字。"
    try:
        text = payload.decode("utf-8-sig").strip().replace("\r\n", "\n")
    except UnicodeError:
        raise _InputError(error) from None
    if not text.startswith(("# Diff comments:", "## User Comment ")):
        raise _InputError(error)
    text = re.split(r"(?mi)^[ \t]*## My request:", text, 1)[0]
    blocks = _HEADER.split(text)[1:]
    if not blocks or len(blocks) > MAX_COMMENTS:
        raise _InputError("請提供 1 到 200 筆 PDF 批註。")
    for block in blocks:
        # Only read explicit page, rectangle and comment fields. Ignore paths.
        sections = re.split(r"(?mi)^[ \t]*Comment[ \t]*:", block)
        if len(sections) != 2:
            raise _InputError(error)
        fields, comment = sections
        pages = re.findall(r"(?mi)^[ \t]*PDF page:\s*(\d{1,3})\s*/\s*(\d{1,3})[ \t]*$", fields)
        positions = re.findall(r"(?mi)^[ \t]*PDF annotation:[ \t]*(.+)$", fields)
        if len(pages) != 1 or len(positions) != 1:
            raise _InputError(error)
        page, total = map(int, pages[0])
        m = _POSITION.fullmatch(" ".join(positions[0].split()))
        if not 1 <= page <= total <= MAX_PAGES or not m or (m[1].lower() == "region") != bool(m[4]):
            raise _InputError(error)
        try:
            x, y, w, h, width, height = (float(v or 0) for v in m.groups()[1:])
        except ValueError:
            raise _InputError(error) from None
        if not (0 < width <= MAX_COORD and 0 < height <= MAX_COORD and
                x + w <= width and y + h <= height and (not m[4] or min(w, h) > 0)):
            raise _InputError(error)
        yield _row(page, (x, y, x+w, y+h), comment.strip())


def extract(payload: bytes) -> list:
    """Return one local, display-space record for each visible drawing comment."""
    if not isinstance(payload, bytes) or not payload or len(payload) > MAX_PDF:
        raise _InputError("請提供不超過 16 MiB 的 PDF 或批註文字。")
    try:
        rows = list(_pdf(payload) if payload[:64].lstrip().startswith(b"%PDF-") else _diff(payload))
    except _InputError:
        raise
    except Exception:
        raise _InputError("無法讀取 PDF 批註，請確認檔案未損壞或加密。") from None
    if not rows:
        raise _InputError("找不到可讀取的 PDF 批註。請保留註解再儲存，或貼上原始批註文字。")
    return rows


if __name__ == "__main__":
    import json

    try:
        result = {"notes": extract(sys.stdin.buffer.read(MAX_PDF+1))}
    except _InputError as exc:
        result = {"error": str(exc)}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
