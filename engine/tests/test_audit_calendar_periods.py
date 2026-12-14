"""Independent date and saved-report oracles for explicit reporting calendars."""
import unittest
from datetime import date, timedelta

from openpyxl import load_workbook

from getittaxed.calendar_math import parse_period
from engine.tests.verified_output_case import VerifiedOutputCase


class ExplicitCalendarPeriods(unittest.TestCase):
    def assert_period(self, text, start, end):
        result = parse_period(text)
        self.assertEqual("resolved", result["status"], result)
        self.assertEqual((start, end), (result["start"], result["end"]))

    def test_week_year_boundaries_and_full_week_ranges(self):
        for text, first, last in (
            ("2026-W01", "2025-12-29", "2026-01-04"),
            ("ISO week 53 of 2020", "2020-12-28", "2021-01-03"),
            ("ISO week 2025-W52 through 2026-W02", "2025-12-22", "2026-01-11"),
            ("Period: ISO week 1 of 2027", "2027-01-04", "2027-01-10"),
        ):
            with self.subTest(text=text):
                self.assert_period(text, first, last)

    def test_day_count_and_half_years(self):
        for text, first, last in (
            ("week starting 2026-12-14", "2026-12-14", "2026-12-20"),
            ("fortnight ending 2024-03-01", "2024-02-17", "2024-03-01"),
            ("17-day period starting 2026-12-23", "2026-12-23", "2027-01-08"),
            ("1-day period ending 2100-03-01", "2100-03-01", "2100-03-01"),
            ("calendar H1 2024", "2024-01-01", "2024-06-30"),
            ("calendar half-year 2 of 2024", "2024-07-01", "2024-12-31"),
        ):
            with self.subTest(text=text):
                self.assert_period(text, first, last)

    def test_fiscal_midmonth_and_adjacent_quarters_do_not_drift(self):
        self.assert_period("Fiscal year 2026/27 starting 15 April", "2026-04-15", "2027-04-14")
        self.assert_period("Q2 of fiscal year 2026 starting 15 April", "2026-07-15", "2026-10-14")
        previous_end = None
        for quarter, first, last in (
            (1, "2024-01-31", "2024-04-29"),
            (2, "2024-04-30", "2024-07-30"),
            (3, "2024-07-31", "2024-10-30"),
            (4, "2024-10-31", "2025-01-30"),
        ):
            for policy in ("using clamped calendar months", "preserving month ends"):
                self.assert_period(f"Q{quarter} of fiscal year 2024 starting 31 January {policy}", first, last)
            if previous_end:
                self.assertEqual(date.fromisoformat(first), date.fromisoformat(previous_end) + timedelta(days=1))
            previous_end = last

    def test_invalid_or_incomplete_named_periods_never_fall_back_to_one_day(self):
        for text in (
            "ISO week 53 of 2021",
            "ISO week 2026-W02 through 2026-W01",
            "0-day period starting 2026-12-14",
            "week starting 2026-02-29",
            "fortnight ending 0001-01-02",
            "calendar H3 2026",
            "fiscal year 2026/26 starting 15 April",
            "Q1 of fiscal year 2024 starting 31 January",
            "Q1 of fiscal year 2024 starting 15 January preserving month ends",
            "ISO week 1",
        ):
            with self.subTest(text=text):
                result = parse_period(text)
                self.assertIn(result["status"], ("invalid", "ambiguous"), result)
                self.assertIsNone(result["start"])
                self.assertIsNone(result["end"])


class CalendarReportOracle(VerifiedOutputCase):
    def test_current_period_mutates_saved_financial_result_at_both_boundaries(self):
        self.records([
            {"Date": "2025-12-28", "Amount": "1000"},
            {"Date": "2025-12-29", "Amount": "1.25"},
            {"Date": "2026-01-04", "Amount": "2.75"},
            {"Date": "2026-01-05", "Amount": "10"},
            {"Date": "2026-01-11", "Amount": "20"},
            {"Date": "2026-01-12", "Amount": "999"},
        ])
        self.book.active["A1"] = "Sum of Amount in C5"
        for period, expected in (("2026-W01", 4), ("2026-W02", 30), ("14-day period starting 2025-12-29", 34)):
            self.book.active["D2"] = "Period: " + period
            report = self.checked_report()
            reopened = load_workbook(report, data_only=True)
            try:
                self.assertEqual(expected, reopened.active["C5"].value)
            finally:
                reopened.close()
