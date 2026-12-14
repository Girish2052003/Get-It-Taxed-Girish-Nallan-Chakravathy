"""Focused independent checks for the engine-side AIUX and UFE contribution."""
from __future__ import annotations

import copy
from decimal import Decimal as D
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest

from getittaxed.workspace_presentation import compose, attach, COMPONENTS
from getittaxed.forecast_classical import ses, croston, tsb, holt_winters_additive
from getittaxed.forecast_models import MODELS, candidates


def preferences(**overrides):
    return dict(adaptation_level="maximum", dynamic_components=True, adaptive_layout=True,
                show_charts=True, lock_layout=False, lock_components=False,
                preferred_component="auto", **{}) | overrides


def observed():
    return {"verified": True, "verification": {"passed": True}, "total": "17",
            "rows": [{"group": "Private account", "value": "17"}],
            "series": [{"date": "2025-01-01", "value": "8"},
                       {"date": "2025-02-01", "value": "9"}],
            "input_sha256": "private evidence", "sources": [{"path": "/private/source.csv"}]}


def result(action="analytics", **overrides):
    out = {"action": action, "mode": "deterministic", "analytics": observed()}
    out.update(overrides)
    return out


def projected():
    return {"status": "ok", "verification": {"passed": True, "forecast_is_audit_evidence": False},
            "predictions": [{"date": "2025-03-01", "value": "10", "lower": "8", "upper": "12"}]}


class PresentationTests(unittest.TestCase):
    def test_timeline_and_rank_are_data_bound_in_every_mode(self):
        for mode in ("deterministic", "hybrid", "agentic"):
            with self.subTest(mode=mode):
                payload = result(mode=mode)
                original = copy.deepcopy(payload)
                plan = compose(payload, preferences())
                self.assertEqual(payload, original)
                self.assertEqual(plan["primary"], "chart")
                self.assertEqual(plan["components"][0]["binding"], "analytics.series")
                self.assertEqual(set(x["id"] for x in plan["components"]),
                                 {"cards", "chart", "table", "evidence", "followup"})
                self.assertEqual(len(plan["components"]), len({x["id"] for x in plan["components"]}))
                self.assertNotIn("Private account", json.dumps(plan))
                self.assertNotIn("/private", json.dumps(plan))
                payload["analytics"]["ranking"] = {"direction": "top"}
                ranked = compose(payload, preferences())
                self.assertEqual(ranked["primary"], "table")
                self.assertEqual(ranked["reason"], "group_table")

    def test_forecast_does_not_override_observation_or_evidence(self):
        payload = result("forecast", forecast=projected())
        plan = compose(payload, preferences())
        self.assertEqual(plan["primary"], "chart")
        self.assertEqual(plan["components"][0]["binding"], "forecast.predictions")
        self.assertIn("evidence", [x["id"] for x in plan["components"]])
        self.assertEqual(next(x for x in plan["components"] if x["id"] == "projection")["kind"], "estimates")
        self.assertEqual(compose(payload, preferences(show_charts=False))["primary"], "projection")
        self.assertEqual(compose(payload, preferences(preferred_component="table"))["primary"], "projection")
        payload["forecast"]["verification"]["passed"] = False
        rejected = compose(payload, preferences())
        self.assertEqual(rejected["primary"], "table")
        self.assertNotIn("projection", [x["id"] for x in rejected["components"]])
        self.assertFalse(any(x["binding"].startswith("forecast.") for x in rejected["components"]))

    def test_locks_static_and_manual_preferences_do_not_erase_evidence(self):
        payload = result()
        for overrides in ({"lock_layout": True}, {"lock_components": True},
                          {"adaptive_layout": False}, {"adaptation_level": "minimal"}):
            plan = compose(payload, preferences(**overrides))
            self.assertEqual(plan["primary"], "auto")
            self.assertFalse(plan["adaptive"])
        for overrides in ({"dynamic_components": False}, {"adaptation_level": "static"}):
            plan = compose(payload, preferences(**overrides))
            self.assertEqual([x["id"] for x in plan["components"]], ["table", "evidence"])
        plan = compose(payload, preferences(show_charts=False, preferred_component="chart"))
        self.assertNotIn("chart", [x["id"] for x in plan["components"]])

    def test_unverified_values_and_malicious_component_names_are_not_promoted(self):
        payload = result()
        payload["analytics"]["verified"] = False
        payload["analytics"]["components"] = [{"id": "run arbitrary code"}]
        plan = compose(payload, preferences())
        self.assertEqual([x["id"] for x in plan["components"]], ["audit"])
        self.assertTrue(all(x["id"] in COMPONENTS for x in plan["components"]))
        with self.assertRaises(ValueError):
            compose(payload, preferences(preferred_component="run arbitrary code"))
        with self.assertRaises(ValueError):
            compose(payload, preferences(dynamic_components="true"))
        with self.assertRaises(ValueError):
            compose(result(mode="unknown"), preferences())

    def test_help_audit_and_result_receipts_are_distinct(self):
        for action in ("help", "audit"):
            payload = {"action": action, "mode": "deterministic", "message": "Review",
                       "evidence": [{"value": "private"}]}
            wrapped = attach(payload, preferences())
            self.assertEqual(wrapped["presentation"]["primary"], "audit")
            self.assertEqual({k: v for k, v in wrapped.items() if k != "presentation"}, payload)
            self.assertNotIn("private", json.dumps(wrapped["presentation"]))
            self.assertNotIn("presentation", payload)


class ClassicalModelTests(unittest.TestCase):
    def test_exponential_smoothing_against_rational_oracle(self):
        values = list(map(D, ("10", "20", "30")))
        level = Fraction(10)
        for value in (20, 30):
            level += Fraction(3, 10) * (value - level)
        self.assertEqual([Fraction(v) for v in ses(values, 3, {})], [level] * 3)
        self.assertEqual(ses(values, 2, {}), [D("18.1")] * 2)

    def test_intermittent_candidates_and_zero_run(self):
        values = list(map(D, (0, 4, 0, 0, 6)))
        self.assertEqual(croston(values, 2, {}), [D(2)] * 2)
        p = Fraction(1, 2)
        for event in (0, 0, 1):
            p += Fraction(15, 100) * (event - p)
        expected = p * Fraction(43, 10)
        self.assertEqual(Fraction(tsb(values, 1, {})[0]), expected)
        self.assertEqual(croston(values + [D(0)] * 5, 1, {}), croston(values, 1, {}))
        self.assertLess(tsb(values + [D(0)] * 5, 1, {})[0], tsb(values, 1, {})[0])
        for method in (croston, tsb):
            for invalid in ([D(0)] * 10, [D(-1), D(3), D(4)]):
                with self.assertRaises(ValueError):
                    method(invalid, 1, {})

    def test_additive_seasonal_oracle_signed_values_and_unseen_horizon(self):
        values = [D(-5), D(15), D(-5), D(15), D(-5), D(15)]
        self.assertEqual(holt_winters_additive(values, 5, {"season_length": 2}),
                         [D(-5), D(15), D(-5), D(15), D(-5)])
        with self.assertRaises(ValueError):
            holt_winters_additive(values[:3], 1, {"season_length": 2})
        trend_values = [D(3 * i + (2 if i % 2 else -2)) for i in range(10)]
        self.assertEqual(holt_winters_additive(trend_values, 3, {"season_length": 2}),
                         [D(3 * i + (2 if i % 2 else -2)) for i in range(10, 13)])

    def test_registry_admission_disable_and_mode_independence(self):
        from getittaxed.workspace_catalog import schema
        from getittaxed.config import DEFAULTS
        names = {"ses", "croston", "tsb", "holt_winters_additive"}
        self.assertTrue(names <= set(MODELS))
        for mode in ("deterministic", "hybrid", "agentic"):
            self.assertTrue(names <= set(schema(mode, DEFAULTS)["forecast_model"]["options"]))
        cfg = {"learning_enabled": False, "disabled_algorithms": [], "ml_window": 256, "season_length": 4}
        full = [D(x) for x in [0, 1, 0, 4] * 8]
        active, _ = candidates(full, cfg)
        self.assertTrue(names <= set(active))
        active, skipped = candidates(full[:6], cfg)
        self.assertNotIn("holt_winters_additive", active)
        self.assertIn("holt_winters_additive", skipped)
        active, skipped = candidates(full, {**cfg, "disabled_algorithms": ["tsb"]})
        self.assertNotIn("tsb", active)
        self.assertIn("tsb", skipped)

    def test_new_models_through_existing_chronological_verifier(self):
        from getittaxed.forecast import forecast
        from getittaxed.forecast_evidence import receipt
        data = [{"date": f"{2020 + i // 12:04}-{i % 12 + 1:02}-01",
                 "value": str((0, 4, 0, 6)[i % 4])} for i in range(120)]
        for model in ("ses", "croston", "tsb", "holt_winters_additive"):
            with self.subTest(model=model):
                opts = dict(series=data, model=model, frequency="monthly", horizon=3,
                            learning_enabled=False, season_length=4)
                forecasted = forecast(opts)
                self.assertEqual(forecasted["status"], "ok", forecasted.get("summary"))
                self.assertEqual(forecasted["members"], [model])
                self.assertEqual(forecasted["receipt_sha256"], receipt(forecasted))
                self.assertFalse(forecasted["verification"]["forecast_is_audit_evidence"])
                self.assertEqual(len(forecasted["predictions"]), 3)
                changed = copy.deepcopy(data)
                changed[-1]["value"] = "1000"
                replay = forecast({**opts, "series": changed})
                self.assertEqual(replay["status"], "ok", replay.get("summary"))
                self.assertEqual(forecasted["trials"], replay["trials"])
                self.assertEqual(forecasted["members"], replay["members"])

    def test_real_private_engine_attaches_plan_without_changing_financial_result(self):
        from getittaxed.service import Application
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "data.csv"
            source.write_text("Date,Product,Amount\n2025-01-01,A,12\n2025-02-01,A,5\n", encoding="utf-8")
            app = Application(root / "state")
            try:
                response = app.dispatch("workspace.run", {
                    "source": str(source), "action": "analytics", "mode": "deterministic",
                    "metric": "Amount", "date_column": "Date", "dimension": "Product", "frequency": "monthly",
                })
                self.assertTrue(response["analytics"]["verification"]["passed"])
                self.assertEqual(response["analytics"]["total"], "17")
                self.assertEqual(response["presentation"]["mode"], "deterministic")
                self.assertIn("table", [x["id"] for x in response["presentation"]["components"]])
                self.assertEqual(response["presentation"]["reason"], "timeline")
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
