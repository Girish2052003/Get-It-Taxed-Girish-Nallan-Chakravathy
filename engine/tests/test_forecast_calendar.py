"""Calendar and forecast contract tests using synthetic observations only."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.forecast import forecast
from getittaxed.forecast_calendar import calendar_for, recommend
from getittaxed.forecast_evidence import receipt
from scripts.universal_acceptance import configure, host, local_provider


def sequence(start, step, size):
    return [start + i * step for i in range(size)]


def months(start, stride, size):
    return [date(start.year + (start.month - 1 + stride * i) // 12,
                 (start.month - 1 + stride * i) % 12 + 1, 1) for i in range(size)]


def history(keys):
    return [{"date": key.isoformat(), "value": str(i + 1)} for i, key in enumerate(keys)]


def source(folder, keys, metric="Volume"):
    path = folder / (metric + ".csv")
    path.write_text(f"Date,{metric}\n" + "".join(f"{key.isoformat()},{i+1}\n" for i, key in enumerate(keys)),
                    encoding="utf-8")
    return str(path)


class CalendarTests(unittest.TestCase):
    def checked(self, **options):
        result = forecast({"model": "trend", "learning_enabled": False, **options})
        self.assertEqual(result["status"], "ok", result["summary"])
        self.assertEqual(receipt(result), result["receipt_sha256"])
        self.assertFalse(result["verification"]["forecast_is_audit_evidence"])
        self.assertEqual(result["calendar"]["frequency"], result["frequency"])
        self.assertEqual(result["settings"]["horizon"], len(result["predictions"]))
        for row in result["predictions"] + result["scenario"]:
            self.assertTrue(Decimal(row["lower"]) <= Decimal(row["value"]) <= Decimal(row["upper"]))
        folds = result["backtest"]["folds"]
        absolute = sum(abs(Fraction(f["actual"]) - Fraction(f["prediction"])) for f in folds)
        self.assertEqual(round(absolute / len(folds), 8), Fraction(result["backtest"]["mae"]))
        self.assertGreater(result["interval"]["sample_count"], 0)
        self.assertTrue(all(f["trained_through"] < f["date"] for f in folds))
        return result

    def test_calendar_boundaries_exact_predictions_and_replayed_scores(self):
        day = date(2024, 1, 1)
        clock = datetime(2024, 2, 28, 23, 45, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        irregular = [day + timedelta(days=i*(i+1)//2) for i in range(40)]
        for label, keys, opts in (
            ("minutely", sequence(clock, timedelta(minutes=1), 40), {}),
            ("hourly", sequence(clock.replace(minute=0), timedelta(hours=1), 40), {}),
            ("daily", sequence(day, timedelta(days=1), 40), {}),
            ("weekly", sequence(day, timedelta(weeks=1), 40), {}),
            ("fortnightly", sequence(day, timedelta(weeks=2), 40), {}),
            ("monthly", months(day, 1, 40), {}),
            ("quarterly", months(date(2024, 2, 1), 3, 40), {"fiscal_month": 2}),
            ("half_yearly", months(day, 6, 40), {}),
            ("yearly", months(day, 12, 40), {}),
            ("financial_year", months(date(2024, 4, 1), 12, 40), {"fiscal_month": 4}),
            ("custom", sequence(clock, timedelta(minutes=17), 40),
             {"interval_size": 17, "interval_unit": "minute", "interval_anchor": clock.isoformat()}),
            ("custom", sequence(day, timedelta(days=9), 40), {"interval_size": 9, "interval_unit": "day"}),
            ("custom", months(day, 5, 40), {"interval_size": 5, "interval_unit": "month"}),
            ("custom", irregular, {"custom_boundaries": [d.isoformat() for d in irregular]}),
        ):
            with self.subTest(frequency=label, options=opts):
                result = self.checked(series=history(keys[:32]), frequency=label, horizon=7, scenario_pct="10", **opts)
                self.assertEqual(result["frequency"], label)
                self.assertEqual([r["date"] for r in result["predictions"]], [d.isoformat() for d in keys[32:39]])
                self.assertEqual(result["backtest"]["mae"], "0")
                self.assertEqual(result["backtest"]["baseline"]["mae"], "1")
                self.assertEqual(result["predictions"][-1]["value"], "39")
                self.assertEqual(result["scenario"][-1]["value"], "42.9")

    def test_business_calendar_rank_is_inverse_across_closures_and_a_century(self):
        d = date(1926, 1, 1)
        dates = [d + timedelta(days=i) for i in range(366 * 201)]
        closed = {date(y, 4, 1) for y in range(1926, 2127)}
        weekdays = [1, 2, 4, 5, 6]
        opened = [x for x in dates if x.isoweekday() in weekdays and x not in closed]
        grid = calendar_for(dict(frequency="daily", working_days=weekdays,
                                 holidays=[x.isoformat() for x in closed]), opened[:1])
        mid = len(opened)//2
        for i in range(0, len(opened), 97):
            self.assertEqual(grid.shift(opened[mid], i-mid), opened[i])
            self.assertEqual(grid.distance(opened[mid], opened[i]), i-mid)
        dt = datetime(2024, 3, 29, 23, 59)
        params = dict(frequency="minutely", working_days=[1, 2, 3, 4, 5], holidays=["2024-04-01"])
        grid = calendar_for(params, [dt])
        expected = datetime(2024, 4, 2)
        self.assertEqual(grid.shift(dt, 1), expected)
        self.assertEqual(grid.shift(expected, -1), dt)
        self.assertEqual(grid.distance(dt, expected), 1)
        out = self.checked(series=history(sequence(dt-timedelta(minutes=40), timedelta(minutes=1), 41)),
                           horizon=1, **params)
        self.assertEqual(out["predictions"][0]["date"], expected.isoformat())

    def test_custom_boundaries_need_exclusive_end_and_matching_offsets(self):
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        keys = [start + timedelta(minutes=i*i) for i in range(32)]
        edges = [k.isoformat() for k in keys]
        config = dict(series=history(keys[:24]), frequency="custom", custom_boundaries=edges, horizon=7)
        out = self.checked(**config)
        self.assertEqual(out["predictions"][-1]["date"], edges[-2])
        for bad in (dict(horizon=8), dict(custom_boundaries=edges[:-1]),
                    dict(custom_boundaries=edges[:2]+edges[1:]), dict(custom_boundaries=list(reversed(edges))),
                    dict(custom_boundaries=[s.removesuffix("+00:00") for s in edges])):
            self.assertEqual(forecast({**config, **bad})["status"], "invalid")
        with self.assertRaises(ValueError):
            recommend([keys[0], keys[1].replace(tzinfo=None)])

    def test_auto_frequency_horizon_and_explicit_cycle_overrides(self):
        start = date(2020, 1, 1)
        for freq, keys, horizon in (
            ("daily", sequence(start, timedelta(days=1), 90), 7),
            ("weekly", sequence(start, timedelta(weeks=1), 26), 6),
            ("monthly", months(start, 1, 60), 12),
            ("custom", sequence(datetime(2024, 1, 1), timedelta(minutes=15), 144), 36),
        ):
            with self.subTest(frequency=freq):
                result = self.checked(series=history(keys), frequency="auto", horizon=0)
                self.assertEqual(result["frequency"], freq)
                self.assertEqual(result["settings"]["horizon"], horizon)
        for name in ("daily", "hourly", "minutely"):
            too_fine = forecast(dict(series=history(months(start, 1, 36)), frequency=name))
            self.assertEqual(too_fine["status"], "insufficient_evidence")
            self.assertFalse(too_fine["predictions"])
        rows = history(sequence(start, timedelta(days=1), 90))
        for i, row in enumerate(rows):
            row["value"] = str(i % 11)
        out = self.checked(series=rows, frequency="auto", horizon=123, season_length=11, model="seasonal")
        self.assertEqual(len(out["predictions"]), 123)
        self.assertEqual(out["backtest"]["rmse"], "0")

    def test_rolling_totals_overlap_and_calendar_retention(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dates = sequence(date(2024, 1, 1), timedelta(days=1), 45)
            data = source(root, dates)
            options = dict(frequency="rolling", rolling_days=7, horizon=4)
            out = self.checked(source=data, metric="Volume", **options)
            direct = self.checked(series=history(dates), **options)
            self.assertEqual(out["predictions"], direct["predictions"])
            self.assertEqual(out["observed"], direct["observed"])
            self.assertEqual(out["observed"][0]["date"], dates[6].isoformat())
            self.assertEqual(out["observed"][-1]["value"], str(sum(range(39, 46))))
            self.assertEqual(out["predictions"][0]["value"], str(sum(range(40, 47))))
            count = self.checked(source=data, metric="Count of rows", **options)
            self.assertTrue(all(p["value"] == "7" for p in count["observed"] + count["predictions"]))
            self.assertEqual(len(set(count["series_lineage"][0]["evidence"]) &
                                 set(count["series_lineage"][1]["evidence"])), 6)
            bad = forecast(dict(**options, series=history(dates[:13]+dates[14:])))
            self.assertEqual(bad["status"], "insufficient_evidence")
            prior = self.checked(series=history(dates[:37]), learning_enabled=True, **options)
            later = self.checked(series=history(dates), previous_forecast=prior, learning_enabled=True, **options)
            self.assertEqual(later["outcome"]["windows"], 4)
            changed = forecast(dict(**options, series=history(dates), previous_forecast=prior,
                                    holidays=["2027-01-01"]))
            self.assertEqual(changed["status"], "invalid")
            self.assertIn("different scope", changed["summary"])

    def test_ledger_backed_subday_groups_and_calendar_readback(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            keys = sequence(datetime(2024, 1, 1, tzinfo=timezone.utc), timedelta(minutes=15), 60)
            path = root / "inputs.csv"
            path.write_text("Date,Measure,Department\n" + "".join(
                f"{d.isoformat()},{i+1},{g}\n" for i, d in enumerate(keys) for g in ("A", "B")),
                encoding="utf-8")
            output = root / "review.xlsx"
            result = self.checked(source=str(path), metric="Measure", dimension="Department",
                                  frequency="auto", horizon=9, export_path=str(output))
            self.assertEqual(result["calendar"]["interval_size"], 15)
            self.assertEqual(result["calendar"]["utc_offset_minutes"], 0)
            self.assertEqual(result["predictions"][0]["date"], "2024-01-01T15:00:00+00:00")
            self.assertEqual(result["bottom_up"][0]["predictions"][0]["value"], "122")
            wb = load_workbook(output, read_only=True)
            try:
                self.assertIn(("interval_size", "1", "15"), list(wb["Calendar"].values))
                self.assertEqual(list(wb["Forecast"].values)[1][0], result["predictions"][0]["date"])
                self.assertEqual(len(list(wb["Source rows"].values)), 121)
            finally:
                wb.close()

    def test_invalid_calendar_is_never_an_implicit_monthly_fallback(self):
        data = history(months(date(2024, 1, 1), 1, 36))
        for bad in (dict(frequency="infinite"), dict(frequency="custom", interval_unit="century"),
                    dict(frequency="custom", interval_unit="minute", interval_size=0),
                    dict(frequency="custom", interval_unit="day", interval_size=True),
                    dict(frequency="rolling", rolling_days=0), dict(frequency="financial_year", fiscal_month=13),
                    dict(working_days=[]), dict(working_days=[0]), dict(working_days=[1,1]),
                    dict(holidays=["2025-02-29"]), dict(holidays=["2025-02-28"]*2)):
            with self.subTest(options=bad):
                self.assertEqual(forecast(dict(series=data, **bad))["status"], "invalid")

    def test_long_minute_requests_obey_measured_and_selected_memory(self):
        data = history(sequence(datetime(2024, 1, 1), timedelta(minutes=1), 120))
        with patch("getittaxed.forecast._estimate", side_effect=AssertionError):
            rejected = forecast(dict(series=data, frequency="minutely", horizon=36525 * 24 * 60))
            self.assertEqual(rejected["status"], "rejected")
            self.assertIn("memory", rejected["summary"])
            with patch("getittaxed.hardware._measure_resources", return_value={"memory": {"available_bytes": 1000}}):
                result = forecast(dict(series=data, frequency="minutely", horizon=1))
                self.assertEqual(result["status"], "rejected")

    def test_resolved_fiscal_year_custom_cadence_and_leap_month_ends(self):
        annual = history(months(date(1999, 4, 1), 12, 24))
        out = self.checked(series=annual, fiscal_month=4)
        self.assertEqual(out["frequency"], "financial_year")
        self.assertEqual(out["predictions"][0]["date"], "2023-04-01")
        self.assertEqual(self.checked(series=annual)["frequency"], "yearly")
        month_ends = [d - timedelta(days=1) for d in months(date(2024, 3, 1), 1, 24)]
        result = self.checked(series=history(month_ends))
        self.assertEqual(result["predictions"][0]["date"], "2026-02-28")
        self.assertEqual(result["predictions"][1]["date"], "2026-03-31")
        irregular_anchor = sequence(datetime(2024, 2, 1, 9, 7), timedelta(minutes=17), 25)
        custom = self.checked(series=history(irregular_anchor))
        self.assertEqual(custom["calendar"]["interval_size"], 17)
        self.assertEqual(custom["predictions"][0]["date"], "2024-02-01T16:12:00")

    def test_last_incomplete_rolling_window_must_not_project_into_known_history(self):
        with tempfile.TemporaryDirectory() as folder:
            dates = sequence(date(2024, 1, 1), timedelta(days=1), 50)
            path = source(Path(folder), dates[:46] + dates[-1:])
            out = forecast(dict(source=path, frequency="rolling", rolling_days=4, horizon=14))
            self.assertEqual(out["status"], "insufficient_evidence")
            self.assertIn("trailing window", out["summary"])
            self.assertFalse(out["predictions"])

    def test_partial_month_uses_true_two_step_origins_with_embargo(self):
        first = date(2020, 1, 1)
        dates = sequence(first, timedelta(days=1), (date(2024, 1, 16)-first).days)
        data = [{"date": d.isoformat(), "value": str((d.year-2020)*12+d.month if d.day == 1 else 0)}
                for d in dates]
        options = dict(frequency="daily", frequencies=["monthly"], horizon=3, scenario_pct="10", risk_threshold="48")
        result = self.checked(series=data, **options)
        self.assertEqual(result["observed"][-1]["date"], "2023-12-01")
        self.assertEqual(result["predictions"][0], dict(date="2024-02-01", value="50", lower="50", upper="50"))
        self.assertEqual(result["scenario"][0]["value"], "55")
        self.assertEqual(result["backtest"]["lead"], 2)
        self.assertEqual(result["backtest"]["baseline"]["mae"], "2")
        self.assertEqual(result["interval"]["first_lead"], 2)
        self.assertNotIn("one_step_radius", result["interval"])
        self.assertIn("Lead-two", result["decisions"]["simulation"]["assumptions"])
        ev = result["evaluation"]
        keys = [p["date"] for p in result["observed"]]
        self.assertEqual(keys.index(ev["calibration_start"]) - keys.index(ev["selection_end"]), 2)
        self.assertEqual(keys.index(ev["holdout_start"]) - keys.index(ev["calibration_end"]), 2)
        for fold in result["backtest"]["folds"]:
            self.assertEqual(keys.index(fold["date"]) - keys.index(fold["trained_through"]), 2)
        data[-1]["value"] = "90000000"
        changed = self.checked(series=data, **options)
        for key in ("predictions", "trials", "backtest", "interval"):
            self.assertEqual(result[key], changed[key])
        insufficient = forecast(dict(series=data[:380], **options))
        self.assertEqual(insufficient["status"], "insufficient_evidence")
        self.assertFalse(forecast(dict(series=data, stock_on_hand="10", **options))["predictions"])


class ForecastCalendarProtocolTests(unittest.TestCase):
    def test_operational_examples_in_every_execution_mode(self):
        start = date(2018, 1, 1)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            jobs = [
                ("Sales", "daily", sequence(start, timedelta(days=1), 90), 90),
                ("Collections", "weekly", sequence(start, timedelta(weeks=1), 26), 26),
                ("Expenses", "monthly", months(start, 1, 60), 60),
            ]
            inputs = {m:source(root, keys, m) for m, f, keys, n in jobs}
            with local_provider() as (port, audit), host(root/"state") as call:
                configure(call, port, learning=True)
                audit["action"] = "forecast"
                for mode in ("deterministic", "hybrid", "agentic"):
                    for metric, frequency, stamps, horizon in jobs:
                        with self.subTest(mode=mode, frequency=frequency):
                            reply = call("workspace.run", mode=mode, action="forecast",
                                         prompt="Forecast the selected business measure.",
                                         source=inputs[metric], metric=metric, frequency="auto", horizon=horizon)
                            out = reply["forecast"]
                            self.assertEqual(out["status"], "ok", out["summary"])
                            self.assertEqual(out["frequency"], frequency)
                            self.assertEqual(len(out["predictions"]), horizon)
                            self.assertEqual(out["observed"], history(stamps))
                            self.assertEqual(out["predictions"][-1]["value"], str(len(stamps) + horizon))
                            self.assertEqual(out["backtest"]["mae"], "0")
                            self.assertEqual(out["receipt_sha256"], receipt(out))
                            self.assertEqual(reply["routing"]["agent_attempted"], mode == "agentic")
                self.assertFalse(audit["errors"])

    def test_primary_auto_horizon_and_simultaneous_intervals(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            keys = sequence(date(2024, 1, 1), timedelta(days=1), 366)
            with host(root/"state") as call:
                configure(call, learning=False)
                result = call("workspace.run", action="forecast", mode="deterministic",
                              source=source(root, keys), metric="Volume", frequency="auto",
                              horizon=0, frequencies=["auto", "weekly", "monthly"])
            out = result["forecast"]
            report = out["multiresolution"]
            self.assertEqual(report["primary"], "daily")
            self.assertEqual(report["horizons"], {"daily": 7, "weekly": 13, "monthly": 3})
            self.assertEqual(out["predictions"], report["results"][0]["predictions"])
            self.assertEqual(out["settings"]["horizon"], 7)
            self.assertEqual(receipt(out), out["receipt_sha256"])
