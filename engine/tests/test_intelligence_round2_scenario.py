"""Live private-engine what-if previews with immutable result and scope binding."""
import copy
from fractions import Fraction
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from getittaxed.forecast_evidence import receipt
from getittaxed.service import Application
from getittaxed.workspace_presentation import compose


class ScenarioPreviewTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        source = self.root / "source.csv"
        source.write_text("Date,Product,Amount\n" + "".join(
            f"{2020+i//12:04}-{i%12+1:02}-01,A,{i+1}\n" for i in range(48)), encoding="utf-8")
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)
        self.args = {"mode": "deterministic", "company": "Example", "workspace_id": "W",
                     "source": str(source), "metric": "Amount", "action": "forecast",
                     "frequency": "monthly", "horizon": 30, "model": "trend"}
        self.forecast = self.app.dispatch("workspace.run", self.args)
        self.assertEqual(self.forecast["forecast"]["status"], "ok", self.forecast["message"])

    def preview(self, **kw):
        args = {k: self.args[k] for k in ("mode", "company", "workspace_id")}
        args.update(receipt_sha256=self.forecast["forecast"]["receipt_sha256"], scenario_pct="-20", **{})
        args.update(kw)
        return self.app.dispatch("workspace.scenario.preview", args)

    def test_exact_frozen_projection_no_retraining_or_source_reads(self):
        original = copy.deepcopy(self.forecast)
        with patch("getittaxed.workspace._execute", side_effect=AssertionError("unexpected recomputation")), \
             patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError("unexpected AI")):
            answer = self.preview(offset=24, limit=6)
        self.assertEqual(answer["total"], 30)
        self.assertEqual(len(answer["rows"]), 6)
        for actual, projected in zip(answer["rows"], original["forecast"]["predictions"][24:], strict=True):
            self.assertEqual(actual["date"], projected["date"])
            self.assertEqual(Fraction(actual["value"]), Fraction(projected["value"]) * Fraction(4, 5))
            self.assertEqual(actual["baseline"], projected["value"])
        self.assertEqual(self.forecast, original)
        self.assertEqual(receipt(self.forecast["forecast"]), self.forecast["forecast"]["receipt_sha256"])
        self.assertFalse(answer["forecast_is_audit_evidence"])
        self.assertTrue(answer["verified_arithmetic"])
        # Even a same-process caller mutating its returned result cannot
        # replace the immutable admitted preview values.
        self.forecast["forecast"]["predictions"][0]["value"] = "99999999"
        answer = self.preview()
        self.assertEqual(answer["first"]["baseline"], original["forecast"]["predictions"][0]["value"])

    def test_reject_stale_wrong_scope_and_forged_inputs(self):
        for changes in ({"mode": "hybrid"}, {"company": "Other"}, {"workspace_id": "Other"},
                        {"receipt_sha256": "0"*64}, {"scenario_pct": "-101"}, {"offset": 30},
                        {"limit": 201}, {"predictions": []}, {"limit": True}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.preview(**changes)
        self.app.dispatch("workspace.run", {"mode": "deterministic", "prompt": "help"})
        with self.assertRaisesRegex(ValueError, "no longer available"):
            self.preview()

    def test_component_admission_and_configuration(self):
        ids = {x["id"] for x in self.forecast["presentation"]["components"]}
        self.assertIn("comparison", ids)
        self.assertIn("scenario", ids)
        values = self.forecast["presentation"]["preferences"]
        self.assertTrue(values["show_comparison_component"])
        self.assertTrue(values["show_scenario_component"])
        plan = compose(self.forecast, {**values, "show_comparison_component": False, "show_scenario_component": False})
        self.assertFalse({"comparison", "scenario"} & {x["id"] for x in plan["components"]})
        plan = compose(self.forecast, {**values, "dynamic_components": False})
        self.assertFalse({"comparison", "scenario"} & {x["id"] for x in plan["components"]})
        for mode in ("deterministic", "hybrid", "agentic"):
            settings = self.app.dispatch("workspace.settings", {"mode": mode})
            self.assertTrue(settings["defaults"]["show_comparison_component"])
            self.assertTrue(settings["defaults"]["show_scenario_component"])
