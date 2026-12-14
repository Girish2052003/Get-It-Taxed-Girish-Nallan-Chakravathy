"""Opt-in support snapshots. Never copy free text, event data or receipt contents."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
from pathlib import Path
import re
import sqlite3
import sys
import zipfile

from . import __version__


# Events and receipt references are bounded independently of the size of the
# underlying evidence. A category always comes from a public vocabulary.
LIMIT = 1000
_STATUSES = frozenset("queued indexing planning running cancelled interrupted failed waiting partial verified".split())
_EVENTS = frozenset("""
    run.started run.resumed run.finished attempt.started attempt.resumed attempt.interrupted
    attempt.waiting attempt.partial attempt.verified attempt.failed evidence.partial evidence.verified
    acceptance.revoked publication.started publication.revised publication.verified publication.failed
    task.unresolved
""".split())
_GUIDANCE = {
    key: message for keys, message in (
        ("missing source_processing source_population_incompatible",
         "Check the missing inputs and read permissions in the local issue list before retrying."),
        ("scope_ambiguous scope_mismatch scope_unconfirmed ambiguous contradictory interpretation_unresolved",
         "Resolve conflicting declarations in a reviewed copy of the master before starting another audit."),
        ("unsupported template_feature_unsupported template_validation number_format_unsupported",
         "Check the file format and the local template validation report."),
        ("dependency_blocked dependency_unresolved partial_output requirement_unresolved no_audit_outputs",
         "Review pending requirements and resolve the upstream issues first."),
        ("verification_failed execution_unverified final_formula_mismatch final_input_provenance requirement_mismatch",
         "Keep the evidence and review failed checks before relying on the output."),
        ("planning_waiting model_output_capacity model_response_incomplete model_budget_exhausted",
         "Review provider availability, model limits and remaining budget before resuming."),
        ("timeout processing_failure branch_processing_failure",
         "Review the local failure details, storage availability and execution limits before retrying."),
        ("checkpoint_unreadable", "Preserve the local audit folder and check access or restore from a verified backup."),
        ("ledger_unavailable", "Preserve the local audit database and retry when it is readable."),
        ("other", "Open the local issue list for details. Keep private records on this device."),
    ) for key in keys.split()
}


def _version(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", value) else None


def _components():
    versions = {"engine": __version__, "protocol": 1, "python": ".".join(map(str, sys.version_info[:3])),
                "sqlite": _version(sqlite3.sqlite_version)}
    for package in ("openpyxl", "xlrd", "lxml", "duckdb", "pypdf", "cryptography", "httpx", "zstandard", "rarfile"):
        try:
            versions[package] = _version(metadata.version(package))
        except (metadata.PackageNotFoundError, OSError, ValueError):
            versions[package] = None
    return versions


def _run_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) else None


def _timestamp(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}(?:\.[0-9]{1,6})?\+00:00", value):
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def _digest(document):
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _read_runs(directory, read_record, errors):
    runs = []
    for path in sorted(directory.glob("*/run.json")):
        identity = _run_id(path.parent.name)
        try:
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("Redirected checkpoint")
            record = read_record(path)
            if not isinstance(record, dict) or identity is None or record.get("run_id") != identity:
                raise ValueError("Invalid run identity")
        except (OSError, ValueError, RecursionError):
            errors[identity, "checkpoint_unreadable"] += 1
            continue
        status = record.get("status")
        runs.append({"run_id": identity, "status": status if isinstance(status, str) and status in _STATUSES else "unknown",
                     "created_at": _timestamp(record.get("created_at")), "engine_version": _version(record.get("engine_version"))})
        issues = record.get("issues", [])
        if not isinstance(issues, list):
            errors[identity, "checkpoint_unreadable"] += 1
            continue
        for issue in issues:
            category = issue.get("category") if isinstance(issue, dict) else None
            errors[identity, category if isinstance(category, str) and category in _GUIDANCE else "other"] += 1
    return sorted(runs, key=lambda run: run["created_at"] or "", reverse=True)


def _read_ledger(path):
    events, receipts, truncated = [], [], []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("BEGIN")
        # No branch names, task labels, event payloads, values or receipt bodies
        # are included. Receipt IDs hash each immutable table's primary key.
        for seq, ts, run, kind in db.execute(
                "SELECT seq,ts,run,kind FROM audit_events ORDER BY seq DESC LIMIT ?", (LIMIT + 1,)):
            if len(events) == LIMIT:
                truncated.append("events")
                break
            stamp = None
            if isinstance(ts, (float, int)) and 0 <= ts < 253402300799:
                stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat()
            events.append({"sequence": seq, "created_at": stamp, "run_id": _run_id(run),
                           "kind": kind if kind in _EVENTS else "other"})
        for kind, query in (
            ("task", "SELECT run,branch,logical,attempt FROM audit_receipts ORDER BY rowid DESC LIMIT ?"),
            ("partial", "SELECT run,branch,logical,attempt FROM audit_partial_receipts ORDER BY rowid DESC LIMIT ?"),
            ("publication", "SELECT run,branch,attempt FROM audit_publication_receipts ORDER BY rowid DESC LIMIT ?"),
        ):
            for index, key in enumerate(db.execute(query, (LIMIT + 1,))):
                if index == LIMIT:
                    truncated.append(kind)
                    break
                receipts.append({"run_id": _run_id(key[0]), "kind": kind,
                                 "id": _digest(["getittaxed.support.receipt.v1", kind, *key])})
    return {"available": True, "limit_per_kind": LIMIT, "truncated": truncated,
            "events": list(reversed(events)), "receipts": receipts}


def export_bundle(output_path, data_dir, ledger_path, state_lock, read_record, created_at):
    """Keep the original ZIP member, return shape and run summaries for older clients."""
    path = Path(output_path).absolute()
    conflict = "Choose a new diagnostic filename to avoid replacing another file."
    if path.exists() or path.is_symlink():
        raise ValueError(conflict)
    errors = Counter()
    with state_lock:
        runs = _read_runs(data_dir / "runs", read_record, errors)
    try:
        log = _read_ledger(ledger_path)
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        log = {"available": False, "events": [], "receipts": []}
        errors[None, "ledger_unavailable"] += 1
    categories = [{"run_id": identity, "category": category, "count": count, "next_step": _GUIDANCE[category]}
                  for (identity, category), count in sorted(errors.items(), key=lambda item: (item[0][0] or "", item[0][1]))]
    document = {"schema": 2, "engine_version": __version__, "components": _components(), "runs": runs,
                "error_categories": categories, "ledger": log,
                "privacy": "No source paths, records, template contents, prompts, credentials, or issue text included."}
    # Two exports of unchanged input have the same digest, even at different times.
    document.update(snapshot_sha256=_digest(document), created_at=created_at)
    content = json.dumps(document, sort_keys=True, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(path, "x") as archive:
            archive.writestr(zipfile.ZipInfo("diagnostics.json"), content, compress_type=zipfile.ZIP_DEFLATED)
    except FileExistsError as exc:
        raise ValueError(conflict) from exc
    return {"output_path": str(path.resolve())}
