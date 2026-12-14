"""Calendar-cell cutoffs remain tied to current workbook values, epochs and exact predicates."""
import copy
from datetime import date, datetime
from decimal import Decimal
import unittest

from openpyxl import load_workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900
from openpyxl.workbook.defined_name import DefinedName

from getittaxed import execution, workbooks
from getittaxed.deterministic.compiler import _bound_filter_cells
from getittaxed.deterministic.language import condition, RuleError
from engine.tests.verified_output_case import VerifiedOutputCase


class CalendarInputTests(VerifiedOutputCase):
    def setUp(self):
        super().setUp()
        self.records([{"Event": "2026-03-30", "Amount": "1"}, {"Event": "2026-03-31", "Amount": "2"},
                      {"Event": "2026-04-01", "Amount": "4"}, {"Event": "2026-04-02", "Amount": "8"}])
        self.settings = self.book.create_sheet("Current Limits")
        self.book.defined_names.add(DefinedName("Cutoff", attr_text="'Current Limits'!$B$2"))

    def check_saved(self, caption, expected):
        self.book.active["A1"] = caption
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(expected, saved.active["C5"].value)
        finally:
            saved.close()

    def test_native_excel_epoch_date_mutation_and_tamper(self):
        for epoch in (CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904):
            self.book.epoch = epoch
            for day, expected in ((date(2026, 3, 31), 3), (date(2026, 4, 1), 7)):
                self.settings["B2"] = day
                self.settings["B2"].number_format = "yyyy-mm-dd"
                self.check_saved("Sum of Amount where [Event] on or before named cell Cutoff in C5", expected)
                task, = self.plan["tasks"]
                self.assertEqual(day.isoformat(), task["deterministic"]["filter_parameters"][0]["value"])
                self.assertEqual("date", task["deterministic"]["filter_parameters"][0]["value_type"])
                self.assertIn({"sheet": "Current Limits", "cell": "B2", "text":
                               next(c["value"] for s in self.manifest["sheets"] if s["name"] == "Current Limits"
                                    for c in s["cells"] if c["address"] == "B2")}, task["requirement_refs"])
                changed = copy.deepcopy(task)
                changed["operation"]["filters"][0]["value"] = "2026-04-02"
                denied = execution.execute_task(changed, self.context)
                self.assertEqual(("unresolved", "ungrounded_requirement", []),
                                 (denied["status"], denied["category"], denied["writes"]))

    def test_mixed_and_both_cell_calendar_ranges(self):
        self.settings["B2"], self.settings["B3"] = "2026-03-31", date(2026, 4, 1)
        self.check_saved("Sum of Amount where Event between named cell Cutoff as date and cell 'Current Limits'!B3 in C5", 6)
        self.check_saved("Sum of Amount where Event between 2026-03-30 and cell 'Current Limits'!B3 in C5", 7)
        self.check_saved("Sum of Amount where Event between named cell Cutoff and 2026-04-02 in C5", 14)
        self.check_saved("Sum of Amount where Event = named cell Cutoff as date in C5", 2)

    def test_invalid_fictitious_fractional_and_untyped_calendar_cells(self):
        caption = "Event on or before named cell Cutoff"
        self.book.epoch = CALENDAR_WINDOWS_1900
        for raw, fmt in ((60, "yyyy-mm-dd"), (46112.5, "yyyy-mm-dd"), (46112, "General"),
                         (46112, "hh:mm:ss"), ("31/03/2026", "General"), ("=DATE(2026,3,31)", "yyyy-mm-dd"),
                         (datetime(2026, 3, 31, 12, 0), "yyyy-mm-dd")):
            with self.subTest(raw=raw, fmt=fmt):
                self.settings["B2"] = raw
                self.settings["B2"].number_format = fmt
                self.book.save(self.master)
                manifest = workbooks.inspect_template(self.master)
                intent = {"filters": condition(caption, {})}
                with self.assertRaises(RuleError):
                    _bound_filter_cells(intent, {"sheet": "Sheet", "refs": []}, manifest)
        self.settings["B2"] = date(2026, 3, 31)
        self.book.save(self.master)
        manifest = workbooks.inspect_template(self.master)
        with self.assertRaisesRegex(RuleError, "not an ordinary numeric threshold"):
            _bound_filter_cells({"filters": condition("Amount > named cell Cutoff", {})},
                                {"sheet": "Sheet", "refs": []}, manifest)

    def test_reversed_calendar_range_fails_before_population_selection(self):
        self.settings["B2"], self.settings["B3"] = "2026-04-02", "2026-03-30"
        self.book.save(self.master)
        manifest = workbooks.inspect_template(self.master)
        intent = {"filters": condition("Event between named cell Cutoff as date and cell 'Current Limits'!B3", {})}
        with self.assertRaisesRegex(RuleError, "reversed"):
            _bound_filter_cells(intent, {"sheet": "Sheet", "refs": []}, manifest)
