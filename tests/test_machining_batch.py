"""The batch CLI uses the same native drawings and machining ledger as StepDraft."""
import csv
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import ezdxf
import pymupdf

from machining import store
from machining_batch import main

EX = Path(__file__).resolve().parents[1] / "examples" / "machining"
SAMPLE, VARIANT = str(EX / "sample.step"), str(EX / "variant.step")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return list(csv.DictReader(fp))


class Batch(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STEPDRAFT_DATA=str(self.out / "library")))

    def run_cli(self, code, *args):
        output = StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            result = main(["--out", str(self.out), *map(str, args)])
        self.assertEqual(result, code, output.getvalue())

    def test_collect_approve_and_draw(self):
        self.run_cli(0, "--reference", SAMPLE, EX / "reference.pdf",
                     "--reference", VARIANT, EX / "legend.csv")
        source = self.out / "candidates.csv"
        rules = rows(source)
        self.assertEqual(len(rules), 10)
        self.assertTrue(all(r["approved"] == "no" and r["evidence"] for r in rules))
        self.assertEqual({r["origin"] for r in rules},
                         {"sample.step / reference.pdf", "variant.step / legend.csv"})
        self.run_cli(1, "--rules", source, "--draw", SAMPLE)
        self.assertFalse((self.out / "sample").exists())
        for rule in rules:
            if rule["process"] == "grind":
                rule["approved"] = "yes"
        approved = self.out / "approved.csv"
        with approved.open("w", encoding="utf-8", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=rules[0])
            writer.writeheader()
            writer.writerows(rules)
        original = self.out / "sample"
        original.write_bytes(b"keep")
        self.run_cli(1, "--rules", approved, "--draw", SAMPLE, self.out / "missing.step", VARIANT)
        self.assertEqual(original.read_bytes(), b"keep")
        self.assertFalse((self.out / "library").exists())
        for name, stem in [("sample_2", "sample"), ("variant", "variant")]:
            base = self.out / name / stem
            with pymupdf.open(base.with_suffix(".pdf")) as pdf:
                self.assertGreaterEqual(len(pdf), 3)
            doc = ezdxf.readfile(base.with_suffix(".dxf"))
            self.assertTrue(doc.modelspace().query("DIMENSION"))
            self.assertIn("STEPDRAFT_MACHINING", doc.rootdict)
            features = rows(base.with_suffix(".machining.csv"))
            self.assertEqual([f["process"] for f in features if f["process"] != "unknown"], ["grind"])
            self.assertEqual(sum(bool(f["drawing_id"]) for f in features), 7)
            with ZipFile(base.with_suffix(".zip")) as archive:
                self.assertIn(f"{stem}.machining.csv", archive.namelist())

    def test_local_library_and_failed_reference(self):
        key = sha256(Path(SAMPLE).read_bytes()).hexdigest()
        rule = dict(kind="hole", color="#2476D5", process="drill")
        store.update(key, dict(approved=True, revision=0, add=[rule]))
        self.run_cli(1, "--reference", SAMPLE, self.out / "missing.pdf",
                     "--reference", SAMPLE, EX / "legend.csv",
                     "--use-library", "--orientation", "original", "--draw", SAMPLE)
        self.assertEqual(len(rows(self.out / "candidates.csv")), 5)
        report = json.loads((self.out / "sample/sample.json").read_text(encoding="utf-8"))
        self.assertIn("dimension_style", report)
        self.assertEqual(report["machining"]["counts"].get("drill"), 5)
        self.assertNotIn("grind", report["machining"]["counts"])
        self.assertEqual(len(store.load(key)["rules"]), 1)
