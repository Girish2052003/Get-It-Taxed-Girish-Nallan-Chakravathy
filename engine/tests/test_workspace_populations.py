"""GIT-138, local inspection of branch input selections in retained audits."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from getittaxed.service import Application


class BranchPopulationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)

    def test_published_branch_rows_are_inspectable_locally_in_every_mode(self):
        run = self.app.dispatch("demo.start", {})["run_id"]
        end = time.monotonic() + 90
        while run in self.app.active and time.monotonic() < end:
            time.sleep(.05)
        self.assertEqual(self.app.record(run)["status"], "verified")
        with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError), \
                patch.object(self.app.store.credentials, "get", side_effect=AssertionError):
            for mode in ("deterministic", "hybrid", "agentic"):
                response = self.app.dispatch("workspace.run", {"run_id": run, "prompt": "Sheet Summary B1", "mode": mode})
                self.assertEqual(response["method"], "local")
                self.assertNotIn("history", response)
                populations = response["populations"]
                self.assertEqual(len(populations), 2)
                rows = {r["branch"]: r for r in populations}
                self.assertEqual(rows["East"]["selected_rows"], [2, 3, 4])
                self.assertEqual(rows["West"]["selected_rows"], [5, 6])
                self.assertEqual(rows["East"]["excluded_rows"]["branch"], [5, 6])
                for row in populations:
                    self.assertEqual(row["selected_count"] + row["excluded_count"], 8)
                    self.assertEqual(row["task_id"], "Summary!B1")
                    self.assertNotIn("operation", row)
            complete = self.app.dispatch("workspace.run", {"run_id": run, "prompt": "Review branch populations"})
            self.assertEqual(len(complete["populations"]), 6)  # A table task is shown once per branch.
            with patch.object(self.app.memory, "_namespace_for_run", return_value=("other", "other")):
                with self.assertRaisesRegex(ValueError, "organization scope"):
                    self.app.dispatch("workspace.run", {"run_id": run})

    def test_issue_evidence_is_bound_to_matching_task_and_checked_for_mutation(self):
        run = "b" * 32
        path = self.root / "source-selection.json"
        evidence = {"path": "rows.csv", "sheet": "data", "matching_records": 3,
                    "excluded_rows": {"date": [2]}, "excluded_counts": {"date": 12},
                    "excluded_rows_truncated": True, "other_catalog_table_examples": [{"path": "unrelated.csv"}]}
        task = "Result!B2"
        issue = {"task_id": task, "evidence": evidence}
        row = {"sheet": "Result", "cell": "B2", "task_id": task, "status": "unresolved",
               "evidence_ref": "tasks.issues[0].evidence"}
        path.write_text(json.dumps({"cells": [row, {**row, "task_id": "unrelated", "cell": "C3"}],
                                    "tasks": {"issues": [issue]}}), encoding="utf-8")
        branch = {"scope": {"branch": "Coast"}, "accountability": {"name": path.name,
                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}
        record = {"run_id": run, "output_dir": str(self.root), "status": "partial", "completed_branches": [branch]}
        with patch.object(self.app, "record", return_value=record):
            response = self.app.dispatch("workspace.run", {"run_id": run, "prompt": "Show unresolved"})
            source, = response["populations"]
            self.assertEqual(source["excluded_count"], 12)
            self.assertTrue(source["excluded_rows_truncated"])
            self.assertIsNone(source["selected_rows"])
            self.assertEqual(source["selected_count"], 3)
            self.assertNotIn("unrelated.csv", json.dumps(response))
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed after publication"):
                self.app.dispatch("workspace.run", {"run_id": run})
