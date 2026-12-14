"""Calendar and provenance oracles for the additive observation contract."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook, Workbook

from getittaxed.analytics import analyze
from getittaxed.analytics_input import COUNT_METRIC


class TemporalAnalyticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "events.csv"

    def data(self, rows, header=("Timestamp", "Amount")):
        with self.file.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def call(self, frequency="auto", **kw):
        report = analyze(dict(source=str(self.file), frequency=frequency, **kw))
        self.assertTrue(report["verified"])
        self.assertEqual(len(report["time_evidence"]), report["lines"])
        self.assertEqual(sum(Fraction(e["value"]) for e in report["time_evidence"]), Fraction(report["total"]))
        self.assertEqual(len(report["series"]), len(report["series_lineage"]))
        json.dumps(report, allow_nan=False)
        return report

    def test_auto_daily_weekly_monthly_full_histories_and_annual_seasonality(self):
        first = date(2022, 1, 3)
        for expected, gap, count, lag in (("daily", 1, 90, 7), ("weekly", 7, 26, 13), ("monthly", 0, 60, 12)):
            labels = [(first + timedelta(days=gap * i)).isoformat() if gap else
                      f"{2018 + i // 12}-{1 + i % 12:02}" for i in range(count)]
            self.data((stamp, i % lag) for i, stamp in reversed(list(enumerate(labels))))
            reply = self.call(season_length=lag)
            self.assertEqual(reply["frequency"], expected)
            self.assertEqual(len(reply["series"]), count)
            self.assertEqual(reply["temporal_profile"]["missing_periods"], 0)
            self.assertFalse(reply["temporal_profile"]["irregular"])
            self.assertEqual(reply["series_lineage"][0]["evidence"], [f"S1:{1+count}"])
            cycles = reply["temporal_profile"]["seasonality"]["cycles"]
            self.assertTrue(any(r["periods"] == lag and r["candidate"] and
                                r["improvement_basis_points"] == 10000 for r in cycles))

    def test_irregular_weekly_collection_gaps_remain_visible_after_monthly_aggregation(self):
        self.data([("2024-01-24", 10), ("2024-01-10", 2), ("2024-01-03", 5)])
        weekly = self.call("weekly")
        self.assertEqual([x["date"] for x in weekly["series"]], ["2024-01-01", "2024-01-08", "2024-01-22"])
        self.assertEqual(weekly["temporal_profile"]["missing_periods"], 1)
        self.assertTrue(weekly["temporal_profile"]["irregular"])
        self.assertEqual(weekly["temporal_profile"]["seasonality"]["status"], "gaps")
        monthly = self.call("monthly")["temporal_profile"]
        self.assertEqual(monthly["missing_source_periods"], 1)
        self.assertEqual(monthly["missing_periods"], 0)
        self.assertIsNone(monthly["missing_dates"])
        self.assertEqual(monthly["recommended_frequency"], "weekly")

    def test_subday_preserves_local_offsets_original_precision_and_group_ties(self):
        self.data([("2024-02-29T23:59:59.900000+05:30", "1.02", "a"),
                   ("2024-03-01T00:00:00+05:30", "-2.4", "b"),
                   ("2024-02-29T23:59:17+05:30", "0.91", "a")],
                  ("Timestamp", "Amount", "Category"))
        out = self.call("minute", dimension="Category", forecast_groups=True)
        self.assertEqual(out["series"], [{"date": "2024-02-29T23:59:00+05:30", "value": "1.93"},
                                         {"date": "2024-03-01T00:00:00+05:30", "value": "-2.4"}])
        self.assertEqual(out["time_evidence"][0]["precision"], "microsecond")
        self.assertEqual(out["time_evidence"][0]["groups"], {"Category": "a"})
        self.assertEqual(out["time_evidence"][0]["offset"], "+0530")
        self.assertEqual(out["series_lineage"][0]["evidence"], ["S1:2", "S1:4"])
        self.assertEqual(out["temporal_profile"]["merged_timestamps"], 1)
        self.assertTrue(out["temporal_profile"]["irregular"])
        self.assertEqual(self.call("hourly", start="2024-02-29T23:59:20+05:30",
                                   end="2024-02-29")["total"], "1.02")
        self.assertEqual(self.call("daily")["series"][1]["date"], "2024-03-01")
        self.assertRaises(ValueError, self.call, "hourly", start="2024-02-29T20:00")

    def test_custom_relative_and_irregular_exclusive_boundaries(self):
        base = datetime(2024, 10, 1, 12)
        self.data(((base + timedelta(minutes=i)).isoformat(), f"{i}.05") for i in range(10))
        reply = self.call("custom", interval_unit="minute", interval_size=3,
                          interval_anchor="2024-10-01T11:59")
        self.assertEqual([x["value"] for x in reply["series"]], ["1.10", "9.15", "18.15", "17.10"])
        edges = [(base + timedelta(minutes=i)).isoformat() for i in (0, 1, 7, 10)]
        windows = self.call("custom", custom_boundaries=edges)
        self.assertEqual([x["lines"] for x in windows["series_lineage"]], [1, 6, 3])
        self.assertEqual([x["date"] for x in windows["series"]], edges[:3])
        with self.assertRaises(ValueError):
            self.call("custom", custom_boundaries=edges[:3])
        with self.assertRaises(ValueError):
            self.call("custom", custom_boundaries=edges[::-1])

    def test_subday_text_patterns_and_native_workbook(self):
        self.data([("29/02/2024 11:58", 10), ("29/02/2024 12:07", 2)])
        x = self.call("hourly", date_format="%d/%m/%Y %H:%M")
        self.assertEqual(x["series"][0]["date"], "2024-02-29T11:00:00")
        self.assertEqual(x["time_evidence"][0]["original"], "29/02/2024 11:58")
        book = Workbook()
        book.active.append(["Timestamp", "Amount"])
        book.active.append([datetime(2024, 2, 29, 11, 58), 10])
        book.active.append([datetime(2024, 2, 29, 12, 7), 2])
        self.file = self.root / "native.xlsx"
        book.save(self.file)
        self.assertEqual(self.call("hourly")["series"], x["series"])

    def test_native_clock_midnight_requires_excel_time_style(self):
        book = Workbook()
        book.active.append(["Timestamp", "Amount"])
        book.active.append([datetime(2024, 3, 1), 2])
        book.active.append([datetime(2024, 3, 1, 1), 3])
        self.file = self.root / "midnight.xlsx"
        book.save(self.file)
        result = self.call("hourly")
        self.assertEqual(result["series"][0], {"date": "2024-03-01T00:00:00", "value": "2"})
        self.assertEqual(result["time_evidence"][0]["native_midnight"]["Timestamp"]["cell"], "A2")
        book.active["A2"].number_format = "yyyy-mm-dd"
        book.save(self.file)
        self.assertRaises(ValueError, self.call, "hourly")

    def test_month_heading_prevents_daily_allocation_and_unjustified_exchange(self):
        self.data([("2024-02-29", 100, "EUR"), ("2024-03-31", 200, "EUR")], ("Month", "Sales", "Currency"))
        self.assertRaises(ValueError, self.call, "daily")
        monthly = self.call()
        self.assertEqual(monthly["time_evidence"][0]["original"], "2024-02-29")
        self.assertEqual(monthly["time_evidence"][0]["precision"], "month")
        self.assertRaisesRegex(ValueError, "transaction date", self.call, "monthly", currency_to="USD",
                               exchange_rates=[{"from": "EUR", "to": "USD", "rate": "1.1", "date": "2024-02-01"}])

    def test_closed_dates_explicit_only_sparse_ranges_reopen_workbook(self):
        first = date(2024, 1, 1)
        self.data(((first + timedelta(days=i)).isoformat(), (1 if i != 4 else 0)) for i in range(10) if i != 3)
        target = self.root / "readback.xlsx"
        out = self.call("daily", working_days=[1, 2, 3, 4, 5], holidays=["2024-01-03"], export_path=str(target))
        self.assertEqual(out["total"], "5")
        self.assertEqual(out["temporal_profile"]["missing_periods"], 1)
        self.assertEqual(out["temporal_profile"]["holiday_observations"], 1)
        self.assertEqual(out["temporal_profile"]["seasonality"]["status"], "gaps")
        self.assertEqual(out["series"][2], {"date": "2024-01-05", "value": "0"})
        self.assertEqual(out["excluded"], ["S1:4", "S1:6", "S1:7"])
        self.assertEqual(self.call("daily")["total"], "8")
        book = load_workbook(target, data_only=False, read_only=True)
        try:
            self.assertEqual(len(list(book["Calendar exclusions"].values)), 4)
            self.assertEqual(len(list(book["Original observations"].values)), 7)
            self.assertEqual(len(list(book["Missing intervals"].values)), 2)
            self.assertEqual(len(list(book["Time profile"].values)) > 1, True)
        finally:
            book.close()

    def test_rolling_counts_signed_amounts_repeats_and_gap_reset(self):
        self.data([("2024-01-12", -10), ("2024-01-12", -10), ("2024-01-15", 2),
                   ("2024-01-17", 4), ("2024-01-18", 6), ("2024-01-19", -1)])
        options = dict(working_days=[1, 2, 3, 4, 5], rolling_days=2)
        out = self.call("rolling", **options)
        self.assertEqual(out["total"], "-9")
        self.assertEqual([x["value"] for x in out["series"]], ["-18", "10", "5"])
        self.assertTrue(all(x["cumulative"] is None for x in out["series_lineage"]))
        self.assertEqual(out["series_lineage"][0]["window_start"], "2024-01-12")
        self.assertEqual(out["series_lineage"][1]["window_start"], "2024-01-17")
        counts = self.call("rolling", metric=COUNT_METRIC, **options)
        self.assertEqual([x["value"] for x in counts["series"]], ["3", "2", "2"])
        self.assertEqual(counts["series_lineage"][0]["evidence"], ["S1:2", "S1:3", "S1:4"])
        self.assertEqual(self.call("rolling", rolling_days=20)["series"], [])
        self.data([("2024-01-11", 1), ("2024-01-12", 1), ("2024-01-16", 4)])
        incomplete = self.call("rolling", **options)
        self.assertTrue(incomplete["temporal_profile"]["incomplete_latest_window"])
        self.data([("2024-01-12", 10, "EUR"), ("2024-01-15", 12, "")], ("Date", "Amount", "Currency"))
        self.assertRaisesRegex(ValueError, "missing currency", self.call, "rolling", **options)

    def test_rolling_groups_must_cover_the_same_physical_observations(self):
        rows = [("2024-01-11", 1, "A"), ("2024-01-12", 1, "A"), ("2024-01-12", 4, "B")]
        options = dict(rolling_days=2, dimension="Plant", forecast_groups=True)
        self.data(rows, ("Date", "Amount", "Plant"))
        incomplete = self.call("rolling", **options)
        self.assertTrue(incomplete["temporal_profile"]["incomplete_groups"])
        self.data(rows + [("2024-01-11", 0, "B")], ("Date", "Amount", "Plant"))
        full = self.call("rolling", **options)
        self.assertFalse(full["temporal_profile"]["incomplete_groups"])

    def test_coarse_aggregation_keeps_unobserved_dates_and_advisory_fiscal_basis(self):
        self.data([("2024-01-02", 1), ("2024-01-03", 2), ("2024-01-07", 3)])
        out = self.call("monthly")["temporal_profile"]
        self.assertEqual(out["missing_periods"], 0)
        self.assertEqual(out["missing_dates"], 3)
        self.data([(f"{y}-04-01", y) for y in range(2020, 2025)])
        out = self.call("yearly")["temporal_profile"]
        self.assertEqual(out["candidate_fiscal_month"], 4)
        self.assertEqual(out["fiscal_month"], 1)

    def test_rolling_budget_precedes_expansion_without_charging_absent_windows(self):
        origin = date(2024, 1, 1)
        self.data([((origin + timedelta(days=i)).isoformat(), 1, "A") for i in range(400)],
                  ("Date", "Amount", "Product"))
        with patch("getittaxed.analytics.time_series", side_effect=AssertionError("premature allocation")):
            with self.assertRaisesRegex(ValueError, "memory budget"):
                self.call("rolling", forecast_groups=True, rolling_days=200, max_memory_mb=1)
        self.assertEqual(self.call("rolling", rolling_days=36525, max_memory_mb=1)["series"], [])

    def test_no_invented_clock_midnight_or_finer_periods(self):
        for stamps in (["2024-03-01", "2024-03-02"], ["2024-03-01", "2024-03-01T10:00"]):
            self.data((t, 9) for t in stamps)
            self.assertRaises(ValueError, self.call, "hourly")
        self.data([("2024-01", 100), ("2024-02", 200)])
        for frequency in ("daily", "minutely", "weekly", "fortnightly", "rolling"):
            self.assertRaises(ValueError, self.call, frequency)
        self.assertRaises(ValueError, self.call, "monthly", start="2024-01-18")
        out = self.call("monthly")
        self.assertIsNone(out["overview"]["active_days"])
        self.assertNotIn("DoD", [w["period"] for w in out["comparisons"]])
        self.assertEqual(out["policy"]["anchor"], "2024-02-29")
        self.assertEqual(self.call("daily", frequencies=["daily", "monthly"])["frequency"], "monthly")
        self.data([("plant", 100, 200)], ("Branch", "2024", "2025"))
        self.assertRaises(ValueError, self.call, "monthly", unpivot=["2024", "2025"])
        out = self.call("auto", unpivot=["2024", "2025"])
        self.assertEqual(out["frequency"], "yearly")
        self.assertEqual(out["time_evidence"][0]["precision"], "year")

    def test_civil_calendar_centuries_fiscal_and_fortnight_alignment(self):
        self.data([("1924-02-29", 2), ("2124-02-29", 3)])
        reply = self.call("daily")
        self.assertEqual(reply["temporal_profile"]["missing_periods"],
                         (date(2124, 2, 29) - date(1924, 2, 29)).days - 1)
        self.assertEqual(len(reply["series"]), 2)
        self.data([("2024-03-31", 1), ("2024-04-01", 2), ("2024-04-14", 4),
                   ("2024-04-15", 8), ("2024-10-01", 16)])
        x = self.call("financial_year", fiscal_month=4)
        self.assertEqual(x["series"], [{"date": "2023-04-01", "value": "1"},
                                       {"date": "2024-04-01", "value": "30"}])
        self.assertEqual([p["value"] for p in self.call("half_yearly", fiscal_month=4)["series"]], ["1", "14", "16"])
        x = self.call("fortnightly", interval_anchor="2024-04-01")
        self.assertEqual(x["series"][1], {"date": "2024-04-01", "value": "6"})

    def test_unknown_offsets_and_submicrosecond_inputs_never_truncated(self):
        for t in ("2024-03-01T01:00+03:00", "2024-03-01T01:00",
                  "2024-03-01T01:00:00.0012345+02:00", "2024-03-01T01:00+02:80"):
            self.data([("2024-03-01T00:00+02:00", 1), (t, 2)])
            self.assertRaises(ValueError, self.call, "hourly")

    def test_repeated_holiday_candidate_does_not_remove_any_actual_dates(self):
        days = [date(2022, 1, 1) + timedelta(days=i) for i in range(365 * 3)]
        self.data((d.isoformat(), 1) for d in days if d.weekday() < 5 and (d.month, d.day) != (5, 1))
        reply = self.call("daily")
        pattern = reply["temporal_profile"]
        self.assertEqual(pattern["possible_working_days"], [1, 2, 3, 4, 5])
        self.assertIn("05-01", pattern["possible_recurring_closures"])
        self.assertEqual(reply["excluded"], [])
        self.assertFalse(reply["calendar_exclusions"])


if __name__ == "__main__":
    unittest.main()
