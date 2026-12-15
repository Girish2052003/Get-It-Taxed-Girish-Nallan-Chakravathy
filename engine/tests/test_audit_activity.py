from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from getittaxed.audit_activity import snapshot
from getittaxed.shared_budget import SharedBudget


class Activity(unittest.TestCase):
    def test_receipts_are_distinct_from_reservations_and_no_prompt_leaks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            budget = SharedBudget(path / "model-budget.sqlite")
            for n in range(13):
                budget.record_response({"role": "planner", "private": "do not show", "usage": {"input_tokens": 15,
                    "output_tokens": 7, "reasoning_tokens": 2}, "completion_state": "complete", "capacity_limited": n == 12})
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
            self.assertEqual("capacity", usage["events"][-1]["outcome"])
            self.assertEqual(4, snapshot(record, path, False)["elapsed"])
            record["execution_mode"] = "deterministic"
            self.assertNotIn("usage", snapshot(record, path, True))
