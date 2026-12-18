"""Supervisor stop messages must retain useful evidence without customer text."""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from getittaxed.audit_activity import deadline_message
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.mcp_workspace import _diagnostics
from getittaxed.service import Application


class StopDetails(unittest.TestCase):
    def test_deadline_is_bounded_and_contains_no_raw_input(self):
        for field in ("worksheet_rows", "feature_rows"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temp:
                run = "a"*32
                app = Application(temp, lambda event: None)
                try:
                    path = Path(temp) / "runs" / run
                    path.mkdir(parents=True)
                    settings = {**deepcopy(DEFAULTS), "run_timeout_seconds": 120}
                    atomic_json(path / "run.json", dict(run_id=run, settings=settings, elapsed_seconds=120,
                        issues=[], status="indexing", progress={"phase": "indexing", field: 512,
                            "path": "PRIVATE", "message": "PRIVATE", "total": 9999}))
                    with patch.object(app.local_models, "ensure_for_settings") as prepare:
                        app._supervise_invocation(run, threading.Event())
                        prepare.assert_not_called()
                    record = app.record(run)
                    self.assertEqual((record["status"], record["elapsed_seconds"]), ("failed", 120))
                    message = record["progress"]["message"]
                    self.assertIn("512 rows", message)
                    self.assertIn("No completed source inventory", message)
                    self.assertNotIn("PRIVATE", str(record["issues"]) + str(record["progress"]))
                    self.assertEqual(_diagnostics(record)["progress"], {field: 512})
                    app._supervise_invocation(run, threading.Event())
                    self.assertEqual(1, len(app.record(run)["issues"]))
                finally:
                    app.shutdown()

    def test_unsuitable_counts_and_untrusted_phase_are_omitted(self):
        for number in (-1, 0, 1048577, True, "PRIVATE"):
            message = deadline_message({"status": "indexing", "progress": {"worksheet_rows": number},
                                        "source_capture": {"path": "PRIVATE"}})
            self.assertNotIn("PRIVATE", message)
            self.assertNotIn("rows scanned", message)
            self.assertNotIn("No completed", message)
        self.assertNotIn("PRIVATE", deadline_message({"progress": {"phase": "PRIVATE"}}))

    def test_duplicate_cancellation_is_coalesced_but_distinct_causes_remain(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Application(temp, lambda event: None)
            try:
                run = "a"*32
                path = Path(temp) / "runs" / run
                path.mkdir(parents=True)
                retained = {"category": "missing", "reason": "An independent source field is missing."}
                atomic_json(path / "run.json", dict(run_id=run, settings=deepcopy(DEFAULTS),
                    elapsed_seconds=0, issues=[retained], status="queued"))
                stop = threading.Event()
                stop.set()
                with patch.object(app.local_models, "ensure_for_settings"):
                    for _ in range(2):
                        app._supervise_invocation(run, stop)
                record = app.record(run)
                self.assertEqual(record["issues"][0], retained)
                self.assertEqual(len(record["issues"]), 2)
                self.assertEqual(record["issues"][1]["category"], "cancelled")
            finally:
                app.shutdown()
