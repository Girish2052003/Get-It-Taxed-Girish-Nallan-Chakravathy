"""Sorted period and running-total acceptance using independent ledger amounts."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed import analytics
from scripts.universal_acceptance import configure, host


class RunningTotalsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.csv"
        self.export = self.root / "answer.xlsx"

    def report(self, **params):
        return analytics.analyze({"source": str(self.source), "frequency": "daily", **params})

    def test_running_prefixes_tied_rows_cutoffs_and_group_gaps(self):
        self.source.write_text(
            "Timestamp,Outlet,Amount\n"
            "2025-01-03T10:00:00,x,-4\n"
            "2025-01-01T10:00:00,x,10\n"
            "2025-01-02T10:00:00,y,3\n"
            "2025-01-01T10:00:00,x,10\n"
            "2025-01-03T10:00:00,x,1\n"
            "2025-01-04T10:00:00,x,2\n"
            "2025-01-04T10:01:00,x,200\n"
            "2025-01-01T09:59:59,y,100\n", encoding="utf-8")
        with host(self.root / "state") as call:
            configure(call)
            report = call("workspace.run", action="analytics", mode="deterministic", source=str(self.source),
                          export_path=str(self.export), frequency="daily", dimension="Outlet",
                          start="2025-01-01T10:00:00", end="2025-01-04T10:00:00")["analytics"]
        self.assertEqual(report["excluded"], ["S1:8", "S1:9"])
        self.assertEqual([x["value"] for x in report["series"]], ["20", "3", "-3", "2"])
        daily = report["series_lineage"]
        self.assertEqual([r["cumulative"] for r in daily], ["20", "23", "20", "22"])
        self.assertEqual([r["cumulative_lines"] for r in daily], [2, 3, 5, 6])
        self.assertEqual(daily[0]["evidence"], ["S1:3", "S1:5"])
        first = next(g for g in report["group_series"] if g["group"] == "x")
        detail = first["series_lineage"]
        self.assertEqual([r["cumulative"] for r in detail], ["20", "17", "19"])
        self.assertEqual([r["missing_periods_since_previous"] for r in detail], [None, 1, 0])
        self.assertEqual(detail[1]["previous_observed_period"], "2025-01-01")
        self.assertEqual([r["previous"] for r in detail], [None, None, "-3"])
        self.assertEqual([r["difference"] for r in detail], [None, None, "5"])
        self.assertEqual([r["change_pct"] for r in detail], [None, None, "-166.67"])
        book = load_workbook(self.export, read_only=True)
        self.addCleanup(book.close)
        sheet = book["Group time series"]
        headers = next(sheet.values)
        values = sheet.iter_rows(min_row=2, max_col=len(headers), values_only=True)
        items = [dict(zip(headers, row, strict=True)) for row in values if row[1] == "x"]
        self.assertEqual([x["Cumulative"] for x in items], ["20", "17", "19"])
        self.assertEqual([x["Cumulative lines"] for x in items], ["2", "4", "5"])
        self.assertEqual([x["Difference"] for x in items], [None, None, "5"])
        refs = list(book["Group time evidence"].values)[1:]
        self.assertCountEqual([row[-1] for row in refs], [f"S1:{i}" for i in range(2, 8)])

    def test_observed_zero_closures_ranking_and_missing_amounts(self):
        self.source.write_text("Date,Branch,Amount\n2025-01-07,a,10\n2025-01-06,a,999\n"
                               "2025-01-03,a,0\n2025-01-03,b,2\n", encoding="utf-8")
        report = self.report(dimension="Branch", rank_limit=1, working_days=[1, 2, 3, 4, 5], holidays=["2025-01-06"])
        group, = report["group_series"]
        self.assertEqual(group["group"], "a")
        first, last = group["series_lineage"]
        self.assertEqual((first["cumulative"], last["cumulative"]), ("0", "10"))
        self.assertEqual((last["missing_periods_since_previous"], last["difference"], last["change_pct"]), (0, "10", None))
        self.assertEqual(report["series_lineage"][-1]["cumulative"], "12")
        self.source.write_text("Date,Branch,Amount\n2025-01-07,a,10\n2025-01-06,a,\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "amount"):
            self.report(dimension="Branch")

    def test_prefix_replay_blocks_modified_intermediate_totals_and_equal_value_swaps(self):
        self.source.write_text("Date,Item,Amount\n2025-01-01,z,4\n2025-01-02,z,4\n2025-01-03,z,7\n", encoding="utf-8")
        build = analytics.time_series
        for attack in ("intermediate", "sources", "ordering"):
            def edited(*args):
                points, rows = build(*args)
                if attack == "intermediate":
                    rows[1]["cumulative"] = "9"
                elif attack == "sources":
                    rows[0]["evidence"], rows[1]["evidence"] = rows[1]["evidence"], rows[0]["evidence"]
                else:
                    points[0], points[1] = points[1], points[0]
                return points, rows

            with patch.object(analytics, "time_series", edited):
                with self.assertRaisesRegex(ArithmeticError, "Running total"):
                    self.report(export_path=str(self.export))
                self.assertFalse(self.export.exists())

    def test_cross_century_sparse_coarse_history_and_overlapping_windows(self):
        self.source.write_text("Year,Area,Amount\n2126,a,-0.01\n1926,a,400000000000000000000000000000000.01\n",
                               encoding="utf-8")
        report = self.report(frequency="yearly", dimension="Area")
        a, b = report["group_series"][0]["series_lineage"]
        self.assertEqual(a["date"], "1926-01-01")
        self.assertEqual(b["missing_periods_since_previous"], 199)
        self.assertEqual(Decimal(b["cumulative"]), Decimal("400000000000000000000000000000000"))
        self.assertIsNone(b["difference"])
        self.source.write_text("Date,Area,Amount\n2025-01-01,x,5\n2025-01-02,x,0\n2025-01-03,x,8\n", encoding="utf-8")
        out = self.report(frequency="rolling", rolling_days=2, dimension="Area", forecast_groups=True)
        self.assertEqual([p["cumulative"] for p in out["series_lineage"]], [None, None])
        self.assertEqual([p["cumulative"] for p in out["group_series"][0]["series_lineage"]], [None, None])


if __name__ == "__main__":
    unittest.main()
