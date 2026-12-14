"""A stored blank below an exact requested heading differs from a layout spacer."""
from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path
import tempfile
import time
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed import execution, sources, workbooks
from getittaxed.config import DEFAULTS
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.service import Application, final_accountability


class PreparedTableCells(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "form.xlsx"
        self.folder = self.root / "data"
        self.folder.mkdir()
        (self.folder / "journal.csv").write_text(
            "Company,Branch,Date,Ticket,Fee\n"
            "North Dock,Pier,2029-01-01,D-5,12.00\n"
            "North Dock,Pier,2029-01-01,D-1,12.40\n"
            "North Dock,Pier,2029-01-07,D-3,23.75\n"
            "North Dock,Pier,2029-01-07,D-3,23.75\n"
            "North Dock,Pier,2029-01-31,D-4,51.15\n"
            "North Dock,Pier,2029-02-01,D-2,99.00\n"
            "Outer Bay,Pier,2029-01-03,D-6,80.00\n"
            "North Dock,Pier,2029-01-04,D-7,-3.00\n", encoding="utf-8")
        self.fill = PatternFill("solid", fgColor="E6F3E9")
        self.suffix = " where Fee > 12; source header row is 1"

    def save(self, *, row=3, start=1, stride=1, change=None, summary=False):
        book = Workbook()
        if summary:
            cover = book.active
            cover.title = "Summary"
            cover.append(["Company", "North Dock"])
            cover.append(["Period", "2029-01-01 to 2029-01-31"])
            cover.append(["Branches", "Discover from source"])
            cover["A5"] = "Sum of Fee" + self.suffix
            cover["A6"] = "Count of rows" + self.suffix
            cover["B5"].fill = self.fill
            cover["B6"].fill = self.fill
            sheet = book.create_sheet()
        else:
            sheet = book.active
        sheet.title = "Activities"
        sheet.cell(row - 2, start, "List Ticket, Fee" + self.suffix)
        sheet.cell(row - 1, start, "Ticket")
        sheet.cell(row - 1, start + stride, "Fee")
        for col in range(start, start + stride + 1):
            sheet.cell(row, col).fill = self.fill
        if change:
            change(sheet)
        book.save(self.path)
        book.close()

    def plan(self, **kwargs):
        self.save(**kwargs)
        template = workbooks.inspect_template(self.path)
        inventory = sources.index_sources(self.folder, self.root / "index")
        plan = DeterministicPlanner(self.root / "planner").build(template, inventory)
        self.template, self.inventory = template, inventory
        return plan

    @staticmethod
    def cell(plan, address):
        return next(c for c in plan["cells"] if c["sheet"] == "Activities" and c["cell"] == address)

    def test_scoped_report_writes_both_prepared_cells_and_retains_repeats(self):
        self.save(summary=True)
        app = Application(self.root / "state")
        self.addCleanup(app.shutdown)
        app.store.save({**DEFAULTS, "network_mode": "offline", "allow_remote_ai": False, "profiles": [],
                        "max_workers": 1, "worker_selection": "manual", "adaptive_concurrency": False})
        started = app.start(dict(template_path=str(self.path), source_path=str(self.folder),
                                 output_dir=str(self.root / "reports"), execution_mode="deterministic"))
        end = time.monotonic() + 90
        while started["run_id"] in app.active and time.monotonic() < end:
            time.sleep(.05)
        self.assertNotIn(started["run_id"], app.active)
        record = app.record(started["run_id"])
        self.assertEqual(record["status"], "verified", record["issues"])
        self.assertEqual(record["summary"]["verified_cells"], 10)
        self.assertEqual(record["summary"]["required_cells"], 10)
        self.assertEqual(record["summary"]["unresolved_cells"], 0)
        report, = record["reports"]
        book = load_workbook(report, data_only=True)
        self.addCleanup(book.close)
        self.assertEqual(Decimal(str(book["Summary"]["B5"].value)), Decimal("111.05"))
        self.assertEqual(book["Summary"]["B6"].value, 4)
        sheet = book["Activities"]
        self.assertEqual([(t, Decimal(str(v))) for t, v in sheet.iter_rows(min_row=3, values_only=True)],
                         [("D-1", Decimal("12.40")), ("D-3", Decimal("23.75")),
                          ("D-3", Decimal("23.75")), ("D-4", Decimal("51.15"))])
        self.assertEqual(sheet["B3"].fill.fgColor.rgb[-6:], "E6F3E9")

    def test_exact_cited_offsets_own_only_prepared_columns(self):
        for row, start, stride in ((3, 1, 1), (12, 4, 3), (33, 25, 4)):
            with self.subTest(row=row, start=start, stride=stride):
                plan = self.plan(row=row, start=start, stride=stride)
                task, = plan["tasks"]
                end = f"{get_column_letter(start+stride)}{row}"
                self.assertEqual(self.cell(plan, end)["task_id"], task["id"])
                policy = execution.build_cell_input_policy(plan, self.template)
                self.assertNotIn("activities!" + end, policy["verified_blank_cells"])
                for col in range(start + 1, start + stride):
                    where = f"{get_column_letter(col)}{row}"
                    self.assertEqual(self.cell(plan, where)["kind"], "blank")
                    self.assertIn("activities!" + where, policy["verified_blank_cells"])

    def test_intentional_blanks_and_other_purposes_never_grant_ownership(self):
        def validation(sheet):
            rule = DataValidation(type="list", formula1='"red,blue"')
            sheet.add_data_validation(rule)
            rule.add("B3")

        for change in (lambda s: setattr(s["B3"], "comment", Comment("Manual entry", "Editor")),
                       lambda s: s.merge_cells("B3:C3"), validation,
                       lambda s: s.__setitem__("D9", "Leave B3 blank"),
                       lambda s: s.__setitem__("B3", "Manual figure"),
                       lambda s: s.__setitem__("B3", "=2+3"),
                       lambda s: s.__setitem__("D9", "Count rows at B3.")):
            with self.subTest(change=change):
                plan = self.plan(change=change)
                self.assertNotEqual(self.cell(plan, "B3").get("task_id"), self.cell(plan, "A3")["task_id"])

    def test_later_styled_blanks_and_manual_classifications_remain_protected(self):
        for follow in (False, True):
            with self.subTest(follow=follow):
                plan = self.plan(change=(lambda s: setattr(s["B4"], "fill", self.fill)) if follow else None)
                task, = plan["tasks"]
                context = dict(inventory=self.inventory, scope=plan["scope"], template_path=str(self.path))
                result = execution.execute_task(task, context)
                self.assertEqual(result["status"], "computed")
                if not follow:
                    plan = copy.deepcopy(plan)
                    cell = self.cell(plan, "B3")
                    cell.update(kind="blank", reason="Reserved by author")
                    cell.pop("task_id")
                _, writes, issues, summary = final_accountability(
                    plan, self.template, {"results": {task["id"]: result}, "issues": []})
                self.assertTrue(any(x["category"] == "output_ownership" for x in issues), issues)
                self.assertEqual(summary["verified_cells"], 0)
                self.assertFalse(any(w["cell"] == ("B4" if follow else "B3") for w in writes))


if __name__ == "__main__":
    unittest.main()
