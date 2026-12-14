"""Independent checks for combining forecasts across unequal calendar periods."""
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from openpyxl import load_workbook

from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import receipt


class CalendarCover(unittest.TestCase):
    def generate(self, start, horizons, export=None):
        first = start.replace(year=start.year - (12 if 'yearly' in horizons else 2))
        series = [{"date": (first + timedelta(days=i)).isoformat(), "value": str((i % 17)**2 - 50)}
                  for i in range((start - first).days)]
        result = forecast(dict(series=series, model="naive", frequency="daily", learning_enabled=False,
                               frequencies=list(horizons), resolution_horizons=horizons, export_path=export))
        self.assertEqual(result["status"], "ok", result["summary"])
        self.assertEqual(result["receipt_sha256"], receipt(result))
        report = result["multiresolution"]
        self.assertEqual(report["skipped"], [])
        return report

    def independently_check(self, report, start, end, frequency):
        # Deliberately replay every civil day, independent of the product's
        # half-open endpoint search and decimal accumulation.
        by_name = {r["frequency"]: r["predictions"] for r in report["nested"]}
        parent = by_name[frequency][0]
        self.assertEqual(parent["from_frequency"], "mixed")
        self.assertEqual([s["frequency"] for s in parent["segments"]], ["daily", "weekly"])
        covered = []
        total, count = Fraction(), 0
        for segment in parent["segments"]:
            family = segment["frequency"]
            points = [p for p in by_name[family] if segment["first"] <= p["date"] <= segment["last"]]
            self.assertEqual(len(points), segment["parts"])
            subtotal = sum(Fraction(p["value"]) for p in points)
            self.assertEqual(subtotal, Fraction(segment["value"]))
            count += len(points)
            total += subtotal
            for point in points:
                for i in range(7 if family == "weekly" else 1):
                    covered.append(date.fromisoformat(point["date"]) + timedelta(days=i))
        self.assertEqual(covered, [start + timedelta(days=i) for i in range((end - start).days)])
        self.assertEqual(Fraction(parent["value"]), total)
        self.assertEqual(parent["parts"], count)
        direct = next(r for r in report["results"] if r["frequency"] == frequency)
        self.assertEqual(parent["direct"], direct["predictions"][0]["value"])
        self.assertNotEqual(parent["direct"], parent["value"])
        self.assertEqual(receipt(direct), direct["receipt_sha256"])
        return parent

    def test_leap_and_common_years_from_nonoverlapping_days_and_weeks(self):
        for year in (2017, 2023, 2028):
            with self.subTest(year=year):
                start, end = date(year, 1, 1), date(year + 1, 1, 1)
                # Daily extends past Monday. A greedy path that takes all
                # available days can no longer consume that complete week.
                report = self.generate(start, {"yearly": 1, "daily": 4, "weekly": 52})
                parent = self.independently_check(report, start, end, "yearly")
                self.assertEqual(parent["parts"], 54 if year == 2028 else 53)

    def test_uncovered_day_and_overlapping_rolling_windows_stay_direct(self):
        start = date(2028, 1, 1)
        for days, weeks in ((1, 52), (2, 51)):
            report = self.generate(start, {"daily": days, "rolling": 366, "weekly": weeks, "yearly": 1})
            parent = next(r for r in report["nested"] if r["frequency"] == "yearly")
            self.assertEqual(parent["status"], "direct")
            self.assertNotIn("segments", parent["predictions"][0])
            self.assertTrue(all(not r["predictions"] for r in report["reconciliation"] if
                                "rolling" in (r["from_frequency"], r["to_frequency"])))

    def test_short_month_readback_and_request_order_independence(self):
        start, end = date(2025, 8, 1), date(2025, 9, 1)
        horizons = {"monthly": 1, "daily": 4, "weekly": 4}
        with tempfile.TemporaryDirectory() as raw:
            book = Path(raw) / "mixed.xlsx"
            report = self.generate(start, horizons, str(book))
            parent = self.independently_check(report, start, end, "monthly")
            other = self.generate(start, dict(reversed(list(horizons.items()))))
            self.assertEqual(report["nested"], other["nested"])
            loaded = load_workbook(book, read_only=True)
            try:
                self.assertEqual(list(loaded["Mixed calendar coverage"].values)[1:], [
                    ("monthly", start.isoformat(), str(i), s["frequency"], s["first"],
                     s["last"], str(s["parts"]), s["value"])
                    for i, s in enumerate(parent["segments"], 1)])
            finally:
                loaded.close()
