"""Public synthetic comparisons. No fixture is a professionally accepted baseline."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from lxml import etree as ET

from getittaxed.acceptance import S
from getittaxed.service import Application


class ComparisonHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        state = cls.root / "state"
        app = Application(state)
        cls.addClassCleanup(app.shutdown)
        run_id = app.dispatch("demo.start", {})["run_id"]
        until = time.monotonic() + 120
        while run_id in app.active and time.monotonic() < until:
            time.sleep(.025)
        record = app.record(run_id)
        if record["status"] != "verified":
            raise AssertionError(record["issues"])
        east, west = sorted(record["completed_branches"], key=lambda b: b["scope"]["branch"])
        cls.params = {"run_id": run_id, "report_path": east["report"]}
        cls.other = {**cls.params, "report_path": west["report"]}
        cls.scope = east["scope"]
        cls.ledger = Path(record["output_dir"]) / east["accountability"]["name"]
        # Change only a signed exact decimal and the generated narrative. Preserve
        # the original cached formula and every other physical package part.
        baseline = cls.root / "different.xlsx"
        with zipfile.ZipFile(east["report"]) as source, zipfile.ZipFile(baseline, "x") as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "xl/worksheets/sheet3.xml":
                    tree = ET.fromstring(content)
                    tree.find(f'.//{S}c[@r="B2"]/{S}v').text = "-300.30"
                    node = tree.find(f'.//{S}c[@r="B4"]')
                    for child in list(node):
                        node.remove(child)
                    node.set("t", "inlineStr")
                    ET.SubElement(ET.SubElement(node, S + "is"), S + "t").text = "Investigate the threshold."
                    content = ET.tostring(tree)
                target.writestr(name, content)
        cls.receipt = app.dispatch("acceptance.compare", {**cls.params, "expected_scope": cls.scope,
                                "baseline_confirmed": False, "baseline_path": str(baseline)})
        baseline.unlink()
        app.shutdown()
        cls.app = Application(state)
        cls.addClassCleanup(cls.app.shutdown)

    def review(self, **args):
        return self.app.dispatch("acceptance.review", {**self.params,
                                 "receipt_sha256": self.receipt["receipt_sha256"], **args})

    def test_scoped_reopen_sheets_rows_exact_text_and_recorded_observations(self):
        receipts = self.app.dispatch("acceptance.history", self.params)["receipts"]
        self.assertIn(self.receipt["receipt_sha256"], {r["receipt_sha256"] for r in receipts})
        self.assertFalse(self.app.dispatch("acceptance.history", self.other)["receipts"])
        self.assertFalse(self.receipt["accepted"])
        self.assertEqual(self.receipt["mismatch_count"], 2)
        sheets = self.review(view="sheets")["items"]
        self.assertEqual([s["differences"] for s in sheets], [0, 0, 2])
        self.assertEqual(sum(s["cells"] for s in sheets), self.receipt["compared_cells"])
        rows = self.review(view="rows", sheet="Summary")["items"]
        self.assertEqual([row["row"] for row in rows if row["differences"]], [2, 4])
        self.assertEqual(sum(row["formulas"] for row in rows), 1)
        observations = self.review(view="observations")["items"]
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["task"], "Summary!B4")
        self.assertEqual(observations[0]["expected"]["value"], "Investigate the threshold.")
        self.assertGreater(self.review(view="texts")["total"], len(observations))

    def test_unexplained_differences_stay_open_with_direct_and_upstream_evidence(self):
        saved = self.review()
        self.assertEqual(saved["status"], "mismatch")
        self.assertFalse(saved["baseline_confirmed"])
        self.assertIn("synthetic_sample", {issue["category"] for issue in saved["issues"]})
        self.assertEqual(self.receipt["execution_status"], "verified")
        differences = {row["cell"]: row for row in saved["items"]}
        self.assertEqual(set(differences), {"B2", "B4"})
        self.assertEqual(differences["B2"]["expected"]["value"], "-300.30")
        self.assertEqual(differences["B2"]["actual"]["value"], "300.3")
        task = differences["B2"]["task_evidence"][0]
        self.assertEqual(task["sources"][0]["file"], "transactions.csv")
        self.assertEqual([row[0][1] for row in task["task_row_examples"]], [3, 4])
        self.assertIn("Summary!B2", differences["B4"]["task_evidence"][0]["upstream"])
        self.assertEqual(self.app.record(self.params["run_id"])["status"], "verified")

    def test_other_user_replaced_receipt_cross_branch_and_altered_evidence_rejected(self):
        for args in (self.other, {"page": True}, {"receipt_sha256": "0"*64}, {"view": "custom"}):
            with self.assertRaises(ValueError):
                self.review(**args)
        with patch.object(self.app.memory, "_namespace_for_run", return_value="other"):
            with self.assertRaises(ValueError):
                self.review()
        path = Path(self.receipt["receipt_path"])
        original = path.read_bytes()
        try:
            path.write_bytes(original + b" ")
            with self.assertRaises(ValueError):
                self.review()
        finally:
            path.write_bytes(original)
        original = self.ledger.read_bytes()
        try:
            self.ledger.write_bytes(original + b" ")
            with self.assertRaises(ValueError):
                self.app.dispatch("acceptance.compare", {**self.params, "expected_scope": self.scope,
                    "baseline_confirmed": False, "baseline_path": self.app.record(self.params["run_id"])["template_path"]})
        finally:
            self.ledger.write_bytes(original)
        self.assertEqual(json.loads(path.read_bytes())["status"], "mismatch")
