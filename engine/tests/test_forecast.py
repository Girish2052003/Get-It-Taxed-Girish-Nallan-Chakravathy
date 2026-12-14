"""Offline UFE contract tests. All observations here are synthetic."""
from __future__ import annotations

import copy
import hashlib
import json
import random
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import receipt, verify_scores
from getittaxed.forecast_models import MODELS


def monthly(n=24, transform=lambda i: i + 1):
    return [{"date": f"{2020 + i // 12:04}-{1 + i % 12:02}-01", "value": str(transform(i))} for i in range(n)]


class ForecastTests(unittest.TestCase):
    def checked(self, series=None, **options):
        request = dict(options)
        if series is not None:
            request["series"] = series
        before = copy.deepcopy(request)
        result = forecast(request)
        self.assertEqual(request, before)
        self.assertEqual(result["status"], "ok", result.get("summary"))
        self.assertEqual(result["receipt_sha256"], receipt(result))
        self.assertFalse(result["verification"]["forecast_is_audit_evidence"])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        return result

    def test_exact_ols_and_residuals_identical_across_modes(self):
        rows = monthly(24, lambda n: Decimal("12345678901234567890.12345") + Decimal(".01234") * n)
        baseline = None
        for mode in ("deterministic", "hybrid", "agentic"):
            result = self.checked(rows, mode=mode, backtest_windows=0, training_window=0, season_length=0)
            self.assertEqual(result["model"], "trend")
            self.assertEqual(result["backtest"]["mae"], "0")
            self.assertEqual(result["backtest"]["baseline"]["mae"], "0.01234")
            self.assertEqual(result["predictions"][-1]["value"], "12345678901234567890.48131")
            if baseline:
                self.assertEqual(result["predictions"], baseline)
            baseline = result["predictions"]

    def test_chronological_embargo_between_selection_calibration_and_holdout(self):
        original = monthly(48)
        last_changed = copy.deepcopy(original)
        last_changed[-1]["value"] = "5000000"
        left, right = self.checked(original), self.checked(last_changed)
        self.assertEqual(left["trials"], right["trials"])
        self.assertEqual(left["members"], right["members"])
        self.assertEqual(left["interval"]["one_step_radius"], right["interval"]["one_step_radius"])
        self.assertNotEqual(left["backtest"]["mae"], right["backtest"]["mae"])
        self.assertNotEqual(left["series_sha256"], right["series_sha256"])
        for a, b in zip(left["backtest"]["folds"], right["backtest"]["folds"]):
            self.assertLess(a["trained_through"], a["date"])
            self.assertEqual(a["prediction"], b["prediction"])
        # Changing a calibration outcome affects uncertainty but cannot select another model.
        modified = copy.deepcopy(original)
        modified[-7]["value"] = "-1"
        compare = self.checked(modified)
        self.assertEqual(compare["trials"], left["trials"])
        self.assertNotEqual(compare["interval"]["one_step_radius"], left["interval"]["one_step_radius"])

    def test_no_model_receives_a_future_point(self):
        observed = monthly(32)
        calls = []
        def check(y, horizon, cfg):
            calls.append(tuple(y))
            return [y[-1]] * horizon
        with patch.dict(MODELS, {"naive": (check, 1, "prefix probe")}):
            result = self.checked(observed, model="naive")
        for data in calls:
            self.assertEqual(data, tuple(range(1, len(data) + 1)))
        self.assertEqual([len(x) for x in calls], list(range(32 - sum(
            result["settings"][key] for key in ("selection_windows", "calibration_windows", "backtest_windows")
        ), 33)))

    def test_seeded_randomized_oracle_permutation_and_tamper(self):
        rng = random.Random(100082)
        for n in (10, 20, 33, 75):
            data = monthly(n, lambda _: Decimal(rng.randrange(-9999, 9999)) / 100)
            result = self.checked(data, model="naive", confidence="0.8")
            count = result["backtest"]["windows"]
            errors = [Fraction(b["value"]) - Fraction(a["value"]) for a, b in zip(data[-count-1:], data[-count:])]
            self.assertEqual(Fraction(result["backtest"]["mae"]), round(sum(map(abs, errors)) / count, 8))
            rng.shuffle(data)
            self.assertEqual(self.checked(data, model="naive", confidence="0.8"), result)
            trial = copy.deepcopy(result["backtest"])
            trial["folds"][0]["prediction"] = "50000"
            with self.assertRaises(ArithmeticError):
                verify_scores(result["observed"], trial["folds"], trial)
            trial = copy.deepcopy(result["backtest"])
            trial["rmse"] = "100000"
            with self.assertRaises(ArithmeticError):
                verify_scores(result["observed"], trial["folds"], trial)

    def test_uncertainty_bounds_and_manual_rejection(self):
        data = monthly(60, lambda n: n % 7)
        result = self.checked(data, model="naive", horizon=20)
        self.assertTrue(result["interval"]["rank_available"])
        self.assertEqual(result["interval"]["one_step_radius"], "6")
        self.assertEqual(result["interval"]["empirical_through"], 4)
        self.assertEqual(result["interval"]["tested_through"], 7)
        self.assertEqual(result["predictions"][3]["upper"], "7")
        self.assertEqual(result["predictions"][3]["lower"], "-1")
        self.assertEqual(result["predictions"][8]["upper"], "21")
        self.assertEqual(result["predictions"][8]["lower"], "-15")
        self.assertEqual(result["backtest"]["by_lead"][6]["mae"], "0")
        self.assertEqual(result["backtest"]["by_lead"][6]["windows"], 1)
        for row in result["predictions"]:
            self.assertLessEqual(Decimal(row["lower"]), Decimal(row["value"]))
            self.assertGreaterEqual(Decimal(row["upper"]), Decimal(row["value"]))
        rejected = forecast({"series": data, "max_mae": "0.1", "model": "naive"})
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(rejected["predictions"])

    def test_real_bundled_models_and_ensemble(self):
        data = monthly(120, lambda n: [4, 0, 0, 8, 1, 0, 3, 0, 0, 2, 0, 0][n % 12])
        result = self.checked(data, model="ensemble", epochs=1)
        self.assertEqual(len(result["members"]), 3)
        self.assertEqual({t["model"] for t in result["trials"]}, set(MODELS))
        self.assertEqual(result["diagnostics"]["page_hinkley"]["status"], "ok")
        seasonal = self.checked(data, model="seasonal")
        self.assertEqual(seasonal["backtest"]["rmse"], "0")
        for model in ("neural", "sba", "quantile_regression", "ridge"):
            x = self.checked(data, model=model, epochs=1)
            self.assertEqual(x["members"], [model])
            self.assertTrue(x["predictions"])
            self.assertEqual(x["backtest"]["windows"], 12)

    def test_disabling_learning_or_specific_models_prevents_execution(self):
        data = monthly(100)
        with patch("getittaxed.intelligence.registry.AlgorithmRegistry.get", side_effect=AssertionError):
            for options in ({"learning_enabled": False}, {"disabled_algorithms": ["quantile_regression", "page_hinkley", "neural"]}):
                result = self.checked(data, **options)
                self.assertIn("quantile_regression", result["skipped"])
                self.assertNotIn("page_hinkley", result["diagnostics"])
                self.assertEqual(result["model"], "trend")
                fail = forecast(dict(series=data, model="neural", **options))
                self.assertEqual(fail["status"], "insufficient_evidence")

    def test_calendar_century_both_directions_period_boundaries_and_budget(self):
        years = [{"date": f"{year}-01-01", "value": str(year)} for year in range(1926, 2027)]
        result = self.checked(years, horizon=100, frequency="year", model="trend")
        self.assertEqual(result["predictions"][-1]["date"], "2126-01-01")
        self.assertEqual(result["predictions"][-1]["value"], "2126")
        result = self.checked(monthly(1200), horizon=1200, model="naive")
        self.assertEqual(result["predictions"][-1]["date"], "2219-12-01")
        rows = [{"date": (date(2099, 12, 31) + timedelta(days=n)).isoformat(), "value": "0"} for n in range(60)]
        self.assertEqual(self.checked(rows, frequency="daily")["predictions"][0]["date"], "2100-03-01")
        self.assertEqual(forecast({"series": rows, "frequency": "daily", "horizon": 36525,
                                   "max_memory_mb": 1})["status"], "rejected")
        self.assertEqual(forecast({"series": years, "frequency": "yearly", "horizon": 8000})["status"], "invalid")

    def test_scenario_profit_independent_calculation_and_bootstrap(self):
        assumptions = {"revenue": "1000000", "procurement": "600000", "expenses": "200000",
                       "volume_pct": "15", "unit_cost_pct": "5", "expense_pct": "0"}
        result = self.checked(monthly(), places=2, scenario_pct="-20", profit_scenario=assumptions,
                              stock_on_hand="10", risk_threshold="26", seed=3)
        self.assertEqual(result["predictions"][0]["value"], "25")
        self.assertEqual(result["scenario"][0]["value"], "20")
        self.assertEqual(result["observed"][-1]["value"], "24")
        decisions = result["decisions"]
        self.assertEqual(decisions["operating_profit"]["profit"], "225500")
        self.assertEqual(decisions["operating_profit"]["margin_pct"], "19.61")
        self.assertEqual(decisions["operating_profit"]["profit_change_pct"], "12.75")
        self.assertEqual(decisions["threshold"]["simulated_below_fraction"], "1")
        self.assertEqual(decisions["inventory"]["minimum_order"], "15")
        self.assertEqual(decisions["inventory"]["simulated_stockout_fraction"], "1")

    def test_actual_outcomes_scope_protection_and_tamper(self):
        first = self.checked(monthly(24), company="A", model="naive")
        result = self.checked(monthly(27), company="A", previous_forecast=first)
        self.assertEqual(result["outcome"]["mae"], "2")
        self.assertEqual(result["outcome"]["windows"], 3)
        for changes in ({"company": "B"}, {"learning_enabled": False}, {"metric": "Other metric"}):
            self.assertFalse(forecast({"series": monthly(27), "company": "A", "previous_forecast": first,
                                       **changes})["predictions"])
        first["predictions"][0]["value"] = "99"
        self.assertEqual(forecast({"series": monthly(27), "company": "A",
                                   "previous_forecast": first})["status"], "invalid")

    def test_missing_duplicate_irregular_and_unsupported_are_not_zero(self):
        data = monthly()
        for series in ([], data[:9], data[:12] + data[13:], data + data[-1:],
                       data[:-1] + [dict(data[-1], value=None)]):
            result = forecast({"series": series})
            self.assertEqual(result["status"], "insufficient_evidence")
            self.assertFalse(result["predictions"])
        for value in (True, 1.0, "0e50000", "NaN", "1.0.0"):
            self.assertEqual(forecast({"series": data[:-1] + [dict(data[-1], value=value)]})["status"], "invalid")
        for invalid in ({"horizon": -1}, {"confidence": "1"}, {"model": "imaginary"},
                        {"scenario_pct": "-101"}, {"model": "neural"}, {"horizon": True},
                        {"profit_scenario": {"revenue": 123}}):
            self.assertFalse(forecast({"series": data, **invalid})["predictions"])
        x = self.checked(monthly(transform=lambda n: 0))
        self.assertTrue(all(r["value"] == "0" for r in x["predictions"]))
        self.assertTrue(any("certainty" in w for w in x["warnings"]))

    def test_verified_analytics_to_xlsx_literal_text_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            path = source / "measurements.csv"
            content = "Date,Queue length\n" + "".join(f"{r['date']},{r['value']}\n" for r in monthly())
            path.write_text(content, encoding="utf-8")
            output = root / "analysis.xlsx"
            result = self.checked(source=str(source), metric="Queue length", export_path=str(output), scenario_pct="15")
            self.assertEqual(result["export_sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
            self.assertEqual(result["sources"][0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            book = load_workbook(output)
            self.assertEqual(book["Forecast"]["B2"].value, "25")
            self.assertEqual(book["Observed"].max_row, 25)
            self.assertEqual(book["Source rows"].max_row, 25)
            self.assertEqual(book["Hypothetical"]["B2"].value, "28.75")
            book.close()
            before = output.read_bytes()
            self.assertEqual(forecast({"series": monthly(), "export_path": str(output)})["status"], "invalid")
            self.assertEqual(output.read_bytes(), before)
            inside = source / "invalid.xlsx"
            self.assertEqual(forecast({"source": str(source), "export_path": str(inside)})["status"], "invalid")
            self.assertFalse(inside.exists())
            secure = root / "literal.xlsx"
            self.checked(monthly(), metric="=2+2", export_path=str(secure))
            book = load_workbook(secure)
            self.assertEqual(book["Method and limits"]["B2"].value, "=2+2")
            self.assertEqual(book["Method and limits"]["B2"].data_type, "s")
            book.close()

    def test_group_forecasts_reconcile_and_incomplete_groups_withhold_totals(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rows.csv"
            rows = "Date,Queue length,Service location\n"
            for i, observation in enumerate(monthly()):
                rows += f"{observation['date']},{i+1},First\n{observation['date']},{(i+1)*2},Second\n"
            path.write_text(rows, encoding="utf-8")
            output = path.with_suffix(".xlsx")
            result = self.checked(source=str(path), dimension="Service location", metric="Queue length",
                                  export_path=str(output))
            self.assertEqual(len(result["groups"]), 2)
            self.assertEqual(result["bottom_up"][0]["status"], "ok")
            self.assertEqual(result["bottom_up"][0]["predictions"][0]["value"], "75")
            self.assertEqual(result["bottom_up"][0]["predictions"][0]["difference_from_direct"], "0")
            book = load_workbook(output)
            self.assertEqual(book["Group forecasts"].max_row, 13)
            self.assertEqual(book["Bottom up"].max_row, 7)
            book.close()
            path.write_text(rows + "2020-04-01,33,Incomplete\n", encoding="utf-8")
            partial = self.checked(source=str(path), dimension="Service location", metric="Queue length")
            self.assertEqual(partial["bottom_up"][0]["status"], "partial")
            self.assertFalse(partial["bottom_up"][0]["predictions"])
            self.assertTrue(any("withheld" in w for w in partial["warnings"]))

    def test_duplicate_group_or_changed_historical_total_rejected(self):
        group = {"dimension": "tier", "group": "First", "series": monthly()}
        for altered in ([group, group], [dict(group, series=monthly(23))]):
            result = forecast({"series": monthly(), "group_series": altered})
            self.assertEqual(result["status"], "invalid")
            self.assertFalse(result["predictions"])
