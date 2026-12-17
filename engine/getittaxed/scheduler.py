"""Bounded subprocess scheduling. Only the owning parent can commit a receipt."""
import json
import multiprocessing as mp
import os
import tempfile
import threading
import time
from collections import defaultdict, deque
from multiprocessing.connection import wait
from pathlib import Path

from .contracts import (PlanError, canonical, empty_table_result, fingerprint, graph_issues, positive_number,
                        valid_checks, valid_result, validate_plan, query_is_tabular, valid_partial_result, valid_partial_checks)
from .source_population_compatibility import require_compatible_source_population


def _failure(category, reason, evidence=None):
    info = {"category": category, "reason": str(reason)[:4000]}
    if isinstance(evidence, dict) and evidence:
        info["evidence"] = evidence
    return info


def _tool_count(record):
    count = record.get("tool_calls", 0)
    if type(count) is not int or count < 0:
        raise ValueError("Invalid reported tool count")
    return count


def _unchanged_local_rule(task, settings, failure, attempt):
    """Keep the unresolved issue, without paying for the same compilation again."""
    if (attempt < 2 or settings.get("execution_mode_contract") != 1
            or settings.get("execution_mode") != "deterministic"
            or task.get("kind") != "unresolved" or task.get("depends_on")
            or failure.get("category") not in {"ambiguous", "missing", "unsupported"}
            or failure["category"] != task["operation"].get("category")):
        return False
    from .deterministic.compiler import COMPILER_CONTRACT
    return (task.get("deterministic", {}).get("compiler_contract") == COMPILER_CONTRACT
            and (failure.get("evidence") or {}).get("unchanged_local_rule") == COMPILER_CONTRACT)


def _attempt(task, context, execute_task, verify_task):
    # Independent copies prevent either adapter changing the verifier's inputs.
    task_wire, context_wire = canonical(task), canonical(context)
    result = execute_task(json.loads(task_wire), json.loads(context_wire))
    if not isinstance(result, dict):
        return _failure("processing_failure", "Executor returned a malformed result")
    calls = _tool_count(result)
    if calls > context["max_tool_calls"]:
        return _failure("budget_exhausted", "Execution exceeded the attempt's tool budget")
    if result.get("status") == "waiting" and result.get("category") in {"model_budget_exhausted", "model_output_capacity", "model_response_incomplete"}:
        return {**_failure(result["category"], result.get("reason") or "The model request could not complete within its capacity"),
                "paused": True}
    if result.get("status") == "unresolved":
        return _failure(str(result.get("category") or "unresolved"), result.get("reason") or "Executor reported an unresolved result", result.get("evidence"))
    partial = valid_partial_result(result)
    if not valid_result(result) and not partial:
        return _failure("verification_failed", "Computed result lacks the required value, writes or evidence")
    target = (task["sheet"].casefold(), task["target"].upper())
    effective_kind = result.get("effective_task", task).get("kind") if task["kind"] == "unresolved" else task["kind"]
    empty_table = query_is_tabular(result.get("effective_task", task)["operation"]) and empty_table_result(result)
    outputs = [*result["writes"], *(result["unresolved_cells"] if partial else [])]
    if not empty_table and not any((w["sheet"].casefold(), w["cell"].upper()) == target for w in outputs):
        return _failure("verification_failed", "Result omits its declared output target")
    verify_context = json.loads(context_wire)
    verify_context["max_tool_calls"] -= calls
    verification = verify_task(json.loads(task_wire), json.loads(canonical(result)), verify_context)
    # Do not keep a whole verifier input alive while reconstructing publication
    # inputs. Any aliases intentionally returned by the verifier remain owned by
    # its report; the next gate still receives its own independent JSON copy.
    del verify_context
    if not isinstance(verification, dict):
        return _failure("verification_failed", "Verifier did not return a check report")
    if calls + _tool_count(verification) > context["max_tool_calls"]:
        return _failure("budget_exhausted", "Verification exceeded the attempt's tool budget")
    if not valid_checks(verification) or (partial and not valid_partial_checks(verification)):
        return _failure("verification_failed", verification.get("reason") or "Independent checks did not pass",
                        verification.get("evidence"))
    from .publication import receipt_issues
    publication_context = json.loads(context_wire)
    del context_wire
    publication_issues = receipt_issues(task, result, publication_context)
    del publication_context
    if publication_issues:
        return _failure(publication_issues[0]["category"], publication_issues[0]["reason"],
                        {"publication_checks": publication_issues, "computed_evidence": result["evidence"]})
    verification["checks"].append({"name": "committed_output_publication", "passed": True})
    return {"result": result, "verification": verification}


def _readmit(task, result, context, verify_task):
    """Check historical evidence without executing, claiming or charging it again."""
    task_wire, result_wire, context_wire = canonical(task), canonical(result), canonical(context)
    partial = valid_partial_result(result)
    if not valid_result(result) and not partial:
        return {**_failure("verification_failed", "Retained result lacks the required value, writes or evidence"),
                "readmission_rejected": True}
    target = (task["sheet"].casefold(), task["target"].upper())
    empty_table = query_is_tabular(result.get("effective_task", task)["operation"]) and empty_table_result(result)
    outputs = [*result["writes"], *(result["unresolved_cells"] if partial else [])]
    if not empty_table and not any((w["sheet"].casefold(), w["cell"].upper()) == target for w in outputs):
        return {**_failure("verification_failed", "Retained result omits its declared output target"),
                "readmission_rejected": True}
    verify_context = json.loads(context_wire)
    verify_context["retained_verification"] = True
    approval = result.get("repair_receipt", {})
    if context.get("attempt_number", 1) > 1 and isinstance(approval, dict):
        settings = verify_context.get("settings", {})
        roles = dict(settings.get("roles", {}))
        if approval.get("mode") == "model_reviewed":
            # These names are provenance, not current inference routing. The
            # current worker must still reconstruct the exact receipt and find
            # its authenticated digest in the retained approval database.
            roles.update(repair=approval.get("repair_profile"), verifier=approval.get("verifier_profile"))
        elif approval.get("mode") == "deterministic_reinspection":
            roles.pop("repair", None)
        verify_context["settings"] = {**settings, "roles": roles}
    verification = verify_task(json.loads(task_wire), json.loads(result_wire), verify_context)
    del verify_context
    if not isinstance(verification, dict) or type(verification.get("passed")) is not bool:
        return _failure("retained_verification_incomplete", "Current verifier did not return a completed check report")
    if _tool_count(verification):
        return _failure("retained_verification_incomplete", "Retained evidence requires a deterministic check without additional tool calls")
    if verification.get("verification_incomplete") is True:
        return _failure("retained_verification_incomplete", verification.get("reason") or "Current verification could not access its retained evidence")
    if verification["passed"] is False:
        checks, reason = verification.get("checks"), verification.get("reason")
        complete = (isinstance(reason, str) and bool(reason.strip()) and isinstance(checks, list) and bool(checks)
                    and all(isinstance(check, dict) and any(key in check for key in ("passed", "ok"))
                            and all(type(check[key]) is bool for key in ("passed", "ok") if key in check)
                            for check in checks))
        if not complete:
            return _failure("retained_verification_incomplete", "Current verifier returned an incomplete negative check report")
        return {**_failure("verification_failed", verification.get("reason") or "Current independent checks rejected retained evidence",
                           verification.get("evidence")), "readmission_rejected": True}
    if not valid_checks(verification) or (partial and not valid_partial_checks(verification)):
        return _failure("retained_verification_incomplete", "Current verifier returned an incomplete or malformed check report")
    from .publication import receipt_issues
    publication_context = json.loads(context_wire)
    del context_wire
    publication_issues = receipt_issues(json.loads(task_wire), json.loads(result_wire), publication_context)
    del publication_context
    if publication_issues:
        return {**_failure(publication_issues[0]["category"], publication_issues[0]["reason"],
                           {"publication_checks": publication_issues, "computed_evidence": result["evidence"]}),
                "readmission_rejected": True}
    return {"result": json.loads(result_wire), "verification": verification}


def _worker(task, context, execute_task, verify_task, destination, deadline, retained=None):
    parent = mp.parent_process()
    if parent is not None:
        def watch_parent():
            wait([parent.sentinel])
            os._exit(3)
        threading.Thread(target=watch_parent, daemon=True).start()
    try:
        from .modes import execution_boundary
        with execution_boundary(context.get("settings", {})):
            payload = canonical(_attempt(task, context, execute_task, verify_task) if retained is None
                                else _readmit(task, retained, context, verify_task))
    except Exception as exc:
        payload = canonical(_failure("processing_failure", f"{type(exc).__name__}: {exc}"))
    if time.monotonic() >= deadline:
        payload = canonical(_failure("timeout", "Task attempt exceeded its deadline"))
    temporary = destination + ".part"
    with open(temporary, "w", encoding="utf-8") as file:
        file.write(payload)
    os.replace(temporary, destination)


def _stop(process):
    if process.is_alive():
        process.terminate()
        process.join(0.2)
    if process.is_alive():
        process.kill()
    process.join()
    process.close()


def _cancelled(cancel):
    if cancel is None:
        return False
    return bool(cancel() if callable(cancel) else cancel.is_set())


def _policy(settings):
    values = {"max_workers": 4, "run_timeout_seconds": 7200, "task_timeout_seconds": 120,
              "max_tool_calls": 100, "repair_limit": 3}
    values.update({k: settings[k] for k in values if k in settings})
    for key in ("run_timeout_seconds", "task_timeout_seconds"):
        if not positive_number(values[key]):
            raise PlanError(f"Invalid setting {key}")
    for key, low, high in (("max_workers", 1, None), ("max_tool_calls", 0, None), ("repair_limit", 0, 3)):
        n = values[key]
        if type(n) is not int or n < low or (high is not None and n > high):
            raise PlanError(f"Invalid setting {key}")
    return values


def run_tasks(ledger, run_id, plan, context, *, execute_task, verify_task, branch_key="", cancel=None, emit=None, scope_requests=None):
    """Run one branch and return verified receipts and task-scoped unresolved issues."""
    # This gate precedes ledger ownership/begin: even a fully cached old branch
    # cannot be recertified, claimed or have its counters changed by a resume.
    require_compatible_source_population(context.get("inventory", {}))
    validate_plan(plan)
    if not isinstance(run_id, str) or not run_id.strip() or not isinstance(branch_key, str):
        raise PlanError("run_id and branch_key must be strings")
    digest = context.get("inventory", {}).get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
        raise PlanError("Source inventory requires a SHA-256 digest")
    policy = _policy(context.get("settings", {}))
    from .runtime_configuration import execution_settings
    signature = fingerprint({"version": 1, "plan": plan, "scope": context["scope"], "source": digest,
                             "settings": execution_settings(context.get("execution_identity_settings", context.get("settings", {})))})
    logical = {t["id"]: canonical([t["sheet"].casefold(), t["target"].upper()]) for t in plan["tasks"]}
    with ledger.owner(run_id, branch_key):
        ledger.begin(run_id, branch_key, signature, logical)
        with tempfile.TemporaryDirectory(prefix="gitax-attempt-", dir=context.get("run_dir")) as temp:
            return _schedule(ledger, run_id, branch_key, plan, context, policy, logical, temp,
                             execute_task, verify_task, cancel, emit, scope_requests)


def _schedule(ledger, run, branch, plan, context, policy, logical, temp, execute_task, verify_task, cancel, emit, scope_requests):
    tasks = {t["id"]: t for t in plan["tasks"]}
    advice = context.get("adaptive_intelligence") or {}
    ordering = advice.get("task_ordering", []) if isinstance(advice, dict) else []
    if not isinstance(ordering, list) or not all(isinstance(k, str) and k in tasks for k in ordering):
        ordering = []
    priorities = {key: index for index, key in enumerate(dict.fromkeys(ordering))}
    issues, results, active, remaining = {}, {}, {}, {}
    partial_results = {}
    retained = {}
    dependencies = {k: list(task["depends_on"]) for k, task in tasks.items()}
    states = ledger.states(run, branch)
    attempts = {k: v["attempts"] for k, v in states.items()}
    last = {k: _failure(v["category"], v["reason"]) for k, v in states.items() if v["category"]}
    latest_evidence = {k: {"evidence_attempt": v["evidence_attempt"], "evidence": json.loads(v["failure_evidence"])}
                       for k, v in states.items() if v["failure_evidence"]}
    limit = policy["repair_limit"] + 1
    deadline = time.monotonic() + policy["run_timeout_seconds"]
    for k, v in states.items():
        if v["state"] in {"verified", "partial"}:
            retained[k] = json.loads(v["receipt"])["result"]
            effective = retained[k].get("effective_task", {})
            added = effective.get("depends_on", []) if isinstance(effective, dict) else []
            if isinstance(added, list) and all(isinstance(dep, str) for dep in added):
                dependencies[k] = list(dict.fromkeys([*dependencies[k], *added]))
        elif attempts[k] >= limit and v["state"] != "waiting":
            issues[k] = last.get(k, _failure("budget_exhausted", "All attempts consumed"))
        elif (v["state"] == "failed" and v["evidence_attempt"] == attempts[k]
              and _unchanged_local_rule(tasks[k], context.get("settings", {}),
                                        {**last.get(k, {}), **latest_evidence.get(k, {})}, attempts[k])):
            issues[k] = last[k]
    for k, (category, reason) in graph_issues([{**task, "depends_on": dependencies[k]} for k, task in tasks.items()]).items():
        issues[k] = _failure(category, reason)
    parents = defaultdict(list)
    ready = deque()
    for k, task in tasks.items():
        if k in results or k in issues:
            continue
        remaining[k] = sum(d not in results for d in dependencies[k])
        if remaining[k] == 0:
            ready.append(k)
        for dep in dependencies[k]:
            parents[dep].append(k)

    def notify_terminal(key):
        queue = deque([key])
        while queue:
            parent = queue.popleft()
            for child in parents[parent]:
                if child in issues or child in results:
                    continue
                if parent in issues:
                    issues[child] = _failure("dependency_blocked", f"Unverified dependency {parent}")
                    queue.append(child)
                else:
                    remaining[child] -= 1
                    if remaining[child] == 0:
                        ready.append(child)

    for k in list(issues):
        notify_terminal(k)

    def settle(k, payload):
        nonlocal status
        if k in retained:
            if "verification" in payload:
                # The current checks admit the original result, never a new
                # execution or a rewrite of the immutable historical receipt.
                if valid_partial_result(retained[k]):
                    partial_results[k] = retained[k]
                    issues[k] = {**_failure("partial_output", retained[k]["reason"]), "partial_output_contract": 1}
                else:
                    results[k] = retained[k]
            else:
                latest_evidence.pop(k, None)
                if payload.get("readmission_rejected") is True:
                    issues[k] = _failure(payload["category"], payload["reason"], payload.get("evidence"))
                    ledger.reject_publication(run, branch, [{"task_id": k, **issues[k]}])
                else:
                    issues[k] = _failure("retained_verification_incomplete", payload["reason"])
                    status = "waiting"
            # A rejected parent's cached descendants are withheld, not revoked:
            # their current verifier has not yet established a rejection.
            notify_terminal(k)
            if emit:
                emit({"completed": len(results) + len(issues), "total": len(tasks),
                      "message": f"{k}: " + ("retained evidence checked" if k in results else "retained evidence withheld")})
            return
        if payload.get("paused") is True and payload.get("category") in {"model_budget_exhausted", "model_output_capacity", "model_response_incomplete"}:
            ledger.pause_attempt(run, branch, logical[k], attempts[k],
                                 category=payload["category"], reason=payload["reason"])
            issues[k] = _failure(payload["category"], payload["reason"])
            status = "waiting"
            if emit:
                emit({"completed": len(results), "total": len(tasks), "message": f"{k}: waiting for model budget or capacity"})
            return
        if "verification" in payload:
            ledger.complete_attempt(run, branch, logical[k], attempts[k], result=payload["result"], verification=payload["verification"])
            if valid_partial_result(payload["result"]):
                partial_results[k] = payload["result"]
                issues[k] = {**_failure("partial_output", payload["result"]["reason"]), "partial_output_contract": 1}
            else:
                results[k] = payload["result"]
        else:
            ledger.complete_attempt(run, branch, logical[k], attempts[k], **payload)
            last[k] = {"category": payload["category"], "reason": payload["reason"]}
            if payload.get("evidence"):
                latest_evidence[k] = {"evidence": payload["evidence"], "evidence_attempt": attempts[k]}
            if attempts[k] < limit and not _unchanged_local_rule(
                    tasks[k], context.get("settings", {}), payload, attempts[k]):
                ready.append(k)
                return
            issues[k] = payload
        notify_terminal(k)
        if emit:
            emit({"completed": len(results) + len(issues), "total": len(tasks), "message": f"{k}: " + ("verified" if k in results else "unresolved")})

    cancelled_tasks = set()

    def apply_requests():
        if scope_requests is None:
            return
        entire, selected = scope_requests()
        if not entire and not selected:
            return
        # A committed receipt is never revoked by a cancellation request.
        # A queued task has no claim to spend. A running claim remains spent.
        candidates = set(tasks) if entire else set(selected)
        candidates -= cancelled_tasks
        if not candidates:
            return
        cancelled_tasks.update(candidates)
        stopped = []
        for k in candidates:
            if k not in tasks or k in issues or k in results or k in retained:
                continue
            reason = "Outstanding branch work stopped by user" if entire else "Task stopped by user"
            issues[k] = _failure("cancelled", reason)
            if k in active:
                process, _, _ = active.pop(k)
                _stop(process)
                ledger.complete_attempt(run, branch, logical[k], attempts[k], **issues[k])
            stopped.append(k)
        for k in stopped:
            notify_terminal(k)
        if emit and stopped:
            emit({"completed": len(results) + len(issues), "total": len(tasks),
                  "message": f"Stopped {len(stopped)} outstanding tasks. Verified evidence retained."})

    status = None
    ctx = mp.get_context("spawn")
    serial = 0
    try:
        while ready or active:
            now = time.monotonic()
            if _cancelled(cancel) or now >= deadline:
                status = "deadline" if now >= deadline else "cancelled"
                break
            apply_requests()
            while ready and status != "waiting" and len(active) < policy["max_workers"]:
                if _cancelled(cancel) or time.monotonic() >= deadline:
                    break
                if priorities:
                    # Only reorder already-ready tasks. No proposal can remove
                    # a task, bypass a dependency, add a worker or reset limits.
                    k = min(ready, key=lambda key: priorities.get(key, len(priorities)))
                    ready.remove(k)
                else:
                    k = ready.popleft()
                if k in issues or k in results:
                    continue
                task = tasks[k]
                if k not in retained:
                    attempts[k] = ledger.claim(run, branch, logical[k], limit)
                tool_budget = 0 if k in retained else min(task.get("max_tool_calls", policy["max_tool_calls"]), policy["max_tool_calls"])
                local = {**context, "template_sha256": plan["template_sha256"], "upstream": {d: results[d] for d in dependencies[k]}, "attempt_number": attempts[k],
                         "available_upstream": results, "previous_failure": last.get(k), "max_tool_calls": tool_budget}
                timeout = min(task.get("timeout_seconds", policy["task_timeout_seconds"]), policy["task_timeout_seconds"])
                serial += 1
                path = Path(temp) / f"{serial}.json"
                end = time.monotonic() + timeout
                process = ctx.Process(target=_worker, args=(task, local, execute_task, verify_task, str(path), end, retained.get(k)), daemon=True)
                try:
                    process.start()
                except Exception as exc:
                    process.close()
                    settle(k, _failure("processing_failure", f"Worker failed to start: {exc}"))
                else:
                    active[k] = (process, end, path)
            if not active:
                if status == "waiting":
                    break
                continue
            interval = max(0, min(0.05, deadline - time.monotonic(), min(end for _, end, _ in active.values()) - time.monotonic()))
            # Poll every worker below, limiting each Windows wait set to 60 handles.
            wait([p.sentinel for p, _, _ in active.values()][:60], timeout=interval)
            if _cancelled(cancel) or time.monotonic() >= deadline:
                continue
            apply_requests()
            for k, (process, end, path) in list(active.items()):
                if process.is_alive():
                    if time.monotonic() < end:
                        continue
                    payload = _failure("timeout", "Task attempt exceeded its deadline")
                else:
                    try:
                        if process.exitcode != 0:
                            raise ValueError(f"Worker exited with code {process.exitcode}")
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError) as exc:
                        payload = _failure("processing_failure", f"No valid worker receipt: {exc}")
                _stop(process)
                del active[k]
                settle(k, payload)
    finally:
        for k, (process, _, _) in active.items():
            _stop(process)
            if k not in retained:
                interrupted = _failure(status or "interrupted", "Attempt stopped before verification")
                ledger.complete_attempt(run, branch, logical[k], attempts[k], **interrupted)
    for k in tasks.keys() - results.keys() - issues.keys():
        issues[k] = _failure(status or "dependency_blocked", "Run stopped before verification" if status else "Unresolved dependency")
    items = [{"task_id": k, **issues[k], **latest_evidence.get(k, {})} for k in tasks if k in issues]
    status = status or ("partial" if items or plan["issues"] else "verified")
    ledger.finish(run, branch, status, items)
    return {"status": status, "results": results, "partial_results": partial_results, "issues": items, "attempts": attempts}
