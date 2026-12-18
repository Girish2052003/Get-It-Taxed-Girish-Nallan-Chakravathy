"""Small witnesses for routine CI. The release matrix checks all 96 combinations."""

import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from scripts import bounded_workbook_checks as matrix


class BoundedWorkbookChecks(unittest.TestCase):
    def test_native_tables_guided_reports_and_failure_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            rows = matrix.run_cases(Path(work), (("blank", -1, 1), ("prefilled", 0, None)))
        self.assertCountEqual(
            [(mode, state, filled) for mode in matrix.MODES for state, filled in (("verified", 3), ("partial", 1))],
            [(row["mode"], row["status"], row["filled"]) for row in rows],
        )
        self.assertTrue(any(row["mode"] == "hybrid" and row["requests"] for row in rows))

    def test_oracle_rejects_stale_invented_and_modified_results(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            case = matrix.fixture(root / "inputs", "prefilled", None, 1)
            expected = matrix.oracle(case, None, 1)
            path = root / "report.xlsx"
            book = load_workbook(case["template"])
            self.addCleanup(book.close)
            total, count = case["targets"]
            sheet = book[case["sheet"]]
            sheet[count] = 2
            sheet[total] = None
            book.save(path)
            matrix.verify_file(path, case, expected, guided=False)
            for cell, mutation in ((total, 9999), (total, 0), (total, "0"), (count, 1),
                                   (case["formula"], "=0"), ("Z77", 123)):
                with self.subTest(cell=cell, mutation=mutation):
                    original = sheet[cell].value
                    sheet[cell] = mutation
                    book.save(path)
                    with self.assertRaises(AssertionError):
                        matrix.verify_file(path, case, expected, guided=False)
                    sheet[cell] = original

    def test_finite_domain_has_every_ordered_pair_in_each_layout(self):
        expected = {(layout, first, second) for layout in ("blank", "prefilled")
                    for first in (-1, 0, 1, None) for second in (-1, 0, 1, None)}
        self.assertCountEqual(matrix.DOMAIN, expected)
        self.assertEqual(len(expected) * len(matrix.MODES), 96)
