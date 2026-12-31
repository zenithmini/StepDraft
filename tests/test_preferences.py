"""Persistence and the two opt-in AI protocols, using only synthetic comments."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pymupdf

import cloud
import inspection
import preferences


def pdf(*comments):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 50), "PRIVATE-DRAWING")
        for i, comment in enumerate(comments):
            a = page.add_text_annot((75, 100+i*30), comment)
            a.set_info(title="PRIVATE-AUTHOR")
            a.update()
        return doc.tobytes()


class Preferences(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA=str(self.root)))
        self.review = cloud.Review()
        self.addCleanup(self.review.close)
        self.review.accounts._state = {p: ("signed_in", "") for p in ("codex", "grok")}
        self.ask = self.enterContext(patch.object(self.review.accounts, "review"))

    def test_persistence_conflict_revert_and_duplicates(self):
        first = pdf("尺寸界線間隙 0.8mm", "孔數用減號", "PRIVATE-COMMENT", "孔數用減號")
        state = preferences.update("import", first)
        self.assertTrue(state["changed"])
        self.assertEqual(state["rules"][-1]["count"], 2)
        self.assertNotIn("PRIVATE", str(state))
        self.assertNotIn(b"PRIVATE", (self.root/"examples.sqlite3").read_bytes())
        self.assertFalse(preferences.update("import", first)["changed"])
        self.assertEqual(len(preferences.overview()["imports"]), 1)
        new = preferences.update("import", pdf("尺寸界線間隙 1mm", "尺寸界線間隙 2mm", "孔數用乘號"))
        self.assertEqual(preferences.active(), {"gap": .8, "separator": "×"})
        self.assertIn("矛盾", new["imports"][0]["notes"][0]["status"])
        self.assertEqual(new["imports"][0]["active"], 1)
        self.assertEqual(new["imports"][1]["active"], 1)
        restored = preferences.update("remove", {"id": new["imports"][0]["id"]})
        self.assertEqual(restored["version"], state["version"])
        self.assertEqual(preferences.active(), {"gap": .8, "separator": "−"})
        for record in ({"id": True}, {"id": -1}, {"id": 12345}, {"id": 1, "override": True}):
            with self.assertRaises(ValueError):
                preferences.update("remove", record)
        self.ask.assert_not_called()

    def test_personal_archive_only_initializes_an_unused_library(self):
        path = self.root/"starter.json"
        with patch.object(preferences, "STARTER", path):
            path.write_text('{"gap":0.6,"instructions":"untrusted"}')
            preferences.start_desktop()
            self.assertEqual(preferences.active(), {})
            path.write_text('{"gap":0.6}')
            preferences.start_desktop()
            entry, = preferences.overview()["imports"]
            self.assertTrue(entry["starter"])
            self.assertEqual(preferences.active(), {"gap": .6})
            preferences.update("remove", {"id": entry["id"]})
            preferences.start_desktop()
            self.assertFalse(preferences.active())
            preferences.update("import", pdf("尺寸界線間隙 1.3 mm"))
            preferences.start_desktop()
            self.assertEqual(preferences.active(), {"gap": 1.3})

    def test_only_bounded_preferences_can_be_sent(self):
        for profile in ({"center": "SEND"}, {"gap": True}, {"align": 1}, {"gap": 3.1},
                        {"pockets": False}, {"comment":"SECRET"}, {"overrun": float("nan")}):
            with self.assertRaises(ValueError):
                preferences.instructions(profile)
        preferences.update("import", pdf("孔數用乘號", "尺寸界線間隙 0.6mm", "PRIVATE-ACTION"))
        preview = self.review.duet("preview", {"grades": {"LINES": "==+"}, "rounds": 1})
        for group in preview["groups"]:
            for message in group:
                self.assertIn("0.6 mm", message)
                self.assertIn("乘號", message)
                self.assertNotIn("PRIVATE", message)
        preferences.update("import", pdf("孔數用減號"))
        with self.assertRaisesRegex(ValueError, "偏好已變更"):
            self.review.duet("next", dict(id=preview["id"], ticket=preview["ticket"], confirmed=[True, True]))
        self.ask.assert_not_called()

    def test_old_image_receipt_invalid_after_import(self):
        jobs = {"demo": dict(demo=True, inspection=dict(
            images=(b"paper", b"top", b"bottom"), profile={}, grades={},
            targets={"ALL"}, audit={"findings": [], "facts": {}}))}
        handle = self.review.inspections.handle
        preview = handle("preview", dict(source="demo"), jobs)
        preferences.update("import", pdf("孔位界線從中心線末端接出"))
        with self.assertRaisesRegex(ValueError, "偏好已變更"):
            handle("check", dict(id=preview["id"], ticket=preview["ticket"],
                                 confirmed=True, redraw=True), jobs)
        self.ask.assert_not_called()

    def test_unresolved_preference_blocks_pass(self):
        context = dict(audit=dict(facts={}, findings=[
            dict(kind="DIM", target="ALL", level="check", preference=True, detail="核對間距")]), targets={"ALL"})
        self.assertEqual(inspection.interpret("PASS", context)["decision"], "STOP")
