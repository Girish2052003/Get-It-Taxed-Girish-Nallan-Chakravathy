"""A final report status cannot expose settings while its invocation still owns work."""
import json
from pathlib import Path
import tempfile
import time
import unittest

from getittaxed.config import atomic_json
from getittaxed.service import Application


def terminal_worker_still_running(data_dir, run_id, cancel, events):
    # A supervisor-boundary fixture, not a financial execution or verified audit.
    record_path = Path(data_dir) / "runs" / run_id / "run.json"
    record = json.loads(record_path.read_text())
    record.update(status="partial", summary={"verified_cells": 0})
    atomic_json(record_path, record)
    while not cancel.wait(.05):
        pass


class SupervisorStatusTests(unittest.TestCase):
    def test_terminal_report_and_running_invocation_remain_distinct_until_owner_exits(self):
        with tempfile.TemporaryDirectory() as temporary:
            app = Application(temporary, lambda event: None)
            app._process_target = terminal_worker_still_running
            try:
                run_id = app.dispatch("demo.start", {})["run_id"]
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    status = app.dispatch("audit.status", {"run_id": run_id})
                    if status["status"] == "partial":
                        break
                    time.sleep(.05)
                self.assertEqual(status["status"], "partial")
                self.assertTrue(status["invocation_active"])
                with self.assertRaisesRegex(ValueError, "Finish or cancel"):
                    app.dispatch("settings.save", {"settings": app.store.get()})
                app.dispatch("audit.cancel", {"run_id": run_id})
                while time.monotonic() < deadline:
                    status = app.dispatch("audit.status", {"run_id": run_id})
                    if not status["invocation_active"]:
                        break
                    time.sleep(.05)
                self.assertFalse(status["invocation_active"])
                app.dispatch("settings.save", {"settings": app.store.get()})
                self.assertEqual(status["summary"]["verified_cells"], 0)
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
