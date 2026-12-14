"""Closed next-step plans and focused layout contracts."""
import copy
import json
import unittest

from getittaxed.workspace_presentation import compose
from getittaxed.workspace_guidance import ACTIONS


def settings(**overrides):
    return {"adaptation_level": "maximum", "dynamic_components": True, "adaptive_layout": True,
            "show_charts": True, "show_comparison_component": True, "show_scenario_component": True,
            "lock_components": False, "lock_layout": False, "preferred_component": "auto",
            "guided_actions": True, "adaptive_result_focus": True,
            "recommendation_frequency": "frequent", "recommendation_relevance": "broad", **overrides}


def data(action="analytics", **overrides):
    return {"mode": "deterministic", "action": action,
            "analytics": {"verified": True, "verification": {"passed": True},
                "rows": [{"group": "private group", "value": "1234"}],
                "series": [{"date": "2025-01-01", "value": "1"}, {"date": "2025-02-01", "value": "2"}],
                "comparisons": [{"period": "MoM", "current": "2", "previous": "1"}]},
            **overrides}


class Guidance(unittest.TestCase):
    def test_every_mode_focus_and_registered_actions(self):
        for mode in ("deterministic", "hybrid", "agentic"):
            result = data(mode=mode)
            initial = copy.deepcopy(result)
            plan = compose(result, settings())
            self.assertEqual(result, initial)
            self.assertEqual(plan["primary"], "chart")
            self.assertEqual(set(plan["focus"]["expanded"]), {"chart", "cards", "followup"})
            self.assertEqual(set(plan["focus"]["deferred"]), {"comparison", "table", "evidence"})
            self.assertIn({"id": "compare_periods", "component": "comparison"}, plan["next_steps"])
            self.assertTrue(all(ACTIONS[a["id"]] == a["component"] for a in plan["next_steps"]))
            self.assertNotIn("private group", json.dumps(plan))
            self.assertNotIn("1234", json.dumps(plan))

    def test_failed_forecast_and_unverified_results_never_get_scenario_action(self):
        result = data("forecast", forecast={"status": "rejected", "predictions": [{"value": "private"}]},
                      scenario_preview={"available": True})
        plan = compose(result, settings())
        self.assertIn({"id": "review_evidence", "component": "evidence"}, plan["next_steps"])
        self.assertNotIn("scenario", [a["component"] for a in plan["next_steps"]])
        result["analytics"]["verification"]["passed"] = False
        self.assertEqual(compose(result, settings())["next_steps"], [])

    def test_successful_forecast_and_settings(self):
        result = data("forecast", forecast={"status": "ok", "verification": {
            "passed": True, "forecast_is_audit_evidence": False},
            "predictions": [{"date": "2025-03-01", "value": "3"}]}, scenario_preview={"available": True})
        plan = compose(result, settings())
        self.assertIn("scenario", plan["focus"]["deferred"])
        self.assertIn({"id": "explore_scenario", "component": "scenario"}, plan["next_steps"])
        self.assertNotIn("scenario", [a["component"] for a in compose(result, settings(show_scenario_component=False))["next_steps"]])
        for options in ({"lock_layout": True}, {"lock_components": True}, {"adaptive_result_focus": False}):
            self.assertEqual(compose(result, settings(**options))["focus"]["deferred"], [])
        for options in ({"guided_actions": False}, {"recommendation_frequency": "off"},
                        {"dynamic_components": False}, {"adaptation_level": "static"}):
            self.assertEqual(compose(result, settings(**options))["next_steps"], [])

    def test_help_and_adaptation_levels(self):
        result = {"mode": "deterministic", "action": "audit", "issues": [{"private": "do not copy"}]}
        self.assertNotIn("do not copy", json.dumps(compose(result, settings())))
        self.assertEqual(compose(result, settings())["primary"], "audit")
        self.assertEqual(compose({"mode": "deterministic", "action": "help"}, settings())["next_steps"], [])
        for level, maximum in (("minimal",1),("balanced",2),("advanced",3),("maximum",4)):
            self.assertLessEqual(len(compose(data(), settings(adaptation_level=level))["next_steps"]), maximum)
