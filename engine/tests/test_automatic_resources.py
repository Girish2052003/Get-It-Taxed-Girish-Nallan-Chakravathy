"""Hardware advice is a captured execution choice, never a hidden budget reset."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import DEFAULTS, SettingsStore
from getittaxed.demo import create_demo
from getittaxed.hardware import select_execution_workers
from getittaxed.runtime_configuration import require_same_limits, validate_history
from getittaxed.service import Application

if __package__:
    from . import test_service_release as fixtures
    from .test_audit_memory import wait_for_memory_audit
else:
    import test_service_release as fixtures
    from test_audit_memory import wait_for_memory_audit


class AutomaticResources(unittest.TestCase):
    def test_new_installation_recommends_automatically_and_old_preferences_remain_manual(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SettingsStore(temporary)
            self.assertEqual("automatic", store.get()["worker_selection"])
            original = {key: value for key, value in DEFAULTS.items() if key != "worker_selection"}
            original["max_workers"] = 3
            store.path.write_text(json.dumps(original))
            self.assertEqual("manual", store.get()["worker_selection"])
            selected, evidence = select_execution_workers(store.get())
            self.assertEqual(3, selected["max_workers"])
            self.assertEqual("manual", evidence["mode"])

    def test_manual_choice_never_calls_measurement_and_invalid_auto_result_is_rejected(self):
        with patch("getittaxed.hardware.recommend_workers", side_effect=AssertionError("Manual choice must remain user controlled")):
            selected, _ = select_execution_workers({**DEFAULTS, "max_workers": 7})
        self.assertEqual(7, selected["max_workers"])
        with patch("getittaxed.hardware.recommend_workers", return_value={"recommended_workers": True}):
            with self.assertRaisesRegex(ValueError, "invalid worker"):
                select_execution_workers({**DEFAULTS, "worker_selection": "automatic"})

    def test_new_runs_remeasure_but_resume_keeps_the_committed_limit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = Application(root / "application")
            self.addCleanup(app.shutdown)
            settings = {**copy.deepcopy(DEFAULTS), "worker_selection": "automatic", "max_workers": 9}
            app.store.save(settings)
            paths = create_demo(root / "example")
            # Stop only process launch; exercise the real settings selection,
            # durable run-record creation, resume API and history validation.
            with patch.object(app, "_launch") as launched:
                with patch("getittaxed.hardware.recommend_workers", side_effect=[
                    {"recommended_workers": 2, "warnings": []},
                    {"recommended_workers": 1, "warnings": []},
                ]) as measured:
                    first = app.start(paths)["run_id"]
                    second = app.start(paths)["run_id"]
                self.assertEqual(2, measured.call_count)
                app._update(first, status="interrupted")
                with patch("getittaxed.hardware.recommend_workers", side_effect=AssertionError("Resume must not remeasure")):
                    app.resume(first)
            self.assertEqual(3, launched.call_count)
            self.assertEqual(2, app.record(first)["settings"]["max_workers"])
            self.assertEqual(1, app.record(second)["settings"]["max_workers"])
            self.assertEqual(2, validate_history(app.record(first))["max_workers"])
            self.assertEqual(9, app.store.get()["max_workers"])
            self.assertEqual(2, app.record(first)["resource_selection"]["selected_workers"])

    def test_legacy_manual_limits_remain_comparable_and_auto_mode_cannot_change_mid_run(self):
        old = {key: value for key, value in DEFAULTS.items() if key != "worker_selection"}
        require_same_limits(old, DEFAULTS)
        with self.assertRaisesRegex(ValueError, "original execution limits"):
            require_same_limits(DEFAULTS, {**DEFAULTS, "worker_selection": "automatic"})

    def test_live_model_switch_preserves_measured_workers_and_charged_attempt(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        app = Application(root / "application")
        # LIFO cleanup releases actual foreground ownership before deleting its
        # files, including when a bounded observation or assertion fails.
        self.addCleanup(app.shutdown)
        paths = create_demo(root / "example")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with fixtures.planner_server(plan) as (port, server):
            settings = fixtures.model_settings(port)
            settings.update(worker_selection="automatic", max_workers=9)
            app.store.save(settings)
            server["blocked"] = True
            with patch("getittaxed.hardware.recommend_workers", return_value={"recommended_workers": 2, "warnings": []}):
                run = app.start({**paths, "execution_mode": "agentic"})["run_id"]
            self.assertTrue(server["entered"].wait(15))
            updated = copy.deepcopy(settings)
            updated["profiles"][0]["model"] = "replacement-model"
            with patch("getittaxed.hardware.recommend_workers", side_effect=AssertionError("An active model switch must not remeasure workers")):
                result = app.dispatch("audit.reconfigure", {"run_id": run, "settings": updated})
            server["blocked"] = False
            server["release"].set()
            # This includes planning, both publications and historical learning.
            # Observe real progress with the existing bounded memory-audit
            # helper; do not change the application's captured limits.
            record = wait_for_memory_audit(app, run)
        self.assertTrue(result["resumed"])
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertEqual(2, record["settings"]["max_workers"])
        self.assertEqual(2, record["initial_execution_settings"]["max_workers"])
        self.assertEqual(2, record["resource_selection"]["selected_workers"])
        self.assertEqual(1, len(record["configuration_revisions"]))
        self.assertEqual(2, validate_history(record)["max_workers"])
        from getittaxed.shared_budget import SharedBudget
        budget = SharedBudget(app._run_path(run) / "model-budget.sqlite").snapshot()
        self.assertGreaterEqual(budget["calls"], 6)
        checkpoints = json.loads((app._run_path(run) / "planning-checkpoints.json").read_text())
        self.assertEqual(1, checkpoints["inventory:page:1"]["attempts"])


if __name__ == "__main__":
    unittest.main()
