"""Bounded observations of failed local attempts, without historical answers.

A failure is evidence that an attempt did not verify, not that its method is
always wrong. Candidates remain pending until user approval, and every method
slot must bind to the current audit. Only attempt one has a committed original
operation: failed repair operations are deliberately not reconstructed from
mutable checkpoints or model prose.

This verifies retained input commitments and append-only execution history; it
does not repeat source extraction or award financial verification. Optional
learning budgets cannot limit the audit itself. Event rows are streamed and only
their bounded metadata prefix is read, never potentially large/private evidence
or error prose. The existing additive ledger triggers preserve old append SQL
when an installation rolls back to an earlier release.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import zipfile

from .audit_memory_patterns import method_from_task, template_shape, validate_pattern
from .contracts import canonical, fingerprint, validate_plan
from .runtime_configuration import validate_history
from .workbooks import inspect_template


# "interrupted" is a settled invocation whose original run may later resume.
# Only already completed attempt.failed events qualify; an unfinished active
# attempt and an attempt.interrupted event do not establish a failed method.
TERMINAL = frozenset({"verified", "partial", "failed", "cancelled", "interrupted"})
PHASES = {1: "initial_execution", 2: "reinspect", 3: "alternative_retrieval", 4: "independent_reconstruction"}
FAILURES = frozenset({"missing", "ambiguous", "contradictory", "unsupported", "processing_failure",
    "verification_failed", "repair_failed", "repair_provider_unavailable", "dependency_blocked", "dependency_cycle",
    "budget_exhausted", "timeout", "interrupted", "cancelled", "deadline", "unresolved", "other",
    "final_input_provenance", "final_formula_mismatch", "publication_failed", "output_conflict"})
CORRECTION = {"missing": "missing_evidence", "dependency_blocked": "dependency", "dependency_cycle": "dependency",
              "final_formula_mismatch": "formula", "publication_failed": "output_mapping", "output_conflict": "output_mapping"}
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
IDENT = re.compile(r"[a-f0-9]{32}\Z")
MAX_METADATA = 64 * 1024 * 1024
MAX_TEMPLATE_EXPANDED = 64 * 1024 * 1024
MAX_EVENTS = 50000
MAX_CANDIDATE_BYTES = 1024 * 1024


class _OptionalLimit(Exception):
    pass


def _json(path, check):
    check()
    if path.stat().st_size > MAX_METADATA:
        raise _OptionalLimit("metadata_size_limit")
    with path.open(encoding="utf-8") as handle:
        result = json.load(handle)
    check()
    return result


def _hash(path, check):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            check()
            digest.update(chunk)
    check()
    return digest.hexdigest()


def _leading_fields(wire, wanted):
    """Read complete leading object values without parsing the omitted tail.

    Engine JSON writes inventory identity before large arrays. Ledger canonical
    JSON writes attempt/category before evidence. No regular expression guesses
    a nested field, and incomplete or changed serialization is not accepted.
    """
    decoder, position, found = json.JSONDecoder(), 0, {}

    def whitespace():
        nonlocal position
        while position < len(wire) and wire[position] in " \t\r\n":
            position += 1

    whitespace()
    if position >= len(wire) or wire[position] != "{":
        raise ValueError("Invalid execution history metadata")
    position += 1
    while True:
        whitespace()
        key, position = decoder.raw_decode(wire, position)
        if not isinstance(key, str) or key in found:
            raise ValueError("Invalid execution history metadata")
        whitespace()
        if position >= len(wire) or wire[position] != ":":
            raise ValueError("Invalid execution history metadata")
        position += 1
        whitespace()
        found[key], position = decoder.raw_decode(wire, position)
        if wanted <= found.keys():
            return {key: found[key] for key in wanted}
        whitespace()
        if position >= len(wire) or wire[position] != ",":
            raise ValueError("Incomplete execution history metadata")
        position += 1


def _inventory_sha(path, check):
    check()
    with path.open(encoding="utf-8") as handle:
        prefix = handle.read(65536)
    try:
        digest = _leading_fields(prefix, {"sha256"})["sha256"]
    except (ValueError, RecursionError):
        # Older/canonical serializers may put arrays before the digest. A small
        # inventory remains supported; a huge one is explicitly deferred.
        digest = _json(path, check).get("sha256")
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("The retained source inventory lacks its original identity")
    return digest


def _scopes(plan, company, branch):
    base = plan["scope"]
    for definition in base.get("companies") or [base]:
        current = {**base, **definition}
        current.pop("companies", None)
        if current.get("company") not in (None, company):
            continue
        yield {**current, "company": company, "branches": [branch] if branch else [], "branch": branch,
               "branch_aliases": current.get("metadata", {}).get("branch_aliases", {}).get(branch, [])}


def _worker_counts(budget):
    # Service divides the worker budget over concurrently active branches. A
    # cancelled run may not have started every branch, so the surviving ledger
    # count is insufficient to reconstruct that divisor. Distinct quotients
    # cover exactly the possible allocations in O(sqrt(budget)), not O(budget).
    divisor = 1
    while divisor <= budget:
        quotient = budget // divisor
        yield max(1, quotient)
        divisor = budget // quotient + 1


def _bound_scope(plan, branch, signature, source_digest, settings, check):
    try:
        company, name = json.loads(branch)
    except (ValueError, TypeError):
        raise ValueError("The failed attempt has an invalid retained branch identity") from None
    if not isinstance(company, str) or not company.strip() or len(company) > 1024:
        return None
    if name is not None and not isinstance(name, str):
        raise ValueError("The failed attempt has an invalid branch identity")
    budget = settings.get("max_workers", 4)
    if type(budget) is not int or budget < 1:
        raise ValueError("The failed attempt has invalid execution settings")
    for scope in _scopes(plan, company, name):
        for workers in _worker_counts(budget):
            check()
            from .runtime_configuration import execution_settings
            expected = fingerprint({"version": 1, "plan": plan, "scope": scope, "source": source_digest,
                                    "settings": execution_settings({**settings, "max_workers": workers})})
            if expected == signature:
                return scope
    raise ValueError("The failed attempt history does not match the retained plan, scope and inputs")


def collect_failed_experiences(data_dir, run_dir, run_record=None, *, max_candidates=512, max_seconds=5.0):
    """Return pending, answer-free candidates from supported terminal local runs.

    Missing pre-execution inputs and optional resource limits yield explicit
    skips; altered commitments and inconsistent attempt histories raise. A
    caller must treat either outcome as optional and preserve the audit result.
    """
    # Import lazily to keep the memory-store wrapper/helper dependency acyclic.
    from .audit_memory import checked_path
    if type(max_candidates) is not int or not 1 <= max_candidates <= 512:
        raise ValueError("Optional failure learning permits 1 to 512 candidates per invocation")
    if type(max_seconds) not in (int, float) or not 0 < max_seconds <= 60:
        raise ValueError("Optional failure learning needs a time budget from zero to 60 seconds")
    started, skipped = time.monotonic(), Counter()
    result = {"version": 1, "run_id": None, "candidates": [], "observed_count": 0, "examined_count": 0,
              "skipped": [], "truncated": False, "limits": {"candidates": max_candidates, "seconds": max_seconds,
              "events": MAX_EVENTS, "candidate_bytes": MAX_CANDIDATE_BYTES, "metadata_bytes": MAX_METADATA}}

    def check():
        if time.monotonic() - started >= max_seconds:
            raise _OptionalLimit("time_limit")

    def finish():
        result["skipped"] = [{"category": key, "count": count} for key, count in sorted(skipped.items())]
        result["elapsed_seconds"] = round(time.monotonic() - started, 6)
        return result

    db = None
    try:
        root = checked_path(Path(data_dir) / "runs", directory=True)
        directory = checked_path(run_dir, directory=True)
        if directory.parent != root or not IDENT.fullmatch(directory.name):
            raise ValueError("Failure learning requires a retained run from this installation")
        result["run_id"] = directory.name
        record_path = checked_path(directory / "run.json")
        record = _json(record_path, check)
        if record.get("run_id") != directory.name:
            raise ValueError("Failure learning run identity changed")
        if run_record is not None and fingerprint(run_record) != fingerprint(record):
            raise ValueError("Failure learning requires the final persisted run record")
        if record.get("status") not in TERMINAL:
            skipped["run_not_terminal"] = 1
            return finish()
        if record.get("demonstration") or record.get("model_acceptance"):
            skipped["demonstrations_and_model_samples_are_not_client_learning"] = 1
            return finish()
        if not all((directory / name).is_file() for name in ("plan.json", "source-inventory.json", "input-commitment.json")):
            skipped["no_committed_execution_inputs"] = 1
            return finish()
        commitment = _json(checked_path(directory / "input-commitment.json"), check)
        if not commitment.get("plan_sha256"):
            skipped["no_committed_execution_plan"] = 1
            return finish()
        plan_path, inventory_path = (checked_path(directory / name) for name in ("plan.json", "source-inventory.json"))
        snapshot = checked_path(record.get("snapshot_path", ""))
        if snapshot.parent != directory:
            raise ValueError("Failure learning requires the retained template snapshot")
        for path, digest, label in ((plan_path, commitment.get("plan_sha256"), "plan"),
                (inventory_path, commitment.get("inventory_file_sha256"), "source inventory"),
                (snapshot, commitment.get("template_sha256"), "template")):
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest) or _hash(path, check) != digest:
                raise ValueError("Failure learning rejected the changed " + label + " commitment")
        if record.get("snapshot_sha256") != commitment["template_sha256"]:
            raise ValueError("Failure learning template identity differs from its original commitment")
        plan = _json(plan_path, check)
        validate_plan(plan)
        if plan["template_sha256"] != commitment["template_sha256"]:
            raise ValueError("The failed plan does not belong to the retained template")
        source_digest = _inventory_sha(inventory_path, check)
        settings = validate_history(record)
        tasks = {task["id"]: task for task in plan["tasks"]}
        db = sqlite3.connect(checked_path(Path(data_dir) / "audit.db").as_uri() + "?mode=ro", uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        db.set_progress_handler(lambda: int(time.monotonic() - started >= max_seconds), 10000)
        db.execute("BEGIN")
        guards = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name IN ('immutable_audit_event','permanent_audit_event')")}
        if len(guards) != 2:
            skipped["ledger_history_unprotected"] = 1
            return finish()
        result["observed_count"] = db.execute("SELECT COUNT(*) FROM audit_events WHERE run=? AND kind='attempt.failed'", (directory.name,)).fetchone()[0]
        if not result["observed_count"]:
            return finish()
        with zipfile.ZipFile(snapshot) as package:
            if sum(item.file_size for item in package.infolist()) > MAX_TEMPLATE_EXPANDED:
                raise _OptionalLimit("template_size_limit")
        template = inspect_template(snapshot)
        check()
        if template["sha256"] != commitment["template_sha256"]:
            raise ValueError("The retained template changed during failure learning")
        provenance = {"template_sha256": template["sha256"], "source_sha256": source_digest,
                      "plan_sha256": commitment["plan_sha256"], "pattern_sha256": template_shape(template), "run_id": directory.name}
        event_count, candidate_bytes = 0, 0
        for branch in db.execute("SELECT branch,fingerprint FROM audit_branches WHERE run=? ORDER BY branch", (directory.name,)):
            check()
            scope = _bound_scope(plan, branch["branch"], branch["fingerprint"], source_digest, settings, check)
            if scope is None:
                skipped["company_scope_unresolved"] += db.execute("SELECT COUNT(*) FROM audit_events WHERE run=? AND branch=? AND kind='attempt.failed'", (directory.name, branch["branch"])).fetchone()[0]
                continue
            beginning = db.execute("SELECT substr(data,1,4096) FROM audit_events WHERE run=? AND branch=? AND kind='run.started' ORDER BY seq LIMIT 1",
                                   (directory.name, branch["branch"])).fetchone()
            if not beginning or json.loads(beginning[0]).get("fingerprint") != branch["fingerprint"]:
                raise ValueError("The branch execution identity no longer matches immutable history")
            stored = {row["task_id"]: dict(row) for row in db.execute("SELECT task_id,logical,attempts FROM audit_tasks WHERE run=? AND branch=?", (directory.name, branch["branch"]))}
            if set(stored) != set(tasks) or any(row["logical"] != canonical([tasks[ident]["sheet"].casefold(), tasks[ident]["target"].upper()])
                    or type(row["attempts"]) is not int or not 0 <= row["attempts"] <= 4 for ident, row in stored.items()):
                raise ValueError("Failed task identities do not match the retained execution plan")
            active, last = {}, Counter()
            rows = db.execute("SELECT seq,task_id,kind,substr(data,1,4096) AS metadata FROM audit_events WHERE run=? AND branch=? AND kind IN ('attempt.started','attempt.failed','attempt.verified','attempt.interrupted') ORDER BY seq",
                              (directory.name, branch["branch"]))
            for event in rows:
                check()
                event_count += 1
                if event_count > MAX_EVENTS:
                    raise _OptionalLimit("event_limit")
                wanted = {"attempt", "category"} if event["kind"] == "attempt.failed" else {"attempt"}
                metadata = _leading_fields(event["metadata"], wanted)
                ident, attempt = event["task_id"], metadata.get("attempt")
                if ident not in tasks or type(attempt) is not int or attempt not in PHASES or attempt > stored[ident]["attempts"]:
                    raise ValueError("Failure history contains an unbacked task attempt")
                if event["kind"] == "attempt.started":
                    if ident in active or attempt != last[ident] + 1:
                        raise ValueError("Failure history contains an inconsistent attempt sequence")
                    active[ident], last[ident] = attempt, attempt
                    continue
                if active.pop(ident, None) != attempt:
                    raise ValueError("Failure history has no matching active attempt")
                if event["kind"] != "attempt.failed":
                    continue
                result["examined_count"] += 1
                category = metadata.get("category")
                category = category if isinstance(category, str) and category in FAILURES else "other"
                pattern = {"schema": 1, "category": CORRECTION.get(category, "other"),
                           "fresh_binding_required": True, "disposition": "previous_attempt_failed"}
                if attempt == 1 and len(canonical(tasks[ident]).encode("utf-8")) <= 65536:
                    method = method_from_task(tasks[ident])
                    if method is not None and len(canonical(method).encode("utf-8")) <= 8192:
                        pattern["method"] = method
                validate_pattern(pattern)
                candidate = {"company": scope["company"], "scope": {"company": scope["company"], "branch": scope.get("branch")},
                             "task_id": ident, "attempt": attempt, "category": category, "phase": PHASES[attempt],
                             "pattern": pattern, "provenance": provenance}
                size = len(canonical(candidate).encode("utf-8"))
                if candidate_bytes + size > MAX_CANDIDATE_BYTES:
                    raise _OptionalLimit("candidate_byte_limit")
                result["candidates"].append(candidate)
                candidate_bytes += size
                if len(result["candidates"]) >= max_candidates and result["examined_count"] < result["observed_count"]:
                    raise _OptionalLimit("candidate_limit")
        # Re-read small identities after extraction so a concurrent resume or
        # changed input cannot be silently associated with this terminal result.
        if fingerprint(_json(record_path, check)) != fingerprint(record):
            raise ValueError("Run state changed while collecting failed attempt history")
        return finish()
    except _OptionalLimit as exc:
        result["truncated"] = True
        skipped[str(exc)] += max(1, result["observed_count"] - result["examined_count"])
        return finish()
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc) and time.monotonic() - started >= max_seconds:
            result["truncated"] = True
            skipped["time_limit"] += max(1, result["observed_count"] - result["examined_count"])
            return finish()
        raise ValueError("Failure learning could not read consistent local attempt history") from exc
    finally:
        if db is not None:
            db.close()
