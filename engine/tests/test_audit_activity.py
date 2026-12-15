from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import json
import unittest

from getittaxed.audit_activity import snapshot, typical_duration
from getittaxed.shared_budget import SharedBudget


class Activity(unittest.TestCase):
    def test_receipts_are_distinct_from_reservations_and_no_prompt_leaks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            budget = SharedBudget(path / "model-budget.sqlite")
            for n in range(13):
                budget.record_response({"role": "planner", "private": "do not show", "usage": {"input_tokens": 15,
                    "output_tokens": 7, "reasoning_tokens": 2}, "summary": {"tasks": 3, "free_text": "do not show", "accepted": False, "issues": "do not show"},
                    "completion_state": "complete", "capacity_limited": n == 12})
            record = {"execution_mode": "agentic", "settings": {"api_key": "do not show"}, "issues": ["do not show"],
                      "invocation_started_at": (datetime.now(timezone.utc) - timedelta(seconds=12)).isoformat(),
                      "elapsed_seconds": 4, "completed_branches": [{"report": "do not show"}, {"status": "waiting"}]}
            view = snapshot(record, path, True)
            self.assertNotIn("do not show", str(view))
            self.assertEqual(1, view["branches_done"])
            self.assertGreaterEqual(view["elapsed"], 16)
            usage = view["usage"]
            self.assertEqual([195, 91, 26, 0, 13], [usage[k] for k in (
                "input_tokens", "output_tokens", "reasoning_tokens", "reserved", "responses")])
            self.assertEqual(12, len(usage["events"]))
            self.assertEqual({"tasks": 3, "accepted": False}, usage["events"][0]["summary"])
            self.assertEqual("capacity", usage["events"][-1]["outcome"])
            self.assertEqual(4, snapshot(record, path, False)["elapsed"])
            record["execution_mode"] = "deterministic"
            self.assertNotIn("usage", snapshot(record, path, True))

    def test_completion_estimate_excludes_other_templates_modes_and_incomplete_work(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp).resolve()
            record = {"execution_mode": "hybrid", "run_id": "current", "snapshot_sha256": "a" * 64}
            self.assertIsNone(typical_duration(path, record))
            for n, change in enumerate(({}, {"elapsed_seconds": 19}, {"elapsed_seconds": 20},
                                        {"status": "waiting"}, {"execution_mode": "agentic"},
                                        {"snapshot_sha256": "b" * 64}, {"invocation_started_at": "active"})):
                d = path / str(n)
                d.mkdir()
                (d / "run.json").write_text(json.dumps({**record, "status": "partial", "elapsed_seconds": 400, **change}))
            self.assertEqual(20, typical_duration(path, record))
