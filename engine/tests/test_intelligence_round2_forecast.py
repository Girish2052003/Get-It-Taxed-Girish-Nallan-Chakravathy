"""Fitted lag families and independent, honest forecast quality gates."""
from decimal import Decimal as D, localcontext
from fractions import Fraction
from unittest import TestCase
from unittest.mock import patch

from getittaxed.forecast import forecast
from getittaxed.forecast_models import MODELS, candidates
from getittaxed.forecast_lag_models import seasonal_drift, ridge_lags, lag_knn, lag_quantile
from getittaxed.forecast_quality import relative_scores
from getittaxed.forecast_evidence import receipt


def monthly(n, values):
    return [{"date": f"{2010+i//12:04}-{i%12+1:02}-01", "value": str(values(i))} for i in range(n)]


class ForecastFamilies(TestCase):
    def test_seasonal_drift_exactly_reconstructs_unseen_cycles(self):
        y = [D(100 + 3*i + (0, 7, -4)[i%3]) for i in range(30)]
        predicted = seasonal_drift(y, 10, {"season_length": 3})
        self.assertEqual(predicted, [D(100 + 3*i + (0, 7, -4)[i%3]) for i in range(30, 40)])

    def test_actual_lag_fit_constant_and_analog_oracle(self):
        cfg = {"ml_window": 256, "forecast_lag_count": 2, "forecast_neighbors": 1,
               "forecast_ridge_pct": 5, "epochs": 3}
        with localcontext() as ctx:
            ctx.prec = 100
            constant = [D("123456789012345678901.0001")] * 20
            for fn in (ridge_lags, lag_knn, lag_quantile):
                self.assertEqual(fn(constant, 4, cfg), constant[:4])
            sequence = [D(i % 3) for i in range(24)]
            self.assertEqual(lag_knn(sequence, 9, cfg), [D(i % 3) for i in range(9)])
        for fn in (ridge_lags, lag_knn, lag_quantile):
            with self.assertRaises(ValueError):
                fn([D(1)] * 3, 1, cfg)

    def test_registered_mode_equivalence_and_no_holdout_leakage(self):
        data = monthly(90, lambda i: 20 + i%4)
        for name in ("seasonal_drift", "ridge_lags", "lag_knn", "lag_quantile"):
            params = dict(series=data, model=name, frequency="monthly", season_length=4,
                          horizon=4, epochs=1, forecast_lag_count=2, forecast_neighbors=3)
            result = forecast(params)
            self.assertEqual(result["status"], "ok", result["summary"])
            self.assertEqual(result["members"], [name])
            self.assertEqual(result["receipt_sha256"], receipt(result))
            altered = [*data[:-1], {**data[-1], "value": "999"}]
            replay = forecast({**params, "series": altered, "mode": "hybrid"})
            self.assertEqual(replay["status"], "ok", replay["summary"])
            self.assertEqual(replay["trials"], result["trials"])
            self.assertEqual(replay["members"], result["members"])
            same = forecast({**params, "mode": "agentic"})
            self.assertEqual(same["predictions"], result["predictions"])

    def test_alias_disable_and_parameter_admission(self):
        cfg = dict(learning_enabled=True, disabled_algorithms=["quantile_regression"],
                   ml_window=256, season_length=12, forecast_lag_count=3, forecast_neighbors=5)
        active, skipped = candidates([D(i % 5) for i in range(60)], cfg)
        self.assertNotIn("lag_quantile", active)
        self.assertIn("lag_quantile", skipped)
        active, _ = candidates([D(i) for i in range(15)], {**cfg, "forecast_lag_count": 12})
        self.assertNotIn("lag_knn", active)
        self.assertNotIn("ridge_lags", active)
        active, _ = candidates([D(i % 5) for i in range(60)], {**cfg, "learning_enabled": False})
        self.assertIn("seasonal_drift", active)
        self.assertNotIn("lag_knn", active)


class QualityTests(TestCase):
    def test_exact_relative_metrics_and_undefined_denominators(self):
        folds = [{"actual": "-10", "prediction": "-8", "baseline": "-6"},
                 {"actual": "0", "prediction": "1", "baseline": "0"}]
        report = relative_scores(folds)
        self.assertEqual(Fraction(report["wape_pct"]), 30)
        self.assertEqual(Fraction(report["baseline_wape_pct"]), 40)
        self.assertEqual(Fraction(report["mae_skill_pct"]), 25)
        zero = relative_scores([{"actual": "0", "prediction": "2", "baseline": "0"}])
        self.assertIsNone(zero["wape_pct"])
        self.assertIsNone(zero["mae_skill_pct"])
        self.assertEqual(zero["baseline_comparison"], "worse")

    def test_final_holdout_gate_never_switches_a_model(self):
        rows = monthly(48, lambda i: 10 if i < 40 else 100)
        bad = lambda y, horizon, cfg: [D("-999")] * horizon
        with patch.dict(MODELS, {"bad_probe": (bad, 2, "test-only wrong forecast")}):
            report = forecast(dict(series=rows, model="bad_probe", horizon=3))
            self.assertEqual(report["status"], "ok", report["summary"])
            self.assertEqual(report["backtest"]["baseline_comparison"], "worse")
            self.assertEqual(report["members"], ["bad_probe"])
            strict = forecast(dict(series=rows, model="bad_probe", horizon=3,
                                   forecast_baseline_policy="not_worse_than_baseline"))
            self.assertEqual(strict["status"], "rejected")
            self.assertEqual(strict["predictions"], [])
        good = forecast(dict(series=monthly(48, lambda i: 4), model="naive", horizon=3,
                             forecast_baseline_policy="not_worse_than_baseline", forecast_min_coverage_pct=100))
        self.assertEqual(good["status"], "ok", good["summary"])
        self.assertEqual(good["backtest"]["baseline_comparison"], "equal")
        self.assertEqual(good["quality"]["status"], "accepted")
        bad_coverage = forecast(dict(series=monthly(48, lambda i: 1 if i < 44 else 1000+i),
                                     model="naive", horizon=3, forecast_min_coverage_pct=100))
        self.assertEqual(bad_coverage["status"], "rejected")
        self.assertIn("coverage", bad_coverage["summary"])
