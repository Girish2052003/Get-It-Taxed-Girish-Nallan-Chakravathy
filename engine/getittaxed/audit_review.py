"""Read-only local projection of a committed plan or a single report's cell ledger."""
from __future__ import annotations

import json
from pathlib import Path, PureWindowsPath
import re

from .audit_exports import _load_bound
from .audit_memory import checked_path
from .workbooks import digest_file

PAGE = 40


def _scope(scope):
    return {k: scope.get(k) for k in ("company", "branch", "period_start", "period_end", "aliases", "branch_aliases")}


def _plan_lines(plan, scopes):
    for scope in scopes:
        yield {"scope": _scope(scope)}
    for task in plan["tasks"]:
        op = task["operation"]
        line = {"sheet": task["sheet"], "target": task["target"], "kind": task["kind"],
                "instructions": list(dict.fromkeys(r["text"] for r in task.get("requirement_refs", [])
                                                    if isinstance(r.get("text"), str) and r["text"]))}
        # Display known policy fields exactly. Never serialize the entire operation,
        # source rows, model exchanges, paths or unrelated profile settings.
        line["rules"] = {k: op[k] for k in ("scope_fields", "aggregate", "field", "filters", "deduplicate",
                                             "rounding", "period_start", "period_end") if k in op}
        yield line
    for issue in plan.get("issues", []):
        yield {"issue": issue.get("category"), "reason": issue.get("reason")}


def _cell_evidence(tasks, cell):
    """Project recorded inputs only. Never promote a partial or failed task."""
    task = cell.get("task_id")
    if not task:
        return {}
    ref = cell.get("evidence_ref", "")
    if isinstance(ref, str) and ref.startswith("tasks.issues["):
        # A failed task can have several attempts, each with a different
        # selection. Resolve only the precise failure the final gate cited.
        match = re.fullmatch(r"tasks\.issues\[(0|[1-9][0-9]{0,9})\]\.evidence", ref)
        if not match or cell.get("status") != "unresolved":
            return {}
        issues = tasks.get("issues", ())
        index = int(match[1])
        if index >= len(issues) or issues[index].get("task_id") != task:
            return {}
        return issues[index].get("evidence") or {}
    complete = tasks.get("results", {}).get(task)
    partial = tasks.get("partial_results", {}).get(task)
    if complete is not None and partial is not None:
        return {}
    return (complete or partial or {}).get("evidence") or {}


def _ledger_page(ledger, page):
    # A table can have many cells backed by large multi-input receipts.
    # Count the reviewed population once. Only project evidence for this page.
    selection = _page((c for c in ledger["cells"] if c.get("status") != "preserved"), page)
    lines = []
    for cell in selection["items"]:
        evidence = _cell_evidence(ledger["tasks"], cell)
        line = {k: cell.get(k) for k in ("sheet", "cell", "status", "reason", "task_id")}
        line["sources"] = []
        for source in evidence.get("inputs") or [evidence]:
            if isinstance(source.get("selected_rows"), list):
                rows = source["selected_rows"]
                count, first = len(rows), rows[:10]
            elif (source is evidence and cell.get("status") == "unresolved" and
                  str(cell.get("evidence_ref", "")).startswith("tasks.issues[") and
                  source.get("selection_complete") is True and source.get("table_id")):
                # Direct failures retain a bounded sample. A short sample
                # cannot stand in for all matching records or a verified value.
                count, first = source.get("matching_records"), source.get("selected_row_examples")
                total = source.get("source_count")
                if (type(count) is not int or type(total) is not int or not 0 <= count <= total
                        or not isinstance(source.get("path"), str) or not isinstance(first, list)
                        or len(first) != min(count, 10)
                        or any(type(row) is not int or row <= 0 for row in first)):
                    continue
            else:
                continue
            line["sources"].append({"name": PureWindowsPath(source.get("path") or "").name,
                                    "sheet": source.get("sheet"), "count": count, "first_rows": first})
        lines.append(line)
    return {**selection, "items": lines}


def _page(lines, page):
    start = page * PAGE
    items, count = [], 0
    for count, item in enumerate(lines, 1):
        if start < count <= start + PAGE:
            items.append(item)
    if start and not items:
        raise ValueError("This page is unavailable. Refresh the review.")
    return {"items": items, "page": page, "total": count, "more": count > start + len(items)}


def review(app, params):
    run = params["run_id"]
    page = params.get("page", 0)
    if set(params) - {"run_id", "page", "report_path"} or type(page) is not int or page < 0:
        raise ValueError("Choose a review page for the selected audit.")
    directory = app._run_path(run)
    namespace = app.memory._namespace()
    if namespace != app.memory._namespace_for_run(run):
        raise ValueError("Choose an audit in the current account.")
    record = app.record(run)
    status = record["status"]
    if "report_path" in params:
        report = params["report_path"]
        matches = [b for b in record.get("completed_branches", []) if b.get("report") == report]
        if not isinstance(report, str) or report not in record["reports"] or len(matches) != 1 or run in app.active:
            raise ValueError("Choose one published report from this stopped audit.")
        branch = matches[0]
        if digest_file(checked_path(report)) != branch.get("structure", {}).get("sha256"):
            raise ValueError("The published workbook has changed. Check the original report.")
        receipt = branch["accountability"]
        name = receipt["name"]
        if Path(name).name != name or not name.endswith("-accountability.json"):
            raise ValueError("Unexpected report evidence name.")
        ledger = _load_bound(Path(record["output_dir"]) / name, receipt["sha256"])
        if ledger.get("scope") != branch["scope"]:
            raise ValueError("The selected report and recorded scope disagree.")
        result = {"scope": _scope(branch["scope"]), **_ledger_page(ledger, page)}
    else:
        committed = directory / "input-commitment.json"
        if not committed.is_file():
            raise ValueError("Scope is unavailable until planning finishes.")
        digest = json.loads(checked_path(committed).read_bytes()).get("plan_sha256")
        if not digest:
            raise ValueError("Scope is unavailable until planning finishes.")
        plan = _load_bound(directory / "plan.json", digest)
        if status == "running" and run in app.active:
            live = json.loads(checked_path(directory / "active-scopes.json").read_bytes())
            scopes = live["branches"]
            basis = "running"
        else:
            scopes = [b["scope"] for b in record.get("completed_branches", [])]
            basis = "recorded"
        result = {"basis": basis, "scope_count": len(scopes), "include_hidden": record.get("include_hidden_sources"),
                  **_page(_plan_lines(plan, scopes), page)}
    # Reject transitions across users, publication and resume during the read.
    latest = app.record(run)
    if (namespace != app.memory._namespace() or status != latest["status"]
            or latest.get("invocation_started_at") != record.get("invocation_started_at")
            or latest.get("reports") != record.get("reports")):
        raise ValueError("The audit changed. Refresh the review.")
    return {"status": status, "run_id": run, **result}
