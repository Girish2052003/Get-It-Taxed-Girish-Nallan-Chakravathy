"""Managed runtime preparation must consume the existing logical audit budget."""
import copy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.service import Application


class StartupSupervisorBudgetTests(unittest.TestCase):
    def test_initial_and_resumed_invocations_pass_only_actual_remaining_time(self):
        # Stop at the parent startup boundary, before any audit child exists.
        # This is budget/ownership evidence, not financial-model acceptance.
        for already_spent in (0, 110):
            with self.subTest(already_spent=already_spent), tempfile.TemporaryDirectory() as temporary:
                app = Application(temporary, lambda _event: None)
                try:
                    settings = copy.deepcopy(DEFAULTS)
                    settings["run_timeout_seconds"] = 120
                    run_id = "a" * 32
                    directory = Path(temporary) / "runs" / run_id
                    directory.mkdir(parents=True)
                    atomic_json(directory / "run.json", {"run_id": run_id, "settings": settings,
                        "status": "partial", "elapsed_seconds": already_spent, "issues": []})
                    cancel = threading.Event()
                    captured = []
                    def prepare(selected, **arguments):
                        captured.append(arguments["deadline_seconds"])
                        self.assertEqual(selected, settings)
                        self.assertIs(arguments["cancel"], cancel)
                        cancel.set()
                        return {"required": False}
                    with patch.object(app.local_models, "ensure_for_settings", side_effect=prepare):
                        app._supervise_invocation(run_id, cancel)
                    self.assertEqual(len(captured), 1)
                    self.assertGreater(captured[0], 120 - already_spent - 5)
                    self.assertLessEqual(captured[0], 120 - already_spent)
                    effective = app.local_models._startup_budget(captured[0])
                    self.assertLessEqual(effective, min(60, 120 - already_spent))
                    record = app.record(run_id)
                    self.assertEqual(record["settings"], settings)
                    self.assertGreaterEqual(record["elapsed_seconds"], already_spent)
                    self.assertLessEqual(record["elapsed_seconds"], 120)
                    self.assertEqual(record["status"], "cancelled")
                finally:
                    app.shutdown()


if __name__ == "__main__":
    unittest.main()
