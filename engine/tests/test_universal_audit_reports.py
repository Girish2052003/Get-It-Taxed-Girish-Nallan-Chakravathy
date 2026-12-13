"""Reconstructed reports use synthetic offices, shifted headings and altered cutoffs."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from getittaxed import execution, publication, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from openpyxl import Workbook, load_workbook


class InvoiceSchedules(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = self.root / "source"
        self.files.mkdir()
        self.template = self.root / "report.xlsx"
        self.headings = [
            "Invoice Date",
            "Invoice No",
            "Client Name",
            "Revenue",
            "Cost",
            "Gross Profit",
            "Margin %",
        ]
        self.revision = 0

    def export(self, branch, *, nested=False, corrupt=False, extra=False, mismatched_period=False):
        book = Workbook()
        data = book.active
        for line in (
            "Cobalt Services",
            "Branch: " + branch,
            "Bill margin statement",
            "From: 01-Apr-26 To: " + ("29-Jun-26" if mismatched_period else "30-Jun-26"),
        ):
            data.append([line])
        data.append([])
        data.append(["Serial No", *self.headings])
        if nested:
            data.append([None, "Item Name", "Pack", "Qty", "Free", "Rate", "Cost", "Margin"])
        for index, (amount, cost, margin) in enumerate(
            ((100, 120, -20), (100, 115, -15), (120, 60, 50), (-100, -60, -40)), 1
        ):
            data.append(
                [
                    index,
                    f"2126-04-0{index}",
                    str(index).zfill(3),
                    "vendor",
                    amount,
                    cost,
                    amount - cost + int(corrupt),
                    margin,
                ]
            )
            if nested:
                data.append([None, "item", "pack", 2, 0, 20, 20, 50])
        if extra:
            data.append([None, "2126-04-10", "101", 3, 90, 120, -30, -33.33])
        data.append([None, None, None, "Total", None, None, None, -10])
        book.save(self.files / (branch + ".xlsx"))
        book.close()

    def plan(self, criterion="Above 15%", period="Q2 2126", display=None):
        book = Workbook()
        data = book.active
        data.title = "Summary"
        data["H3"] = "Company: Cobalt Services"
        data["H4"] = "Period: " + period
        data["D15"] = "List of invoices sold below cost"
        data["D16"] = "Gross loss " + criterion + " shown below"
        for col, heading in enumerate(reversed(self.headings), 4):
            data.cell(19, col, heading)
        if display:
            data["G20"].number_format = display
            from openpyxl.styles import Font
            data["G20"].font = Font(bold=True)
        book.save(self.template)
        book.close()
        self.revision += 1
        snapshot = workbooks.inspect_template(self.template)
        inv = sources.index_sources(self.files, self.root / "cache")
        plan = DeterministicPlanner(self.root / f"task{self.revision}").build(snapshot, inv)
        (self.task,) = plan["tasks"]
        self.context = {
            "inventory": inv,
            "scope": plan["scope"],
            "template_path": str(self.template),
            "upstream": {},
            "cell_input_policy": execution.build_cell_input_policy(plan, snapshot),
        }
        self.scopes = service.discover_scopes(plan, inv, context=self.context)

    def test_shifted_reordered_headings_branch_split_nested_rows_and_mutated_cutoff(self):
        self.export("Right")
        self.export("Left", nested=True)
        for criterion, count in (("Above 15%", 1), ("At least 15%", 2), ("more than 20%", 0)):
            self.plan(criterion)
            self.assertEqual("table", self.task["kind"], self.task["operation"].get("reason"))
            self.assertEqual({"Right", "Left"}, {s["branch"] for s in self.scopes})
            for scope in self.scopes:
                self.context["scope"] = scope
                result = execution.execute_task(self.task, self.context)
                self.assertEqual("computed", result["status"], result.get("reason"))
                self.assertEqual(count * 7, len(result["writes"]))
                self.assertEqual(4, result["evidence"]["invoice_reports"][0]["invoice_count"])
                self.assertTrue(execution.verify_task(self.task, result, self.context)["passed"])
                path = self.root / "saved.xlsx"
                workbooks.write_report(self.template, path, result["writes"])
                publication.verify_saved_report(self.template, path, result["writes"], [])
                saved = load_workbook(path, data_only=True)
                self.assertEqual("001" if count else None, saved.active["I20"].value)
                saved.close()
                for change in ("threshold", "source", "field", "remove"):
                    bad = deepcopy(self.task)
                    op = bad["operation"]
                    if change == "threshold":
                        op["invoice_margin"]["points"] = "0"
                    elif change == "remove":
                        del op["invoice_margin"]
                    elif change == "source":
                        op["relation"]["inputs"].pop()
                    else:
                        op["columns"][0]["field"] = "cost"
                    self.assertNotEqual("computed", execution.execute_task(bad, self.context)["status"])

    def test_century_span_uses_explicit_years_and_refuses_ambiguous_details(self):
        from getittaxed.invoice_reports import _day
        from getittaxed.relation_schema import RelationError
        self.export("Right")
        period = "01-Jan-1926 to 31-Dec-2126"
        path = self.files / "Right.xlsx"
        book = load_workbook(path)
        book.active["A4"] = "From: 01-Jan-1926 To: 31-Dec-2126"
        book.active["B7"] = "1926-01-01"
        book.active["B8"] = "2126-12-31"
        book.save(path)
        book.close()
        self.plan("at least 15%", period)
        self.assertEqual(self.task["kind"], "table", self.task["operation"].get("reason"))
        self.context["scope"] = self.scopes[0]
        result = execution.execute_task(self.task, self.context)
        self.assertEqual(result["status"], "computed", result.get("reason"))
        self.assertEqual(len(result["writes"]), 14)
        self.assertTrue(execution.verify_task(self.task, result, self.context)["passed"])
        with self.assertRaisesRegex(RelationError, "ambiguous"):
            _day("01-Jan-26", {"start": "1926-01-01", "end": "2126-12-31"})

    def test_long_literal_is_text_only_in_verified_presentation_layout(self):
        self.export("Right")
        original = self.files / "Right.xlsx"
        book = load_workbook(original)
        exact = "100.00000000000001"
        book.active["E7"] = exact
        book.save(original)
        book.close()
        for fmt, dependent in ((None, False), ("General", False), ("0.00", False), ("General", True)):
            self.plan(display=fmt)
            self.context["scope"] = self.scopes[0]
            if dependent:
                self.context["cell_input_policy"]["presentation_tables"] = []
            result = execution.execute_task(self.task, self.context)
            self.assertEqual("computed", result["status"], result.get("reason"))
            self.assertTrue(execution.verify_task(self.task, result, self.context)["passed"])
            if dependent or fmt not in (None, "General"):
                self.assertTrue(workbooks.precision_issues(result["writes"]))
                continue
            self.assertEqual(exact, result["evidence"]["exact_decimal_text"]["cells"][0]["observed_decimal"])
            self.assertFalse(workbooks.precision_issues(result["writes"]))
            saved = self.root / "exact.xlsx"
            workbooks.write_report(self.template, saved, result["writes"])
            publication.verify_saved_report(self.template, saved, result["writes"], [])
            book = load_workbook(saved, data_only=True)
            self.assertEqual(exact, book.active["G20"].value)
            book.close()

    def test_cross_export_invoice_conflict_blocks_even_a_second_record_below_cutoff(self):
        self.export("Right")
        original = self.files / "Right.xlsx"
        book = load_workbook(original)
        book.active["F7"] = 102
        book.active["G7"] = -2
        book.active["H7"] = -2
        book.save(self.files / "second.xlsx")
        book.close()
        self.plan()
        self.context["scope"] = self.scopes[0]
        result = execution.execute_task(self.task, self.context)
        self.assertEqual("contradictory", result["category"])

    def test_contradictory_profit_or_ambiguous_line_cannot_be_published(self):
        for options in ({"corrupt": True}, {"nested": True, "extra": True}, {"mismatched_period": True}):
            self.export("West", **options)
            self.plan()
            if self.task["kind"] == "table":
                self.context["scope"] = self.scopes[0]
                self.assertEqual("unresolved", execution.execute_task(self.task, self.context)["status"])
            else:
                self.assertEqual("unresolved", self.task["kind"])
