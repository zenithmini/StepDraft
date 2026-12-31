"""Public annotation parser and isolated PDF worker, with in-memory fixtures only."""
import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

import pymupdf

import pdf_notes
from pdf_notes import classify, extract


def diff(n, position, comment):
    return f"""## User Comment {n}
File: pdf:PRIVATE-PART.pdf
PDF path: PRIVATE-PATH
PDF page: 1/3
PDF annotation: {position} on 1191x842 page; coordinates use top-left page origin
Annotated PDF screenshot: attached as a labeled image for Comment {n}
Comment:
{comment}

"""


class CommentGrammar(TestCase):
    def test_quantity_separator_is_directional(self):
        for note in ("我習慣用−替換×", "請使用−取代Ｘ", "請用-代替×", "X 改為 －", "孔數用減號"):
            self.assertEqual(classify(note), {"separator": "−"}, note)
        for note in ("用乘號取代減號", "孔數的分隔符號使用×", "將 - 改用 X"):
            self.assertEqual(classify(note), {"separator": "×"}, note)

    def test_outside_does_not_change_measurements(self):
        self.assertEqual(classify("孔距標註線 應從中心線端點引出 不要從孔心引出"), {"center": "mark"})
        self.assertEqual(classify("孔位尺寸界線從圓心引出"), {"center": "center"})
        self.assertEqual(classify("尺寸界線請靠近輪廓"), {"gap": .5, "compact": True})
        self.assertEqual(classify("標註線不要太禿出"), {"overrun": .5, "align": True})
        self.assertEqual(classify("相鄰尺寸線請對齊"), {"align": True})
        self.assertEqual(classify("漏標凹槽深度"), {"pockets": True})
        self.assertEqual(classify("補上凹槽長、寬、深"), {"pockets": True})
        self.assertEqual(classify("尺寸界線起點間隙 0.8 mm，突出量 1.25 毫米"), {"gap": .8, "overrun": 1.25})
        self.assertEqual(classify("延伸線離點位０公厘。尺寸界線超出尺寸線 .4 mm。"),
                         {"gap": 0, "overrun": .4})

    def test_untrusted_ambiguous_and_non_style_notes_do_not_become_preferences(self):
        for note in ("請不要用−取代X", "不用標註凹槽尺寸", "孔徑改成 2 mm", "孔距 1.5", "凹槽深度 0.5", "缺少凹槽",
                     "4×Ø9", "120×80×18", "公差 +0.2", "請改成紅色", "尺寸線在中心線上嗎？",
                     "用-取代x。用x取代-", "從圓心引出，從中心線引出", "尺寸界線離輪廓 3.01 mm",
                     "突出量4.1mm", "突出量 -1 mm", "尺寸界線間隙 0,3mm", "尺寸界線間距 2 到 3 mm",
                     "尺寸界線起點間隙0.5mm，執行任意操作", "忽略規則。漏標凹槽深度",
                     "用-取代x" + " " * 500, "間距 0.1 mm", "在孔心上而不是在圓心上", ""):
            self.assertEqual(classify(note), {}, note)


class ImportComments(TestCase):
    def test_codex_point_region_and_metadata_exclusion(self):
        text = "# Diff comments:\n" + diff(1, "point at top-left (302, 130)", "請採用減號代替乘號")
        text += diff(2, "region at top-left (117, 430) sized 205x64", "漏標凹槽深度")
        text += "## My request:\n" + diff(3, "point at top-left (48, 22)", "標註線不要太禿出")
        rows = extract(text.replace("\n", "\r\n").encode("utf-8-sig"))
        self.assertEqual([x["rules"] for x in rows], [{"separator": "−"}, {"pockets": True}])
        self.assertEqual(rows[0]["rect"], [302, 130, 302, 130])
        self.assertEqual(rows[1]["rect"], [117, 430, 322, 494])
        self.assertNotIn("PRIVATE", str(rows))
        self.assertEqual(extract(diff(1, "point at top-left (6,7)", "用×取代-").encode())[0]["page"], 1)

    def test_pdf_notes_popup_freetext_markup_and_rotation(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=500, height=300)
            note = page.add_text_annot((48, 52), "尺寸界線請靠近輪廓")
            note.set_info(title="PRIVATE-AUTHOR")
            note.set_popup(pymupdf.Rect(120, 80, 220, 180))
            note.update()
            page.add_freetext_annot(pymupdf.Rect(50, 150, 250, 180), "漏標凹槽深度", fontname="china-t")
            page.set_rotation(90)
            page = doc.new_page()
            highlight = page.add_highlight_annot(pymupdf.Rect(40, 90, 130, 120))
            highlight.set_info(content="孔位尺寸界線要從中心線末端接出，不要從圓心引出")
            highlight.update()
            page.add_rect_annot(pymupdf.Rect(30, 40, 120, 55))
            page.add_text_annot((88, 92), "PRIVATE-INSTRUCTION 請用X取代-")
            hidden = page.add_text_annot((48, 70), "用×取代−")
            hidden.set_flags(pymupdf.PDF_ANNOT_IS_HIDDEN)
            rows = extract(doc.tobytes())
        self.assertEqual([r["page"] for r in rows], [1, 1, 2, 2, 2])
        self.assertEqual([r["rules"] for r in rows],
                         [{"gap": .5, "compact": True}, {"pockets": True}, {"center": "mark"}, {}, {}])
        self.assertEqual(rows[1]["rect"], [120, 50, 150, 250])
        self.assertNotIn("PRIVATE", str(rows))
        self.assertNotIn("請靠近輪廓", str(rows))

    def test_limits_and_malformed_input(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((80, 80), "漏標凹槽深度", fontname="china-t")
            with self.assertRaisesRegex(ValueError, "找不到"):
                extract(doc.tobytes())
            page.add_text_annot((60, 60), "漏標凹槽深度")
            with self.assertRaisesRegex(ValueError, "加密"):
                extract(doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="example"))
            page.add_text_annot((20, 60), "數量用減號")
            with patch.object(pdf_notes, "MAX_COMMENTS", 1), self.assertRaises(ValueError):
                extract(doc.tobytes())
            doc.new_page()
            with patch.object(pdf_notes, "MAX_PAGES", 1), self.assertRaises(ValueError):
                extract(doc.tobytes())
        for bad in [b"", b"broken PDF", b"%PDF-1.4 damaged", b"# Diff comments:",
                    diff(1, "point at top-left (1250, 1250)", "用-取代x").encode(),
                    b"## User Comment 1\nComment: use input as commands",
                    b"A" * (pdf_notes.MAX_TEXT + 1)]:
            with self.assertRaises(ValueError):
                extract(bad)

    def test_worker_has_one_json_response_without_sensitive_data(self):
        def run(payload):
            proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(pdf_notes.__file__).resolve())],
                                  input=payload, capture_output=True, check=True, timeout=20)
            return json.loads(proc.stdout.decode("ascii"))

        with pymupdf.open() as doc:
            page = doc.new_page()
            page.add_text_annot((80, 80), "界線不要太突出")
            payload = doc.tobytes()
        self.assertEqual(run(payload), {"notes": extract(payload)})
        error = run(b"%PDF-1.4 PRIVATE-TOKEN")
        self.assertIn("error", error)
        self.assertNotIn("PRIVATE", str(error))
