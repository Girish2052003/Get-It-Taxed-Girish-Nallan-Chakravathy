"""Exercise synthetic XLSX populations through the ordinary authored-plan audit path.

This is an imported, independently authored synthetic plan. No AI interprets
the template. The application still indexes every workbook, schedules tasks,
verifies their calculations and dependencies, applies publication checks and
saves the report and accountability ledger through its normal implementation.
"""

from __future__ import annotations

import argparse
import copy
import decimal
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_unique_workbooks as corpus
from openpyxl import Workbook

from getittaxed import __version__
from getittaxed.config import DEFAULTS
from getittaxed.ledger import Ledger
from getittaxed.relations import schema_family_id
from getittaxed.requirements import make_manifest
from getittaxed.service import Application
from getittaxed.workbooks import inspect_template


SCHEMA = 1
SHEET = "Population audit"
RESERVE_BYTES = 512 * 1024 ** 2
DECLARATION = "Synthetic financial execution with an imported independently authored plan; no live AI interpretation"


def _need(condition, reason):
    if not condition:
        raise AssertionError(reason)


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def engine_identity():
    from source_identity import capture
    digest = hashlib.sha256()
    for path in sorted((ROOT / "engine" / "getittaxed").rglob("*.py")):
        digest.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0")
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=5, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        head = None
    return {**capture(), "engine_version": __version__, "git_head": head,
            "engine_python_sources_sha256": digest.hexdigest(), "benchmark_sha256": _hash(__file__)}


def prepare_contract(workspace):
    """Author the fixture contract; bind a whole current schema family, not filenames."""
    workspace = Path(workspace)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET
    instructions = {
        "A1": DECLARATION,
        "A2": "Count every current detail record from every workbook in SOURCE.",
        "A3": "Sum Amount across the same complete current detail population.",
        "A4": "Average Amount per detail record: divide the current total by the current count.",
        "A5": "Source row 1 contains the Record ID and Amount headings; it is not a transaction.",
    }
    for address, text in instructions.items():
        sheet[address] = text
    sheet["B2"].number_format = "0"
    sheet["B3"].number_format = "0.00"
    sheet["B4"] = "=B3/B2"
    sheet["B4"].number_format = "0.0000"
    master = workspace / "synthetic-master.xlsx"
    workbook.save(master)
    template = inspect_template(master)
    family = schema_family_id({"columns": ["Record ID", "Amount"]})
    tasks, requirements = [], []
    header_reference = {"sheet": SHEET, "cell": "A5", "text": instructions["A5"]}
    for row, aggregate in ((2, "count"), (3, "sum")):
        reference = {"sheet": SHEET, "cell": f"A{row}", "text": instructions[f"A{row}"]}
        operation = {"type": "aggregate", "aggregate": aggregate,
                     "relation": {"type": "family", "family_id": family,
                                  "header": corpus.fixture_header(header_reference)}}
        if aggregate == "sum":
            operation["field"] = "Amount"
        tasks.append({"id": f"{SHEET}!B{row}", "sheet": SHEET, "target": f"B{row}",
                      "kind": "aggregate", "depends_on": [], "operation": operation,
                      "requirement_refs": [reference, header_reference]})
        requirements.append({"sheet": SHEET, "target": f"B{row}", "metric": aggregate,
                             "description": instructions[f"A{row}"], "refs": [reference, header_reference]})
    cells = []
    for cell in template["sheets"][0]["cells"]:
        address = cell["address"]
        entry = {"sheet": SHEET, "cell": address, "reason": "Independently authored synthetic requirement"}
        if address in {"B2", "B3"}:
            entry.update(kind="output", task_id=f"{SHEET}!{address}")
        elif cell.get("formula"):
            # The ordinary import path attaches the original formula and its
            # verified upstream dependencies. The benchmark does not run it.
            entry.update(kind="unresolved")
        else:
            entry.update(kind="static" if cell.get("value") not in (None, "") else "blank")
        cells.append(entry)
    manifest = make_manifest(template, requirements)
    plan = {"version": 1, "template_sha256": template["sha256"], "scope": {},
            "tasks": tasks, "cells": cells, "issues": [], "requirement_manifest": manifest}
    plan_path = workspace / "independently-authored-plan.json"
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    return master, plan_path, manifest


def _numeric_cells(path):
    """Read the tiny published worksheet with an independent raw OOXML reader."""
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
    result = {}
    for cell in root.iter(f"{{{corpus.NS}}}c"):
        value = cell.find(f"{{{corpus.NS}}}v")
        if cell.attrib.get("r") in {"B2", "B3", "B4"}:
            _need(value is not None and value.text is not None, "A published financial cell lacks its saved numeric value")
            result[cell.attrib["r"]] = decimal.Decimal(value.text)
    return result


def _check_population(evidence, tables, files, rows):
    expected_count = files * rows
    _need(evidence.get("source_count") == expected_count + files and evidence.get("selected_count") == expected_count
          and evidence.get("relation_count") == expected_count, "A financial result omitted source records")
    _need(not any(evidence.get("excluded_rows", {}).values()), "The full-population benchmark unexpectedly excluded records")
    inputs = evidence.get("inputs", [])
    _need(len(inputs) == files and {entry["id"] for entry in inputs} == set(tables),
          "A financial result omitted or duplicated a source workbook")
    expected_rows = list(range(2, rows + 2))
    for entry in inputs:
        table = tables[entry["id"]]
        _need(entry["path"] == table["path"] and entry["sha256"] == table["sha256"],
              "Financial source identity differs from the independently checked workbook")
        _need(entry.get("row_count") == rows + 1 and entry.get("selected_rows") == expected_rows
              and entry.get("excluded_rows") == {"source_header": [1]},
              "Financial input selection differs from the complete physical detail population")
        decisions = entry.get("header_decisions", [])
        _need(len(decisions) == 1 and decisions[0]["row"] == 1 and decisions[0]["mode"] == "header"
              and decisions[0]["cells"] == corpus.HEADER_CELLS,
              "Financial exclusion does not bind the exact synthetic source headings")
    # Bitmaps prove every selected compound row identity exactly once without
    # materializing another set of every source record in the benchmark itself.
    observed = {}
    selected = evidence.get("selected_rows", [])
    _need(len(selected) == expected_count, "Financial row evidence has the wrong population size")
    for compound in selected:
        _need(isinstance(compound, list) and len(compound) == 1 and len(compound[0]) == 2,
              "Unexpected compound row identity in a simple full-family aggregate")
        table_id, row = compound[0]
        _need(table_id in tables and type(row) is int and 2 <= row < rows + 2,
              "Financial evidence cites a record outside the physical source population")
        bit = 1 << (row - 2)
        _need(not observed.get(table_id, 0) & bit, "Financial evidence duplicates a source record")
        observed[table_id] = observed.get(table_id, 0) | bit
    complete = (1 << rows) - 1
    _need(len(observed) == files and all(value == complete for value in observed.values()),
          "Financial evidence leaves physical source records unaccounted")
    return {"source_workbooks": len(inputs), "selected_records": len(selected),
            "every_physical_detail_row_selected_once": True, "excluded_records": 0,
            "explicitly_excluded_heading_rows": files}


def verify_execution(workspace, files, rows, run_id):
    """Independently check original sources, task population and saved workbook values."""
    workspace = Path(workspace)
    directory = workspace / "application" / "runs" / run_id
    record = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    _need(record["status"] == "verified", "Application did not complete a verified synthetic audit: "
          + json.dumps({"status": record["status"], "issues": record.get("issues", [])[:3]}, default=str))
    _need(not record["issues"] and len(record["reports"]) == 1, "The synthetic audit is incomplete or has unexpected branch reports")
    inventory = json.loads((directory / "source-inventory.json").read_text(encoding="utf-8"))
    proof = corpus._verify(inventory, workspace / "corpus" / "SOURCE", files, rows)
    count = files * rows
    expected = {"B2": decimal.Decimal(count), "B3": decimal.Decimal(count * (count + 1)) / 200,
                "B4": decimal.Decimal(count + 1) / 200}
    report_path = Path(record["reports"][0])
    saved = _numeric_cells(report_path)
    _need(saved == expected, "Saved financial report values differ from independent physical/closed-form expectations")
    account_paths = list(Path(record["output_dir"]).glob("*-accountability.json"))
    _need(len(account_paths) == 1, "The application did not retain exactly one complete accountability ledger")
    accountability = json.loads(account_paths[0].read_text(encoding="utf-8"))
    outcome = accountability["tasks"]
    _need(accountability["status"] == "verified" and outcome["status"] == "verified"
          and not accountability["issues"] and not outcome["issues"], "Task or publication accountability is incomplete")
    _need(set(outcome["results"]) == {f"{SHEET}!{cell}" for cell in expected}, "An expected aggregate or dependent formula is missing")
    _need(all(attempt == 1 for attempt in outcome["attempts"].values()), "An ordinary synthetic calculation unexpectedly required repairs")
    tables = {table["id"]: table for table in inventory["tables"]}
    populations = {}
    for cell, value in expected.items():
        result = outcome["results"][f"{SHEET}!{cell}"]
        _need(decimal.Decimal(result["value"]) == value, "A retained task value differs from the independent expected amount")
        if cell != "B4":
            populations[cell] = _check_population(result["evidence"], tables, files, rows)
    cells = {(cell["sheet"], cell["cell"]): cell for cell in accountability["cells"]}
    _need(all(cells[SHEET, cell]["status"] == "verified" for cell in expected), "An intended output cell is not verified")
    persisted_plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    formula = next(task for task in persisted_plan["tasks"] if task["target"] == "B4")
    _need(set(formula["depends_on"]) == {f"{SHEET}!B2", f"{SHEET}!B3"},
          "The preserved formula did not consume both independently verified upstream tasks")
    ledger = Ledger(workspace / "application" / "audit.db")
    events = ledger.events(run_id)
    _need(sum(event["kind"] == "attempt.verified" for event in events) == 3, "Missing independent verified task receipts")
    _need(sum(event["kind"] == "publication.verified" for event in events) == 1, "The saved report has no successful publication receipt")
    _need(not (directory / "model-budget.sqlite").exists(), "A model budget appeared in a no-model authored-plan benchmark")
    corpus_hash = hashlib.sha256()
    for entry in sorted(inventory["files"], key=lambda x: x["path"]):
        corpus_hash.update(entry["path"].encode("utf-8") + b"\0" + bytes.fromhex(entry["sha256"]))
    return {"physical_corpus_sha256": corpus_hash.hexdigest(), "independent_source_accounting": proof, "source_index_version": inventory["index_version"],
            "source_inventory_sha256": inventory["sha256"], "financial_values": {
                cell: {"expected": str(expected[cell]), "saved": str(saved[cell])} for cell in expected},
            "populations": populations, "application_status": record["status"], "verified_tasks": 3,
            "dependent_formula_tasks": 1, "published_reports": 1, "model_requests": 0,
            "report_sha256": _hash(report_path), "accountability_sha256": _hash(account_paths[0]),
            "raw_run_record": str((directory / "run.json").relative_to(workspace)), "passed": True}


def execute_case(workspace, files, rows=2, *, workers=2, timeout_seconds=1800,
                 task_timeout_seconds=600, reserve_bytes=RESERVE_BYTES, progress=None, repeat=False):
    corpus._positive(files, "Workbook count")
    corpus._positive(rows, "Rows per workbook")
    corpus._positive(workers, "Worker count")
    if type(reserve_bytes) is not int or reserve_bytes < 0:
        raise ValueError("Storage reserve must be a nonnegative integer")
    workspace = Path(workspace).resolve()
    if workspace.exists() and any(workspace.iterdir()):
        raise ValueError("A financial execution measurement requires a new empty workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    identity = engine_identity()
    began = time.perf_counter()
    source, generation = corpus.generate_corpus(workspace / "corpus", files, rows,
                                                reserve_bytes=reserve_bytes, progress=progress)
    master, plan, manifest = prepare_contract(workspace)
    app = Application(workspace / "application")
    settings = copy.deepcopy(DEFAULTS)
    settings.update(network_mode="offline", allow_remote_ai=False, profiles=[], roles={}, max_workers=workers,
                    worker_selection="manual", repair_limit=0, max_tool_calls=1, max_tokens_per_run=1,
                    run_timeout_seconds=timeout_seconds, task_timeout_seconds=task_timeout_seconds)
    settings["updates"].update(auto_check=False, auto_download=False)
    app.store.save(settings)
    def measure(phase):
        started = time.perf_counter()
        last_progress = started - 10
        run = app.start({"template_path": str(master), "source_path": str(source), "output_dir": str(workspace / ("reports" if phase == "cold" else "repeat-reports")),
                         "plan_path": str(plan), "demonstration": True}, authored_requirements=manifest)["run_id"]
        while run in app.active:
            now = time.perf_counter()
            if now - started > timeout_seconds + 10:
                app.cancel(run)
                raise TimeoutError("The complete application exceeded the benchmark deadline")
            if shutil.disk_usage(workspace).free <= reserve_bytes:
                app.cancel(run)
                raise OSError("Financial benchmark stopped before consuming its free-storage reserve")
            if progress and now - last_progress >= 10:
                state = app.record(run)
                progress({"phase": "application", "execution": phase, "status": state["status"],
                          "progress": state.get("progress"), "elapsed_seconds": round(now - started, 3)})
                last_progress = now
            time.sleep(0.1)
        application_seconds = time.perf_counter() - started

        verified_started = time.perf_counter()
        verified = verify_execution(workspace, files, rows, run)
        verification_seconds = time.perf_counter() - verified_started
        _need(engine_identity() == identity, "Application source changed during this measurement; rerun against one fixed source")
        return {**verified, "phase": phase, "application_seconds": round(application_seconds, 6),
                "independent_verification_seconds": round(verification_seconds, 6)}
    try:
        cold = measure("cold")
        warm = measure("warm") if repeat else None
        if warm:
            _need(warm["raw_run_record"] != cold["raw_run_record"], "Repeat reused the initial run")
            for key in ("physical_corpus_sha256", "financial_values", "populations"):
                _need(cold[key] == warm[key], f"Repeat changed {key}")
    finally:
        app.shutdown()
    comparison = {} if warm is None else {
        "repeat_scope": "A second complete run in the same live application with unchanged physical inputs. Each "
                        "audit captures its own evidence. OS page caching is uncontrolled. No speedup is assumed.",
        "warm_run": warm}
    return {"schema": SCHEMA, "measured_at": datetime.now(timezone.utc).isoformat(), "measurement": DECLARATION,
            "workload": {"physical_xlsx_files": files, "distinct_semantic_contents": files, "rows_per_file": rows,
                         "detail_records": files * rows, "aggregate_tasks": 2, "dependent_formula_tasks": 1},
            "not_established": ["Live AI interpretation or provider acceptance", "Anna's actual H1 financial acceptance",
                                "Anna's hardware performance", "GPU inference", "Large task-graph scalability",
                                "Arbitrary Excel features, companies or future templates"],
            "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine(),
                     "python": platform.python_version(), "logical_cpus": os.cpu_count()},
            "code_identity": identity, "execution_settings": {"max_workers": workers, "repair_limit": 0,
                "network_mode": "offline", "task_timeout_seconds": task_timeout_seconds, "run_timeout_seconds": timeout_seconds},
            "generation_seconds": round(generation, 6),
            "total_seconds": round(time.perf_counter() - began, 6), "workspace_footprint": corpus.footprint(workspace), **cold, **comparison}


def storage_preflight(parent, files, rows, *, pilot_files=100, reserve_bytes=RESERVE_BYTES,
                      workers=2, timeout_seconds=1800, task_timeout_seconds=600):
    corpus._positive(files, "Workbook count")
    corpus._positive(pilot_files, "Pilot workbook count")
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    pilot_files = min(files, pilot_files)
    with tempfile.TemporaryDirectory(prefix="getittaxed-financial-pilot-", dir=parent) as directory:
        pilot = execute_case(Path(directory), pilot_files, rows, reserve_bytes=reserve_bytes, workers=workers,
                             timeout_seconds=timeout_seconds, task_timeout_seconds=task_timeout_seconds)
        size = pilot["workspace_footprint"]
        measured_bytes = max(size["logical_bytes"], size["allocated_bytes"] or 0)
    estimated = math.ceil(measured_bytes * files / pilot_files * 1.25)
    free = shutil.disk_usage(parent).free
    return {"pilot_files": pilot_files, "requested_files": files, "rows_per_file": rows,
            "pilot_passed": pilot["passed"], "pilot_application_seconds": pilot["application_seconds"],
            "pilot_workspace_footprint": size, "estimated_full_workload_bytes": estimated,
            "storage_safety_multiplier": 1.25, "reserved_free_bytes": reserve_bytes,
            "observed_free_bytes": free, "storage_estimate_fits": estimated + reserve_bytes <= free,
            "estimate_scope": "A complete synthetic application pilot, including sources, snapshots, row stores, task receipts and saved reports. "
                              "Linear storage projection is not a memory/performance guarantee or acceptance of the requested full workload."}


def benchmark(workspace, files, rows=2, *, pilot_files=100, reserve_bytes=RESERVE_BYTES,
              workers=2, timeout_seconds=1800, task_timeout_seconds=600, progress=None, repeat=False):
    workspace = Path(workspace).resolve()
    if workspace.exists() and any(workspace.iterdir()):
        raise ValueError("A financial execution measurement requires a new empty workspace")
    preflight = storage_preflight(workspace.parent, files, rows, pilot_files=pilot_files,
        reserve_bytes=reserve_bytes, workers=workers, timeout_seconds=timeout_seconds, task_timeout_seconds=task_timeout_seconds)
    if progress:
        progress({"phase": "preflight", **preflight})
    if not preflight["storage_estimate_fits"]:
        raise ValueError("Complete financial execution does not fit the free-storage reserve: " + json.dumps(preflight))
    result = execute_case(workspace, files, rows, reserve_bytes=reserve_bytes, workers=workers,
                          timeout_seconds=timeout_seconds, task_timeout_seconds=task_timeout_seconds, progress=progress, repeat=repeat)
    return {**result, "preflight": preflight}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--files", type=int, default=1000)
    parser.add_argument("--rows-per-file", type=int, default=2)
    parser.add_argument("--pilot-files", type=int, default=100)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--reserve-bytes", type=int, default=RESERVE_BYTES)
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--task-timeout-seconds", type=int, default=600)
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--repeat", action="store_true", help="Run a second complete audit with the same application and corpus")
    args = parser.parse_args()
    if args.report.resolve().is_relative_to((args.workspace / "corpus" / "SOURCE").resolve()):
        parser.error("The receipt must be outside SOURCE")
    options = {"pilot_files": args.pilot_files, "reserve_bytes": args.reserve_bytes,
               "workers": args.workers, "timeout_seconds": args.timeout_seconds,
               "task_timeout_seconds": args.task_timeout_seconds}
    try:
        if args.preflight_only:
            result = {"measurement": "Complete-application storage pilot only; requested workload not executed", "passed": False,
                      "preflight": storage_preflight(args.workspace.parent, args.files, args.rows_per_file, **options)}
        else:
            result = benchmark(args.workspace, args.files, args.rows_per_file, repeat=args.repeat, **options,
                               progress=lambda value: print(json.dumps(value), flush=True))
    except Exception as exc:
        result = {"passed": False, "measurement": DECLARATION, "error": str(exc), "error_type": type(exc).__name__}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result.get("passed") or args.preflight_only and "error" not in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
