"""Nonnegative support comes from verified row membership, never an input label."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from getittaxed.analytics import analyze
from getittaxed.forecast import forecast
from getittaxed.forecast_evidence import receipt
from scripts.universal_acceptance import configure, host


def stamp(day):
    return (date(2024, 2, 1) + timedelta(days=day)).isoformat()


class ForecastCountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "physical.csv"
        self.request = dict(source=str(self.source), frequency="daily", horizon=7, model="trend",
                            action="forecast", mode="deterministic", metric="Count of rows")
        self.declining = [max(1, 18 - day) for day in range(30)]
        self.write_counts(self.declining)

    def write_counts(self, counts, groups=("North",)):
        rows = ["Date,Team"]
        for i, count in enumerate(counts):
            for group in groups:
                rows.extend([f"{stamp(i)},{group}"] * count)
        self.source.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def checked(self, **edits):
        result = forecast({**self.request, "learning_enabled": False, **edits})
        self.assertEqual(result["status"], "ok", result.get("summary"))
        self.assertEqual(result["receipt_sha256"], receipt(result))
        self.assertEqual(result["settings"]["metric_type"], "physical_row_count")
        self.assertEqual(result["settings"]["minimum"], "0")
        for p in result["predictions"] + result["scenario"]:
            self.assertTrue(0 <= Decimal(p["lower"]) <= Decimal(p["value"]) <= Decimal(p["upper"]))
        return result

    def test_support_during_selection_calibration_test_projection_and_export(self):
        book_path = self.root / "workload.xlsx"
        out = self.checked(export_path=str(book_path), scenario_pct="15")
        # Six selection origins. The first three project 3, 2, 1 exactly.
        # The next three predict zero after projection onto the count domain.
        trial = next(t for t in out["trials"] if t["model"] == "trend")
        # Retain the original first-lead regression, then independently
        # verify the additional selection pairs in the new horizon policy.
        self.assertEqual(Decimal(trial["by_lead"][0]["absolute_loss_sum"]), 3)
        from fractions import Fraction
        cfg = out["settings"]
        end = len(self.declining) - cfg["backtest_windows"] - cfg["calibration_windows"]
        start = end - cfg["selection_windows"]
        exact = []
        for lead in range(1, cfg["selection_leads"] + 1):
            errors = []
            for origin in range(start, end - lead + 1):
                values = list(map(Fraction, self.declining[:origin]))
                xbar = Fraction(origin-1, 2)
                ybar = sum(values) / origin
                slope = sum((i-xbar)*(y-ybar) for i,y in enumerate(values)) / sum((i-xbar)**2 for i in range(origin))
                estimate = max(Fraction(0), ybar + slope*(origin+lead-1-xbar))
                estimate = Fraction(round(estimate*10**cfg["places"]), 10**cfg["places"])
                errors.append(Fraction(self.declining[origin+lead-1])-estimate)
            self.assertEqual(Fraction(trial["by_lead"][lead-1]["absolute_loss_sum"]), sum(map(abs, errors)))
            self.assertEqual(Fraction(trial["by_lead"][lead-1]["squared_loss_sum"]), sum(e*e for e in errors))
            exact.extend(errors)
        self.assertEqual(Fraction(trial["selection_loss_sum"]), sum(map(abs, exact)))
        self.assertEqual(out["interval"]["one_step_radius"], "1")
        self.assertEqual(out["interval"]["lower_bounds_limited_to_zero"], 7)
        self.assertEqual(out["backtest"]["holdout_coverage"], "1")
        self.assertEqual(out["backtest"]["mae"], "1")
        self.assertTrue(all(Decimal(r["prediction"]) == 0 for r in out["backtest"]["folds"]))
        self.assertEqual(out["predictions"][0], dict(date=stamp(30), value="0", lower="0", upper="1"))
        self.assertEqual(out["scenario"][0], dict(date=stamp(30), value="0", lower="0", upper="1.15"))
        saved = load_workbook(book_path, read_only=True)
        try:
            self.assertEqual(list(saved["Forecast"].values)[1][1:], ("0", "0", "1"))
            self.assertEqual(list(saved["Hypothetical"].values)[1][1:], ("0", "0", "1.15"))
            self.assertIn("physical_row_count", dict(saved["Method and limits"].values)["settings"])
        finally:
            saved.close()

    def test_risk_simulation_group_reconciliation_and_worker(self):
        self.write_counts([8, 1] * 15, ("North", "South"))
        opts = dict(model="naive", dimension="Team", risk_threshold="0", scenario_pct="-100")
        reference = self.checked(**opts)
        with host(self.root / "state") as call:
            configure(call, learning=False)
            reply = call("workspace.run", **{**self.request, **opts})
        self.assertTrue(reply["analytics"]["verified"])
        self.assertEqual(reply["analytics"]["metric_type"], "physical_row_count")
        result = reply["forecast"]
        self.assertEqual(result["predictions"], reference["predictions"])
        self.assertEqual(result["decisions"]["threshold"]["simulated_below_fraction"], "0")
        self.assertGreater(result["decisions"]["simulation"]["draws_limited_to_zero"], 0)
        self.assertTrue(all(r["lower"] == r["value"] == r["upper"] == "0" for r in result["scenario"]))
        self.assertEqual(len(result["groups"]), 2)
        for group in result["groups"]:
            self.assertEqual(group["status"], "ok")
            self.assertEqual(group["predictions"][0]["lower"], "0")
        self.assertEqual(result["bottom_up"][0]["predictions"][0]["value"], "2")
        self.assertEqual(result["bottom_up"][0]["predictions"][0]["difference_from_direct"], "0")

    def test_missing_period_bad_lineage_and_inapplicable_stock_are_refused(self):
        problems = (lambda r: r["series"][0].update(value="-1"),
                    lambda r: r["series"][0].update(value="1.5"),
                    lambda r: r["series_lineage"].pop(),
                    lambda r: r["series_lineage"][1]["evidence"].__setitem__(
                        0, r["series_lineage"][0]["evidence"][0]),
                    lambda r: r["verification"].update(passed=False))
        for mutate in problems:
            analyzed = analyze(self.request)
            mutate(analyzed)
            with patch("getittaxed.analytics.analyze", return_value=analyzed):
                fail = forecast(self.request)
            self.assertIn(fail["status"], {"invalid", "insufficient_evidence"})
            self.assertFalse(fail["predictions"])
        inventory = forecast(dict(self.request, stock_on_hand="10"))
        self.assertEqual(inventory["status"], "invalid")
        self.assertIn("stock demand", inventory["summary"])
        self.write_counts([2, 0, *self.declining])
        self.assertEqual(forecast(self.request)["status"], "insufficient_evidence")

    def test_positive_history_and_even_a_forged_label_do_not_constrain_signed_measures(self):
        history = [dict(date=stamp(i), value=str(n)) for i, n in enumerate(self.declining)]
        result = forecast(dict(series=history, frequency="daily", metric="Count of rows",
                               model="trend", metric_type="physical_row_count", minimum="0"))
        self.assertEqual(result["status"], "ok")
        self.assertLess(Decimal(result["predictions"][0]["value"]), 0)
        self.assertNotIn("minimum", result["settings"])
        self.source.write_text("Date,Delta\n" + "".join(f"{stamp(i)},{-1-i}\n" for i in range(30)),
                               encoding="utf-8")
        signed = forecast(dict(self.request, metric="Delta", scenario_pct="10", metric_type="physical_row_count"))
        self.assertEqual(signed["status"], "ok")
        self.assertEqual(signed["predictions"][0]["lower"], "-31")
        self.assertEqual(signed["scenario"][0]["value"], "-34.1")
        self.assertNotIn("minimum", signed["settings"])
