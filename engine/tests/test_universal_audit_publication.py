"""Verify actual desktop-engine publication gates on generated styled reports."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font


class ReportPublication(unittest.TestCase):
    def test_blank_detail_cells_and_precision_policy_run_through_the_cli(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            files = root / "exports"
            files.mkdir()
            columns = ["Date", "Invoice No", "Client name", "Sale", "Cost", "GP", "Margin %"]
            book = Workbook()
            for row in [
                ["Stage"],
                ["Branch: Blue"],
                ["Statement"],
                ["From: 2026-01-01 To: 2026-12-31"],
                [],
                ["Serial number", *columns],
                [1, "2026-03-01", "017", "A", "100.00000000000001", 120, -20, -20],
                [2, "2026-03-02", "018", "B", 200, 260, -60, "-30.00000000000001"],
                [None, None, None, "Total"],
            ]:
                book.active.append(row)
            book.save(files / "one.xlsx")
            book.close()
            caption = "List of invoices sold below cost - check external support"
            for case in ("general", "numeric", "occupied"):
                book = Workbook()
                for row in [
                    ["Company: Stage"],
                    ["Period: Calendar year 2026"],
                    [caption],
                    ["Gross loss above 15%"],
                    columns,
                ]:
                    book.active.append(row)
                for row in book.active.iter_rows(min_row=6, max_row=13, max_col=7):
                    for cell in row:
                        cell.font = Font(bold=True)
                if case == "occupied":
                    book.active["B7"] = "retain"
                if case == "numeric":
                    book.active["D6"].number_format = "0.00"
                template = root / (case + ".xlsx")
                book.save(template)
                book.close()
                process = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "getittaxed",
                        "run",
                        "--mode",
                        "deterministic",
                        "--data-dir",
                        str(root / case),
                        "--source",
                        str(files),
                        "--template",
                        str(template),
                        "--output",
                        str(root / ("out" + case)),
                    ],
                    capture_output=True,
                    timeout=60,
                )
                receipt = json.loads(next((root / case).glob("runs/*/run.json")).read_text())
                categories = {i["category"] for i in receipt["issues"]}
                self.assertTrue(receipt.get("reports"), (categories, process.stderr[:250]))
                saved = load_workbook(receipt["reports"][0], data_only=True)
                self.assertEqual(caption, saved.active["A3"].value)
                if case == "general":
                    self.assertIn("exact_decimal_text", categories)
                    ledger = json.loads(next((root / ("out"+case)).rglob("*-accountability.json")).read_bytes())
                    wording = next(c for c in ledger["cells"] if c["cell"] == "A3")
                    self.assertEqual("unresolved", wording["status"])
                    self.assertNotIn("decimals", wording["reason"])
                    self.assertNotIn("evidence_ref", wording)
                    self.assertEqual("100.00000000000001", saved.active["D6"].value)
                    self.assertEqual("-30.00000000000001", saved.active["G7"].value)
                    self.assertEqual("018", saved.active["B7"].value)
                    self.assertEqual(14, receipt["summary"]["verified_cells"])
                else:
                    self.assertIn("excel_precision" if case == "numeric" else "output_ownership", categories)
                    self.assertIsNone(saved.active["D6"].value)
                    if case == "occupied":
                        self.assertEqual("retain", saved.active["B7"].value)
                saved.close()
