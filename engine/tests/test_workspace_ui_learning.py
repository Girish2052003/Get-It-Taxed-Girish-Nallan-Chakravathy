"""Private-engine preference learning, admission, isolation and erasure."""
from pathlib import Path
import tempfile
import unittest
import uuid

from getittaxed.service import Application
from getittaxed.intelligence.behavioral import validate_event
from getittaxed.workspace_settings import Profiles
from getittaxed.workspace_ui_learning import _branch

AVAILABLE = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
             "battery_percent": None, "battery_present": False}


class ViewLearning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)
        self.source = self.root / "private-source.csv"
        self.source.write_text("Date,Product,Amount\n2025-01-03,ConfidentialItem,10\n"
                               "2025-02-03,ConfidentialItem,20\n", encoding="utf-8")
        self.context = {"mode": "deterministic", "company": "ConfidentialCompany", "workspace_id": "W"}
        self.run_args = {**self.context, "source": str(self.source), "metric": "Amount",
                         "action": "analytics", "dimension": "Product"}

    def enable(self):
        service = self.app.intelligence
        disabled = [row["id"] for row in service.algorithms()["algorithms"]
                    if row["id"] != "content_recommendation"]
        service.configure({"behavior_enabled": True, "behavior_personalization": True,
                           "min_training_samples": 8, "max_algorithms": 1,
                           "disabled_algorithms": disabled, "selection_mode": "single",
                           "latency_weight": 0., "exploration": 0.})
        self.app.dispatch("workspace.save", {**self.context,
                          "values": {"personalize_ui": True, "remember_history": True}})

    def opportunity(self):
        result = self.app.dispatch("workspace.run", self.run_args)
        self.assertTrue(result["analytics"]["verified"])
        return result

    def choice(self, result, component="table"):
        return self.app.dispatch("workspace.ui.feedback", {**self.context,
            "token": result["ui_learning"]["token"], "component": component})

    def test_opt_in_visible_choices_scope_and_replay(self):
        self.assertNotIn("ui_learning", self.opportunity())
        self.enable()
        result = self.opportunity()
        self.assertIn("table", result["ui_learning"]["choices"])
        before = self.app.dispatch("workspace.settings", self.context)["effective"]
        self.assertEqual(self.choice(result)["status"], "recorded")
        self.assertEqual(self.choice(result)["status"], "already_recorded")
        for extra in ({"mode": "hybrid"}, {"company": "Other"}, {"workspace_id": "Other"},
                      {"component": "followup"}, {"prompt": "private text"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.app.dispatch("workspace.ui.feedback", {**self.context,
                    "token": result["ui_learning"]["token"], "component": "table", **extra})
        service = self.app.intelligence
        context = Profiles(self.app)._context_key("deterministic", self.context)
        scope = service.store.scope("", branch=_branch(context, "analytics"))["key"]
        samples = service.store.samples(scope, "personalization")
        self.assertEqual(len(samples), len(result["ui_learning"]["choices"]))
        self.assertEqual(sum(row["y"] for row in samples), 1)
        self.assertTrue(all(not row["metadata"]["financial_correctness_claim"] for row in samples))
        for private in ("ConfidentialItem", "ConfidentialCompany", str(self.source)):
            self.assertNotIn(private, str(samples))
        self.assertEqual(before, self.app.dispatch("workspace.settings", self.context)["effective"])
        newer = self.opportunity()
        with self.assertRaises(ValueError):
            self.choice(result)
        self.app.dispatch("workspace.save", {**self.context, "values": {"lock_components": True}})
        with self.assertRaises(ValueError):
            self.choice(newer)

    def test_real_evaluated_learning_and_scoped_forget(self):
        self.enable()
        for _ in range(8):
            self.app.workspace_ui_session = uuid.uuid4().hex
            result = self.opportunity()
            self.assertEqual(self.choice(result)["status"], "recorded")
        service = self.app.intelligence
        service.notify_activity(idle_ms=31000)
        training = service.background.tick(resources=AVAILABLE)
        self.assertEqual(training["state"], "completed", training)
        advice = self.app.dispatch("workspace.ui.recommend", {**self.context,
                                  "token": result["ui_learning"]["token"]})
        self.assertTrue(advice["learned"], advice)
        self.assertEqual(advice["component"], "table")
        self.assertFalse(advice["settings_changed"])
        self.assertTrue(advice["model_versions"])
        self.assertEqual(self.app.dispatch("workspace.settings", self.context)["effective"]["preferred_component"], "auto")
        self.assertEqual(self.app.dispatch("workspace.ui.forget", self.context)["status"], "forgotten")
        result = self.opportunity()
        advice = self.app.dispatch("workspace.ui.recommend", {**self.context, "token": result["ui_learning"]["token"]})
        self.assertFalse(advice["learned"])

    def test_closed_choice_contract(self):
        base = {"version": 1, "event_id": uuid.uuid4().hex, "session_id": uuid.uuid4().hex,
                "kind": "setting", "page": "workspace", "setting": "ui_component",
                "setting_value": "table", "candidate_values": ["table", "chart"]}
        self.assertEqual(validate_event(base)["candidate_values"], ["chart", "table"])
        for bad in ({"candidate_values": ["table", "private"]}, {"candidate_values": ["table", "table"]},
                    {"candidate_values": ["chart", "cards"]}, {"candidate_values": None},
                    {"setting": "worker_selection", "setting_value": "automatic"},
                    {"kind": "action"}):
            with self.assertRaises(ValueError):
                validate_event({**base, **bad})
