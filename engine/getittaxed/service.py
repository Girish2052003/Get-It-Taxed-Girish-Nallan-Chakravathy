"""Application run lifecycle, final accountability gate, and private JSON host."""
from __future__ import annotations

import copy
import hashlib
import html
import json
import multiprocessing as mp
import os
import queue
import re
import shutil
import stat
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import date, datetime, timezone
from multiprocessing.connection import wait
from pathlib import Path

from .paths import within_protected_path
from .run_records import read_run_record as _read_run_record
from . import __version__
from .config import SettingsStore, atomic_json, redact, unique_fields
from .contracts import PlanError, empty_table_result, fingerprint, validate_plan, query_is_tabular, query_output_offsets
from .workers import execute_task, verify_task
from .issue_export import issue_rows, write_issues
from .ledger import Ledger
from .planning import PlanningBudgetInsufficient, PlanningContractIncompatible, PlanningInterrupted, PlanningPaused, RequirementInventoryIncomplete, ScopeDeclarationsAmbiguous, TemplatePlanner, all_cells, attach_formula_dependencies, structural_plan_check
from .providers import ModelResponseIncomplete, ProviderBudgetExhausted, ProviderGateway, ProviderUnavailable
from .shared_budget import SharedBudget
from .scheduler import run_tasks
from .sources import SourceCompatibilityError, index_sources, verify_inventory_integrity
from .source_population_compatibility import SourcePopulationIncompatible, require_compatible_source_population
from .updates import UpdateManager, sha256_file
from .automatic_updates import Maintenance, maintenance_guard
from .workbooks import inspect_template, number_format_issues, precision_issues, validation_issues, write_report
from .execution import build_cell_input_policy, date_value, final_formula_issues
from .requirements import requirement_gate_issues, validate_requirement_mapping
from .relations import query_scope_bindings


def now():
    return datetime.now(timezone.utc).isoformat()


def _output_identity(output):
    observed = output.lstat()
    if not stat.S_ISDIR(observed.st_mode) or output.resolve(strict=True) != output:
        raise PlanError("The audit output destination was redirected.")
    return observed.st_dev, observed.st_ino


@contextmanager
def _atomic_output_text(path, encoding="utf-8"):
    with tempfile.TemporaryDirectory(prefix=".getittaxed-pending-", dir=path.parent) as directory:
        staging = Path(directory) / path.name
        with staging.open("w", encoding=encoding, newline="") as handle:
            yield handle
        os.replace(staging, path)


def _withheld_notice_process(record, result):
    """Refresh history labels without reading rejected inputs or following reports.

    Output folders may be network shares. All path checks and writes stay in a
    bounded child, including notices for an invocation that cannot start.
    """
    try:
        selection = Path(record["output_dir"])
        if not selection.is_absolute():
            raise PlanError("The retained output folder is not an absolute path.")
        output = selection.resolve(strict=True)
        if output != selection:
            # Recent historical runs could retain an initial spelling alias,
            # while their published report paths recorded the real directory.
            # Only that recorded parent can authorize an alias here; do not
            # open report files or adopt a newly redirected destination.
            reports = record["historical_reports"]
            if not reports or any(not Path(item["path"]).is_absolute()
                                  or Path(item["path"]).parent != output for item in reports):
                raise PlanError("The retained output alias differs from the recorded report directory.")

        def selection_identity():
            observed = selection.lstat()
            reparse = getattr(observed, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            if not stat.S_ISDIR(observed.st_mode) or reparse or selection.resolve(strict=True) != output:
                raise PlanError("The retained output folder was redirected.")
            return observed.st_dev, observed.st_ino

        identity = _output_identity(output)
        if selection_identity() != identity:
            raise PlanError("The retained output folder changed during its identity check.")
        paths = [record.get(key) for key in ("source_path", "template_path", "snapshot_path", "snapshot_source_path", "run_dir")]
        paths.append(record.get("source_capture", {}).get("path"))
        for value in filter(None, paths):
            path = Path(value)
            if not path.is_absolute():
                raise PlanError("A retained protected input path is invalid.")
            if within_protected_path(output, path):
                raise PlanError("The retained output folder overlaps protected audit inputs.")

        def recheck():
            if selection_identity() != identity or _output_identity(output) != identity:
                raise PlanError("The output folder changed while its history notice was being written.")

        status = "rechecking" if record["status"] == "queued" else record["status"]
        notice = {"run_id": record["run_id"], "status": status, "current_reports": [],
                  "historical_reports": record["historical_reports"]}
        recheck()
        with _atomic_output_text(output / "Report status.json") as handle:
            json.dump(notice, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            recheck()
        esc = html.escape
        items = "".join(f'<li>{esc(Path(item["path"]).name)} — {esc(item["reason"])}</li>'
                        for item in record["historical_reports"])
        page = ('<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width"><title>Get It Taxed report status</title>'
                '<style>body{font:16px system-ui;max-width:1000px;margin:48px auto;padding:24px}</style>'
                f'<h1>Get It Taxed</h1><h2>{esc(status.upper())}</h2>'
                '<p>No earlier report is currently accepted by this invocation.</p>'
                '<h2>Historical reports</h2><p>These files are retained for history and are not current accepted outputs. '
                'Their original contents and verification labels describe the earlier publication.</p>'
                f'<ul>{items}</ul><p>{esc(record.get("progress", {}).get("message", ""))}</p>'
                '<p><a href="Report status.json">Current and historical report status</a> · '
                '<a href="run-manifest.json">Previous publication manifest</a></p>'
                f'<p>Run {esc(record["run_id"])}</p></html>')
        recheck()
        with _atomic_output_text(output / "Audit Summary.html") as handle:
            handle.write(page)
            recheck()
        if record.get("retire_results") and output.name == "Details":
            from .guided_results import retire
            retire(output, recheck)
        result.send({"ok": True})
    except Exception as exc:
        result.send({"ok": False, "reason": str(exc)})
    finally:
        result.close()


def _read_input_commitment(path):
    if path.is_symlink():
        raise PlanError("The retained audit has an invalid input integrity commitment.")
    if not path.exists():
        return {}
    try:
        commitment = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise PlanError("The retained audit has an unreadable input integrity commitment.") from exc
    if not isinstance(commitment, dict) or any(
        not re.fullmatch(r"[a-f0-9]{64}", str(commitment.get(key)))
        for key in ("template_sha256", "inventory_file_sha256")
    ):
        raise PlanError("The retained audit has an invalid input integrity commitment.")
    return commitment


def _read_committed_inventory(path, expected_digest):
    if not path.is_file():
        raise PlanError("The retained source inventory is missing.")
    retained = path.read_bytes()
    if hashlib.sha256(retained).hexdigest() != expected_digest:
        raise PlanError("The retained source inventory failed the run's input integrity commitment.")
    try:
        inventory = json.loads(retained)
    except (ValueError, UnicodeError) as exc:
        raise PlanError("The retained source inventory is not readable JSON.") from exc
    if not isinstance(inventory, dict):
        raise PlanError("The retained source inventory is not a catalog object.")
    return inventory


def safe_name(value):
    name = re.sub(r"[^\w .-]", "_", str(value or "Audit"), flags=re.UNICODE).strip(" .")[:100]
    if not name or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *("COM"+str(i) for i in range(1,10)), *("LPT"+str(i) for i in range(1,10))}:
        name = "Audit_" + name
    return name


def _identity(value):
    return str(value).strip().casefold()


def _in_period(values, fields, scope, date_format=None):
    start, end = scope.get("period_start"), scope.get("period_end")
    if not start and not end:
        return True
    field = fields.get("date")
    if not field:
        return None
    value = values.get(field)
    try:
        observed = date_value(value, date_format)
    except (TypeError, ValueError):
        return None
    return (not start or observed >= date.fromisoformat(start)) and (not end or observed <= date.fromisoformat(end))


def _company_scope(base, company):
    """Apply company overrides without losing applicable global scope evidence."""
    scope = copy.deepcopy({**base, **company})
    scope.pop("companies", None)
    if company is base:
        return scope
    parent_meta, child_meta = base.get("metadata", {}), company.get("metadata", {})
    if not isinstance(parent_meta, dict) or not isinstance(child_meta, dict):
        raise PlanError("Invalid scope metadata.")
    metadata = copy.deepcopy({**parent_meta, **child_meta})
    # Company aliases belong to their named entity, not every child entity.
    if (company.get("company") and _identity(company["company"]) != _identity(base.get("company"))
            and "aliases" not in company):
        scope.pop("aliases", None)
    # [] means deferred discovery. It cannot broaden an explicit common list.
    if base.get("branches") and not company.get("branches"):
        scope["branches"] = copy.deepcopy(base["branches"])

    def references(meta, key):
        value = meta.get(key, [])
        if not isinstance(value, list):
            raise PlanError("Scope citations must be lists of original references.")
        return value

    if "requirement_refs" in parent_meta or "requirement_refs" in child_meta:
        refs = []
        for ref in [*references(parent_meta, "requirement_refs"), *references(child_meta, "requirement_refs")]:
            if ref not in refs:
                refs.append(copy.deepcopy(ref))
        metadata["requirement_refs"] = refs
    child_period = any(company.get(key) for key in ("period_start", "period_end")) or bool(child_meta.get("period_refs"))
    if not child_period:
        for key in ("period_start", "period_end"):
            if key in base:
                scope[key] = base[key]
    if "period_refs" in parent_meta or "period_refs" in child_meta:
        # A grounded company-specific period overrides the default period;
        # its citations must not be mixed with a contradictory global period.
        metadata["period_refs"] = copy.deepcopy(references(child_meta if child_period else parent_meta, "period_refs"))

    mappings, canonical_names = {}, {}
    for meta in (parent_meta, child_meta):
        aliases = meta.get("branch_aliases", {})
        if (not isinstance(aliases, dict) or any(not isinstance(key, str) or not key.strip()
                or not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values)
                for key, values in aliases.items())):
            raise PlanError("Branch aliases must map named branches to lists of names.")
        for canonical, values in aliases.items():
            name = canonical_names.setdefault(_identity(canonical), canonical)
            existing = mappings.setdefault(name, [])
            existing.extend(value for value in values if value not in existing)
    inverse = {}
    for canonical, values in mappings.items():
        for value in [canonical, *values]:
            identity = _identity(value)
            if identity in inverse and _identity(inverse[identity]) != _identity(canonical):
                raise PlanError("A branch alias identifies more than one branch across global and company scope.")
            inverse[identity] = canonical
    if scope.get("branches"):
        active = {_identity(inverse.get(_identity(value), value)) for value in scope["branches"]}
        mappings = {name: values for name, values in mappings.items() if _identity(name) in active}
    if "branch_aliases" in parent_meta or "branch_aliases" in child_meta:
        metadata["branch_aliases"] = mappings
    if "metadata" in base or "metadata" in company:
        scope["metadata"] = metadata
    return scope


def discover_scopes(plan, inventory, issues=None, *, context=None):
    base = plan["scope"]
    companies = base.get("companies") or [base]
    if not isinstance(companies, list) or not all(isinstance(value, dict) for value in companies):
        raise PlanError("Company scope definitions must be a list of scope objects.")
    expanded = []
    company_identities = set()
    reported = set()
    tables = {t["id"]: t for t in inventory["tables"]}
    queries = []
    seen_queries = set()
    def report_scope_issue(issue):
        if issues is None:
            raise PlanError(issue["reason"])
        issues.append(issue)

    for task in plan["tasks"]:
        if task["kind"] not in {"aggregate", "table", "lookup"}:
            continue
        operation = task["operation"]
        try:
            from .relations import _check_detail_rules, compile_query, query_scope_inputs
            _check_detail_rules(compile_query(operation, inventory),
                                {**(context or {}), "inventory": inventory}, task.get("requirement_refs", []))
            inputs = query_scope_inputs(operation, inventory)
        except (ValueError, KeyError) as exc:
            report_scope_issue({"category": "scope_ambiguous", "task_id": task["id"], "reason": str(exc)})
            continue
        for item in inputs:
            query = {"table_id": item["table"]["id"], "scope_fields": item["scope_fields"],
                     "date_format": item.get("date_format", operation.get("date_format")),
                     "scope_values": item.get("scope_values", {})}
            for name in ("fields", "context_fields", "detail_key", "header"):
                if name in item:
                    query[name] = item[name]
            ident = fingerprint(query)
            if ident not in seen_queries:
                queries.append(query)
                seen_queries.add(ident)
    def scoped_value(record, operation, dimension):
        field = operation.get("scope_fields", {}).get(dimension)
        return record["values"].get(field) if field else operation.get("scope_values", {}).get(dimension)
    def scope_records(operation, scope):
        constants = operation.get("scope_values", {})
        # A validated empty export can still identify its producer and branch.
        # Constant metadata never needs a subtotal row to establish that scope.
        if constants.get("company") and constants.get("branch") and (constants.get("date") or not (scope.get("period_start") or scope.get("period_end"))):
            yield {"row":None,"values":{},"evidence":{"scope_metadata":True}}
            return
        from .relations import _source_population
        table = tables[operation["table_id"]]
        mapping = operation.get("fields") or {field: field for field in table["columns"]}
        try:
            _, body, _, _, _ = _source_population(table, mapping, operation.get("detail_key"),
                                                  operation.get("context_fields"), header=operation.get("header"))
        except (ValueError, KeyError) as exc:
            identity = ("population", fingerprint(operation))
            if identity not in reported:
                reported.add(identity)
                report_scope_issue({"category": "scope_ambiguous", "table_id": table["id"],
                                    "reason": "The complete source population could not establish its scopes: " + str(exc)})
            return
        yield from body
    def applicable(record, operation, scope):
        if operation.get("scope_values", {}).get("date", {}).get("mode") == "validity":
            # A reference schedule can price an observed transaction. It cannot
            # establish a reporting company or branch in the absence of one.
            return False
        if operation.get("scope_values", {}).get("date"):
            from .relations import metadata_period_matches
            try:
                verdict = metadata_period_matches(operation["scope_values"]["date"], scope)
            except ValueError:
                verdict = None
            if verdict is True and operation.get("scope_fields", {}).get("date"):
                verdict = _in_period(record["values"], operation["scope_fields"], scope, operation.get("date_format"))
        else:
            verdict = _in_period(record["values"], operation.get("scope_fields", {}), scope, operation.get("date_format"))
        identity = (operation["table_id"], record.get("row"), operation.get("scope_fields", {}).get("date"))
        if verdict is None and issues is not None and identity not in reported:
            reported.add(identity)
            issues.append({"category": "scope_ambiguous", "table_id": operation["table_id"], "row": record.get("row"),
                           "reason": f"The sample-period membership of source row {record.get('row')} cannot be established from the mapped date field {identity[2]!r}. The row was not silently classified as outside scope."})
        if verdict is not True:
            return False
        unavailable = record["evidence"].get("unavailable_fields", {})
        for dimension, field in operation.get("scope_fields", {}).items():
            if dimension == "date":
                continue  # Period applicability already handled date uncertainty.
            identity = ("source", operation["table_id"], record["row"], dimension, field)
            value = record["values"].get(field)
            missing = value is None or isinstance(value, str) and not value.strip()
            if (field in unavailable or missing) and identity not in reported:
                reported.add(identity)
                detail = unavailable.get(field, {}).get("detail", "The declared source scope field is blank")
                report_scope_issue({"category": "scope_ambiguous", "table_id": operation["table_id"],
                                    "row": record["row"], "dimension": dimension, "field": field,
                                    "reason": f"The source cannot establish {dimension} for row {record['row']}: " + detail})
        return True
    for company in companies:
        scope = _company_scope(base, company)
        validate_plan({**plan, "scope": scope})
        if scope.get("company"):
            aliases = {_identity(value) for value in [scope["company"], *scope.get("aliases", [])]}
            if company_identities & aliases:
                raise PlanError("Company definitions contain overlapping identities or aliases; the intended scope is ambiguous.")
            company_identities.update(aliases)
        # A supplied explicit company scope is never broadened based on discovered names.
        company_names = [scope.get("company")]
        if not scope.get("company"):
            found = {}
            for operation in queries:
                field = operation.get("scope_fields", {}).get("company") or operation.get("scope_values", {}).get("company")
                if field and operation.get("table_id") in tables:
                    for record in scope_records(operation, scope):
                        if applicable(record, operation, scope) and scoped_value(record, operation, "company") not in (None, ""):
                            value = str(scoped_value(record, operation, "company")).strip()
                            if value:
                                found.setdefault(_identity(value), value)
            if found:
                company_names = [found[key] for key in sorted(found)]
        for company_name in company_names:
            current = {**scope, "company": company_name}
            branches = list(current.get("branches") or [])
            alias_map = current.get("metadata", {}).get("branch_aliases", {})
            if not isinstance(alias_map, dict) or any(not isinstance(vals, list) or not all(isinstance(v, str) for v in vals) for vals in alias_map.values()):
                raise PlanError("Branch aliases must map branch names to lists of names.")
            inverse = {}
            for canonical, aliases in alias_map.items():
                for alias in [canonical, *aliases]:
                    normalized = _identity(alias)
                    if normalized in inverse and _identity(inverse[normalized]) != _identity(canonical):
                        raise PlanError("A branch alias identifies more than one branch.")
                    inverse[normalized] = canonical
            if not branches:
                found = {}
                allowed = {_identity(v) for v in [company_name, *current.get("aliases", [])] if v}
                for operation in queries:
                    fields = operation.get("scope_fields", {})
                    field = fields.get("branch") or operation.get("scope_values", {}).get("branch")
                    if not field or operation.get("table_id") not in tables:
                        continue
                    for record in scope_records(operation, current):
                        company_value = scoped_value(record, operation, "company")
                        company_field = fields.get("company")
                        company_unknown = (company_value is None
                            or isinstance(company_value, str) and not company_value.strip()
                            or company_field in record["evidence"].get("unavailable_fields", {}))
                        # A known different company establishes exclusion. A
                        # missing/unavailable identity must reach the period
                        # and scope checks before it can be left undiscovered.
                        if allowed and not company_unknown and _identity(company_value) not in allowed:
                            continue
                        if not applicable(record, operation, current):
                            continue
                        if allowed and company_unknown:
                            continue
                        if scoped_value(record, operation, "branch") not in (None, ""):
                            raw = str(scoped_value(record, operation, "branch")).strip()
                            value = inverse.get(_identity(raw), raw)
                            if value:
                                found.setdefault(_identity(value), value)
                branches = [found[key] for key in sorted(found)]
            else:
                branches = list({_identity(inverse.get(_identity(v), v)): inverse.get(_identity(v), v) for v in branches}.values())
            for branch in branches or [None]:
                aliases = alias_map.get(branch, [])
                expanded.append({**current, "branches": [branch] if branch else [], "branch": branch, "branch_aliases": aliases})
    return expanded


def final_accountability(plan, template, outcome, *, provisional_task=None):
    """Publish only owned, compatible receipts; quarantine failures and descendants."""
    from openpyxl.utils.cell import range_boundaries
    from .contracts import valid_partial_result

    def publication_copy(result):
        # The gate edits writes and exposes some nested values in its return
        # objects. Keep those independent. Physical source lineage can contain
        # millions of records and is read-only throughout publication.
        if not isinstance(result, dict) or "evidence" not in result:
            return copy.deepcopy(result)
        copied = copy.deepcopy({k: v for k, v in result.items() if k != "evidence"})
        copied["evidence"] = result["evidence"]
        return copied

    originals = all_cells(template)
    results = {identity: publication_copy(r) for identity, r in outcome["results"].items()}
    issues = copy.deepcopy(outcome["issues"])
    partial_ids = set()
    for identity, raw in outcome.get("partial_results", {}).items():
        receipt = publication_copy(raw)
        if identity in results or not valid_partial_result(receipt):
            results.pop(identity, None)
            issues.append({"task_id": identity, "category": "verification_failed",
                           "reason": "A partial output receipt is malformed or conflicts with a fully verified result."})
        else:
            results[identity] = receipt
            partial_ids.add(identity)
    tasks = {task["id"]: task for task in plan["tasks"]}
    # Worker completion order is not a report change. Keep the plan's task
    # order while retaining every task's own output-row and cell sequence.
    # Unknown result identities still fail instead of being silently dropped.
    task_order = {identity: index for index, identity in enumerate(tasks)}
    results = dict(sorted(results.items(), key=lambda item: task_order[item[0]]))
    classifications = {(c["sheet"], c["cell"]): c for c in plan["cells"]}
    bad, owners = set(), {}
    effective_tasks = {task["id"]: results.get(task["id"], {}).get("effective_task", task) for task in plan["tasks"]}
    effective_cells = [({**cell, "kind": "output"} if cell["kind"] == "unresolved"
                        and cell.get("task_id") in results and results[cell["task_id"]].get("repair_receipt")
                        and effective_tasks[cell["task_id"]]["kind"] != "unresolved" else cell) for cell in plan["cells"]]
    effective_plan = {**plan, "tasks": list(effective_tasks.values()), "cells": effective_cells}
    issues.extend(requirement_gate_issues(effective_plan, template))
    # A bad planner classification cannot erase an independently inventoried
    # output. Keep the missing requirement visible in the cell ledger and clear
    # its historical value even if the planner called it an intentional blank.
    from .requirements import task_satisfies_requirement, validate_requirement_manifest
    required_targets = set()
    try:
        validate_requirement_manifest(plan.get("requirement_manifest"), template)
    except (ValueError, KeyError, TypeError):
        pass
    else:
        for req in plan["requirement_manifest"]["requirements"]:
            key = req["sheet"], req["target"]
            required_targets.add(key)
            entry = classifications.get(key, {})
            owner = effective_tasks.get(entry.get("task_id"))
            if entry.get("kind") in {"static", "blank", None} or not task_satisfies_requirement(owner, req):
                if entry.get("task_id") in results:
                    bad.add(entry["task_id"])
                    issues.append({"task_id": entry["task_id"], "category": "requirement_mismatch",
                                   "reason": "The computed receipt does not satisfy its independently inventoried requirement."})
                classifications[key] = {"sheet": key[0], "cell": key[1], "kind": "unresolved",
                                        **({"task_id": entry["task_id"]} if entry.get("task_id") else {}),
                                        "reason": "The independent requirement inventory requests " + req["metric"] + "; its planned owner or original citations are missing or inconsistent."}

    def reject(task_id, category, reason, **location):
        bad.add(task_id)
        issues.append({"task_id": task_id, "category": category, "reason": reason, **location})

    def effective_kind(task_id):
        result = results[task_id]
        return result.get("effective_task", tasks[task_id])["kind"]

    def tabular(task_id):
        return query_is_tabular(results[task_id].get("effective_task", tasks[task_id])["operation"])

    def table_contains(task_id, key):
        effective = effective_tasks[task_id]
        ac, ar, _, _ = range_boundaries(effective["target"])
        wc, wr, _, _ = range_boundaries(key[1])
        return (key[0] == effective["sheet"] and wr >= ar
                and wc - ac in query_output_offsets(effective["operation"]))

    partial_unknowns = {}
    def evidence_ref(task_id):
        return ("tasks.partial_results." if task_id in partial_ids else "tasks.results.") + task_id + ".evidence"

    for task_id, result in results.items():
        task = tasks[task_id]
        kind = effective_kind(task_id)
        unknown_writes = []
        if task_id in partial_ids:
            if kind != "table" or effective_tasks[task_id]["operation"].get("partial_output_contract") != 1:
                reject(task_id, "verification_failed", "A partial receipt needs its captured final table projection contract.")
            for unknown in result["unresolved_cells"]:
                key = (unknown["sheet"], unknown["cell"])
                partial_unknowns[key] = {**unknown, "task_id": task_id}
                formula = originals.get(key, {}).get("formula")
                unknown_writes.append({"sheet": key[0], "cell": key[1], "kind": "formula" if formula else "value",
                                       "value": formula or None})
        for write in [*result.get("writes", []), *unknown_writes]:
            key = (write["sheet"], write["cell"])
            if key in owners and owners[key] != task_id:
                reject(task_id, "output_conflict", f"Another task owns the same output {key[0]}!{key[1]}.")
                reject(owners[key], "output_conflict", f"Another task owns the same output {key[0]}!{key[1]}.")
            owners[key] = task_id
            classification = classifications.get(key)
            operation = effective_tasks[task_id]["operation"]
            if (kind == "table" and ("invoice_margin" in operation or "observed_scheme_listing" in operation
                    or "sales_return_report" in operation or "observed_comparison" in operation)
                    and table_contains(task_id, key) and write.get("kind") == "value"
                    and classification and classification["kind"] == "blank" and not classification.get("task_id")
                    and key in originals and originals[key].get("value") is None
                    and not originals[key].get("formula")):
                # Claim only concrete, verified writes beneath the cited output
                # headings. Unused styled positions and spacers remain blank.
                classifications[key] = classification = {**classification, "kind": "output", "task_id": task_id,
                    "reason": "Verified report detail under its current cited heading."}
            first = result["writes"][0] if result.get("writes") else {}
            spill = (kind == "expression" and task["operation"].get("excel_formula")
                     and write.get("spill_anchor") == task["target"] and key[0] == task["sheet"]
                     and first.get("kind") == "formula" and first.get("cell") == task["target"]
                     and first.get("sheet") == task["sheet"] and first.get("value") == task["operation"]["excel_formula"])
            if (spill and classification and classification["kind"] == "blank" and not classification.get("task_id")
                    and originals.get(key, {}).get("value") is None):
                classifications[key] = classification = {**classification, "kind":"output", "task_id":task_id,
                                                         "reason":"Dynamic array follower."}
            repaired_unresolved = (classification and classification["kind"] == "unresolved"
                                   and classification.get("task_id") == task_id and result.get("repair_receipt"))
            if classification and (classification.get("task_id") != task_id or
                                   classification["kind"] not in {"output", "formula", "observation"} and not repaired_unresolved):
                reject(task_id, "output_ownership", f"Write to {key[0]}!{key[1]} conflicts with its declared cell purpose or owner.")
            if not spill and not tabular(task_id) and key != (task["sheet"], task["target"]):
                reject(task_id, "output_ownership", "A scalar task attempted to write outside its declared target.")
            if not spill and classification is None and (not tabular(task_id) or key in originals):
                reject(task_id, "output_ownership", f"No explicit owner authorizes {key[0]}!{key[1]}.")
            if tabular(task_id):
                if not table_contains(task_id, key):
                    reject(task_id, "output_ownership", "A table write lies outside its declared columns and data origin.")
            if originals.get(key, {}).get("formula") and write["kind"] != "formula":
                reject(task_id, "formula_integrity", f"An output would replace the formula at {key[0]}!{key[1]}.")

    # An explicitly owned prior output cannot survive an empty/shorter result.
    # Clearing is restricted to that table's declared data cells and appears in
    # the accountability artifact just like a populated value.
    cleared = set()
    for key, cell in classifications.items():
        task_id = cell.get("task_id")
        if task_id not in results or task_id in bad or not tabular(task_id) or key in owners:
            continue
        if cell["kind"] != "output" or originals.get(key, {}).get("formula"):
            continue
        if not table_contains(task_id, key):
            reject(task_id, "output_ownership", "A stale-output classification lies outside the table's declared columns and data origin.")
            continue
        result = results[task_id]
        if not result.get("writes") and not empty_table_result(result) and task_id not in partial_ids:
            reject(task_id, "verification_failed", "A table without writes lacks an independently verified empty-result receipt.")
            continue
        # A preformatted row beyond the verified population contains no stale
        # value to clear. Preserve it without counting it as a verified result.
        if (cell.get("prepared_table_tail") is True and key not in required_targets
                and originals.get(key, {}).get("kind") == "blank" and originals[key].get("value") is None):
            classifications[key] = {"sheet": key[0], "cell": key[1], "kind": "blank",
                                    "reason": "No source row needed this prepared position."}
            continue
        result["writes"].append({"sheet": key[0], "cell": key[1], "kind": "value", "value": None})
        owners[key] = task_id
        cleared.add(key)

    def remove_bad():
        changed = True
        while changed:
            changed = False
            for task_id, task in tasks.items():
                effective = results.get(task_id, {}).get("effective_task", task)
                if task_id in results and task_id not in bad and set(effective["depends_on"]) & bad:
                    reject(task_id, "dependency_blocked", "A required upstream result failed the final output gate.")
                    changed = True
        for task_id in bad:
            results.pop(task_id, None)

    for task_id, result in results.items():
        precision = result.get("evidence", {}).get("exact_decimal_text")
        if precision and provisional_task is None:
            issues.append({"sheet": tasks[task_id]["sheet"], "category": "exact_decimal_text",
                           "reason": precision["notice"], "cells": [item["cell"] for item in precision["cells"]]})
        for issue in precision_issues(result.get("writes", [])):
            reject(task_id, issue["category"], issue["reason"],
                   **{k: value for k, value in issue.items() if k not in {"category", "reason", "task_id"}})
    proposed_writes = [write for result in results.values() for write in result.get("writes", [])]
    for issue in number_format_issues(template, proposed_writes):
        owner = owners[(issue["sheet"], issue["cell"])]
        reject(owner, issue["category"], issue["reason"],
               **{k: value for k, value in issue.items() if k not in {"category", "reason", "task_id"}})
    remove_bad()
    if any(sheet.get("data_validations") for sheet in template["sheets"]):
        proposed = [write for result in results.values() for write in result.get("writes", [])]
        # An explicitly unavailable projection is not a claimed dropdown
        # selection. Validate the real cleared state, while allowing only
        # those exact unknown cells to remain unresolved.
        for key, unknown in partial_unknowns.items():
            if unknown["task_id"] in results:
                formula = originals.get(key, {}).get("formula")
                proposed.append({"sheet": key[0], "cell": key[1], "kind": "formula" if formula else "value",
                                 "value": formula or None})
        final_owners = {(write["sheet"], write["cell"]): identity for identity, result in results.items()
                        for write in result.get("writes", [])}
        for issue in validation_issues(template["path"], proposed):
            key = (issue["sheet"], issue["cell"])
            unknown = partial_unknowns.get(key)
            if unknown and unknown["task_id"] in results:
                if not issue.get("blank_cells"):
                    continue
                left, top, right, bottom = range_boundaries(issue["range"])
                unknown_blanks = 0
                for position, item in partial_unknowns.items():
                    column, row, _, _ = range_boundaries(position[1])
                    if (item["task_id"] in results and position[0] == key[0] and not originals.get(position, {}).get("formula")
                            and left <= column <= right and top <= row <= bottom):
                        unknown_blanks += 1
                if issue["blank_cells"] == unknown_blanks:
                    continue
            owner = final_owners.get((issue["sheet"], issue["cell"]))
            planned_owner = classifications.get((issue["sheet"], issue["cell"]), {}).get("task_id")
            if provisional_task and planned_owner and planned_owner != provisional_task and planned_owner not in results:
                # This is a pending output, not a preserved selection. Its owner
                # will validate the populated value in its own bounded attempt.
                continue
            if owner is None and planned_owner:
                # A failed output remains that task's issue. It cannot turn into
                # an invalid preserved input that poisons independent receipts.
                issues.append({**issue,"task_id":planned_owner})
                continue
            details = {key: value for key, value in issue.items() if key not in {"category", "reason", "task_id"}}
            if owner is not None:
                reject(owner, issue["category"], issue["reason"], **details)
            else:
                issues.append(issue)
                # An invalid preserved input can steer the whole interpreted
                # scope. Without a verified owner, no result may silently
                # assume that this contradictory template selection is valid.
                for identity in results:
                    reject(identity, "template_validation",
                           "A preserved template selection requires resolution before its audit results can be accepted: " + issue["reason"], **details)
        remove_bad()
    formula_tasks = [results.get(task["id"], {}).get("effective_task", task) for task in plan["tasks"]]
    input_policy = build_cell_input_policy({**plan, "tasks": formula_tasks}, template)
    for issue in final_formula_issues(template["path"], results, plan["tasks"], cell_policy=input_policy):
        reject(issue["task_id"], issue["category"], issue["reason"],
               **{k: issue[k] for k in ("sheet", "cell") if k in issue})
    remove_bad()
    writes, occupied = [], {}
    for task_id, result in results.items():
        for write in result.get("writes", []):
            occupied[(write["sheet"], write["cell"])] = task_id
            writes.append(write)
    partial_unknowns = {key: value for key, value in partial_unknowns.items() if value["task_id"] in results}
    for key in partial_unknowns:
        formula = originals.get(key, {}).get("formula")
        writes.append({"sheet": key[0], "cell": key[1], "kind": "formula" if formula else "value", "value": formula or None})
    # Unowned warnings belong to the workbook or a specific source cell.
    # A missing task ID is never a common identity for unrelated instructions.
    issue_by_task = {i["task_id"]: i for i in issues if i.get("task_id") in tasks}
    failure_evidence_refs = {issue.get("task_id"): (index, issue) for index, issue in enumerate(outcome["issues"])
                             if issue.get("task_id") in tasks and issue.get("evidence")}
    # A rejected repair can supply a new terminal reason but no new measured
    # evidence. Keep the two attempts distinct. Index once for large tables.
    prior_precision = {}
    for identity, (_, failure) in failure_evidence_refs.items():
        attempt = failure.get("evidence_attempt")
        latest = outcome.get("attempts", {}).get(identity)
        if (failure.get("category") != "repair_failed" or type(attempt) is not int
                or type(latest) is not int or not 1 <= attempt < latest
                or not isinstance(failure["evidence"], dict)):
            continue
        checks = failure["evidence"].get("publication_checks")
        for check in checks if isinstance(checks, list) else ():
            if (isinstance(check, dict) and check.get("category") == "excel_precision"
                    and check.get("precision_code") == "significant_digits"
                    and isinstance(check.get("sheet"), str) and isinstance(check.get("cell"), str)):
                prior_precision[identity, check["sheet"], check["cell"]] = attempt
    entries = []
    def unresolved_projection_entry(key, classification=None):
        unknown = partial_unknowns[key]
        identity = unknown["task_id"]
        entry = {**(classification or {"sheet": key[0], "cell": key[1], "kind": "output"}),
            "status": "unresolved", "task_id": identity, "reason": unknown["reason"],
            "category": unknown["category"], "requested_expression": unknown["requested_expression"],
            "required_fields": unknown["required_fields"], "row_identity": unknown.get("row_identity"),
            "partial_output_contract": 1, "evidence_ref": evidence_ref(identity)}
        issues.append({key: value for key, value in entry.items() if key in
            {"task_id", "sheet", "cell", "reason", "category", "partial_output_contract"}})
        return entry
    for cell in classifications.values():
        key, kind = (cell["sheet"], cell["cell"]), cell["kind"]
        entry = dict(cell)
        if key in partial_unknowns:
            entry = unresolved_projection_entry(key, entry)
        elif key in occupied:
            identity = occupied[key]
            result = results[identity]
            is_empty = tabular(identity) and result.get("outcome") == "no_matching_records"
            entry.update({"status": "no_matching_records" if is_empty else "verified", "task_id": identity,
                          "evidence_ref": evidence_ref(identity)})
            if key in cleared:
                entry["reason"] = "The complete verified table population has no record at this owned output position; the prior cell value was cleared."
            if kind == "unresolved":
                entry["kind"] = "output"
        elif kind in {"static", "blank"}:
            entry["status"] = "preserved" if kind == "static" else "intentionally_blank"
        else:
            entry["status"] = "unresolved"
            owner = effective_tasks.get(cell.get("task_id"))
            outside_table = (owner and query_is_tabular(owner["operation"])
                             and not table_contains(cell["task_id"], key)
                             and key not in required_targets)
            if outside_table:
                # An incorrect classification cannot authorize changing a spacer
                # or a neighboring table's cell. Keep the unresolved claim in
                # the ledger while preserving the original cell contents.
                entry["reason"] = "This cell is outside its assigned table's declared output columns; its original contents were preserved."
            elif originals.get(key, {}).get("formula"):
                # Preserve the user's formula, but never display its historical
                # cached number as the value of an unresolved current audit.
                writes.append({"sheet": key[0], "cell": key[1], "kind": "formula", "value": originals[key]["formula"]})
            elif key in required_targets or cell.get("task_id") in tasks or not cell.get("classification_unknown"):
                # The template can contain last year's figures. An unresolved
                # current output must never display those figures as evidence.
                writes.append({"sheet": key[0], "cell": key[1], "kind": "value", "value": None})
            issue = issue_by_task.get(cell.get("task_id"))
            if not outside_table:
                entry["reason"] = issue["reason"] if issue else cell.get("reason", "Requested cell has no verified result.")
            if cell.get("task_id") in failure_evidence_refs:
                index, failure = failure_evidence_refs[cell["task_id"]]
                entry["evidence_ref"] = f"tasks.issues[{index}].evidence"
                entry["evidence_attempt"] = failure.get("evidence_attempt")
                earlier = prior_precision.get((cell["task_id"], *key))
                if earlier and not outside_table and issue and issue["category"] == "repair_failed":
                    entry["reason"] = (f"Attempt {earlier} produced more than 15 significant digits. "
                                       "Excel cannot keep that value exact. Check the source and specify a "
                                       "rounding method and places only if allowed. Later repair failed. "
                                       + entry["reason"])
            issues.append({"category": issue.get("category", "unresolved") if issue else "unresolved",
                           "sheet": cell["sheet"], "cell": cell["cell"], "reason": entry["reason"], "task_id": cell.get("task_id")})
        entries.append(entry)
    seen = {(c["sheet"], c["cell"]) for c in entries}
    for key, task_id in occupied.items():
        if key not in seen:
            entries.append({"sheet": key[0], "cell": key[1], "kind": "output", "status": "verified", "task_id": task_id,
                            "reason": "Dynamically generated table output" if tabular(task_id) else "Dynamic array follower.",
                            "evidence_ref": evidence_ref(task_id)})
    for key in partial_unknowns:
        if key not in seen:
            entries.append(unresolved_projection_entry(key))
    inventory_issues = [*plan.get("issues", []), *plan.get("requirement_manifest", {}).get("issues", [])]
    if provisional_task is None and any(issue.get("category") in {
            "inventory_page_unresolved", "requirement_inventory_incomplete"} for issue in inventory_issues):
        # A failed discovery pass can hide a global company, period or selection
        # rule. Keep internally checked candidates, but they cannot authorize
        # any intended financial output until discovery is complete. This is a
        # publication hold, not a failed task or another semantic repair.
        reason = ("Requirement discovery is incomplete; unreviewed template instructions may control the entire audit. "
                  "Retained calculations are provisional and cannot be accepted as intended financial outputs.")
        issues.append({"category": "inventory_publication_blocked", "reason": reason,
                       "publication_only": True})
        for entry in entries:
            if entry["status"] in {"verified", "no_matching_records"}:
                entry.update(status="unresolved", candidate_status="provisional", reason=reason)
        withheld = []
        for write in writes:
            original = originals.get((write["sheet"], write["cell"]), {})
            withheld.append({"sheet": write["sheet"], "cell": write["cell"],
                             "kind": "formula" if original.get("formula") else "value",
                             "value": original.get("formula") or None})
        writes = withheld
    summary = {"accounted_cells": len(entries), "verified_cells": sum(c["status"] == "verified" for c in entries),
               "unresolved_cells": sum(c["status"] == "unresolved" for c in entries),
               "preserved_cells": sum(c["status"] in {"preserved", "intentionally_blank"} for c in entries),
               "required_cells": sum(c["kind"] in {"output", "formula", "observation", "unresolved"} for c in entries),
               "no_matching_cells": sum(c["status"] == "no_matching_records" for c in entries)}
    return entries, writes, issues, summary


def _network_policy(original, current):
    levels = {"offline": 0, "local": 1, "online": 2}
    mode = min((original.get("network_mode", "offline"), current.get("network_mode", "offline")), key=lambda v: levels.get(v, 0))
    return {"network_mode": mode, "allow_remote_ai": all(item.get("allow_remote_ai") is True
                                                         for item in (original, current))}


def _run_process(data_dir, run_id, cancel, events, revision_key=None):
    """Killable boundary covering parsing, model I/O, execution and report writing."""
    parent = mp.parent_process()
    if parent is not None:
        def watch_parent():
            wait([parent.sentinel])
            os._exit(3)
        threading.Thread(target=watch_parent, daemon=True).start()
    app = Application(data_dir, emit=events.put, recover=False)
    if revision_key is not None:
        app._revision_key = revision_key
    app._run(run_id, cancel)


_production_worker = _run_process


class Application:
    def __init__(self, data_dir, emit=None, *, recover=True):
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.desktop_state = {"pages": [], "current_page": "", "navigation_locked": True}
        self.control_pipe = None
        self.chat_bridge = self.chat_policy = None
        from .control_extensions import ControlExtensions
        self.control_extensions = ControlExtensions(self)
        self.fresh_install = not (self.data_dir / "settings.json").exists() and not (self.data_dir / "intelligence").exists()
        self.store = SettingsStore(self.data_dir)
        self.maintenance = Maintenance(self.data_dir)
        self.emit = emit or (lambda value: None)
        # Only this application session can authenticate its planning fragments.
        self._revision_key = os.urandom(32)
        self.active = {}
        self.supervisors = set()
        self.supervisor_failures = {}
        self.reconfiguring = None
        self.lock = threading.RLock()
        self.state_lock = threading.RLock()
        self.ledger = Ledger(self.data_dir / "audit.db")
        from .local_models import LocalModelManager
        self.local_models = LocalModelManager(self.data_dir, self.store.get, emit=self.emit,
                                               settings_saver=self.store.save, ownership_factory=lambda: self._foreground("maintenance"))
        from .model_catalog import ModelCatalog
        self.model_catalog = ModelCatalog(self.data_dir, lambda: ProviderGateway(self.store.get(), self.store.credentials))
        self.intelligence_busy = False
        self.workspace_cancel = None
        self.report_reviews = None
        self.ml_provisioner = None
        self.alia = None
        self.foreground_leases = {}
        self.intelligence_error = None
        try:
            from .intelligence import IntelligenceService
            self.intelligence = IntelligenceService(self.data_dir, event=self.emit)
        except Exception as exc:
            # Optional learning storage/dependencies cannot remove the user's
            # existing audit workflow. The Learning page reports the real cause.
            self.intelligence = None
            self.intelligence_error = str(exc)
        from .audit_memory import MemoryStore
        self.memory = MemoryStore(self.data_dir, intelligence=self.intelligence)
        if recover:
            from .audit_history import recover_history
            recover_history(self)
        for path in (self.data_dir / "runs").glob("*/run.json") if recover else ():
            record = _read_run_record(path)
            if record.get("status") in {"queued", "indexing", "planning", "running"} or (record.get("invocation_started_at") and record.get("status") != "verified"):
                if record.get("invocation_started_at"):
                    spent = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(record["invocation_started_at"])).total_seconds())
                    record["elapsed_seconds"] = float(record.get("elapsed_seconds", 0)) + min(spent, float(record.get("invocation_budget_seconds", spent)))
                    record["invocation_started_at"] = None
                record["status"] = "interrupted"
                record["progress"] = {"message": "Previous execution stopped. Resume uses saved evidence and remaining repair budgets."}
                atomic_json(path, record)
            journal_path = path.parent / "configuration-switch.json"
            if journal_path.exists():
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
                if journal.get("state") != "committed":
                    # Credential and configuration files cannot commit in one
                    # filesystem transaction. Never guess which secret survived
                    # a crash. A new explicit apply validates the desired state.
                    record.update(status="waiting", configuration_update_pending=True,
                                  progress={"message": "A model switch was interrupted. Reapply the desired model settings before resuming; completed work and budgets are retained."})
                    atomic_json(path, record)

    def _alia_controller(self):
        with self.lock:
            if self.intelligence is None:
                raise ValueError("Persistent learning is unavailable; the audit core remains available.")
            if self.alia is None:
                from .intelligence.alia.lifecycle import RuntimeController
                self.alia = RuntimeController(self.data_dir, self.intelligence, self.store.get,
                    active_audit=lambda: bool(self.active or self.reconfiguring or self.intelligence_busy
                        or self.local_models.is_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy)),
                    fresh_install=self.fresh_install)
            return self.alia

    def _foreground(self, kind="maintenance"):
        if self.intelligence is not None:
            return self._alia_controller().foreground(kind)
        # A damaged optional learning database must not disable audits. The
        # process-level resource barrier is independent of that database.
        from .intelligence.alia.lifecycle import Coordination
        return Coordination(self.data_dir).foreground(kind)

    def _update_controller(self):
        if self.intelligence is not None:
            return self._alia_controller()
        # Update coordination must remain available when the optional learning
        # database is damaged. Its process locks and authenticated IPC are independent.
        with self.lock:
            if self.alia is None:
                from .intelligence.alia.lifecycle import RuntimeController
                self.alia = RuntimeController(self.data_dir, None, self.store.get)
            return self.alia

    def _run_path(self, run_id):
        if not re.fullmatch(r"[a-f0-9]{32}", run_id or ""):
            raise ValueError("Invalid run identifier.")
        return self.data_dir / "runs" / run_id

    def record(self, run_id):
        # Serialize this application's updates. The spawned audit worker has
        # its own lock, so reads also tolerate its brief Windows replacements.
        with self.state_lock:
            return _read_run_record(self._run_path(run_id) / "run.json")

    def _update(self, run_id, **changes):
        with self.state_lock:
            path = self._run_path(run_id) / "run.json"
            record = _read_run_record(path)
            record.update(changes)
            record["updated_at"] = now()
            atomic_json(path, record)
            return record

    def _progress(self, run_id, data):
        self._update(run_id, progress=data)
        self.emit({"event": "progress", "run_id": run_id, "data": data})

    def _capture_learning(self):
        try:
            if self.intelligence is None:
                raise ValueError(self.intelligence_error or "Learning is unavailable.")
            return self.intelligence.config(), True
        except Exception as exc:
            from .intelligence.store import DEFAULTS
            self.intelligence_error = str(exc)
            # Disabled execution is explicit; this must not reassign a failed
            # namespace to local/local historical memory.
            return {**copy.deepcopy(DEFAULTS), "enabled": False, "auto_learn": False, "auto_promote": False}, False

    def start(self, params, *, authored_requirements=None, model_acceptance=False, review_context=None):
        with self.lock:
            self.maintenance.publisher.require_current()
            if self.ml_provisioner is not None and self.ml_provisioner.busy:
                raise ValueError("Wait for optional library provisioning to finish before starting an audit.")
            if self.intelligence_busy:
                raise ValueError("Wait for the current learning update to finish before starting an audit.")
            if self.active or self.reconfiguring:
                raise ValueError("An audit is already active. Finish or cancel it first.")
            if self.local_models.is_busy:
                raise ValueError("Wait for local model provisioning to finish before starting an audit.")
            # Keep profile and account changes out until this snapshot owns the run.
            return self._start_checked(params, authored_requirements, model_acceptance, review_context)

    def _start_checked(self, params, authored_requirements, model_acceptance, review_context):
        # Network-share stat/resolve calls can block indefinitely. The host only
        # checks lexical paths; all filesystem I/O is inside the watchdog below.
        template, source = (Path(os.path.abspath(params[key])) for key in ("template_path", "source_path"))
        extras = params.get("extra_source_paths", [])
        if not isinstance(extras, list) or not all(isinstance(item, str) and item.strip() for item in extras):
            raise ValueError("Additional evidence roots must be a list of folder paths.")
        extras = [os.path.abspath(item) for item in extras]
        if template.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
            raise ValueError("Choose an Excel master template.")
        output = Path(os.path.abspath(params["output_dir"]))
        if any(output.is_relative_to(root) for root in [source, *extras]) or output == template:
            raise ValueError("Choose an output folder outside SOURCE so generated reports cannot become input evidence.")
        from .modes.controller import capture_mode
        from .workspace_settings import Profiles, RUNTIME
        profiles = Profiles(self)
        execution_mode, settings = capture_mode(params, profiles.config, default=profiles.default_mode)
        effective, include_hidden, preference_scope = profiles.audit_execution(execution_mode, params)
        settings = {**settings, **{k: effective[k] for k in (*RUNTIME, "roles")}}
        if execution_mode != "deterministic":
            settings = self.store.with_credential_status(copy.deepcopy(settings))
        from .hardware import select_execution_workers
        settings, resource_selection = select_execution_workers(settings)
        # A plan file is a developer/import feature, never a hidden automatic fallback.
        plan_file = Path(os.path.abspath(params["plan_path"])) if params.get("plan_path") else None
        headings = params.get("first_row_headings", False)
        if type(headings) is not bool or headings and (
                plan_file or execution_mode not in {"deterministic", "hybrid"} or model_acceptance
                or authored_requirements is not None or review_context is not None):
            raise ValueError("Confirm first-row headings only for a new local or AI-assisted template audit.")
        if not plan_file and execution_mode == "agentic":
            gateway = ProviderGateway(settings, self.store.credentials)
            for role in ("planner", "verifier", "repair"):
                gateway.role_profile(role)
        identity = uuid.uuid4().hex
        directory = self._run_path(identity)
        directory.mkdir(parents=True)
        snapshot = directory / ("template" + template.suffix.lower())
        out = output / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + identity[:8])
        intelligence_config, namespace_available = profiles.learning, profiles.available
        record = {"run_id": identity, "status": "queued", "created_at": now(), "template_path": str(template),
                  "extra_source_paths": extras, "include_hidden_sources": include_hidden,
                  "source_path": str(source), "snapshot_path": str(snapshot), "output_dir": str(out),
                  "settings": settings, "initial_execution_settings": copy.deepcopy(settings),
                  "configuration_revisions": [], "resource_selection": resource_selection,
                  "reports": [], "issues": [], "summary": {}, "progress": {"message": "Queued"},
                  "demonstration": bool(params.get("demonstration", False)), "model_acceptance":bool(model_acceptance), "engine_version": __version__,
                  "execution_mode": execution_mode, "execution_mode_contract": 1,
                  "intelligence_contract": 1,
                  "agent_intelligence_contract": 1,
                  "intelligence_config": intelligence_config,
                  "intelligence_namespace_available": namespace_available,
                  "snapshot_sha256": None, "imported_plan_path": str(plan_file) if plan_file else None, "elapsed_seconds": 0}
        if headings:
            record["first_row_headings"] = True
        if params.get("guided_output") is True and not model_acceptance:
            record["guided_output"] = True
        if preference_scope is not None:
            record["preference_scope"] = preference_scope
        if review_context is not None:
            record["review_context"] = copy.deepcopy(review_context)
        if authored_requirements is None:
            from .local_preview import configure
            configure(record, params)
        elif params.get("local_preview") or params.get("preview_first_row_headings"):
            raise ValueError("An authored test cannot request an additional local preview.")
        atomic_json(directory / "run.json", record)
        # This internal argument is used by the bundled demonstration and
        # explicitly authored integration fixtures, never accepted over JSON RPC.
        if authored_requirements is not None:
            atomic_json(directory / "requirement-manifest.json", authored_requirements)
            self._update(identity, requirements_origin="independently_authored",
                         requirement_manifest_sha256=sha256_file(directory / "requirement-manifest.json"))
        self._launch(identity)
        return {"run_id": identity}

    def _launch(self, run_id):
        with self.lock:
            if self.ml_provisioner is not None and self.ml_provisioner.busy:
                raise ValueError("Wait for optional library provisioning to finish before resuming the audit.")
            if self.intelligence_busy:
                raise ValueError("Wait for the current learning update before resuming the audit.")
            if self.active or self.reconfiguring:
                raise ValueError("An audit is already active. Its branches and tasks execute concurrently; finish it before starting another run.")
            ctx = mp.get_context("spawn")
            (self._run_path(run_id) / "active-scopes.json").unlink(missing_ok=True)
            cancel = ctx.Event()
            thread = threading.Thread(target=self._supervise, args=(run_id, cancel), daemon=True, name="audit-supervisor")
            foreground = self._foreground("audit")
            self.active[run_id] = (cancel, thread)
            self.foreground_leases[run_id] = foreground
            self.supervisors.add(thread)
            try:
                thread.start()
            except Exception:
                # A failed start must not leave an owner that no thread can
                # release. Never remove a different or already started owner.
                if thread.ident is None:
                    owner = self.active.get(run_id)
                    if owner is not None and owner[1] is thread:
                        self.active.pop(run_id, None)
                    self.supervisors.discard(thread)
                    self.foreground_leases.pop(run_id, foreground).close()
                raise

    def _supervise(self, run_id, cancel):
        """Keep the invocation occupied through checkpoint and resource cleanup."""
        current = threading.current_thread()
        try:
            self._supervise_invocation(run_id, cancel)
        except Exception:
            message = ("Get It Taxed could not save the final audit checkpoint. Restore access to its data folder "
                       "and restart the application before resuming. Saved evidence and attempt limits remain retained.")
            with self.lock:
                owner = self.active.get(run_id)
                if owner is not None and owner[1] is current:
                    self.supervisor_failures[run_id] = message
            # Do not rewrite or invent a completed durable checkpoint when its
            # storage just failed. Restart recovery charges the retained
            # invocation timestamp/budget before any further execution.
        finally:
            with self.lock:
                owner = self.active.get(run_id)
                lease = (self.foreground_leases.get(run_id)
                         if owner is not None and owner[1] is current else None)
            # Closing the OS reservation can wake optional workers. Do not
            # hold the application lock while that finishes, but retain the
            # active owner so status and idle-only mutations stay truthful.
            released, cleanup_failed = lease is None, False
            if lease is not None:
                try:
                    lease.close()
                except Exception:
                    cleanup_failed = True
                released = getattr(lease, "released", False) is True
                cleanup_failed = cleanup_failed or not released
            with self.lock:
                if owner is not None and owner[1] is current and self.active.get(run_id) is owner:
                    if cleanup_failed:
                        self.supervisor_failures.setdefault(run_id,
                            "Get It Taxed could not complete audit resource cleanup. Restart the application "
                            "before resuming this audit. Saved evidence and attempt limits remain retained.")
                    if released:
                        self.active.pop(run_id, None)
                        if self.foreground_leases.get(run_id) is lease:
                            self.foreground_leases.pop(run_id, None)
                    # Uncertain OS ownership remains fail-closed until process
                    # exit; a dead thread must not advertise reusable resources.
                self.supervisors.discard(current)

    def _supervise_invocation(self, run_id, cancel):
        record = self._hold_previous_reports(run_id)
        elapsed = float(record.get("elapsed_seconds", 0))
        remaining = max(0, float(record["settings"]["run_timeout_seconds"]) - elapsed)
        started = time.monotonic()
        ctx = mp.get_context("spawn")
        events = ctx.Queue()
        notifications = queue.Queue(maxsize=256)
        notifications_done = threading.Event()
        def publish_events():
            while not notifications_done.is_set() or not notifications.empty():
                try:
                    event = notifications.get(timeout=.1)
                except queue.Empty:
                    continue
                try:
                    self.emit(event)
                except Exception:
                    pass
        def notify(event):
            # UI output backpressure must not stop the process watchdog. The
            # authoritative progress/results remain in run.json for polling.
            try:
                notifications.put_nowait(event)
            except queue.Full:
                pass
        threading.Thread(target=publish_events, daemon=True, name="audit-notifications").start()
        target = getattr(self, "_process_target", _run_process)
        args = (str(self.data_dir), run_id, cancel, events)
        if target is _production_worker and record.get("execution_mode") == "deterministic":
            args += (self._revision_key,)
        process = ctx.Process(target=target, args=args, name="audit-invocation")
        reason = None
        optional_learning_stopped = False
        cancelled_at = None
        try:
            if remaining <= 0:
                reason = "deadline"
                return
            self._update(run_id, status="queued", invocation_started_at=now(), invocation_budget_seconds=remaining,
                         progress={"message": "Preparing the audit and checking saved progress."},
                         execution_completed_monotonic=None)
            self.local_models.ensure_for_settings(record["settings"], cancel=cancel,
                                                   deadline_seconds=max(0, remaining - (time.monotonic() - started)))
            if cancel.is_set() or time.monotonic() - started >= remaining:
                reason = "cancelled" if cancel.is_set() else "deadline"
                return
            process.start()
            while process.is_alive():
                try:
                    event = events.get(timeout=.05)
                    notify(event)
                except queue.Empty:
                    pass
                if time.monotonic() - started >= remaining:
                    completed = self.record(run_id)
                    committed_at = completed.get("execution_completed_monotonic")
                    accepted_in_time = (completed.get("status") == "verified" and isinstance(committed_at, (int, float))
                                        and started <= committed_at <= started + remaining)
                    reason = None if accepted_in_time else "deadline"
                    if accepted_in_time:
                        optional_learning_stopped = True
                        self._update(run_id, learning={"learned": False,
                            "reason": "Optional historical learning exceeded the remaining invocation time. The already verified financial reports remain accepted."})
                    cancel.set()
                    break
                if cancel.is_set():
                    if cancelled_at is None:
                        cancelled_at = time.monotonic()
                    if time.monotonic() - cancelled_at >= .75:
                        reason = None if self.record(run_id).get("status") == "verified" else "cancelled"
                        optional_learning_stopped = reason is None
                        break
            if process.is_alive():
                process.terminate()
                process.join(.5)
            if process.is_alive():
                process.kill()
            process.join()
            while True:
                try:
                    notify(events.get_nowait())
                except queue.Empty:
                    break
            if not reason and process.exitcode and self.record(run_id)["status"] not in {"failed", "cancelled", "partial", "verified", "waiting"}:
                reason = "interrupted"
        except Exception as exc:
            reason = "cancelled" if cancel.is_set() else "deadline" if time.monotonic() - started >= remaining else "interrupted"
            if reason == "interrupted":
                self._update(run_id, issues=[{"category": "processing_failure", "reason": str(exc)}])
        finally:
            try:
                if process.pid is not None:
                    if process.is_alive():
                        process.kill()
                        process.join()
                    process.close()
                events.close()
                events.join_thread()
                changes = {"elapsed_seconds": elapsed + min(remaining, time.monotonic()-started), "invocation_started_at": None}
                if reason:
                    from .audit_activity import deadline_message
                    previous = self.record(run_id)
                    if reason == "deadline":
                        message = deadline_message(previous)
                    elif reason == "cancelled":
                        message = "Audit cancelled. Completed checkpoints and remaining repair budgets are retained."
                    else:
                        message = "The audit worker stopped unexpectedly. Completed checkpoints are retained."
                    issues = list(previous.get("issues", []))
                    stop = {"category": "timeout" if reason == "deadline" else reason, "reason": message}
                    if not issues or issues[-1] != stop:
                        issues.append(stop)
                    progress = {"message": message}
                    if reason == "deadline" and isinstance(previous.get("progress"), dict):
                        prior = previous["progress"]
                        phase = prior.get("phase") or previous.get("status")
                        if phase in ("queued", "indexing", "planning", "running", "reporting"):
                            progress["phase"] = phase
                        if phase == "indexing":
                            progress.update({k: prior[k] for k in ("worksheet_rows", "feature_rows")
                                             if type(prior.get(k)) is int and 0 < prior[k] <= 1048576})
                    changes.update(status="cancelled" if reason == "cancelled" else "failed" if reason == "deadline" else "interrupted",
                                   issues=issues, progress=progress)
                self._update(run_id, **changes)
                if reason:
                    self._refresh_withheld_report_notice(run_id)
                # The outer supervisor releases ownership only after the last
                # durable update below. A verified financial result can be
                # displayed now, but review/resume/settings mutations must not
                # race the remaining final-record bookkeeping.
                # Failure observations are optional, bounded and based on the
                # settled immutable attempt history, including watchdog-terminated
                # invocations. They cannot award verified-method trust or change
                # the financial status. A later successful resume may add further
                # candidates without resurrecting invalidated ones.
                try:
                    experience = self.memory.learn_failures(self._run_path(run_id))
                except Exception as exc:
                    experience = {"recorded": False, "candidate_ids": [], "reason": str(exc)}
                self._update(run_id, experience_learning=experience)
                if reason or optional_learning_stopped:
                    notify({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
            finally:
                notifications_done.set()

    def cancel(self, run_id):
        with self.lock:
            if run_id in self.active:
                self.active[run_id][0].set()
        return {"run_id": run_id, "cancellation_requested": True}

    def resume(self, run_id):
        self.maintenance.publisher.require_current()
        if run_id in self.supervisor_failures:
            raise ValueError(self.supervisor_failures[run_id])
        if self.local_models.is_busy:
            raise ValueError("Wait for local model provisioning to finish before resuming an audit.")
        with self.lock:
            if self.active or self.reconfiguring or self.intelligence_busy:
                raise ValueError("An audit is already active. Its branches and tasks execute concurrently; finish it before starting another run.")
        record = self.record(run_id)
        if record.get("preview_of"):
            raise ValueError("This local copy belongs to an AI audit. Resume the original audit or start a new local audit.")
        had_previous_reports = bool(record.get("reports") or record.get("historical_reports")
                                    or record.get("result_dir") or record.get("retire_results"))
        if had_previous_reports:
            record = self._hold_previous_reports(run_id, refresh=False)
        launching = False
        try:
            self._require_retained_population_compatible(run_id, record)
            if record.get("configuration_update_pending"):
                raise ValueError("An interrupted model switch must be resolved by reapplying the desired model settings before resuming.")
            if had_previous_reports:
                self._refresh_withheld_report_notice(run_id)
            # Explicit resume rechecks even a formerly completed run. The
            # scheduler admits saved receipts without executing or charging
            # them again. A launch failure must retain the withdrawal too.
            launching = True
            self._launch(run_id)
        except Exception as exc:
            if had_previous_reports:
                category = "processing_failure" if launching else getattr(
                    exc, "category", "retained_input_unavailable" if isinstance(exc, OSError) else "retained_input_invalid")
                self._update(run_id, status="waiting",
                             issues=[*record.get("issues", []), {"category": category, "reason": str(exc)}],
                             progress={"message": str(exc)})
                self._refresh_withheld_report_notice(run_id)
                try:
                    self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
                except Exception:
                    pass
            raise
        return {"run_id": run_id}

    def _hold_previous_reports(self, run_id, *, refresh=True):
        """Keep old files as history until the current invocation readmits them."""
        record = self.record(run_id)
        # A failed branch can leave just the guided review workbook. Retire
        # it too, or the next checked delivery would find Results occupied.
        if not record.get("reports") and not record.get("result_dir"):
            return self._refresh_withheld_report_notice(run_id) if refresh else record
        historical = {item["path"]: item for item in record.get("historical_reports", [])}
        for path in record.get("reports", []):
            historical[path] = {"path": path, "previous_status": record["status"],
                "current_acceptance": "withheld",
                "reason": "This file belongs to an earlier publication. It is not a current accepted output unless the current checks readmit it."}
        record = self._update(run_id, status="queued", reports=[], historical_reports=list(historical.values()),
                            summary={}, completed_branches=[], result_dir=None, result_workbook=None, result_kind=None,
                            filled_templates=[], filled_cells=0, result_sha256={},
                            retire_results=bool(record.get("result_dir")),
                            progress={"message": "Rechecking retained evidence. Earlier report files remain historical until current verification completes."})
        return self._refresh_withheld_report_notice(run_id) if refresh else record

    def _refresh_withheld_report_notice(self, run_id):
        record = self.record(run_id)
        if (record.get("reports") or record.get("result_dir")
                or not (record.get("historical_reports") or record.get("retire_results"))):
            return record
        payload = {key: record[key] for key in ("run_id", "status", "output_dir", "historical_reports",
                   "source_path", "template_path", "snapshot_path", "progress")}
        payload.update({key: record[key] for key in ("snapshot_source_path", "source_capture", "retire_results") if key in record})
        payload["run_dir"] = str(self._run_path(run_id))
        context = mp.get_context("spawn")
        received, sent = context.Pipe(duplex=False)
        process = context.Process(target=_withheld_notice_process, args=(payload, sent), name="report-history-notice")
        outcome = {"ok": False, "reason": "The output status notice did not finish within five seconds."}
        try:
            process.start()
            sent.close()
            if received.poll(5):
                outcome = received.recv()
        except Exception as exc:
            outcome = {"ok": False, "reason": str(exc)}
        finally:
            if process.pid is not None:
                process.join(.1)
                if process.is_alive():
                    process.terminate()
                    process.join(.2)
                if process.is_alive():
                    process.kill()
                    process.join(.2)
                if not process.is_alive():
                    process.close()
            received.close()
            sent.close()
        issues = [item for item in record.get("issues", []) if item.get("category") != "report_status_unavailable"]
        if not outcome.get("ok"):
            issues.append({"category": "report_status_unavailable", "reason":
                "Earlier reports are withheld. The output folder's previous status page could not be refreshed: "
                + outcome.get("reason", "The notice writer stopped unexpectedly.")})
        # A later status refresh cannot rename a replacement folder. Keep the
        # pending flag on failure so a subsequent resume can retry the move.
        if outcome.get("ok") and record.get("retire_results"):
            return self._update(run_id, issues=issues, retire_results=False)
        return self._update(run_id, issues=issues) if issues != record.get("issues", []) else record

    def _require_retained_population_compatible(self, run_id, record):
        # A capture interrupted before commitment is recaptured by the worker.
        # Only authenticated catalog bytes may deny a resume or model change.
        directory = self._run_path(run_id)
        commitment = _read_input_commitment(directory / "input-commitment.json")
        digest = commitment.get("inventory_file_sha256") or record.get("source_capture", {}).get("inventory_file_sha256")
        if digest:
            inventory = _read_committed_inventory(directory / "source-inventory.json", digest)
            require_compatible_source_population(inventory)

    def reconfigure(self, run_id, requested):
        """Preserve a running or paused run while revising routing and resuming."""
        from .runtime_configuration import ROUTING_FIELDS, make_revision, require_same_limits, validate_history
        from .modes.controller import validate_run_mode
        with self.lock:
            if run_id not in self.active:
                self.maintenance.publisher.require_current()
            if run_id in self.supervisor_failures:
                raise ValueError(self.supervisor_failures[run_id])
            if self.reconfiguring or self.local_models.is_busy or self.intelligence_busy:
                raise ValueError("Wait for the current model operation to finish.")
            record = self.record(run_id)
            self._require_retained_population_compatible(run_id, record)
            resumable = record.get("status") in {"waiting", "cancelled", "interrupted", "failed", "partial"}
            if run_id not in self.active and not record.get("configuration_update_pending") and not resumable:
                raise ValueError("Select a running or resumable retained audit to apply new models.")
            if self.active and run_id not in self.active:
                raise ValueError("Finish the other active audit before changing this retained audit's models.")
            validate_history(record)
            execution_mode = validate_run_mode(record)
            # The paired controller can prepare a partial routing change under
            # the same lock as its validation. JSON clients only send data.
            # Do not keep an outer lock during the supervisor join below.
            if callable(requested):
                requested = requested(record)
            requested = copy.deepcopy(requested)
            # Old routing clients may omit both price fields. Inherit from this
            # audit, never from newer preferences for unrelated future runs.
            if "max_run_cost_usd" not in requested and "max_usd_per_million_tokens" not in requested:
                for field in ("max_run_cost_usd", "max_usd_per_million_tokens"):
                    requested[field] = record["settings"].get(field, "")
            # Mode belongs to the captured audit, not global provider settings.
            # Ordinary routing drafts omit it; an explicit change must still
            # fail before credentials are saved or the running worker pauses.
            for field in ("execution_mode", "execution_mode_contract"):
                if field in record["settings"]:
                    captured = record["settings"][field]
                    if field in requested and (type(requested[field]) is not type(captured) or requested[field] != captured):
                        raise ValueError("An active audit keeps its original execution mode and mode contract.")
                    requested[field] = copy.deepcopy(captured)
            if (record["settings"].get("worker_selection", "manual") == "automatic"
                    and requested.get("worker_selection", "manual") == "automatic"):
                # Automatic measurement is for NEW audits only. A routing
                # change retains the current invocation's committed capacity.
                requested["max_workers"] = record["settings"]["max_workers"]
            # Validate BEFORE stopping a worker or writing credentials. Invalid
            # profiles must not disturb correctly running financial work.
            candidate = self.store.save(requested, validate_only=True)
            # A fresh profile has never saved its publisher preference. The
            # settings writer adds this metadata on first save, even when a
            # routing change preserved the exact original update settings.
            captured_updates = record["settings"].get("updates")
            if (isinstance(captured_updates, dict) and "feed_configured" not in captured_updates
                    and requested.get("updates") == captured_updates):
                candidate["updates"].pop("feed_configured", None)
            require_same_limits(record["settings"], candidate)
            if execution_mode == "agentic":
                gateway = ProviderGateway(candidate, self.store.credentials)
                for role in ("planner", "verifier", "repair"):
                    gateway.role_profile(role)
            # A paused run may predate separately saved preferences for future
            # audits. Applying its models must not copy its old resource limits
            # back over those preferences. Keep one credential/settings write;
            # only routing is shared with the retained run's revision.
            future_requested = self.store.get()
            for field in ROUTING_FIELDS:
                if field in requested:
                    future_requested[field] = copy.deepcopy(requested[field])
                else:
                    future_requested.pop(field, None)
            self.store.save(future_requested, validate_only=True)
            self.reconfiguring = run_id
            running = self.active.get(run_id)
            thread = running[1] if running else None
            if running:
                running[0].set()
        prepared = False
        try:
            # Never hold the ownership lock while the supervisor completes.
            if thread is not None:
                thread.join(35)
            if thread is not None and thread.is_alive():
                raise ValueError("The audit is still pausing. Its settings were not changed; retry after it stops.")
            with self.lock:
                record = self.record(run_id)
                if record["status"] == "verified":
                    saved = self.store.save(future_requested)
                    return {"run_id": run_id, "resumed": False, "settings": saved,
                            "message": "The audit finished before the switch; new models are saved for the next audit."}
                journal = self._run_path(run_id) / "configuration-switch.json"
                atomic_json(journal, {"state": "prepared", "requested_settings": candidate,
                                      "before_sha256": fingerprint(record["settings"]), "prepared_at": now()})
                prepared = True
                self._update(run_id, configuration_update_pending=True)
                saved = self.store.save(future_requested)
                run_settings = copy.deepcopy(candidate)
                for field in ROUTING_FIELDS:
                    if field in saved:
                        run_settings[field] = copy.deepcopy(saved[field])
                    else:
                        run_settings.pop(field, None)
                if "credential_storage" in saved:
                    run_settings["credential_storage"] = copy.deepcopy(saved["credential_storage"])
                revision = make_revision(record, run_settings, now())
                self._update(run_id, settings=run_settings,
                             initial_execution_settings=record.get("initial_execution_settings", record["settings"]),
                             configuration_revisions=[*record.get("configuration_revisions", []), revision],
                             progress={"message": "Model settings changed; resuming saved work and remaining budgets."})
                atomic_json(journal, {"state": "committed", "revision_sha256": revision["sha256"]})
                self._update(run_id, configuration_update_pending=False)
                prepared = False
                self.reconfiguring = None
                self._launch(run_id)
            return {"run_id": run_id, "resumed": True, "settings": saved, "revision": revision["number"]}
        except Exception:
            if prepared:
                self._update(run_id, status="waiting", configuration_update_pending=True,
                             progress={"message": "The model switch did not finish. Reapply the desired model settings; completed work and spent budgets remain retained."})
            raise
        finally:
            with self.lock:
                self.reconfiguring = None

    def _run(self, run_id, cancel):
        from .modes import execution_boundary
        with execution_boundary(self.record(run_id)):
            return self._run_mode(run_id, cancel)

    def _run_mode(self, run_id, cancel):
        directory, record = self._run_path(run_id), self._hold_previous_reports(run_id)
        settings, output = record["settings"], Path(record["output_dir"])
        privacy = _network_policy(settings, self.store.get())
        try:
            from .modes.controller import planner_for, validate_run_mode
            execution_mode = validate_run_mode(record)
            from .runtime_configuration import validate_history
            execution_identity = validate_history(record)
            commitment_path = directory / "input-commitment.json"
            commitment = _read_input_commitment(commitment_path)
            inventory_file = directory / "source-inventory.json"
            source_capture = record.get("source_capture", {})
            expected_inventory_digest = commitment.get("inventory_file_sha256") or source_capture.get("inventory_file_sha256")
            source_selection = Path(record["source_path"])
            current_source = source_selection.resolve()
            template_selection = Path(record["template_path"])
            template_source = template_selection.resolve()
            source_directory = current_source
            if expected_inventory_digest:
                inventory = _read_committed_inventory(inventory_file, expected_inventory_digest)
                inventory_digest = expected_inventory_digest
                if "root" in inventory:
                    source_directory = Path(inventory["root"])
                    if (not source_directory.is_absolute()
                            or source_capture.get("path", str(source_directory)) != str(source_directory)):
                        raise PlanError("The retained source inventory has an invalid SOURCE folder.")
            protected = {source_selection, current_source, source_directory, template_selection, template_source}
            extra_paths = [Path(p) for p in record.get("extra_source_paths", [])]
            for root in extra_paths:
                protected.update({root, root.resolve()})
            if expected_inventory_digest:
                protected.update(Path(path) for path in inventory.get("roots", {}).values())
            if source_directory != current_source:
                protected.add(source_directory.resolve())
            if record.get("snapshot_source_path"):
                retained_template = Path(record["snapshot_source_path"])
                protected.update({retained_template, retained_template.resolve()})
            if commitment.get("template_source_path") and commitment["template_source_path"] != record.get("snapshot_source_path"):
                raise PlanError("The retained template path failed the run's input integrity commitment.")
            output_selection = output
            output = output.resolve()
            if any(output.is_relative_to(path) or within_protected_path(output_selection, path) for path in protected):
                raise PlanError("Choose an output folder outside SOURCE and outside the template path.")
            if not record.get("snapshot_sha256"):
                if not template_source.is_file():
                    raise PlanError("The selected master template is not readable.")
                # All byte copying/hashing lives inside the supervised process.
                # An interrupted uncommitted copy can safely be replaced; no
                # interpretation or task may run until its hash is committed.
                self._update(run_id, status="indexing", progress={"message": "Retaining the selected template snapshot."})
                staging = Path(record["snapshot_path"] + ".part")
                shutil.copyfile(template_source, staging)
                digest = sha256_file(staging)
                os.replace(staging, record["snapshot_path"])
                record = self._update(run_id, snapshot_sha256=digest, snapshot_source_path=str(template_source))
            if record.get("imported_plan_path") and not record.get("imported_plan_sha256"):
                staging = directory / "imported-plan.part"
                shutil.copyfile(record["imported_plan_path"], staging)
                digest = sha256_file(staging)
                os.replace(staging, directory / "imported-plan.json")
                record = self._update(run_id, imported_plan_sha256=digest)
            if sha256_file(record["snapshot_path"]) != record.get("snapshot_sha256"):
                raise PlanError("The retained template snapshot failed its original SHA-256 integrity commitment. Start a new run from authoritative inputs.")
            template = inspect_template(record["snapshot_path"])
            atomic_json(directory / "template-inventory.json", template)
            if not expected_inventory_digest:
                if not source_directory.is_dir():
                    raise PlanError("The selected SOURCE folder is not readable and no committed inventory is available.")
                if (execution_mode == "agentic" and not commitment and not record.get("local_preview")
                        and not record.get("imported_plan_path") and not record.get("review_context")
                        and record.get("requirements_origin") != "independently_authored"):
                    from .planning_selection import preflight_inventory_budget
                    preflight_inventory_budget(settings, template, directory, cancel=cancel)
                if record.get("guided_output"):
                    from .audit_activity import typical_duration
                    duration = typical_duration(directory.parent, self.record(run_id))
                    self._update(run_id, typical_seconds=duration)
                self._update(run_id, status="indexing")
                # Preserve interrupted legacy captures. Re-index to a fresh cache
                # rather than trusting their uncommitted root or overwriting them.
                cache = directory / "evidence"
                if cache.exists():
                    cache = Path(tempfile.mkdtemp(prefix="evidence-recapture-", dir=directory))
                if extra_paths or not record.get("include_hidden_sources", True):
                    from .workspace_discovery import index_roots
                    inventory = index_roots([source_selection, *extra_paths], cache, lambda data: self._progress(run_id, data),
                                            include_hidden=record.get("include_hidden_sources", True))
                else:
                    inventory = index_sources(str(source_directory), str(cache), lambda data: self._progress(run_id, data))
                if Path(inventory["root"]) != source_directory:
                    raise PlanError("The selected SOURCE folder was redirected during capture.")
                atomic_json(inventory_file, inventory)
                inventory_digest = sha256_file(inventory_file)
                record = self._update(run_id, source_capture={"path": str(source_directory),
                    "inventory_file_sha256": inventory_digest})
            current_commitment = {"template_sha256": template["sha256"], "inventory_file_sha256": inventory_digest}
            if record.get("execution_mode_contract") is not None:
                current_commitment.update(execution_mode=execution_mode,
                                          execution_mode_contract=record["execution_mode_contract"])
            if record.get("agent_intelligence_contract") is not None:
                current_commitment["agent_intelligence_contract"] = record["agent_intelligence_contract"]
            if record.get("review_context") is not None:
                review = record["review_context"]
                if review.get("template_sha256") != template["sha256"] or review.get("source_sha256") != inventory["sha256"]:
                    raise PlanError("The correction's template or source files changed. Submit a new review for the current inputs.")
                current_commitment["review_context_sha256"] = fingerprint(review)
            if record.get("intelligence_contract") == 1:
                current_commitment["intelligence_config_sha256"] = fingerprint(record.get("intelligence_config", {}))
                if "intelligence_namespace_available" in record:
                    current_commitment["intelligence_namespace_available"] = record["intelligence_namespace_available"]
            if record.get("first_row_headings") is True:
                current_commitment["first_row_headings"] = True
            if record.get("local_preview") is True:
                current_commitment["local_preview"] = True
                current_commitment["preview_first_row_headings"] = record.get("preview_first_row_headings") is True
            if commitment and commitment.get("local_preview") != current_commitment.get("local_preview"):
                raise PlanError("The original local preview choice changed. Start a new audit.")
            if commitment and commitment.get("first_row_headings") != current_commitment.get("first_row_headings"):
                raise PlanError("The heading choice has changed. Start a new audit to change the source layout.")
            if commitment and any(commitment.get(key) != value for key, value in current_commitment.items()):
                raise PlanError("The retained template or source inventory failed the run's input integrity commitment.")
            verify_inventory_integrity(inventory, require_current_reader=True)
            from .relations import verify_catalog
            catalog_commitment = verify_catalog(inventory)
            require_compatible_source_population(inventory)
            if not commitment:
                commitment = current_commitment
                if record.get("snapshot_source_path"):
                    commitment["template_source_path"] = record["snapshot_source_path"]
                atomic_json(commitment_path, commitment)
            if output.resolve() != output:
                raise PlanError("The audit output destination was redirected before creation.")
            choose_output = record.get("guided_output") and not record.get("guided_root")
            if not choose_output:
                output.mkdir(parents=True, exist_ok=True)
                output_identity = _output_identity(output)
            if record["output_dir"] != str(output):
                # Retain the directory actually admitted for publication. An
                # initial path alias (including Windows short names) is not a
                # later redirect when its historical notice is refreshed.
                record = self._update(run_id, output_dir=str(output))

            def recheck_output():
                if _output_identity(output) != output_identity:
                    raise PlanError("The audit output directory changed during the invocation.")

            if execution_mode == "agentic" and record.get("local_preview") is True:
                from .local_preview import prepare
                record = prepare(self, record, cancel)
                if cancel.is_set():
                    self._update(run_id, status="cancelled", progress={"message": "Stopped before further AI requests."})
                    self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
                    return
                checked = record.get("local_preview_cells", 0)
                self._progress(run_id, {"phase": "planning", "message":
                    f"Local copy ready with {checked:,} verified cells. Starting independent AI checks." if checked
                    else "Local checks did not produce a filled copy. Starting independent AI checks."})

            # Choose the initial evidence layout before any planning identity
            # exists. Model changes and resume reuse the committed choice; they
            # never reset a phase, attempt counter or consumed model budget.
            if execution_mode == "agentic" and (commitment.get("planning_selection_sha256") or
                settings.get("planning_page_selection", "manual") == "automatic"
                and record.get("requirements_origin") != "independently_authored"
                and all(settings.get("roles", {}).get(role) for role in ("planner", "verifier"))):
                from .planning_selection import retained_planning_selection
                selection_budget = SharedBudget.for_run(directory / "model-budget.sqlite", settings)
                selection_gateway = ProviderGateway({**settings, **privacy}, self.store.credentials, budget=selection_budget,
                    on_request=lambda value: atomic_json(directory / "model-budget.json", value))
                selection = retained_planning_selection(selection_gateway, template, directory, commitment,
                    cancel=cancel, emit=lambda data: self._progress(run_id, data))
                settings = {**settings, "planning_page_bytes": selection["selected_page_bytes"]}
                execution_identity = {**execution_identity, "planning_page_bytes": selection["selected_page_bytes"]}
                record = self._update(run_id, planning_selection=selection)
            self.memory.record_working(run_id, {}, template["sha256"], inventory["sha256"], phase="planning")
            if cancel.is_set():
                self._update(run_id, status="cancelled")
                self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
                return
            plan_file = directory / "plan.json"
            if plan_file.exists() and not commitment.get("plan_sha256"):
                # The previous worker stopped between atomic plan write and
                # commitment. No task runs before that second step. Recompile
                # from accepted checkpoints without resetting attempt counters.
                os.replace(plan_file, directory / "uncommitted-plan.json")
            if plan_file.exists():
                if not commitment.get("plan_sha256") or sha256_file(plan_file) != commitment["plan_sha256"]:
                    raise PlanError("The retained execution plan failed its input integrity commitment.")
                plan = json.loads(plan_file.read_text(encoding="utf-8"))
            elif (directory / "imported-plan.json").exists():
                if sha256_file(directory / "imported-plan.json") != record.get("imported_plan_sha256"):
                    raise PlanError("The retained imported plan failed its original SHA-256 integrity commitment.")
                plan = json.loads((directory / "imported-plan.json").read_text(encoding="utf-8"))
                # Synthetic/imported plans bind source tables by header set, not private filenames.
                for task in plan["tasks"]:
                    if task["operation"].get("table_id") == "@synthetic-transactions":
                        expected_columns = set(task["operation"].pop("expected_columns", []))
                        matching = [table for table in inventory["tables"] if expected_columns <= set(table["columns"])]
                        if len(matching) != 1:
                            raise PlanError("The imported plan's table contract is ambiguous.")
                        task["operation"]["table_id"] = matching[0]["id"]
                attach_formula_dependencies(plan, template)
                requirement_file = directory / "requirement-manifest.json"
                if record.get("requirements_origin") == "independently_authored":
                    if sha256_file(requirement_file) != record["requirement_manifest_sha256"]:
                        raise PlanError("The independent authored requirements changed.")
                    manifest = json.loads(requirement_file.read_text(encoding="utf-8"))
                elif execution_mode != "agentic":
                    gateway = None
                    if execution_mode == "hybrid":
                        budget_path = directory / "model-budget.json"
                        budget = SharedBudget.for_run(directory / "model-budget.sqlite", settings)
                        gateway = ProviderGateway({**settings, **privacy}, self.store.credentials, budget=budget,
                            on_request=lambda value: atomic_json(budget_path, value))
                    planner = planner_for(execution_mode, directory, lambda data: self._progress(run_id, data), cancel,
                        memory_store=self.memory, settings=settings, gateway=gateway)
                    manifest, reviewed_scope, inventory_issues = planner.inventory_requirements(template)
                    plan["scope"] = reviewed_scope
                    plan["issues"].extend(i for i in inventory_issues if i not in plan["issues"])
                elif settings.get("roles", {}).get("planner") and settings.get("roles", {}).get("verifier"):
                    budget = SharedBudget.for_run(directory / "model-budget.sqlite", settings)
                    gateway = ProviderGateway({**settings, **privacy}, self.store.credentials, budget=budget)
                    planner = TemplatePlanner(gateway, directory, lambda data: self._progress(run_id, data), cancel, memory_store=self.memory)
                    manifest, reviewed_scope, inventory_issues = planner.inventory_requirements(template)
                    plan["scope"] = reviewed_scope
                    plan["issues"].extend(i for i in inventory_issues if i not in plan["issues"])
                else:
                    from .requirements import make_manifest
                    manifest = make_manifest(template, [], issues=[{"category": "requirement_provenance_unverified",
                        "reason": "This imported plan has no independently inventoried requirements. Configure a planning and verification model to establish completeness."}])
                plan["requirement_manifest"] = manifest
                plan["issues"].extend(i for i in manifest["issues"] if i not in plan["issues"])
                validate_requirement_mapping(plan, manifest, template)
                structural_plan_check(plan, template, inventory)
                atomic_json(plan_file, plan)
            else:
                self._update(run_id, status="planning")
                budget_path = directory / "model-budget.json"
                budget = SharedBudget.for_run(directory / "model-budget.sqlite", settings)
                gateway = (ProviderGateway({**settings, **privacy}, self.store.credentials, budget=budget,
                           on_request=lambda value: atomic_json(budget_path, value)) if execution_mode != "deterministic" else None)
                planner = planner_for(execution_mode, directory, lambda data: self._progress(run_id, data), cancel,
                                      gateway=gateway, memory_store=self.memory, settings=settings)
                if commitment.get("first_row_headings"):
                    local_planner = planner.deterministic if execution_mode == "hybrid" else planner
                    local_planner.first_row_headings = True
                if (execution_mode == "deterministic" and record.get("intelligence_namespace_available")
                        and not (directory / "deterministic-planning").exists()):
                    from .deterministic.revisions import RevisionCache
                    planner.revision = RevisionCache(directory, record, self._revision_key)
                try:
                    plan = planner.build(template, inventory)
                except (ProviderUnavailable, PlanningPaused):
                    raise
                except PlanError as exc:
                    if execution_mode != "agentic":
                        raise
                    if not (directory / "requirement-manifest.json").exists():
                        raise RequirementInventoryIncomplete([
                            {"checkpoint": "inventory", "reason": str(exc)}]) from exc
                    from .planning_recovery import recover_interpretation
                    plan = recover_interpretation(planner, template, inventory, directory, str(exc))
                atomic_json(plan_file, plan)
            if not commitment.get("plan_sha256"):
                commitment["plan_sha256"] = sha256_file(plan_file)
                atomic_json(commitment_path, commitment)
            incomplete = [issue for issue in plan["issues"] if issue.get("category") == "requirement_inventory_incomplete"]
            if incomplete:
                raise RequirementInventoryIncomplete(incomplete)
            conflicts = [issue for issue in plan["issues"] if issue.get("category") == "scope_ambiguous"]
            if conflicts:
                raise ScopeDeclarationsAmbiguous(conflicts)
            structural_plan_check(plan, template, inventory)
            policy_path = directory / "cell-input-policy.json"
            policy = build_cell_input_policy(plan, template)
            if policy_path.exists():
                if json.loads(policy_path.read_text(encoding="utf-8")) != policy:
                    raise PlanError("The retained cell input policy differs from the committed template and execution plan.")
            else:
                atomic_json(policy_path, policy)
            policy_receipt = {"path": str(policy_path), "sha256": sha256_file(policy_path)}
            publication_path = directory / "publication-policy.json"
            atomic_json(publication_path, {"plan": plan, "template": template})
            publication_policy = {"path": str(publication_path), "sha256": sha256_file(publication_path)}
            discovery_issues = []
            scopes = discover_scopes(plan, inventory, discovery_issues,
                                    context={"template_path": record["snapshot_path"], "cell_input_policy": policy_receipt})
            if choose_output:
                from .guided_results import folder_name
                root = output.parent / folder_name(record, scopes, safe_name)
                if root.resolve() != root or any(root.is_relative_to(path) or within_protected_path(root, path) for path in protected):
                    raise PlanError("Choose a new results folder outside the selected input folders.")
                root.mkdir(parents=True, exist_ok=False)
                output = root / "Details"
                output.mkdir()
                output_identity = _output_identity(output)
                record = self._update(run_id, output_dir=str(output), guided_root=str(root))
            elif record.get("guided_root") and (output != Path(record["guided_root"]) / "Details" or
                    any(within_protected_path(output.parent, path) for path in protected)):
                raise PlanError("The original results folder has changed. Check its location before resuming.")
            projections = {}
            from . import audit_scopes
            invocation = audit_scopes.publish(directory, scopes, plan)
            self._update(run_id, status="running", branch_count=len(scopes), progress={
                "phase": "running", "tasks_done": 0, "tasks_total": len(plan["tasks"]) * len(scopes),
                "message": f"Checking {len(plan['tasks']):,} tasks across {len(scopes):,} audit scopes."})
            budget = max(1, settings["max_workers"])
            branch_workers = min(budget, max(1, len(scopes)))
            task_workers = max(1, budget // branch_workers)
            reports, branch_summaries, run_issues = [], [], [*copy.deepcopy(plan["issues"]), *discovery_issues]
            for unsupported in template.get("metadata", {}).get("unsupported", []):
                run_issues.append({"category": "template_feature_unsupported", "reason": str(unsupported)})
            for sheet in template["sheets"]:
                for symbolic in sheet.get("symbolic_ranges", []):
                    run_issues.append({"category": "range_requires_review", "sheet": sheet["name"],
                                       "reason": "A large workbook reference is represented symbolically and requires explicit supported evaluation: " + str(symbolic)})
            if inventory.get("errors"):
                run_issues.extend({"category": "source_processing", "reason": str(error)} for error in inventory["errors"])
            for file in inventory["files"]:
                # The verified container itself is inventory evidence. A failed
                # decode or unreadable child has its own error and file status.
                if file.get("status") not in {"indexed", "archive", "ok", "cached", "non_source"}:
                    run_issues.append({"category": "source_processing", "reason": f"{file['path']}: {file.get('status')}: {file.get('error', '')}"})
            # Immutable during concurrent branch work; sibling outcomes cannot
            # change another report's filename/status depending on finish order.
            global_issues = copy.deepcopy(run_issues)
            # A branch finishing must not make the bar jump to 100% while
            # siblings are still running. Count work separately from acceptance.
            work_done = [0] * len(scopes)
            def branch_progress(index, scope, data):
                with self.state_lock:
                    if data.get("total") == len(plan["tasks"]) and type(data.get("completed")) is int:
                        work_done[index] = min(len(plan["tasks"]), max(0, data["completed"]))
                    self._progress(run_id, {**data, "phase": "running", "branch": scope.get("branch"),
                        "company": scope.get("company"), "tasks_done": sum(work_done),
                        "tasks_total": len(plan["tasks"]) * len(scopes)})
            from .publication import complete_counts, complete_reports

            def branch_run(index, scope):
                from .learning_context import retained_guidance
                learning = retained_guidance(self.memory, directory, template, inventory, scope, phase="repair")
                self.memory.record_working(run_id, scope, template["sha256"], inventory["sha256"], phase="running")
                branch_key = json.dumps([scope.get("company"), scope.get("branch")], ensure_ascii=False)
                name = f"{index+1:03d}-" + safe_name(scope.get("company")) + "-" + safe_name(scope.get("branch") or "All")
                if record.get("guided_output"):
                    name = f"{index+1:03d}-" + safe_name(scope.get("branch") or "All")[:36].rstrip(". ")
                context = {"inventory": inventory, "scope": scope, "template_path": record["snapshot_path"], "run_dir": str(directory),
                           "data_dir": str(self.data_dir), "settings": {**settings, "max_workers": task_workers}, "network_policy": privacy,
                           "execution_identity_settings": {**execution_identity, "max_workers": task_workers},
                           "historical_learning": learning,
                           "cell_input_policy": policy_receipt, "publication_policy": publication_policy,
                           "verified_catalog_sha256": catalog_commitment}
                if self.intelligence is not None and record.get("intelligence_contract") == 1:
                    from .intelligence.integration import retained_audit_intelligence
                    advice = retained_audit_intelligence(self.intelligence, directory, template, inventory,
                        scope, settings, phase="execution", tasks=plan["tasks"])
                    if advice:
                        context["adaptive_intelligence"] = advice
                # Final-gate failures revoke acceptance while retaining immutable
                # receipt history. The same scheduler resumes the same counters;
                # independent accepted tasks are never executed again.
                for gate_round in range(4):
                    outcome = run_tasks(self.ledger, run_id, plan, context, execute_task=execute_task, verify_task=verify_task,
                                        branch_key=branch_key, cancel=cancel,
                                        scope_requests=lambda: audit_scopes.read(directory, invocation, index),
                                        emit=lambda data: branch_progress(index, scope, data))
                    entries, writes, issues, summary = final_accountability(plan, template, outcome)
                    if outcome["status"] == "waiting":
                        # Verified sibling receipts remain in the durable
                        # ledger. A request capacity pause is a paused branch, not a
                        # completed financial report or a new repair phase.
                        return {"report": None, "scope": scope, "summary": summary, "issues": issues,
                                "index": index, "status": "waiting", "attempts": outcome["attempts"], "structure": None}
                    accepted_ids = set(outcome["results"]) | set(outcome.get("partial_results", {}))
                    rejected = {issue["task_id"]: issue for issue in issues
                                if issue.get("task_id") in accepted_ids and issue.get("partial_output_contract") != 1}
                    if not rejected or cancel.is_set():
                        break
                    changed = self.ledger.reject_publication(run_id, branch_key, list(rejected.values()))
                    if not changed or gate_round == 3:
                        break
                    self._progress(run_id, {"branch": scope.get("branch"), "message": "Rechecking failed final-publication tasks within their remaining repair budget."})
                if record.get("guided_output"):
                    from .guided_results import delivery_rows
                    projections[index] = delivery_rows(entries, writes)
                # Partial must be visible from the filename even before reading its ledger.
                clean = outcome["status"] == "verified" and not issues and not global_issues and complete_counts(summary)
                status = "verified" if clean else "partial"
                extension = Path(record["snapshot_path"]).suffix.lower()
                report_path = output / (name + ("-MODEL-SAMPLE" if record.get("model_acceptance") else "-VERIFIED" if clean else "-PARTIAL") + extension)
                verify_inventory_integrity(inventory, require_current_reader=True)
                if sha256_file(record["snapshot_path"]) != commitment["template_sha256"] or sha256_file(inventory_file) != commitment["inventory_file_sha256"] or sha256_file(plan_file) != commitment["plan_sha256"] or sha256_file(policy_path) != policy_receipt["sha256"]:
                    raise PlanError("A retained audit input changed before report commit.")
                evidence_file = name + "-evidence.html"
                annotations = []
                for entry in entries:
                    if entry["status"] in {"verified", "no_matching_records", "unresolved"}:
                        anchor = fingerprint(entry.get("task_id") or [entry["sheet"], entry["cell"]])[:24]
                        message = entry["status"].upper() + ": " + entry.get("reason", "Verified against the retained evidence and independent calculation checks.")
                        annotations.append({"sheet": entry["sheet"], "cell": entry["cell"], "text": message,
                                            "hyperlink": evidence_file + "#" + anchor})
                structure = self._publish_workbook(run_id, branch_key, record["snapshot_path"], report_path, writes,
                                                   annotations, settings.get("repair_limit", 3) + 1, recheck_output)
                if record.get("model_acceptance"):
                    from .model_acceptance import check_saved_branch
                    issues.extend(check_saved_branch(scope, report_path, entries))
                    status = "partial" if issues or not clean else "verified"
                formatting = [{"sheet": sh["name"], "range": value, "status": "preserved", "reason": "Original row/column formatting preserved by package patching."} for sh in template["sheets"] for value in sh.get("formatted_ranges", [])]
                recheck_output()
                publication_hold = next((issue for issue in issues if issue.get("category") == "inventory_publication_blocked"), None)
                atomic_json(output / (name + "-accountability.json"), {"status": status, "scope": scope, "cells": entries, "formatting_ranges": formatting,
                           "issues": issues, "summary": summary, "tasks": outcome, "structure": structure,
                           **({"publication": {"status": "blocked_incomplete_inventory", "candidate_receipt_status": "provisional",
                                                "reason": publication_hold["reason"]}} if publication_hold else {})})
                self._write_evidence_index(output / evidence_file, name + "-accountability.json", plan, outcome, entries, inventory)
                return {"report": str(report_path), "scope": scope, "summary": summary, "issues": issues, "index": index,
                        "accountability": {"name": name + "-accountability.json",
                                           "sha256": sha256_file(output / (name + "-accountability.json"))},
                        "status": status, "attempts": outcome["attempts"], "structure": structure}
            with ThreadPoolExecutor(max_workers=branch_workers) as pool:
                futures = {pool.submit(branch_run, index, scope): (index, scope) for index, scope in enumerate(scopes)}
                for future in as_completed(futures):
                    try:
                        result = future.result()
                    except SourceCompatibilityError:
                        raise
                    except Exception as exc:
                        index, scope = futures[future]
                        result = {"index": index, "scope": scope, "report": None, "status": "failed", "summary": {}, "attempts": {},
                                  "issues": [{"category": "branch_processing_failure", "reason": str(exc), "company": scope.get("company"), "branch": scope.get("branch")}]}
                    if result["report"]:
                        reports.append(result["report"])
                    branch_summaries.append(result)
                    # Durable publications survive cancellation of a later branch.
                    self._update(run_id, reports=sorted(reports), completed_branches=sorted(branch_summaries, key=lambda value: value["index"]))
            branch_summaries.sort(key=lambda result: result["index"])
            all_issues = [*global_issues, *(issue for branch in branch_summaries for issue in branch["issues"])]
            if record.get("model_acceptance"):
                from .model_acceptance import check_sample_scopes
                all_issues.extend(check_sample_scopes(branch_summaries))
            summary = {key: sum(branch["summary"].get(key, 0) for branch in branch_summaries) for key in
                       ("accounted_cells", "verified_cells", "unresolved_cells", "preserved_cells", "required_cells", "no_matching_cells")}
            summary["branches"] = len(branch_summaries)
            summary["repairs"] = sum(max(0, attempt-1) for branch in branch_summaries for attempt in branch["attempts"].values())
            summary["source_files"] = len(inventory["files"])
            summary["source_tables"] = len(inventory["tables"])
            if not summary["required_cells"]:
                all_issues.append({"category": "no_audit_outputs", "reason": "No required audit outputs were defensibly identified."})
            waiting = any(branch["status"] == "waiting" for branch in branch_summaries)
            if (not cancel.is_set() and not waiting and not all_issues
                    and not complete_reports(branch_summaries, len(scopes))):
                all_issues.append({"category": "incomplete_publication", "reason":
                    "The published branch reports do not account for every required cell. Review the report details."})
            status = "cancelled" if cancel.is_set() else "waiting" if waiting else "partial" if all_issues or summary["unresolved_cells"] else "verified"
            historical = [item for item in record.get("historical_reports", []) if item["path"] not in reports]
            manifest = {"run_id": run_id, "status": status, "engine_version": __version__, "template_sha256": template["sha256"],
                        "execution_mode": execution_mode,
                        "execution_mode_contract": record.get("execution_mode_contract", 0),
                        "source_sha256": inventory["sha256"], "summary": summary, "reports": sorted(reports), "branches": branch_summaries,
                        "historical_reports": historical,
                        "branch_issue_start": len(global_issues),
                        "issues": all_issues, "model_configuration": redact(settings), "finished_at": now(), "demonstration": record["demonstration"],
                        "model_acceptance":record.get("model_acceptance",False),
                        "planning_selection": record.get("planning_selection"),
                        "configuration_revisions": record.get("configuration_revisions", [])}
            if commitment.get("first_row_headings"):
                manifest["first_row_headings"] = True
            recheck_output()
            atomic_json(output / "run-manifest.json", manifest)
            atomic_json(output / "source-inventory.json", inventory)
            atomic_json(output / "audit-plan.json", plan)
            delivery = {}
            if record.get("guided_output") and status in {"verified", "partial"}:
                from .guided_results import deliver
                self._update(run_id, status="reporting")
                self._progress(run_id, {"phase": "reporting", "message": "Preparing the filled workbooks and review list."})
                try:
                    delivery = deliver(output, manifest, projections, recheck_output)
                except Exception as exc:
                    status = manifest["status"] = "partial"
                    all_issues.append({"category": "delivery_unavailable", "reason":
                        "Could not prepare the Excel overview. The individual reports are in Details. " + str(exc)})
                manifest.update(delivery)
                recheck_output()
                atomic_json(output / "run-manifest.json", manifest)
            self._write_summary(output, manifest)
            message = ("Verified audit complete." if status == "verified" else
                       "Audit paused because a model request could not complete. Completed receipts and the current repair are retained." if status == "waiting" else
                       "Run completed with explicit unresolved items.")
            if status == "verified" and delivery.get("result_kind") == "review":
                message = ("Checks complete. No values were filled. The review workbook lists checked blanks "
                           "and selections with no matching records.")
            if status == "partial" and record.get("guided_output") and delivery:
                filled = delivery.get("filled_cells", summary["verified_cells"])
                message = (f"Open the Audit status tab to jump to {filled:,} verified cells. "
                           f"{summary['unresolved_cells']:,} still need review." if filled else
                           "No figures were verified. Open the review workbook to see what needs attention.")
                if inventory.get("errors"):
                    message += " Check the source folder. " + str(inventory["errors"][0]["message"])[:260]
            if (status == "partial" and execution_mode in {"deterministic", "hybrid"} and
                    any("Confirm row 1" in str(issue.get("reason", "")) for issue in all_issues)):
                message = ("Check your source files. If row 1 holds the column names on every plain sheet, "
                           "select Row 1 has column names above and start a new audit. Otherwise review the unclear rows.")
            if all_issues and all_issues[-1].get("category") == "delivery_unavailable":
                message = all_issues[-1]["reason"]
            self._update(run_id, status=status, reports=sorted(reports), historical_reports=historical, summary=summary,
                         issues=all_issues, **delivery,
                         progress={"message": message,
                                   "completed": summary["verified_cells"] if status == "waiting" else len(plan["tasks"]),
                                   "total": summary["required_cells"] if status == "waiting" else len(plan["tasks"])})
            if status == "verified":
                # Timestamp only after the financial completion record is
                # durable. Slow publication must not borrow optional-learning
                # treatment to cross the original execution deadline.
                self._update(run_id, execution_completed_monotonic=time.monotonic())
                try:
                    learning_result = ({"learned": False, "reason": "Report correction awaits explicit review and approval."}
                                       if record.get("review_context") else self.memory.learn_run(directory, self.record(run_id)))
                except Exception as exc:
                    learning_result = {"learned": False, "reason": str(exc)}
                self._update(run_id, learning=learning_result)
            self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
        except (SourceCompatibilityError, SourcePopulationIncompatible) as exc:
            issue = {"category": exc.category, "reason": str(exc), **exc.details}
            previous = self.record(run_id)
            retained = [item for item in previous.get("issues", []) if item.get("category") != exc.category]
            self._update(run_id, status="cancelled" if cancel.is_set() else "waiting",
                         issues=[*retained, issue], progress={"message": str(exc)})
            self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
        except ProviderUnavailable as exc:
            issue = {"category": "planning_waiting", "reason": str(exc)}
            if isinstance(exc, (PlanningContractIncompatible, PlanningBudgetInsufficient, PlanningInterrupted, ProviderBudgetExhausted,
                                RequirementInventoryIncomplete, ScopeDeclarationsAmbiguous, ModelResponseIncomplete)):
                issue.update(category=exc.category, **exc.details)
            message = "Planning is paused. Completed checkpoints are retained. " + str(exc)
            if issue["category"] in {"model_budget_exhausted", "planning_budget_insufficient"}:
                message += " Resuming does not reset this limit. Start a new audit to change the budget."
            if self.record(run_id).get("local_preview_workbook"):
                message += " Your separate local Excel results are ready."
            self._update(run_id, status="cancelled" if cancel.is_set() else "waiting",
                         issues=[issue], progress={"message": message})
            self.emit({"event": "run.completed", "run_id": run_id, "data": self.record(run_id)})
        except Exception as exc:
            self._update(run_id, status="cancelled" if cancel.is_set() else "failed", issues=[{"category": "processing_failure", "reason": str(exc)}], progress={"message": str(exc)})
            # Stack trace remains local; support export intentionally excludes it and evidence.
            (directory / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
            self.emit({"event": "run.failed", "run_id": run_id, "data": {"message": str(exc)}})
        finally:
            self._refresh_withheld_report_notice(run_id)
            with self.lock:
                self.active.pop(run_id, None)

    def _publish_workbook(self, run_id, branch_key, template, destination, writes, annotations, limit, recheck_output=None):
        # A revised partial report has new content, but its branch's publication
        # counter never resets. Cell tasks keep their own unchanged counters.
        if recheck_output:
            recheck_output()
        identity = branch_key + ":workbook"
        content_sha256 = fingerprint({"writes": writes, "annotations": annotations})
        state = self.ledger.publication_state(run_id, identity)
        if state["state"] == "verified":
            receipt = json.loads(state["receipt"])
            target = Path(destination)
            published = Path(receipt["structure"].get("path", destination))
            if published.parent != target.parent:
                raise PlanError("The retained publication path is outside the current report directory.")
            if not published.is_file() or sha256_file(published) != receipt["sha256"]:
                raise PlanError("The published workbook changed after verification; its original receipt is retained.")
            if published == target and receipt.get("content_sha256") == content_sha256:
                return receipt["structure"]
            # Older receipts committed worker completion order. Independently
            # prove that the original file already satisfies the current full
            # publication request before treating a different digest as new
            # content. Preserve its bytes, receipt and attempt counter on reuse.
            from .publication import verify_saved_report
            equivalent = False
            try:
                verify_saved_report(template, published, writes, annotations)
            except PlanError:
                # A genuinely revised partial report still uses the original
                # durable publication budget. Unavailable inputs and other I/O
                # failures propagate without reopening a verified publication.
                pass
            else:
                equivalent = True
            if recheck_output:
                recheck_output()
            if sha256_file(published) != receipt["sha256"]:
                raise PlanError("The published workbook changed after verification; its original receipt is retained.")
            if equivalent and published == target:
                return receipt["structure"]
            # A partial report can become verified under a new filename. Keep
            # the authenticated prior file and publish the new destination with
            # the same branch counter, even when its cell content is equivalent.
            self.ledger.reopen_publication(run_id, identity, content_sha256)
            state = self.ledger.publication_state(run_id, identity)
        while state["attempts"] < min(4, limit):
            if recheck_output:
                recheck_output()
            attempt = self.ledger.claim_publication(run_id, identity, limit)
            try:
                if attempt >= 2:
                    inspect_template(template)  # Reopen source package rather than reusing a workbook object.
                # Keep unchecked bytes outside the published file namespace.
                # A private directory on the destination volume permits atomic
                # replacement and cleans up even if the independent checker fails.
                target = Path(destination)
                with tempfile.TemporaryDirectory(prefix=".getittaxed-pending-", dir=target.parent) as temp:
                    staging = Path(temp) / ("candidate" + target.suffix)
                    structure = write_report(template, str(staging), writes, annotations=annotations)
                    from .publication import verify_saved_report
                    saved_checks = verify_saved_report(template, staging, writes, annotations)
                    structure["independent_saved_checks"] = saved_checks
                    if attempt >= 3:
                        with zipfile.ZipFile(staging) as package:
                            if package.testzip() is not None:
                                raise PlanError("Reconstructed workbook archive failed its CRC check.")
                    if attempt == 4:
                        checked = inspect_template(str(staging))
                        actual = all_cells(checked)
                        for write in writes:
                            cell = actual.get((write["sheet"], write["cell"]), {})
                            if write["kind"] == "formula" and cell.get("formula") != write["value"]:
                                raise PlanError("Independent publication reconstruction changed a formula.")
                    if recheck_output:
                        recheck_output()
                    os.replace(staging, destination)
                structure["path"] = str(destination)
                self.ledger.complete_publication(run_id, identity, attempt,
                    receipt={"sha256": sha256_file(destination), "structure": structure,"content_sha256":content_sha256})
                return structure
            except Exception as exc:
                self.ledger.complete_publication(run_id, identity, attempt, reason=str(exc))
                state = self.ledger.publication_state(run_id, identity)
        raise PlanError("Workbook publication exhausted its initial attempt and permitted repairs: " + str(state.get("reason")))

    @staticmethod
    def _write_evidence_index(path, accountability, plan, outcome, entries, inventory):
        esc = html.escape
        encoder = json.JSONEncoder(ensure_ascii=False, indent=2)

        def summary(evidence):
            # Stop the preview when it exceeds the existing display budget.
            # The adjacent accountability JSON retains every row and source.
            brief = {key: value for key, value in evidence.items()
                     if key not in {"selected_rows", "rows", "groups", "lineage", "population"}}
            parts, length = [], 0
            for part in encoder.iterencode(brief):
                length += len(part)
                if length > 16000:
                    counts = {key: len(value) for key, value in evidence.items() if isinstance(value, list)}
                    return "Detailed evidence is retained in the linked accountability JSON. " + str(counts)
                parts.append(part)
            return "".join(parts)

        with _atomic_output_text(path) as handle:
            handle.write('<!doctype html><meta charset="utf-8"><title>Get It Taxed — Evidence</title><style>body{font:16px system-ui;max-width:1000px;margin:auto;padding:2rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}section{border-top:1px solid #ccc;padding:1rem 0}</style>')
            handle.write(f'<h1>Audit evidence and unresolved requirements</h1><p><a href="{esc(accountability,quote=True)}">Complete cell and row evidence ledger</a></p>')
            for task in plan["tasks"]:
                partial = outcome.get("partial_results", {}).get(task["id"])
                result = outcome["results"].get(task["id"]) or partial
                failures = [i for i in outcome["issues"] if i.get("task_id") == task["id"]]
                evidence = result.get("evidence", {}) if result else {}
                problems = [e for e in entries if e.get("task_id") == task["id"] and e["status"] == "unresolved"]
                label = "PARTIAL — verified cells and unresolved cells" if partial else "UNRESOLVED" if problems or not result else "VERIFIED"
                handle.write(f'<section id="{fingerprint(task["id"])[:24]}"><h2>{esc(task["sheet"])}!{esc(task["target"])}</h2><p>{label}</p><ul>')
                input_ids = {i["id"] for i in evidence.get("inputs", [])}
                if evidence.get("table_id"):
                    input_ids.add(evidence["table_id"])
                for source in inventory["files"]:
                    if input_ids.intersection(source.get("table_ids", [])) and source.get("snapshot_path"):
                        uri = Path(source["snapshot_path"]).as_uri()
                        handle.write(f'<li><a href="{esc(uri,quote=True)}">{esc(source["path"])}</a> — SHA-256 {esc(source["sha256"])}</li>')
                handle.write('</ul><pre>')
                if failures or problems:
                    for part in encoder.iterencode(failures or problems):
                        handle.write(esc(part))
                else:
                    handle.write(esc(summary(evidence)))
                handle.write('</pre></section>')
            for entry in entries:
                if entry["status"] == "unresolved" and not entry.get("task_id"):
                    anchor = fingerprint([entry["sheet"], entry["cell"]])[:24]
                    handle.write(f'<section id="{anchor}"><h2>{esc(entry["sheet"])}!{esc(entry["cell"])}</h2><p>UNRESOLVED: {esc(entry["reason"])}</p></section>')

    def _write_summary(self, output, manifest):
        esc = html.escape
        historical = manifest.get("historical_reports", [])
        atomic_json(output / "Report status.json", {"run_id": manifest["run_id"], "status": manifest["status"],
            "current_reports": manifest["reports"], "historical_reports": historical})
        historical_section = ("<h2>Historical reports</h2><p>These files are retained for history and are not current accepted outputs. "
            "Their original contents and verification labels describe the earlier publication.</p><ul>" + "".join(
                f'<li>{esc(Path(item["path"]).name)} — {esc(item["reason"])}</li>' for item in historical) + "</ul>") if historical else ""
        report_links = "".join(f'<li><a href="{esc(Path(path).name, quote=True)}">{esc(Path(path).name)}</a></li>' for path in manifest["reports"])
        def render_issue(row):
            category, sheet, cell, _, reason, scope, company, branch, number, filename = row
            details = ("Whole run" if scope == "run" else
                       f"#{number} · {company or 'Company unspecified'} · {branch or 'Branch unspecified'} · {filename or 'No workbook'}")
            return "<tr>" + "".join(f"<td>{esc(str(v)) if v is not None else ''}</td>"
                                    for v in (details, category, sheet, cell, reason)) + "</tr>"
        issue_table = "".join(render_issue(row) for row in issue_rows(manifest))
        page = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Get It Taxed audit result</title>
<style>body{{font:16px system-ui;max-width:1100px;margin:48px auto;padding:24px;color:#16342c;background:#f6faf8}}h1{{font-size:36px}}.status{{font-weight:700;font-size:24px}}table{{border-collapse:collapse;width:100%;background:white}}td,th{{border:1px solid #d5e1dc;padding:12px;text-align:left}}pre{{white-space:pre-wrap}}</style>
<h1>Get It Taxed</h1><p class="status">{esc(manifest['status'].upper())}{' — SYNTHETIC DEMONSTRATION' if manifest['demonstration'] else ''}</p>
<p>Every report has a separate cell accountability file. Partial reports contain unresolved requirements and must be reviewed.</p><h2>Reports</h2><ul>{report_links}</ul>{historical_section}
<h2>Coverage</h2><pre>{esc(json.dumps(manifest['summary'], indent=2))}</pre><h2>Issues</h2><p><a href="Unresolved issues.csv">Download the issue list</a></p><table><tr><th>Report</th><th>Category</th><th>Worksheet</th><th>Cell</th><th>Evidence-backed reason</th></tr>{issue_table}</table>
<p>Run {esc(manifest['run_id'])} · engine {esc(__version__)}</p><p><a href="run-manifest.json">Run manifest</a> · <a href="Report status.json">Current and historical report status</a> · <a href="source-inventory.json">Source inventory</a> · <a href="audit-plan.json">Interpreted audit requirements</a></p></html>'''
        with _atomic_output_text(output / "Audit Summary.html") as handle:
            handle.write(page)
        with _atomic_output_text(output / "Unresolved issues.csv", "utf-8-sig") as handle:
            write_issues(handle, manifest)

    @maintenance_guard
    def dispatch(self, method, params):
        if not isinstance(params, dict):
            raise ValueError("Application parameters must be an object.")
        extension = self.control_extensions.get(method)
        if extension is not None:
            return self.control_extensions.invoke(extension, params)
        if method in {"guide.ask", "workspace.clarify", "workspace.bind_snapshot", "audit.export", "audit.consolidation.options", "audit.consolidate", "workspace.ocr.inspect", "workspace.ocr.confirm"}:
            with self.lock:
                if self.active or self.intelligence_busy or self.local_models.is_busy or self.reconfiguring or (
                        self.ml_provisioner is not None and self.ml_provisioner.busy):
                    raise ValueError("Finish the current operation before exporting or processing a scan.")
                self.intelligence_busy = True
            try:
                with self._foreground("maintenance"):
                    if method == "guide.ask":
                        from .app_guide import ask
                        return ask(self.store.get(), self.store.credentials, params)
                    if method == "workspace.bind_snapshot":
                        from .workspace_links import bind_snapshot
                        return bind_snapshot(self, params)
                    if method == "workspace.clarify":
                        from .workspace_clarify import clarify
                        return clarify(self, params)
                    if method in {"audit.consolidation.options", "audit.consolidate"}:
                        from .consolidation import dispatch
                        return dispatch(self, method, params)
                    if method == "audit.export":
                        from .audit_exports import export_report
                        return export_report(self, params)
                    from .source_ocr import inspect_scan, confirm_scan
                    if method == "workspace.ocr.inspect":
                        return inspect_scan(params)
                    if within_protected_path(params["export_path"], self.data_dir):
                        raise ValueError("Choose an evidence folder outside private application data.")
                    return confirm_scan(params)
            finally:
                with self.lock:
                    self.intelligence_busy = False
        if method == "assistant.desktop":
            pages = params.get("pages")
            extra = {key: params[key] for key in ("current_section", "mode", "audit_mode", "scope") if key in params}
            if (not isinstance(pages, list) or not all(isinstance(item, str) for item in pages)
                    or not all(isinstance(value, str) for value in extra.values())
                    or not isinstance(params.get("current_page"), str)
                    or type(params.get("navigation_locked", False)) is not bool):
                raise ValueError("Invalid desktop navigation state.")
            self.desktop_state = {**extra, "pages": pages, "current_page": params["current_page"],
                                  "navigation_locked": params.get("navigation_locked", False), "pace": params.get("pace", "Medium")}
            return {"registered": True}
        if method in {"assistant.chat.start", "assistant.chat.status", "assistant.chat.stop",
                      "assistant.chat.configure", "assistant.chat.pause", "assistant.chat.resume", "assistant.chat.restore"}:
            from .chat_bridge import desktop_request
            with self.lock:
                return desktop_request(self, method, params)
        if method in {"assistant.connect", "assistant.disconnect", "assistant.status", "assistant.pair",
                      "assistant.repair", "assistant.export", "assistant.stop"}:
            from .assistant_connection import dispatch
            with self.lock:
                # Emergency withdrawal still works if the learning database failed.
                context = {}
                if method in {"assistant.status", "assistant.pair", "assistant.repair", "assistant.export"} or (
                        method == "assistant.connect" and params.get("full_control")):
                    context["namespace"] = self.memory._namespace()
                result = dispatch(self.data_dir, method, params, **context)
                if method not in {"assistant.status", "assistant.export"}:
                    from .chat_bridge import close
                    if method in {"assistant.disconnect", "assistant.stop"}:
                        try:
                            close(self, revoke=True)
                        except Exception:
                            # Removing the underlying grant already disabled restoration.
                            result["message"] += " Could not remove the old connection preferences."
                    if self.control_pipe is not None:
                        self.control_pipe.refresh()
                    if self.chat_policy is not None and self.chat_policy.binding != self.control_pipe.binding:
                        close(self, revoke=True)
                if method == "assistant.stop":
                    from .desktop_plugin import stop_work
                    count, failed = stop_work(self)
                    result["cancel_requested"] = count
                    result["message"] += f" Requested cancellation of {count} active operations."
                    if failed:
                        result["message"] += " Check remaining background activity in the app."
                if method != "assistant.status":
                    from .control_service import record_activity
                    import secrets
                    try:
                        record_activity(self.data_dir / "assistant" / "activity.json", method,
                                        "repair_needed" if result.get("state") == "repair" else "completed",
                                        secrets.token_hex(8))
                    except Exception:
                        # An unreadable history must never prevent revocation.
                        result["message"] = result.get("message", "") + " Could not save the activity record."
                return result
        if method == "workspace.discover":
            from .workspace_discovery import discover
            return discover(params)
        if method == "workspace.capabilities":
            from .workspace_discovery import capabilities
            return capabilities(self, params)
        if method.startswith("workspace."):
            from .workspace import dispatch as dispatch_workspace
            return dispatch_workspace(self, method, params)
        if method in {"intelligence.alia.policy", "intelligence.alia.runtime.status", "intelligence.alia.runtime.start",
                      "intelligence.alia.runtime.stop", "intelligence.alia.onboard", "intelligence.alia.configure"} or method.startswith(
                          ("intelligence.alia.source.", "intelligence.alia.operations.")):
            return self._alia_controller().dispatch(method, params)
        if method == "intelligence.behavior.activity" and self.intelligence is not None:
            self._alia_controller().notify_activity(params.get("idle_ms"))
            return {"status": "observed", "stored": False}
        if method.startswith("intelligence.provisioning."):
            if self.intelligence is None:
                raise ValueError("Optional learning is unavailable. The audit core remains available.")
            with self.lock:
                if self.ml_provisioner is None:
                    from .intelligence.provisioning import MLProvisioner
                    self.ml_provisioner = MLProvisioner(self.intelligence, self.store.get,
                        ownership_factory=lambda: self._foreground("maintenance"),
                        active_audit=lambda: bool(self.active or self.reconfiguring or self.local_models.is_busy or self.intelligence_busy))
                if method not in {"intelligence.provisioning.status", "intelligence.provisioning.recommendations", "intelligence.provisioning.cancel"}:
                    if self.active or self.reconfiguring or self.local_models.is_busy or self.intelligence_busy:
                        raise ValueError("Finish the active audit or model operation before changing optional libraries.")
                    return self.ml_provisioner.dispatch(method, params)
            return self.ml_provisioner.dispatch(method, params)
        if method.startswith("corrections."):
            read_only = method in {"corrections.list", "corrections.get"}
            with self.lock:
                if self.report_reviews is None:
                    from .report_review import ReportReviews
                    self.report_reviews = ReportReviews(self)
                if not read_only and (self.active or self.reconfiguring or self.intelligence_busy or self.local_models.is_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy)):
                    raise ValueError("Finish the current audit or model operation before changing a report review.")
                if method == "corrections.investigate":
                    # The normal start acquires this reentrant lock and leaves
                    # an active audit owner before other mutations can enter.
                    return self.report_reviews.dispatch(method, params)
                if not read_only:
                    self.intelligence_busy = True
            try:
                if read_only:
                    return self.report_reviews.dispatch(method, params)
                with self._foreground("maintenance"):
                    return self.report_reviews.dispatch(method, params)
            finally:
                if not read_only:
                    with self.lock:
                        self.intelligence_busy = False
        if method.startswith("intelligence."):
            if self.intelligence is None:
                raise ValueError("Learning is unavailable; the audit core is still available. " + str(self.intelligence_error))
            reads = {"intelligence.validate", "intelligence.status", "intelligence.algorithms", "intelligence.events", "intelligence.models", "intelligence.runtime.status", "intelligence.recommendations", "intelligence.label_candidates",
                     "intelligence.behavior.record", "intelligence.behavior.record_batch", "intelligence.behavior.activity", "intelligence.behavior.forget",
                     "intelligence.behavior", "intelligence.behavior.recommendations", "intelligence.behavior.preferences", "intelligence.background.status", "intelligence.background.cancel"}
            reads.update("intelligence.alia." + name for name in {"status", "knowledge", "experiments", "recommendations",
                "resources", "cache", "source_plan", "active_learning", "snapshot"})
            if method == "intelligence.configure" and isinstance(params.get("config"), dict) and set(params["config"]) <= {
                    "enabled", "auto_learn", "behavior_enabled", "behavior_personalization", "background_learning"}:
                return self.intelligence.dispatch(method, params)
            if method in reads:
                return self.intelligence.dispatch(method, params)
            with self.lock:
                if self.active or self.reconfiguring or self.intelligence_busy or self.local_models.is_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy):
                    raise ValueError("Finish or cancel the current audit or model operation before changing learning.")
                self.intelligence_busy = True
            try:
                with self._foreground("maintenance"):
                    if method == "intelligence.configure":
                        before = self.memory._namespace()
                        try:
                            return self.intelligence.dispatch(method, params)
                        finally:
                            with self.lock:
                                if self.memory._namespace() != before:
                                    self.dispatch("assistant.disconnect", {"confirmed": True})
                    return self.intelligence.dispatch(method, params)
            finally:
                with self.lock:
                    self.intelligence_busy = False
        if method == "models.local.recommendations":
            # Read-only hardware/vendor queries must not hold the audit
            # ownership lock or block cancellation while a driver responds.
            return self.local_models.recommendations()
        if method.startswith("memory."):
            with self.lock:
                if (self.active or self.reconfiguring or self.intelligence_busy) and method not in {"memory.status", "memory.list", "memory.get", "memory.export", "memory.backup"}:
                    raise ValueError("Finish or cancel the current audit before changing its learning knowledge.")
                if method in {"memory.status", "memory.list", "memory.get", "memory.export", "memory.backup"}:
                    return self.memory.dispatch(method, params)
                with self._foreground("maintenance"):
                    return self.memory.dispatch(method, params)
        if method.startswith("models.local."):
            with self.lock:
                if (self.active or self.reconfiguring or self.intelligence_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy)) and method not in {
                    "models.local.status", "models.local.snapshot", "models.local.cancel", "models.local.recommendations"
                }:
                    raise ValueError("Wait for active audits to finish before changing managed inference.")
                return self.local_models.dispatch(method, params)
        if method in {"acceptance.history", "acceptance.review"}:
            from .acceptance_history import dispatch
            return dispatch(self, method, params)
        if method == "acceptance.compare":
            from .acceptance import compare_run
            return compare_run(self, params)
        if method == "hello":
            return {"name": "Get It Taxed", "version": __version__, "protocol": 1}
        if method == "settings.get":
            return {"settings": self.store.get()}
        if method == "credentials.status":
            return self.store.credentials.status()
        if method == "credentials.unlock":
            return self.store.credentials.unlock()
        if method == "settings.save":
            with self.lock:
                if self.active or self.reconfiguring or self.local_models.is_busy or self.intelligence_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy):
                    raise ValueError("Finish or cancel the current audit or model provisioning before changing execution settings.")
                return {"settings": self.store.save(params["settings"])}
        if method in {"models.list", "models.test"}:
            gateway = ProviderGateway(self.store.get(), self.store.credentials)
            return gateway.list_models(params["profile"]) if method.endswith("list") else gateway.test(params["profile"])
        if method in {"models.catalog", "models.capabilities"}:
            profile = params.get("profile")
            if profile is None:
                profile = next((p for p in self.store.get()["profiles"] if p["id"] == params.get("profile_id")), None)
            if profile is None:
                raise ValueError("Select a configured provider profile.")
            if method == "models.catalog":
                return self.model_catalog.catalog(profile, refresh=bool(params.get("refresh", False)))
            return self.model_catalog.capabilities(profile, probe=bool(params.get("probe", False)),
                                                   refresh=bool(params.get("refresh", False)))
        if method == "runtime.recommendations":
            from .hardware import recommend_workers
            from .architecture import architecture_info, installed_platform, ArchitectureError
            result = recommend_workers(self.store.get())
            platform = architecture_info()
            try:
                platform["installed_platform"] = installed_platform()
            except (ArchitectureError, OSError):
                platform["installed_platform"] = "unknown"
            result["platform"] = platform
            return result
        if method == "hardware.discover":
            from .hardware import discover_hardware
            return discover_hardware(self.data_dir)
        if method == "audit.profile":
            from .workspace_settings import Profiles
            with self.lock:
                profiles = Profiles(self)
                names = {k: v for k, v in params.items() if k != "execution_mode"}
                return profiles.audit_profile(params.get("execution_mode"), names)[0]
        if method == "audit.start":
            return self.start(params)
        if method == "audit.modes":
            from .modes.controller import catalog
            return catalog()
        if method == "audit.review":
            from .audit_review import review
            return review(self, params)
        if method in {"audit.scopes", "audit.cancel_scope"}:
            from . import audit_scopes
            return audit_scopes.dispatch(self, method, params)
        if method == "audit.cancel":
            return self.cancel(params["run_id"])
        if method == "audit.resume":
            return self.resume(params["run_id"])
        if method == "audit.reconfigure":
            return self.reconfigure(params["run_id"], params["settings"])
        if method == "audit.configuration":
            with self.lock:
                record = self.record(params["run_id"])
                invocation_active = params["run_id"] in self.active
                checkpoint_error = self.supervisor_failures.get(params["run_id"])
            # Captured settings, not today's defaults or a fresh hardware
            # recommendation. Credentials remain input-only; no secure-store
            # secret is accessed or an unlock prompt triggered by this read.
            captured = copy.deepcopy(record["settings"])
            for profile in captured.get("profiles", []):
                profile.pop("api_key", None)
            return {"run_id": record["run_id"], "status": "interrupted" if checkpoint_error else record["status"],
                    "invocation_active": invocation_active, "configuration_update_pending": bool(record.get("configuration_update_pending")),
                    "settings": captured, **({"checkpoint_error": checkpoint_error} if checkpoint_error else {})}
        if method in {"audit.status", "run.details"}:
            with self.lock:
                record = self.record(params["run_id"])
                invocation_active = params["run_id"] in self.active
                checkpoint_error = self.supervisor_failures.get(params["run_id"])
            if checkpoint_error:
                record = {**record, "status": "interrupted", "checkpoint_error": checkpoint_error,
                          "progress": {"message": checkpoint_error},
                          "issues": [*record.get("issues", []), {"category": "processing_failure", "reason": checkpoint_error}]}
            if method == "audit.status" and (params.get("compact") is True or params.get("activity") is True):
                from .audit_activity import snapshot
                view = snapshot(record, self._run_path(params["run_id"]), invocation_active)
                if params.get("compact") is True:
                    return view
                record.update(view)
            return {**{key: value for key, value in record.items() if key != "settings"},
                    "invocation_active": invocation_active}
        if method in {"history.delete", "history.clear"}:
            from .audit_history import dispatch
            return dispatch(self, method, params)
        if method == "history.list":
            with self.state_lock:
                runs = [_read_run_record(path) for path in (self.data_dir / "runs").glob("*/run.json")]
            return {"runs": [{key: value for key, value in run.items() if key != "settings"} for run in sorted(runs, key=lambda x: x["created_at"], reverse=True)]}
        if method in {"demo.start", "models.acceptance.start"} and params != {}:
            raise ValueError("This sample uses a fixed execution mode. It takes no parameters.")
        if method == "demo.start":
            from .demo import create_demo
            paths = create_demo(self.data_dir / "examples")
            manifest = json.loads(Path(paths["plan_path"]).read_text(encoding="utf-8"))["requirement_manifest"]
            return self.start({**paths, "demonstration": True, "execution_mode": "deterministic"}, authored_requirements=manifest)
        if method == "models.acceptance.start":
            from .model_acceptance import start_sample
            return start_sample(self)
        if method == "diagnostics.export":
            from .diagnostics import export_bundle
            return export_bundle(params["output_path"], self.data_dir, self.ledger.path,
                                 self.state_lock, _read_run_record, now())
        if method in {"updates.automatic.check", "updates.automatic.fetch", "updates.automatic.install"}:
            publisher = self.maintenance.publisher
            publisher.progress = self.emit
            if method == "updates.automatic.fetch":
                if params and (set(params) != {"retry"} or type(params["retry"]) is not bool):
                    raise ValueError("The desktop may only request an explicit update retry.")
                return publisher.fetch(**params)
            if params:
                raise ValueError("The automatic update service does not accept parameters.")
            if method == "updates.automatic.check":
                return publisher.discover()
            return self.maintenance.stage(self, method, params, publisher)
        if method.startswith("updates."):
            if method in {"updates.install", "updates.rollback"} and (self.local_models.is_busy or self.intelligence_busy or (self.ml_provisioner is not None and self.ml_provisioner.busy)):
                raise ValueError("Finish or cancel model provisioning before replacing the application.")
            updater = UpdateManager(self.data_dir, self.store.get(), install_root=self.maintenance.publisher.install_root,
                                    active=lambda: bool(self.active or self.reconfiguring or self.intelligence_busy))
            updater.progress = self.emit
            if method == "updates.check":
                return updater.check()
            if method == "updates.download":
                return updater.download()
            if method == "updates.inspect":
                return updater.inspect(params["package_path"])
            if method in {"updates.install", "updates.rollback"}:
                return self.maintenance.stage(self, method, params, updater)
        raise ValueError("Unknown application operation.")

    def start_desktop_assistant(self):
        """Only an initialized desktop owns the local profile and pipe."""
        from .control_pipe import DesktopPipe
        self.control_pipe = DesktopPipe(self)
        try:
            from .desktop_plugin import on_startup
            on_startup(self)
        except Exception:
            self.emit({"event": "assistant.unavailable", "data": {"message": "Check the local plugin with Connect to ChatGPT."}})
        try:
            self.control_pipe.refresh()
        except Exception:
            self.emit({"event": "assistant.unavailable", "data": {"message": "Recreate the local assistant connection."}})

    def _stop_chat(self):
        if self.chat_bridge is not None:
            self.chat_bridge.stop()
            self.chat_bridge = None

    def shutdown(self):
        if self.chat_policy is not None:
            from .chat_bridge import close
            close(self)
        if self.control_pipe is not None:
            self.control_pipe.close()
        with self.lock:
            if self.workspace_cancel is not None:
                self.workspace_cancel.set()
            active = list(self.active.values())
            threads = set(self.supervisors) | {thread for _, thread in active}
            for cancel, _ in active:
                cancel.set()
        for thread in threads:
            thread.join(timeout=10)
        self.local_models.close()
        if self.ml_provisioner is not None:
            self.ml_provisioner.close()
        if self.alia is not None:
            self.alia.close()
        if self.intelligence is not None:
            self.intelligence.close()


def serve(data_dir):
    import sys
    from .stdio_transport import isolated_protocol_input
    # Windows child interpreters must not inherit the protocol pipe while the
    # host is waiting for its next command. Isolate input before any background
    # or request thread can spawn a child, and retain the original wire privately.
    with isolated_protocol_input(sys.stdin) as protocol_input:
        _serve_transport(data_dir, protocol_input)


def _serve_transport(data_dir, protocol_input):
    output_lock = threading.Lock()
    def emit(message):
        with output_lock:
            print(json.dumps(message, default=str, ensure_ascii=False, allow_nan=False), flush=True)
    application = Application(data_dir, emit)
    application.start_desktop_assistant()
    if application.intelligence is not None:
        try:
            application._alia_controller().start()
        except Exception as exc:
            # Optional persistent learning reports its failure without taking
            # the already installed audit core or retained user data offline.
            emit({"event": "intelligence.runtime.unavailable", "data": {"message": str(exc)}})
    # Preserve the order of local approvals and emergency withdrawal, even
    # when background work is occupying the ordinary request pool.
    assistant_requests = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop-pairing")
    slow_requests = ThreadPoolExecutor(max_workers=2, thread_name_prefix="application-io")
    def respond(request):
        try:
            result = application.dispatch(request["method"], request.get("params", {}))
            emit({"id": request["id"], "ok": True, "result": result})
        except Exception as exc:
            emit({"id": request["id"], "ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}})
    try:
        for line in protocol_input:
            request = {}
            try:
                if len(line) > 8 * 1024 * 1024:
                    raise ValueError("Request exceeds the IPC resource budget.")
                request = json.loads(line, object_pairs_hook=unique_fields)
                if not isinstance(request, dict) or not isinstance(request.get("id"), str):
                    raise ValueError("Invalid application request.")
                if request["method"].startswith("assistant."):
                    assistant_requests.submit(respond, request)
                elif request["method"].startswith(("corrections.", "intelligence.alia.", "intelligence.behavior.", "intelligence.provisioning.")) or request["method"] == "intelligence.label_candidates" or request["method"] in {"guide.ask", "audit.review", "workspace.clarify", "workspace.bind_snapshot", "audit.export", "audit.consolidation.options", "audit.consolidate", "workspace.ocr.inspect", "workspace.ocr.confirm", "workspace.discover", "workspace.run", "workspace.save", "workspace.reset", "workspace.settings", "models.list", "models.test", "models.catalog", "models.capabilities", "models.local.recommendations", "hardware.discover", "credentials.unlock", "updates.check", "updates.download", "updates.automatic.check", "updates.automatic.fetch", "updates.inspect", "acceptance.compare", "acceptance.history", "acceptance.review", "audit.reconfigure", "memory.import_history", "memory.export", "memory.backup", "memory.import", "memory.approve", "memory.delete", "memory.feedback", "intelligence.train", "intelligence.evaluate", "intelligence.promote", "intelligence.rollback", "intelligence.export", "intelligence.import", "intelligence.forget", "intelligence.feedback", "intelligence.demo", "intelligence.runtime.import", "intelligence.runtime.status", "intelligence.recommendations", "intelligence.preference", "intelligence.status", "intelligence.algorithms"}:
                    slow_requests.submit(respond, request)
                else:
                    respond(request)
            except Exception as exc:
                emit({"id": request.get("id") if isinstance(request, dict) else None, "ok": False,
                      "error": {"code": type(exc).__name__, "message": str(exc)}})
    finally:
        assistant_requests.shutdown(wait=True, cancel_futures=True)
        application.shutdown()
        slow_requests.shutdown(wait=False, cancel_futures=True)
