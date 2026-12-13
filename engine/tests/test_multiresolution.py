"""Calendar reconciliation exercised through forecasts and the desktop protocol."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.analytics import analyze
from getittaxed.forecast import _forecast, forecast
from getittaxed.forecast_calendar import MAX_PERIODS
from getittaxed.forecast_evidence import receipt
from scripts.universal_acceptance import MODES, configure, digest, host, local_provider


def daily(n=365, start=date(2023, 1, 1)):
    return [{"date": (start + timedelta(days=i)).isoformat(), "value": f"{i + 1}.07"} for i in range(n)]


def options(**kwargs):
    return {"series": daily(), "frequency": "daily", "model": "naive",
            "learning_enabled": False, "frequencies": ["daily", "weekly", "monthly"],
            "resolution_horizons": {"daily": 91, "weekly": 13, "monthly": 3}, **kwargs}


def write_sales(path, rows):
    path.write_text("Date,Team,Amount\n" + "".join(
        f"{r['date']},{team},{r['value']}\n" for r in rows for team in ("River", "Valley")), encoding="utf-8")


class MultipleForecasts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def verify(self, actual, expected):
        self.assertEqual(actual["status"], "ok", actual.get("summary"))
        self.assertEqual(actual["receipt_sha256"], receipt(actual))
        report = actual["multiresolution"]
        self.assertEqual(report["primary"], next(iter(expected)))
        by_key = {r["frequency"]: r for r in report["results"]}
        self.assertEqual(set(expected), set(by_key))
        for key, n in expected.items():
            r = by_key[key]
            self.assertEqual(r["receipt_sha256"], receipt(r))
            self.assertEqual(n, len(r["predictions"]))
            self.assertTrue(all(Fraction(p["lower"]) <= Fraction(p["value"]) <= Fraction(p["upper"])
                                for p in r["predictions"]))
            self.assertGreater(r["interval"]["sample_count"], 0)
            folds = r["backtest"]["folds"]
            actuals = {v["date"]: v["value"] for v in r["observed"]}
            self.assertTrue(all(f["trained_through"] < f["date"] and actuals[f["date"]] == f["actual"]
                                for f in folds))
            mae = sum(abs(Fraction(f["prediction"]) - Fraction(f["actual"])) for f in folds) / len(folds)
            self.assertEqual(Fraction(r["backtest"]["mae"]), round(mae, 8))
        for link in report["reconciliation"]:
            fine = by_key[link["from_frequency"]]["predictions"]
            dates = [v["date"] for v in fine]
            for p in link["predictions"]:
                children = fine[dates.index(p["first"]):dates.index(p["last"]) + 1]
                self.assertEqual(p["parts"], len(children))
                amount = sum(Fraction(v["value"]) for v in children)
                self.assertEqual(Fraction(p["value"]), amount)
                self.assertEqual(Fraction(p["difference_from_direct"]), amount - Fraction(p["direct"]))
        return by_key, {(l["from_frequency"], l["to_frequency"]): l for l in report["reconciliation"]}

    def test_leap_year_and_independent_tests_at_four_frequencies(self):
        horizons = {"yearly": 1, "weekly": 52, "monthly": 12, "daily": 366}
        request = options(series=daily(4383, date(2012, 1, 1)),
                          frequencies=list(horizons), resolution_horizons=horizons)
        result = forecast(request)
        models, links = self.verify(result, horizons)
        self.assertEqual(len(models["yearly"]["observed"]), 12)
        self.assertEqual(links["daily", "yearly"]["predictions"][0]["parts"], 366)
        self.assertEqual(links["daily", "monthly"]["predictions"][1]["parts"], 29)
        self.assertEqual(links["weekly", "monthly"]["status"], "skipped")
        self.assertEqual(links["weekly", "yearly"]["predictions"], [])
        self.assertTrue(all(p["parts"] == 7 for p in links["daily", "weekly"]["predictions"]))
        nested = {r["frequency"]: r["predictions"] for r in result["multiresolution"]["nested"]}
        year = Fraction(nested["yearly"][0]["value"])
        self.assertNotEqual(year, Fraction(models["yearly"]["predictions"][0]["value"]))
        self.assertEqual(year, sum(Fraction(p["value"]) for p in nested["monthly"]))
        self.assertEqual(year, sum(Fraction(p["value"]) for p in nested["daily"]))

    def test_incomplete_weeks_and_months_retain_direct_totals_outside_child_range(self):
        horizons = {"daily": 60, "weekly": 10, "monthly": 3}
        result = forecast(options(resolution_horizons=horizons))
        _, links = self.verify(result, horizons)
        self.assertEqual(links["daily", "weekly"]["status"], "partial")
        self.assertEqual(len(links["daily", "weekly"]["predictions"]), 8)
        self.assertEqual([p["parts"] for p in links["daily", "monthly"]["predictions"]], [31, 29])
        march = result["multiresolution"]["nested"][-1]["predictions"][-1]
        self.assertEqual(march["from_frequency"], "monthly")
        self.assertEqual(march["value"], march["direct"])

    def test_partial_trailing_period_shifts_forecasts_groups_and_calibration_one_lead(self):
        source = self.root / "days.csv"
        write_sales(source, daily(745, date(2022, 1, 1)))
        params = dict(source=str(source), action="forecast", metric="Amount", dimension="Team",
                      model="naive", horizon=3, frequencies=["daily", "weekly", "monthly"],
                      export_path=str(self.root / "trailing.xlsx"))
        models, _ = self.verify(forecast(params), {"daily": 3, "weekly": 3, "monthly": 3})
        starts = {"daily": "2024-01-16", "weekly": "2024-01-22", "monthly": "2024-02-01"}
        for key, r in models.items():
            lead = 1 if key == "daily" else 2
            self.assertEqual(r["predictions"][0]["date"], starts[key])
            self.assertEqual(r["bottom_up"][0]["predictions"][0]["date"], starts[key])
            self.assertEqual(r["backtest"]["lead"], lead)
            dates = [p["date"] for p in r["observed"]]
            for fold in r["backtest"]["folds"]:
                self.assertEqual(dates.index(fold["date"]) - dates.index(fold["trained_through"]), lead)
            if lead == 2:
                v = r["evaluation"]
                self.assertEqual(dates.index(v["calibration_start"]) - dates.index(v["selection_end"]), lead)
                self.assertEqual(dates.index(v["holdout_start"]) - dates.index(v["calibration_end"]), lead)
        book = load_workbook(params["export_path"], read_only=True, data_only=False)
        try:
            self.assertEqual([r[3] for r in list(book["Resolution intervals"].values)[1:]], ["1", "2", "2"])
        finally:
            book.close()

    def test_monthly_source_cannot_feed_finer_projections_or_straddling_years(self):
        rows = [{"date": f"{2000 + i // 12}-{i % 12 + 1:02d}", "value": "1.25"} for i in range(288)]
        result = forecast(options(series=rows, frequency="auto", fiscal_month=4, horizon=12,
                                  frequencies=["daily", "weekly", "monthly", "financial_year", "yearly"],
                                  resolution_horizons={}))
        models, links = self.verify(result, {"monthly": 12, "financial_year": 12, "yearly": 12})
        self.assertEqual([r["frequency"] for r in result["multiresolution"]["skipped"]], ["daily", "weekly"])
        self.assertEqual(models["financial_year"]["observed"][0]["date"], "2000-04-01")
        self.assertEqual(models["financial_year"]["observed"][-1]["date"], "2022-04-01")
        self.assertEqual(links["financial_year", "yearly"]["predictions"], [])
        self.assertEqual(len(links["monthly", "yearly"]["predictions"]), 1)

    def test_offset_clock_missing_hours_and_explicit_exclusive_end(self):
        start = datetime.fromisoformat("2024-01-01T00:00:00+05:30")
        rows = [{"date": (start + timedelta(hours=i)).isoformat(), "value": "0.29"} for i in range(24 * 20)]
        horizons = {"hourly": 48, "daily": 2, "custom": 1}
        boundaries = [(start + timedelta(days=i)).date().isoformat() for i in range(0, 23, 2)]
        request = options(series=rows, frequency="hourly", frequencies=list(horizons),
                          resolution_horizons=horizons, custom_boundaries=boundaries)
        models, links = self.verify(forecast(request), horizons)
        self.assertEqual(models["hourly"]["predictions"][0]["date"], "2024-01-21T00:00:00+05:30")
        self.assertEqual(links["hourly", "custom"]["predictions"][0]["parts"], 48)
        self.assertEqual(links["daily", "custom"]["predictions"][0]["parts"], 2)
        self.assertEqual(links["hourly", "daily"]["predictions"][0]["value"], "6.96")
        short = forecast(dict(request, custom_boundaries=boundaries[:-1]))
        self.verify(short, {"hourly": 48, "daily": 2})
        self.assertEqual(short["multiresolution"]["skipped"][0]["frequency"], "custom")
        self.assertEqual(forecast(dict(request, series=rows[:49] + rows[50:]))["status"], "insufficient_evidence")

    def test_closed_days_and_forecast_holiday(self):
        holidays = ["2023-12-25", "2024-01-01"]
        rows = [r for r in daily() if date.fromisoformat(r["date"]).weekday() < 5 and r["date"] not in holidays]
        horizons = {"daily": 9, "weekly": 2}
        result = forecast(options(series=rows, working_days=[1, 2, 3, 4, 5], holidays=holidays,
                                  frequencies=list(horizons), resolution_horizons=horizons))
        models, links = self.verify(result, horizons)
        self.assertEqual(models["daily"]["predictions"][0]["date"], "2024-01-02")
        self.assertEqual([p["parts"] for p in links["daily", "weekly"]["predictions"]], [4, 5])

    def test_minutes_hours_custom_and_no_fabricated_finer_history(self):
        start = datetime(2026, 3, 10)
        rows = [{"date": (start + timedelta(minutes=i)).isoformat(), "value": "0.025"}
                for i in range(24 * 60)]
        horizons = {"minutely": 120, "hourly": 2, "custom": 8}
        result = forecast(options(series=rows, frequency="auto", frequencies=list(horizons),
                                  resolution_horizons=horizons, interval_size=15, interval_unit="minute"))
        models, links = self.verify(result, horizons)
        self.assertEqual(len(models["hourly"]["observed"]), 24)
        self.assertTrue(all(Fraction(p["value"]) == Fraction(3, 2) for p in models["hourly"]["observed"]))
        self.assertEqual(links["minutely", "hourly"]["predictions"][0]["parts"], 60)
        self.assertEqual(links["custom", "hourly"]["predictions"][0]["parts"], 4)
        self.assertEqual(links["minutely", "custom"]["predictions"][0]["parts"], 15)

    def test_subday_groups_require_daily_coverage_for_trailing_windows(self):
        start = datetime(2024, 1, 1)
        source = self.root / "minutes.csv"
        def write(excluded_day):
            source.write_text("Date,Team,Amount\n" + "".join(
                f"{(start + timedelta(hours=i)).isoformat()},{team},1.25\n"
                for i in range(24 * 20) for team in ("River", "Valley")
                if team == "River" or (i % 24 == 13 and i // 24 != excluded_day)), encoding="utf-8")
        request = dict(source=str(source), metric="Amount", dimension="Team", frequencies=["rolling", "daily"],
                       horizon=2, rolling_days=3, model="naive")
        write(None)
        models, _ = self.verify(forecast(request), {"rolling": 2, "daily": 2})
        history = models["rolling"]["series_lineage"][0]
        self.assertEqual(history["window_start"], "2024-01-01")
        self.assertEqual(history["window_end"], "2024-01-03")
        self.assertEqual(history["lines"], 75)
        self.assertEqual(Fraction(models["rolling"]["observed"][0]["value"]), Fraction("93.75"))
        self.assertEqual(models["rolling"]["bottom_up"][0]["status"], "ok")
        write(9)
        partial = forecast(request)
        rest, _ = self.verify(partial, {"daily": 2})
        self.assertEqual(partial["multiresolution"]["skipped"][0]["frequency"], "rolling")
        self.assertEqual(rest["daily"]["bottom_up"][0]["status"], "partial")

    def test_rolling_counts_and_per_period_source_membership(self):
        source = self.root / "days.csv"
        write_sales(source, daily(91, date(2024, 1, 1)))
        params = dict(source=str(source), action="forecast", metric="Count of rows", dimension="Team",
                      model="naive", horizon=2, frequencies=["daily", "rolling", "weekly"], rolling_days=3)
        analysis = analyze(params)
        models, links = self.verify(_forecast(params, analysis), {"daily": 2, "rolling": 2, "weekly": 2})
        self.assertTrue(all(l["status"] == "skipped" for pair, l in links.items() if "rolling" in pair))
        for key, n in (("daily", 2), ("rolling", 6), ("weekly", 14)):
            r = models[key]
            self.assertEqual(r["verification"]["units"], "physical rows")
            self.assertTrue(all(len(set(p["evidence"])) == n for p in r["series_lineage"]))
            self.assertTrue(all(Fraction(p["value"]) == n for p in r["observed"]))
            self.assertEqual(r["bottom_up"][0]["status"], "ok")
        # A source total alone cannot authenticate a swapped pair of period memberships.
        x, y = analysis["series_lineage"][:2]
        x["evidence"], y["evidence"] = y["evidence"], x["evidence"]
        self.assertEqual(_forecast(params, analysis)["status"], "failed")
        x["evidence"], y["evidence"] = y["evidence"], x["evidence"]
        left, right = analysis["group_series"]
        left["group"], right["group"] = right["group"], left["group"]
        self.assertEqual(_forecast(params, analysis)["status"], "failed")

    def test_direct_rolling_calendar_and_invalid_requests(self):
        req = options(frequency="rolling", rolling_days=3, frequencies=["rolling", "daily"],
                      resolution_horizons={}, horizon=0)
        models, _ = self.verify(forecast(req), {"rolling": 7, "daily": 7})
        self.assertEqual(models["rolling"]["observed"][0], {"date": "2023-01-03", "value": "6.21"})
        for invalid in ({"frequencies": []}, {"frequencies": ["nonsense"]},
                        {"multiresolution": 0},
                        {"resolution_horizons": {"monthly": 1}}, {"horizon": True},
                        {"resolution_horizons": {"day": 7, "daily": 8}}):
            self.assertEqual(forecast(dict(req, **invalid))["status"], "invalid")
        self.assertEqual(forecast(dict(req, max_memory_mb=1, horizon=5000))["status"], "rejected")

    def test_huge_or_unavailable_interval_does_not_consume_other_forecast_budgets(self):
        with patch("getittaxed.multiresolution.available_forecast_bytes", return_value=1024**2):
            output = forecast(options(frequencies=["daily", "weekly", "monthly", "rolling"],
                                      resolution_horizons={"daily": MAX_PERIODS, "weekly": 8, "monthly": 1},
                                      rolling_days=MAX_PERIODS))
        self.verify(output, {"weekly": 8, "monthly": 1})
        rejected = {s["frequency"]: s["status"] for s in output["multiresolution"]["skipped"]}
        self.assertEqual(rejected, {"daily": "rejected", "rolling": "insufficient_evidence"})

    def test_century_of_observed_and_projected_months(self):
        rows = [{"date": f"{1926 + i // 12}-{i % 12 + 1:02d}", "value": "3.25"} for i in range(1200)]
        horizons = {"monthly": 1200, "quarterly": 400, "half_yearly": 200, "yearly": 100}
        result = forecast(options(series=rows, frequency="auto", frequencies=list(horizons),
                                  resolution_horizons=horizons))
        models, links = self.verify(result, horizons)
        self.assertEqual(models["monthly"]["observed"][0]["date"], "1926-01-01")
        self.assertEqual(models["monthly"]["predictions"][-1]["date"], "2125-12-01")
        self.assertTrue(all(p["parts"] == 12 and Fraction(p["value"]) == 39
                            for p in links["monthly", "yearly"]["predictions"]))

    def test_holdout_mutation_cannot_enter_calibration_or_selection(self):
        request = options(model="auto")
        before = forecast(request)
        changed = [*request["series"][:-1], {"date": "2023-12-31", "value": "987654.32"}]
        after = forecast(dict(request, series=changed))
        for left, right in zip(before["multiresolution"]["results"], after["multiresolution"]["results"], strict=True):
            self.assertEqual(left["trials"], right["trials"])
            self.assertEqual(left["interval"]["one_step_radius"], right["interval"]["one_step_radius"])
            self.assertNotEqual(left["backtest"]["mae"], right["backtest"]["mae"])

    def test_previous_receipts_are_scored_per_resolution_and_bind_all_points(self):
        request = options(learning_enabled=True, model="naive")
        previous = forecast(request)
        request.update(series=daily(396), previous_forecast=previous)
        result = forecast(request)
        models, _ = self.verify(result, request["resolution_horizons"])
        self.assertEqual([model["outcome"]["windows"] for model in models.values()], [31, 4, 1])
        previous["multiresolution"]["results"][1]["predictions"][0]["value"] = "79900"
        self.assertEqual(forecast(request)["status"], "invalid")

    def test_all_modes_real_workspace_and_saved_reports(self):
        source = self.root / "sales.csv"
        write_sales(source, daily())
        original = digest(source)
        expected = {"daily": 91, "weekly": 13, "monthly": 3}
        with local_provider() as (port, observed), host(self.root / "state") as call:
            configure(call, port, learning=True)
            observed.update(action="forecast", forbidden=["River", "Valley"])
            for mode in MODES:
                requests = observed["requests"]
                output = self.root / (mode + "-outlook.xlsx")
                result = call("workspace.run", mode=mode, action="forecast", prompt="Forecast Amount by Team.",
                              source=str(source), metric="Amount", dimension="Team", export_path=str(output),
                              frequencies=[*expected, "hourly"], resolution_horizons=expected)
                with self.subTest(mode=mode):
                    models, links = self.verify(result["forecast"], expected)
                    self.assertEqual(result["forecast"]["mode"], mode)
                    self.assertEqual(result["forecast"]["export_sha256"], digest(output))
                    self.assertEqual(original, digest(source))
                    for key in expected:
                        m = models[key]
                        self.assertEqual({g["group"] for g in m["groups"]}, {"River", "Valley"})
                        self.assertTrue(m["settings"]["learning_enabled"])
                        self.assertEqual(m["settings"]["model"], "auto")
                        self.assertGreater(len(m["trials"]), 1)
                        self.assertEqual(m["diagnostics"]["page_hinkley"]["status"], "ok")
                        self.assertEqual(m["bottom_up"][0]["status"], "ok")
                        for i, p in enumerate(m["bottom_up"][0]["predictions"]):
                            self.assertEqual(Fraction(p["value"]),
                                             sum(Fraction(g["predictions"][i]["value"]) for g in m["groups"]))
                    book = load_workbook(output, read_only=True, data_only=False)
                    try:
                        def rows(name):
                            return list(book[name].values)[1:]
                        self.assertEqual(len(rows("Resolution forecasts")), sum(expected.values()))
                        self.assertEqual(len(rows("Resolution groups")), 2 * sum(expected.values()))
                        self.assertEqual(len(rows("Nested point forecasts")), sum(expected.values()))
                        self.assertEqual(len(rows("Calendar sums")), 16)
                        self.assertEqual(len(rows("Resolution intervals")), 3)
                        self.assertEqual({r[0] for r in rows("Resolution models")}, set(expected))
                        self.assertEqual({r[0] for r in rows("Resolution source rows")}, set(expected))
                        self.assertEqual(rows("Resolution status")[-1][:2], ("hourly", "incompatible"))
                        self.assertEqual({r[0] for r in rows("Resolution testing")}, set(expected))
                        self.assertEqual(links["weekly", "monthly"]["status"], "skipped")
                    finally:
                        book.close()
                    if mode == "deterministic":
                        self.assertEqual(observed["requests"], requests)
                    if mode == "agentic":
                        self.assertGreater(observed["requests"], requests)
            self.assertEqual(observed["errors"], [])


if __name__ == "__main__":
    unittest.main()
