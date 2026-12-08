"""An independent accepted workbook must catch errors the audit engine might share."""

import tempfile
import hashlib
import json
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from lxml import etree as ET
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from getittaxed import acceptance


SCOPE = {"company": "Example Trading", "branch": "East", "period_start": "2026-04-01", "period_end": "2026-09-30"}


def workbook(path, *, amount=100, cached="200", extra=False, hidden=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Review"
    sheet.append(["Retained amount", amount])
    sheet.append(["Twice the amount", "=B1*2"])
    sheet["B1"].number_format = "0.00"
    if extra:
        sheet["C9"] = 42
    other = book.create_sheet("Notes")
    other["A1"] = "All requirements are independently reviewed."
    other.sheet_state = "hidden" if hidden else "visible"
    book.save(path)
    book.close()
    with zipfile.ZipFile(path) as archive:
        parts = {n: archive.read(n) for n in archive.namelist()}
    root = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    value = root.find(".//s:c[@r='B2']/s:v", ns)
    value.text = cached
    parts["xl/worksheets/sheet1.xml"] = ET.tostring(root)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for n, value in parts.items():
            archive.writestr(n, value)


class FullAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.expected, self.actual = self.root / "accepted.xlsx", self.root / "candidate.xlsx"
        workbook(self.expected)
        workbook(self.actual)

    def compare(self, **overrides):
        params = dict(actual_scope=SCOPE, expected_scope=SCOPE, baseline_confirmed=True,
                      execution_status="verified")
        params.update(overrides)
        return acceptance.compare_workbooks(self.actual, self.expected, **params)

    def test_exact_independent_workbook_and_scope_pass(self):
        # A comparator that calls the execution engine is not an independent oracle.
        with mock.patch("getittaxed.execution.execute_task", side_effect=AssertionError("must not execute")):
            result = self.compare()
        self.assertTrue(result["accepted"], result)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["compared_cells"], 5)
        self.assertEqual(result["mismatch_count"], 0)
        self.assertEqual(result["formula_cells"], 1)

    def test_wrong_amount_and_formula_cache_both_fail(self):
        workbook(self.actual, amount=60, cached="120")
        result = self.compare()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["mismatch_count"], 2)
        self.assertEqual({(d["sheet"], d["cell"]) for d in result["differences"]},
                         {("Review", "B1"), ("Review", "B2")})

    def test_unexpected_populated_cell_is_not_silently_excluded(self):
        workbook(self.actual, extra=True)
        result = self.compare()
        self.assertFalse(result["accepted"])
        self.assertEqual(result["mismatch_count"], 1)
        self.assertEqual(result["differences"][0]["cell"], "C9")

    def test_stale_or_missing_formula_cache_is_not_evidence(self):
        workbook(self.actual, cached=None)
        result = self.compare()
        self.assertFalse(result["accepted"])
        self.assertTrue(any("cache" in d["category"] for d in result["differences"]))

    def test_different_branch_or_period_cannot_be_accepted(self):
        for changed in ({"branch": "West"}, {"period_end": "2026-06-30"}):
            with self.subTest(changed=changed):
                result = self.compare(expected_scope={**SCOPE, **changed})
                self.assertFalse(result["accepted"])
                self.assertTrue(any(i["category"] == "scope_mismatch" for i in result["issues"]))

    def test_matching_partial_audit_remains_unaccepted(self):
        result = self.compare(execution_status="partial")
        self.assertTrue(result["equivalent"])
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "incomplete")

    def test_confirmation_and_scope_are_required(self):
        for changed in ({"baseline_confirmed": False}, {"expected_scope": {}},
                        {"expected_scope": {**SCOPE, "period_end": "bad"}}):
            with self.subTest(changed=changed):
                result = self.compare(**changed)
                self.assertFalse(result["accepted"])
                self.assertTrue(result["issues"])

    def test_sheet_visibility_is_part_of_acceptance(self):
        workbook(self.actual, hidden=True)
        result = self.compare()
        self.assertFalse(result["accepted"])
        self.assertTrue(any(d["category"] == "sheet_structure" for d in result["differences"]))

    def test_equal_serial_with_different_excel_date_epoch_fails(self):
        for path, epoch in ((self.expected, None), (self.actual, CALENDAR_MAC_1904)):
            book = Workbook()
            if epoch is not None:
                book.epoch = epoch
            book.active["A1"] = 45292
            book.active["A1"].number_format = "yyyy-mm-dd"
            book.save(path)
            book.close()
        result = self.compare()
        self.assertFalse(result["accepted"], "Same serial in different date systems is not the same audit date.")
        self.assertTrue(any(d.get("part") == "date_system" for d in result["differences"]))

    def test_application_saves_full_receipt_without_promoting_audit_status(self):
        from getittaxed.config import atomic_json
        from getittaxed.service import Application
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        run = "a" * 32
        directory = app._run_path(run)
        directory.mkdir(parents=True)
        atomic_json(directory / "run.json", {"run_id": run, "status": "partial", "reports": [str(self.actual)],
                    "completed_branches": [{"report": str(self.actual), "scope": SCOPE, "status": "partial",
                                            "structure": {"sha256": hashlib.sha256(self.actual.read_bytes()).hexdigest()}}]})
        result = app.dispatch("acceptance.compare", {"run_id": run, "report_path": str(self.actual),
            "baseline_path": str(self.expected), "expected_scope": SCOPE, "baseline_confirmed": True})
        self.assertTrue(result["equivalent"])
        self.assertFalse(result["accepted"])
        self.assertEqual(app.record(run)["status"], "partial")
        receipt = json.loads(Path(result["receipt_path"]).read_text())
        self.assertEqual(receipt["compared_cells"], 5)
        self.assertEqual(len(app.record(run)["acceptance"]), 1)
        workbook(self.actual, amount=60)
        with self.assertRaisesRegex(ValueError, "changed"):
            app.dispatch("acceptance.compare", {"run_id": run, "report_path": str(self.actual),
                "baseline_path": str(self.expected), "expected_scope": SCOPE, "baseline_confirmed": True})


if __name__ == "__main__":
    unittest.main()
