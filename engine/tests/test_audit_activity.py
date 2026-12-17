from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import json
import unittest

from getittaxed.audit_activity import snapshot, typical_duration
from getittaxed.shared_budget import SharedBudget


class Activity(unittest.TestCase):
    def test_large_sheet_progress_is_throttled_and_does_not_finish_files_early(self):
        from unittest.mock import patch
        from openpyxl import Workbook
        from getittaxed import sources
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "input"
            source.mkdir()
            workbook = Workbook()
            workbook.active.append(["Product", "Amount"])
            for index in range(1024):
                workbook.active.append([f"Private-{index}", index])
            workbook.save(source / "Private-name.xlsx")
            workbook.close()
            events = []
            with patch.object(sources, "_progress_clock", side_effect=range(1000)):
                inventory = sources.index_sources(source, root / "cache", events.append)
            self.assertIsNone(sources._row_progress.get())
            self.assertFalse(inventory["errors"])
            rows = [e for e in events if "worksheet_rows" in e]
            self.assertEqual([e["worksheet_rows"] for e in rows], [512, 1024])
            self.assertNotIn("Private", str(rows))
            self.assertFalse(any("completed" in e for e in rows))
            self.assertEqual(events[-1]["completed"], 1)

    def test_compact_pause_has_only_current_numeric_limits_and_preview_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            preview = {"local_preview": True, "local_preview_run_id": "a" * 32,
                       "local_preview_status": "partial", "local_preview_dir": str(path),
                       "local_preview_workbook": str(path / "Checked.xlsx"), "local_preview_cells": 42,
                       "local_preview_kind": "template"}
            pause = {"category": "planning_budget_insufficient", "minimum_inventory_requests": 12,
                     "remaining_model_requests": 3, "minimum_inventory_reserved_tokens": 2**32,
                     "remaining_reserved_tokens": 0}
            record = {"execution_mode": "agentic", "status": "waiting", "issues": [
                {"category": "timeout"}, {**pause, "reason": "private", "max_calls": "private",
                "used_calls": True, "reserved_tokens": -1, "max_reserved_tokens": 2**64}],
                "local_preview_error": "private", "settings": {"tokens": "private"}, **preview}
            view = snapshot(record, path, False)
            self.assertEqual(pause, view["pause"])
            self.assertEqual(preview, {k: view[k] for k in preview})
            self.assertNotIn("private", str(view))
            record["issues"].append({"category": "processing_failure", "reason": "private"})
            self.assertNotIn("pause", snapshot(record, path, False))
            record["issues"] = [{"category": "model_budget_exhausted", "max_calls": 16, "used_calls": 16}]
            self.assertEqual(record["issues"][0], snapshot(record, path, False)["pause"])
            record.update(status="planning", progress={"page": 2, "pages": 6, "timeout_seconds": 120,
                "attempt": 1, "max_attempts": 2, "interrupted": "timeout"})
            view = snapshot(record, path, True)
            self.assertNotIn("pause", view)
            self.assertEqual(record["progress"], view["progress"])

    def test_review_only_output_keeps_zero_filled_count_distinct_from_verified_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            record = {"execution_mode": "deterministic", "status": "partial", "result_kind": "review", "preview_of": "b" * 32,
                      "filled_cells": 0, "summary": {"verified_cells": 2, "required_cells": 3}}
            view = snapshot(record, Path(temp), False)
            self.assertEqual("review", view["result_kind"])
            self.assertEqual(0, view["filled_cells"])
            self.assertEqual("b" * 32, view["preview_of"])
            self.assertEqual(2, view["summary"]["verified_cells"])
            self.assertNotIn("usage", view)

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
