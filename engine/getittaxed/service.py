"""Application run lifecycle, final accountability gate, and private JSON host."""
from __future__ import annotations

import copy
import csv
import hashlib
import html
import json
import os
import re
import shutil
import threading
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import SettingsStore, atomic_json, redact
from .contracts import PlanError
from .workers import execute_task, verify_task
from .ledger import Ledger
from .planning import TemplatePlanner, all_cells, attach_formula_dependencies, complete_coverage, structural_plan_check
from .providers import Budget, ProviderGateway
from .shared_budget import SharedBudget
from .scheduler import run_tasks
from .sources import index_sources, iter_records
from .updates import UpdateManager, sha256_file
from .workbooks import inspect_template, write_report


def now():
    return datetime.now(timezone.utc).isoformat()


def safe_name(value):
    name = re.sub(r"[^\w .-]", "_", str(value or "Audit"), flags=re.UNICODE).strip(" .")[:100]
    if not name or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *("COM"+str(i) for i in range(1,10)), *("LPT"+str(i) for i in range(1,10))}:
        name = "Audit_" + name
    return name


def discover_scopes(plan, inventory):
    base = plan["scope"]
    companies = base.get("companies") or [base]
    expanded = []
    tables = {t["id"]: t for t in inventory["tables"]}
    queries = [t["operation"] for t in plan["tasks"] if t["kind"] in {"aggregate", "table", "lookup"}]
    for company in companies:
        scope = {**base, **company}
        scope.pop("companies", None)
        # A supplied explicit company scope is never broadened based on discovered names.
        company_names = [scope.get("company")]
        if not scope.get("company"):
            found = set()
            for operation in queries:
                field = operation.get("scope_fields", {}).get("company")
                if field and operation.get("table_id") in tables:
                    for record in iter_records(inventory, operation["table_id"]):
                        if record["values"].get(field) not in (None, ""):
                            found.add(str(record["values"][field]))
            if found:
                company_names = sorted(found)
        for company_name in company_names:
            current = {**scope, "company": company_name}
            branches = list(current.get("branches") or [])
            if not branches:
                found = set()
                allowed = {str(v).strip().casefold() for v in [company_name, *current.get("aliases", [])] if v}
                for operation in queries:
                    fields = operation.get("scope_fields", {})
                    field = fields.get("branch")
                    if not field or operation.get("table_id") not in tables:
                        continue
                    for record in iter_records(inventory, operation["table_id"]):
                        values = record["values"]
                        if allowed and fields.get("company") and str(values.get(fields["company"], "")).strip().casefold() not in allowed:
                            continue
                        if values.get(field) not in (None, ""):
                            found.add(str(values[field]))
                alias_map = current.get("metadata", {}).get("branch_aliases", {})
                inverse = {str(v).strip().casefold(): k for k, vals in alias_map.items() for v in vals}
                branches = sorted({inverse.get(v.strip().casefold(), v) for v in found})
            for branch in branches or [None]:
                aliases = current.get("metadata", {}).get("branch_aliases", {}).get(branch, [])
                expanded.append({**current, "branches": [branch] if branch else [], "branch": branch, "branch_aliases": aliases})
    return expanded


def final_accountability(plan, template, outcome):
    originals = all_cells(template)
    results = outcome["results"]
    issues = copy.deepcopy(outcome["issues"])
    issue_by_task = {i.get("task_id"): i for i in issues}
    entries, writes, occupied = [], [], {}
    for task in plan["tasks"]:
        if task["id"] not in results:
            continue
        for write in results[task["id"]].get("writes", []):
            key = (write["sheet"], write["cell"])
            if key in occupied:
                raise PlanError(f"Multiple verified tasks attempted to write {key[0]}!{key[1]}. Report not committed.")
            occupied[key] = task["id"]
            writes.append(write)
    classifications = {(c["sheet"], c["cell"]): c for c in plan["cells"]}
    for key, task_id in occupied.items():
        classification = classifications.get(key)
        original = originals.get(key)
        if classification and classification["kind"] in {"static", "blank"} and original and original.get("value") not in (None, ""):
            raise PlanError(f"A task would overwrite preserved template content at {key[0]}!{key[1]}.")
    for cell in plan["cells"]:
        key, kind = (cell["sheet"], cell["cell"]), cell["kind"]
        entry = dict(cell)
        if key in occupied:
            identity = occupied[key]
            entry.update({"status": "verified", "task_id": identity, "evidence_ref": "tasks.results."+identity+".evidence"})
            if kind in {"static", "blank"}:
                entry["kind"] = "output"
        elif kind in {"static", "blank"}:
            entry["status"] = "preserved" if kind == "static" else "intentionally_blank"
        elif kind == "output" and cell.get("task_id") in results and results[cell["task_id"]].get("evidence", {}).get("matching_records") == 0:
            entry.update({"status": "no_matching_records", "evidence_ref": "tasks.results."+cell["task_id"]+".evidence"})
        else:
            entry["status"] = "unresolved"
            issue = issue_by_task.get(cell.get("task_id"))
            entry["reason"] = issue["reason"] if issue else cell.get("reason", "Requested cell has no verified result.")
            issues.append({"category": issue.get("category", "unresolved") if issue else "unresolved",
                           "sheet": cell["sheet"], "cell": cell["cell"], "reason": entry["reason"], "task_id": cell.get("task_id")})
        entries.append(entry)
    seen = {(c["sheet"], c["cell"]) for c in entries}
    for key, task_id in occupied.items():
        if key not in seen:
            entries.append({"sheet": key[0], "cell": key[1], "kind": "output", "status": "verified", "task_id": task_id,
                            "reason": "Dynamically generated table output", "evidence_ref": "tasks.results."+task_id+".evidence"})
    summary = {"accounted_cells": len(entries), "verified_cells": sum(c["status"] == "verified" for c in entries),
               "unresolved_cells": sum(c["status"] == "unresolved" for c in entries),
               "preserved_cells": sum(c["status"] in {"preserved", "intentionally_blank"} for c in entries),
               "required_cells": sum(c["kind"] in {"output", "formula", "observation", "unresolved"} for c in entries),
               "no_matching_cells": sum(c["status"] == "no_matching_records" for c in entries)}
    return entries, writes, issues, summary


class Application:
    def __init__(self, data_dir, emit=None):
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = SettingsStore(self.data_dir)
        self.emit = emit or (lambda value: None)
        self.active = {}
        self.lock = threading.RLock()
        self.state_lock = threading.RLock()
        self.ledger = Ledger(self.data_dir / "audit.db")
        for path in (self.data_dir / "runs").glob("*/run.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("status") in {"queued", "indexing", "planning", "running"}:
                record["status"] = "interrupted"
                record["progress"] = {"message": "Previous execution stopped. Resume uses saved evidence and remaining repair budgets."}
                atomic_json(path, record)

    def _run_path(self, run_id):
        if not re.fullmatch(r"[a-f0-9]{32}", run_id or ""):
            raise ValueError("Invalid run identifier.")
        return self.data_dir / "runs" / run_id

    def record(self, run_id):
        return json.loads((self._run_path(run_id) / "run.json").read_text(encoding="utf-8"))

    def _update(self, run_id, **changes):
        with self.state_lock:
            path = self._run_path(run_id) / "run.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record.update(changes)
            record["updated_at"] = now()
            atomic_json(path, record)
            return record

    def _progress(self, run_id, data):
        self._update(run_id, progress=data)
        self.emit({"event": "progress", "run_id": run_id, "data": data})

    def start(self, params):
        with self.lock:
            if self.active:
                raise ValueError("An audit is already active. Finish or cancel it first.")
        template, source = Path(params["template_path"]).resolve(), Path(params["source_path"]).resolve()
        if not template.is_file() or template.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
            raise ValueError("Choose a readable Excel master template.")
        if not source.is_dir():
            raise ValueError("Choose the source evidence folder.")
        output = Path(params["output_dir"]).resolve()
        if output == source or source in output.parents or output == template:
            raise ValueError("Choose an output folder outside SOURCE so generated reports cannot become input evidence.")
        settings = self.store.get()
        # A plan file is a developer/import feature, never a hidden automatic fallback.
        plan_file = Path(params["plan_path"]).resolve() if params.get("plan_path") else None
        if not plan_file:
            gateway = ProviderGateway(settings, self.store.credentials)
            for role in ("planner", "verifier", "repair"):
                gateway.role_profile(role)
        identity = uuid.uuid4().hex
        directory = self._run_path(identity)
        directory.mkdir(parents=True)
        snapshot = directory / ("template" + template.suffix.lower())
        shutil.copy2(template, snapshot)
        if plan_file:
            shutil.copy2(plan_file, directory / "imported-plan.json")
        out = output / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + identity[:8])
        out.mkdir(parents=True)
        record = {"run_id": identity, "status": "queued", "created_at": now(), "template_path": str(template),
                  "source_path": str(source), "snapshot_path": str(snapshot), "output_dir": str(out),
                  "settings": settings, "reports": [], "issues": [], "summary": {}, "progress": {"message": "Queued"},
                  "demonstration": bool(params.get("demonstration", False)), "engine_version": __version__}
        atomic_json(directory / "run.json", record)
        self._launch(identity)
        return {"run_id": identity}

    def _launch(self, run_id):
        with self.lock:
            if self.active:
                raise ValueError("An audit is already active. Its branches and tasks execute concurrently; finish it before starting another run.")
            cancel = threading.Event()
            thread = threading.Thread(target=self._run, args=(run_id, cancel), daemon=True, name="audit-run")
            self.active[run_id] = (cancel, thread)
            thread.start()

    def cancel(self, run_id):
        with self.lock:
            if run_id in self.active:
                self.active[run_id][0].set()
        return {"run_id": run_id, "cancellation_requested": True}

    def resume(self, run_id):
        record = self.record(run_id)
        if record["status"] == "verified":
            return {"run_id": run_id, "message": "This run is already verified; no repairs are needed."}
        self._launch(run_id)
        return {"run_id": run_id}

    def _run(self, run_id, cancel):
        directory, record = self._run_path(run_id), self.record(run_id)
        settings, output = record["settings"], Path(record["output_dir"])
        try:
            template = inspect_template(record["snapshot_path"])
            atomic_json(directory / "template-inventory.json", template)
            inventory_file = directory / "source-inventory.json"
            if inventory_file.exists():
                inventory = json.loads(inventory_file.read_text(encoding="utf-8"))
            else:
                self._update(run_id, status="indexing")
                inventory = index_sources(record["source_path"], str(directory / "evidence"), lambda data: self._progress(run_id, data))
                atomic_json(inventory_file, inventory)
            if cancel.is_set():
                self._update(run_id, status="cancelled")
                self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
                return
            plan_file = directory / "plan.json"
            if plan_file.exists():
                plan = json.loads(plan_file.read_text(encoding="utf-8"))
            elif (directory / "imported-plan.json").exists():
                plan = json.loads((directory / "imported-plan.json").read_text(encoding="utf-8"))
                # Synthetic/imported plans bind source tables by header set, not private filenames.
                for task in plan["tasks"]:
                    if task["operation"].get("table_id") == "@synthetic-transactions":
                        matching = [table for table in inventory["tables"] if set(task["operation"].pop("expected_columns", [])) <= set(table["columns"])]
                        if len(matching) != 1:
                            raise PlanError("The imported plan's table contract is ambiguous.")
                        task["operation"]["table_id"] = matching[0]["id"]
                attach_formula_dependencies(plan, template)
                structural_plan_check(plan, template, inventory)
                atomic_json(plan_file, plan)
            else:
                self._update(run_id, status="planning")
                budget_path = directory / "model-budget.json"
                budget = SharedBudget(directory / "model-budget.sqlite", settings["max_tool_calls"], settings["max_tokens_per_run"])
                gateway = ProviderGateway(settings, self.store.credentials, budget=budget, on_request=lambda value: atomic_json(budget_path, value))
                planner = TemplatePlanner(gateway, directory, lambda data: self._progress(run_id, data), cancel)
                try:
                    plan = planner.build(template, inventory)
                except Exception as exc:
                    plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "cells": [], "tasks": [],
                            "issues": [{"category": "interpretation_unresolved", "reason": str(exc)}]}
                    complete_coverage(plan, template)
                atomic_json(plan_file, plan)
            structural_plan_check(plan, template, inventory)
            scopes = discover_scopes(plan, inventory)
            self._update(run_id, status="running")
            budget = max(1, settings["max_workers"])
            branch_workers = min(budget, max(1, len(scopes)))
            task_workers = max(1, budget // branch_workers)
            reports, branch_summaries, all_issues = [], [], copy.deepcopy(plan["issues"])
            for unsupported in template.get("metadata", {}).get("unsupported", []):
                all_issues.append({"category": "template_feature_unsupported", "reason": str(unsupported)})
            for sheet in template["sheets"]:
                for symbolic in sheet.get("symbolic_ranges", []):
                    all_issues.append({"category": "range_requires_review", "sheet": sheet["name"],
                                       "reason": "A large workbook reference is represented symbolically and requires explicit supported evaluation: " + str(symbolic)})
            if inventory.get("errors"):
                all_issues.extend({"category": "source_processing", "reason": str(error)} for error in inventory["errors"])
            for file in inventory["files"]:
                if file.get("status") not in {"indexed", "ok", "cached"}:
                    all_issues.append({"category": "source_processing", "reason": f"{file['path']}: {file.get('status')}: {file.get('error', '')}"})
            def branch_run(index, scope):
                branch_key = json.dumps([scope.get("company"), scope.get("branch")], ensure_ascii=False)
                name = f"{index+1:03d}-" + safe_name(scope.get("company")) + "-" + safe_name(scope.get("branch") or "All")
                context = {"inventory": inventory, "scope": scope, "template_path": record["snapshot_path"], "run_dir": str(directory),
                           "data_dir": str(self.data_dir), "settings": {**settings, "max_workers": task_workers}}
                outcome = run_tasks(self.ledger, run_id, plan, context, execute_task=execute_task, verify_task=verify_task,
                                    branch_key=branch_key, cancel=cancel, emit=lambda data: self._progress(run_id, {**data, "branch": scope.get("branch"), "company": scope.get("company")}))
                entries, writes, issues, summary = final_accountability(plan, template, outcome)
                # Partial must be visible from the filename even before reading its ledger.
                clean = outcome["status"] == "verified" and not issues and not all_issues and summary["required_cells"] > 0
                status = "verified" if clean else "partial"
                extension = Path(record["snapshot_path"]).suffix.lower()
                report_path = output / (name + ("-VERIFIED" if clean else "-PARTIAL") + extension)
                structure = write_report(record["snapshot_path"], str(report_path), writes)
                formatting = [{"sheet": sh["name"], "range": value, "status": "preserved", "reason": "Original row/column formatting preserved by package patching."} for sh in template["sheets"] for value in sh.get("formatted_ranges", [])]
                atomic_json(output / (name + "-accountability.json"), {"status": status, "scope": scope, "cells": entries, "formatting_ranges": formatting,
                           "issues": issues, "summary": summary, "tasks": outcome, "structure": structure})
                return {"report": str(report_path), "scope": scope, "summary": summary, "issues": issues,
                        "status": status, "attempts": outcome["attempts"], "structure": structure}
            with ThreadPoolExecutor(max_workers=branch_workers) as pool:
                futures = [pool.submit(branch_run, index, scope) for index, scope in enumerate(scopes)]
                for future in as_completed(futures):
                    result = future.result()
                    reports.append(result["report"])
                    branch_summaries.append(result)
                    all_issues.extend(result["issues"])
            summary = {key: sum(branch["summary"].get(key, 0) for branch in branch_summaries) for key in
                       ("accounted_cells", "verified_cells", "unresolved_cells", "preserved_cells", "required_cells", "no_matching_cells")}
            summary["branches"] = len(branch_summaries)
            summary["repairs"] = sum(max(0, attempt-1) for branch in branch_summaries for attempt in branch["attempts"].values())
            summary["source_files"] = len(inventory["files"])
            summary["source_tables"] = len(inventory["tables"])
            if not summary["required_cells"]:
                all_issues.append({"category": "no_audit_outputs", "reason": "No required audit outputs were defensibly identified."})
            status = "cancelled" if cancel.is_set() else "partial" if all_issues or summary["unresolved_cells"] else "verified"
            manifest = {"run_id": run_id, "status": status, "engine_version": __version__, "template_sha256": template["sha256"],
                        "source_sha256": inventory["sha256"], "summary": summary, "reports": sorted(reports), "branches": branch_summaries,
                        "issues": all_issues, "model_configuration": redact(settings), "finished_at": now(), "demonstration": record["demonstration"]}
            atomic_json(output / "run-manifest.json", manifest)
            atomic_json(output / "source-inventory.json", inventory)
            atomic_json(output / "audit-plan.json", plan)
            self._write_summary(output, manifest)
            self._update(run_id, status=status, reports=sorted(reports), summary=summary, issues=all_issues,
                         progress={"message": "Verified audit complete." if status == "verified" else "Run completed with explicit unresolved items.", "completed": len(plan["tasks"]), "total": len(plan["tasks"])})
            self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
        except Exception as exc:
            self._update(run_id, status="cancelled" if cancel.is_set() else "failed", issues=[{"category": "processing_failure", "reason": str(exc)}], progress={"message": str(exc)})
            # Stack trace remains local; support export intentionally excludes it and evidence.
            (directory / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
            self.emit({"event": "run.failed", "run_id": run_id, "data": {"message": str(exc)}})
        finally:
            with self.lock:
                self.active.pop(run_id, None)

    def _write_summary(self, output, manifest):
        esc = html.escape
        report_links = "".join(f'<li><a href="{esc(Path(path).name, quote=True)}">{esc(Path(path).name)}</a></li>' for path in manifest["reports"])
        issue_rows = "".join(f'<tr><td>{esc(str(i.get("category", "")))}</td><td>{esc(str(i.get("sheet", "")))}</td><td>{esc(str(i.get("cell", "")))}</td><td>{esc(str(i.get("reason", "")))}</td></tr>' for i in manifest["issues"])
        page = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Get It Taxed audit result</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:48px auto;padding:24px;color:#16342c;background:#f6faf8}}h1{{font-size:36px}}.status{{font-weight:700;font-size:24px}}table{{border-collapse:collapse;width:100%;background:white}}td,th{{border:1px solid #d5e1dc;padding:12px;text-align:left}}pre{{white-space:pre-wrap}}</style>
<h1>Get It Taxed</h1><p class="status">{esc(manifest['status'].upper())}{' — SYNTHETIC DEMONSTRATION' if manifest['demonstration'] else ''}</p>
<p>Every report has a separate cell accountability file. Partial reports contain unresolved requirements and must be reviewed.</p><h2>Reports</h2><ul>{report_links}</ul>
<h2>Coverage</h2><pre>{esc(json.dumps(manifest['summary'], indent=2))}</pre><h2>Issues</h2><table><tr><th>Category</th><th>Worksheet</th><th>Cell</th><th>Evidence-backed reason</th></tr>{issue_rows}</table>
<p>Run {esc(manifest['run_id'])} · engine {esc(__version__)}</p><p><a href="run-manifest.json">Run manifest</a> · <a href="source-inventory.json">Source inventory</a> · <a href="audit-plan.json">Interpreted audit requirements</a></p></html>'''
        (output / "Audit Summary.html").write_text(page, encoding="utf-8")
        with (output / "Unresolved issues.csv").open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["category", "sheet", "cell", "task_id", "reason"], extrasaction="ignore")
            writer.writeheader()
            # Neutralize spreadsheet formula injection in diagnostic CSV cells.
            for issue in manifest["issues"]:
                writer.writerow({k: ("'"+str(v) if str(v).startswith(("=", "+", "-", "@")) else v) for k, v in issue.items()})

    def dispatch(self, method, params):
        if method == "hello":
            return {"name": "Get It Taxed", "version": __version__, "protocol": 1}
        if method == "settings.get":
            return {"settings": self.store.get()}
        if method == "settings.save":
            if self.active:
                raise ValueError("Finish or cancel the current audit before changing execution settings.")
            return {"settings": self.store.save(params["settings"])}
        if method in {"models.list", "models.test"}:
            gateway = ProviderGateway(self.store.get(), self.store.credentials)
            return gateway.list_models(params["profile"]) if method.endswith("list") else gateway.test(params["profile"])
        if method == "audit.start":
            return self.start(params)
        if method == "audit.cancel":
            return self.cancel(params["run_id"])
        if method == "audit.resume":
            return self.resume(params["run_id"])
        if method in {"audit.status", "run.details"}:
            record = self.record(params["run_id"])
            return {key: value for key, value in record.items() if key != "settings"}
        if method == "history.list":
            runs = [json.loads(path.read_text(encoding="utf-8")) for path in (self.data_dir / "runs").glob("*/run.json")]
            return {"runs": [{key: value for key, value in run.items() if key != "settings"} for run in sorted(runs, key=lambda x: x["created_at"], reverse=True)]}
        if method == "demo.start":
            from .demo import create_demo
            paths = create_demo(self.data_dir / "examples")
            return self.start({**paths, "demonstration": True})
        if method == "diagnostics.export":
            path = Path(params["output_path"]).resolve()
            if path.exists():
                raise ValueError("Choose a new diagnostic filename to avoid replacing another file.")
            path.parent.mkdir(parents=True, exist_ok=True)
            runs = self.dispatch("history.list", {})["runs"]
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("diagnostics.json", json.dumps({"engine_version": __version__, "created_at": now(),
                    "runs": [{k: run.get(k) for k in ("run_id", "status", "created_at", "engine_version")} for run in runs],
                    "privacy": "No source paths, records, template contents, prompts, credentials, or issue text included."}, indent=2))
            return {"output_path": str(path)}
        if method.startswith("updates."):
            updater = UpdateManager(self.data_dir, self.store.get(), active=lambda: bool(self.active))
            if method == "updates.check":
                return updater.check()
            if method == "updates.download":
                return updater.download()
            if method == "updates.inspect":
                return updater.inspect(params["package_path"])
            if method == "updates.install":
                return updater.install(params["package_path"])
            if method == "updates.rollback":
                return updater.rollback()
        raise ValueError("Unknown application operation.")

    def shutdown(self):
        with self.lock:
            threads = list(self.active.values())
            for cancel, _ in threads:
                cancel.set()
        for _, thread in threads:
            thread.join(timeout=10)


def serve(data_dir):
    import sys
    output_lock = threading.Lock()
    def emit(message):
        with output_lock:
            print(json.dumps(message, default=str, ensure_ascii=False, allow_nan=False), flush=True)
    application = Application(data_dir, emit)
    slow_requests = ThreadPoolExecutor(max_workers=2, thread_name_prefix="application-io")
    def respond(request):
        try:
            result = application.dispatch(request["method"], request.get("params", {}))
            emit({"id": request["id"], "ok": True, "result": result})
        except Exception as exc:
            emit({"id": request["id"], "ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}})
    try:
        for line in sys.stdin:
            request = {}
            try:
                if len(line) > 8 * 1024 * 1024:
                    raise ValueError("Request exceeds the IPC resource budget.")
                request = json.loads(line)
                if not isinstance(request, dict) or not isinstance(request.get("id"), str):
                    raise ValueError("Invalid application request.")
                if request["method"] in {"models.list", "models.test", "updates.check", "updates.download", "updates.inspect"}:
                    slow_requests.submit(respond, request)
                else:
                    respond(request)
            except Exception as exc:
                emit({"id": request.get("id") if isinstance(request, dict) else None, "ok": False,
                      "error": {"code": type(exc).__name__, "message": str(exc)}})
    finally:
        application.shutdown()
        slow_requests.shutdown(wait=False, cancel_futures=True)
