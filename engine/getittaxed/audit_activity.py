"""Small, read-only view of audit progress for the live Windows card."""

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3

# Keep large plans, model configuration, evidence, prompts and issue lists off
# the per-second polling path. Full details are still available in History.
FIELDS = ("run_id", "execution_mode", "status", "progress", "summary", "created_at", "updated_at",
          "configuration_update_pending", "demonstration", "model_acceptance", "planning_selection",
          "output_dir", "result_dir", "result_workbook", "guided_output", "guided_root", "branch_count",
          "execution_mode_contract", "checkpoint_error")


def _usage(path):
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
            db.execute("PRAGMA query_only=ON")
            row = db.execute("SELECT calls, tokens, max_calls, max_tokens FROM model_budget WHERE id=1").fetchone()
            if not row:
                return {}
            result = dict(zip(("requests", "reserved", "request_limit", "token_limit"), row))
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_response_events'").fetchone():
                return result
            # Aggregate the recorded measurements, never estimate usage from
            # reservations. Reasoning tokens can already be in output tokens.
            metrics = ("input_tokens", "output_tokens", "reasoning_tokens", "cached_input_tokens")
            expressions = [f"sum(CASE WHEN json_type(metadata,'$.usage.{key}')='integer' "
                           f"THEN max(0,json_extract(metadata,'$.usage.{key}')) END)" for key in metrics]
            totals = db.execute("SELECT count(*)," + ",".join(expressions) + " FROM model_response_events").fetchone()
            result["responses"] = totals[0]
            result.update({k: v for k, v in zip(metrics, totals[1:]) if v is not None})
            events = []
            for seq, stamp, item in db.execute("SELECT id, received_at, metadata FROM model_response_events ORDER BY id DESC LIMIT 12"):
                event = json.loads(item)
                role, state = event.get("role"), event.get("completion_state")
                events.append({"sequence": seq, "at": stamp,
                    "role": role if role in ("planner", "verifier", "repair") else "other",
                    "outcome": "capacity" if event.get("capacity_limited") is True else
                               state if state in ("complete", "incomplete") else "unreported"})
            result["events"] = events[::-1]
            return result
    except (sqlite3.Error, ValueError, OSError, AttributeError):
        return {"temporarily_unavailable": True}


def snapshot(record, directory, active):
    view = {key: record[key] for key in FIELDS if key in record}
    view["invocation_active"] = active
    elapsed = record.get("elapsed_seconds", 0)
    if active and record.get("invocation_started_at"):
        elapsed += max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(record["invocation_started_at"])).total_seconds())
    view["elapsed"] = int(elapsed)
    view["branches_done"] = sum(bool(branch.get("report")) for branch in record.get("completed_branches", ()))
    if record.get("execution_mode") != "deterministic":
        view["usage"] = _usage(directory / "model-budget.sqlite")
    return view
