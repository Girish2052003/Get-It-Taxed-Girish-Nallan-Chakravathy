"""Small, read-only view of audit progress for the live Windows card."""

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
import statistics

# Keep large plans, model configuration, evidence, prompts and issue lists off
# the per-second polling path. Full details are still available in History.
FIELDS = ("run_id", "execution_mode", "status", "progress", "summary", "created_at", "updated_at",
          "configuration_update_pending", "demonstration", "model_acceptance", "planning_selection",
          "typical_seconds", "output_dir", "result_dir", "result_workbook", "guided_output", "guided_root", "branch_count",
          "execution_mode_contract", "checkpoint_error", "result_kind", "filled_cells", "preview_of",
          "local_preview", "local_preview_run_id", "local_preview_status",
          "local_preview_workbook", "local_preview_cells", "local_preview_dir", "local_preview_kind")


def deadline_message(record):
    """Keep the last observed stage without copying private paths or provider text."""
    progress = record["progress"] if isinstance(record.get("progress"), dict) else {}
    phase = progress.get("phase") or record.get("status")
    labels = {"queued": "preparing the audit", "indexing": "indexing source files",
              "planning": "planning the audit", "running": "checking tasks",
              "reporting": "preparing the workbooks"}
    label = labels.get(phase) if isinstance(phase, str) else None
    stage = " Last recorded activity was " + label + "." if label else ""
    if phase == "indexing":
        for field, action in (("feature_rows", "checking Excel formulas and merges"),
                              ("worksheet_rows", "reading Excel data")):
            rows = progress.get(field)
            if type(rows) is int and 0 < rows <= 1048576:
                stage = f" Last recorded activity was {action} with {rows:,} rows scanned in that worksheet pass."
                break
        if not record.get("source_capture"):
            stage += " No completed source inventory was recorded."
    return ("The whole-audit execution deadline was reached." + stage +
            " Completed checkpoints are retained. This run has no execution time remaining."
            " Review the time limit before starting a new audit.")


def _pause(record):
    """Keep the one actionable stop and its numeric limits, never the issue text or model settings."""
    if record.get("status") not in {"waiting", "failed"}:
        return None
    issues = record.get("issues")
    if not isinstance(issues, list) or not issues or not isinstance(issues[-1], dict):
        return None
    issue = issues[-1]
    category = issue.get("category")
    if category not in ("model_budget_exhausted", "planning_budget_insufficient",
                        "model_output_capacity", "model_interrupted", "timeout"):
        return None
    result = {"category": category}
    for field in ("max_calls", "used_calls", "max_reserved_tokens", "reserved_tokens",
                  "requested_reserved_tokens", "minimum_inventory_requests", "remaining_model_requests",
                  "minimum_inventory_reserved_tokens", "remaining_reserved_tokens"):
        value = issue.get(field)
        if type(value) is int and 0 <= value < 2**63:
            result[field] = value
    return result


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
                details = event.get("summary") or {}
                summary = {k: v for k, v in details.items() if
                           k in ("requirements", "tasks", "cells", "issues") and type(v) is int and 0 <= v < 2**31
                           or k in ("accepted", "requested_check") and type(v) is bool}
                events.append({"sequence": seq, "at": stamp, "summary": summary,
                    "role": role if role in ("planner", "verifier", "repair") else "other",
                    "outcome": "capacity" if event.get("capacity_limited") is True else
                               "unusable" if event.get("unusable") is True else
                               state if state in ("complete", "incomplete") else "unreported"})
            result["events"] = events[::-1]
            return result
    except (sqlite3.Error, ValueError, OSError, AttributeError):
        return {"temporarily_unavailable": True}


def snapshot(record, directory, active):
    view = {key: record[key] for key in FIELDS if key in record}
    if pause := _pause(record):
        view["pause"] = pause
    view["invocation_active"] = active
    elapsed = record.get("elapsed_seconds", 0)
    if active and record.get("invocation_started_at"):
        elapsed += max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(record["invocation_started_at"])).total_seconds())
    view["elapsed"] = int(elapsed)
    view["branches_done"] = sum(bool(branch.get("report")) for branch in record.get("completed_branches", ()))
    if record.get("execution_mode") != "deterministic":
        view["usage"] = _usage(directory / "model-budget.sqlite")
    return view


def typical_duration(directory, record):
    """Use only the last few comparable local audits. Do not retain client paths here."""
    if not record.get("snapshot_sha256"):
        return None
    samples = []
    try:
        # Only private, finished runs can inform the estimate. Bounded work,
        # no new telemetry and no dependency on a clock or a provider.
        for path in sorted(directory.glob("*/run.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            if path.parent.name == record["run_id"] or path.resolve() != path or path.stat().st_size > 8_000_000:
                continue
            other = json.loads(path.read_text(encoding="utf-8"))
            if (other.get("snapshot_sha256") == record["snapshot_sha256"] and
                other.get("execution_mode") == record.get("execution_mode") and
                other.get("status") in {"verified", "partial"} and not other.get("invocation_started_at") and
                type(other.get("elapsed_seconds")) in (int, float) and 1 <= other["elapsed_seconds"] <= 604800):
                samples.append(other["elapsed_seconds"])
                if len(samples) >= 5:
                    break
    except (OSError, ValueError, AttributeError, RuntimeError):
        return None
    return round(statistics.median(samples)) if samples else None
