"""Partial aggregates stay visible in analytics, outside complete-period fits."""

import tempfile
import unittest
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from getittaxed.analytics import analyze
from getittaxed.forecast import _forecast, forecast
from getittaxed.forecast_evidence import receipt
from openpyxl import load_workbook


class SourceBoundaries(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "periods.csv"

    def write(self, records):
        self.source.write_text(
            "Date,Units,Route\n" + "".join(f"{d.isoformat()},{amount},{route}\n" for d, amount, route in records),
            encoding="utf-8",
        )

    def options(self, frequency, **kwargs):
        return dict(
            action="forecast",
            source=str(self.source),
            model="trend",
            learning_enabled=False,
            frequency=frequency,
            **{"metric": "Units", "horizon": 10, **kwargs},
        )

    def paired(self, options):
        result = forecast(options)
        self.assertEqual(result["status"], "ok", result["summary"])
        self.assertNotIn("multiresolution", result)
        self.assertEqual(receipt(result), result["receipt_sha256"])
        multiple = forecast({**options, "frequencies": [options["frequency"]]})
        self.assertEqual(multiple["status"], "ok", multiple["summary"])
        for key in ("observed", "predictions", "backtest", "evaluation", "interval", "scenario", "bottom_up"):
            self.assertEqual(result[key], multiple[key], key)
        return result

    def test_partial_month_and_dirty_tail_do_not_reach_model_or_workbook(self):
        start = date(2020, 1, 1)
        observations = [start + timedelta(days=i) for i in range(1475)]
        self.write((d, 1, "X") for d in observations)
        args = self.options("monthly")
        result = self.paired(args)
        self.assertEqual(result["observed"][-1], {"date": "2023-12-01", "value": "31"})
        # Normal equations, exact rational month lengths, extrapolate
        # February from the preceding 48 complete months indexed 1..48.
        days = [monthrange(2020 + i // 12, 1 + i % 12)[1] for i in range(48)]
        x = list(range(1, 49))
        slope = Fraction(
            48 * sum(a * b for a, b in zip(x, days)) - sum(x) * sum(days), 48 * sum(a * a for a in x) - sum(x) ** 2
        )
        february = (sum(days) - sum(x) * slope) / 48 + 50 * slope
        self.assertEqual(Fraction(result["predictions"][0]["value"]), round(february, 6))
        self.assertEqual(result["predictions"][0]["date"], "2024-02-01")
        self.assertEqual(result["backtest"]["lead"], 2)
        self.assertEqual(result["evaluation"]["embargo_periods_per_stage"], 1)
        self.assertEqual(result["interval"]["first_lead"], 2)
        self.assertEqual(result["series_lineage"][-1]["cumulative"], "1461")
        self.write((d, 1 if d.year < 2024 else 10000000, "X") for d in observations)
        analytics = analyze(args)
        self.assertEqual(analytics["series"][-1], {"date": "2024-01-01", "value": "140000000"})
        target = self.root / "projection.xlsx"
        mutated = _forecast(dict(args, export_path=str(target)), analytics)
        self.assertEqual(analytics["series"][-1]["value"], "140000000")
        for key in ("observed", "predictions", "interval", "backtest", "trials"):
            self.assertEqual(result[key], mutated[key], key)
        self.assertEqual(forecast(dict(args, stock_on_hand="500"))["status"], "insufficient_evidence")
        book = load_workbook(target, read_only=True)
        try:
            self.assertEqual(list(book["Observed"].values)[-1], ("2023-12-01", "31"))
            self.assertEqual(list(book["Forecast"].values)[1][:2], ("2024-02-01", "30.480406"))
            self.assertEqual(sum(1 for _ in book["Source rows"].values), 1462)
        finally:
            book.close()

    def test_business_weeks_with_closures_row_counts_and_group_scenarios(self):
        start = date(2023, 10, 5)
        days = [start + timedelta(days=i) for i in range(148)]
        self.write((d, 1, route) for d in days for route in ("A", "B"))
        args = self.options(
            "weekly",
            metric="Count of rows",
            working_days=[1, 2, 3, 4, 5],
            holidays=["2024-01-01", "2024-02-20"],
            dimension="Route",
            scenario_pct="20",
        )
        result = self.paired(args)
        self.assertEqual(result["observed"][0]["date"], "2023-10-09")
        self.assertEqual(result["series_lineage"][0]["cumulative"], "10")
        self.assertEqual(result["predictions"][0]["date"], "2024-03-04")
        self.assertEqual(result["backtest"]["lead"], 2)
        self.assertEqual(result["bottom_up"][0]["status"], "ok")
        self.assertTrue(all(g["interval"]["first_lead"] == 2 for g in result["groups"]))
        self.assertEqual(result["scenario"][0]["date"], "2024-03-04")
        # A holiday closes Friday, making the final Thursday a complete week.
        result = self.paired(dict(args, holidays=[*args["holidays"], "2024-03-01"]))
        self.assertEqual(result["backtest"]["lead"], 1)
        self.assertEqual(result["observed"][-1], {"date": "2024-02-26", "value": "8"})

    def test_clock_to_rolling_uses_only_complete_open_dates(self):
        start = datetime(2024, 2, 1, 13, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.write((start + timedelta(hours=i), 1, "A") for i in range(1200))
        result = self.paired(self.options("rolling", rolling_days=8))
        self.assertEqual(result["observed"][0]["date"], "2024-02-09")
        self.assertEqual(result["observed"][-1]["date"], "2024-03-21")
        self.assertEqual(result["predictions"][0]["date"], "2024-03-23")
        self.assertEqual(result["backtest"]["lead"], 2)
        self.assertTrue(all(Decimal(r["value"]) == 192 for r in result["observed"] + result["predictions"]))
        first, second = result["series_lineage"][:2]
        self.assertIsNone(first["cumulative"])
        self.assertEqual(len(set(first["evidence"]) & set(second["evidence"])), 7 * 24)

    def test_custom_boundaries_skip_partially_known_period_before_automatic_horizon(self):
        start = date(2024, 1, 1)
        edges = [start]
        for i in range(26):
            edges.append(edges[-1] + timedelta(days=4 + i % 3))
        self.write((start + timedelta(days=i), i, "A") for i in range((edges[24] - start).days + 1))
        options = self.options("custom", horizon=0, custom_boundaries=[d.isoformat() for d in edges])
        result = self.paired(options)
        self.assertEqual(result["observed"][-1]["date"], edges[23].isoformat())
        self.assertEqual([p["date"] for p in result["predictions"]], [edges[25].isoformat()])
        self.assertEqual(result["backtest"]["lead"], 2)
        self.assertEqual(forecast(dict(options, horizon=2))["status"], "invalid")

    def test_month_end_labels_are_not_partial_months(self):
        keys = [date(2022 + i // 12, i % 12 + 1, monthrange(2022 + i // 12, i % 12 + 1)[1]) for i in range(28)]
        self.write((day, 3, "Group") for day in keys)
        result = self.paired(self.options("monthly"))
        self.assertEqual(len(result["observed"]), 28)
        self.assertEqual(result["backtest"]["lead"], 1)
        self.assertEqual(result["predictions"][0]["date"], "2024-05-01")

    def test_signed_coverage_replays_rounded_ranges_against_unrounded_observations(self):
        for places, amount in ((0, "0.4"), (1, "-0.04"), (2, "0.004"), (6, "-0.0000004")):
            data = [
                {"date": (date(2024, 1, 1) + timedelta(days=i)).isoformat(), "value": v}
                for i, v in enumerate(["0", amount] * 20)
            ]
            result = forecast(
                {
                    "series": data,
                    "frequency": "daily",
                    "model": "naive",
                    "horizon": 3,
                    "confidence": "0.8",
                    "places": places,
                    "learning_enabled": False,
                }
            )
            self.assertEqual(result["status"], "ok", result["summary"])
            self.assertEqual(result["backtest"]["covered"], 2)
            self.assertEqual(result["interval"]["holdout_coverage"], "0.4")
            for prediction in result["predictions"]:
                self.assertEqual((prediction["lower"], prediction["upper"]), ("0", "0"))
            self.assertTrue(all(Decimal(row["prediction"]) == 0 for row in result["backtest"]["folds"]))
            self.assertEqual(receipt(result), result["receipt_sha256"])
