"""Measure a complete synthetic financial audit, including saved-report checks.

This explicitly authored-plan benchmark measures source indexing, plan validation,
task scheduling, independent verification and report publication. It does not
measure AI interpretation, live-provider accuracy, or a different computer. The
same configurable workload can be run on the intended user's actual machine.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import platform
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT))

from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.utils.cell import get_column_letter

from getittaxed import __version__
from getittaxed.acceptance import _read
from getittaxed.config import atomic_json
from getittaxed.contracts import fingerprint
from getittaxed.hardware import discover_hardware
from getittaxed.relation_schema import schema_family_id
from getittaxed.requirements import make_manifest
from getittaxed.service import Application
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template
from scripts.benchmark_unique_workbooks import (
    GIB, _peak_rss, _positive, _verify, footprint, generate_corpus, raw_records,
    storage_preflight, fixture_header,
)


def amount_threshold(value):
    try:
        result = Decimal(str(value))
    except Exception:
        raise ValueError("Threshold must be a finite decimal") from None
    if not result.is_finite():
        raise ValueError("Threshold must be a finite decimal")
    return result


def implementation_identity():
    """Bind the measurement to its Python implementation, including dirty work."""
    paths = sorted((ROOT / "engine" / "getittaxed").rglob("*.py"))
    paths += [ROOT / "engine" / "requirements.txt", Path(__file__).resolve(),
              ROOT / "scripts" / "benchmark_unique_workbooks.py"]
    files = {str(path.relative_to(ROOT)): sha256_file(path) for path in paths}
    return {"files_sha256": files, "bundle_sha256": fingerprint(files),
            "scope": "Engine Python sources, benchmark implementation and declared dependencies"}


def create_case(workspace, threshold, *, sheet_name="Measured outputs", output_column=4):
    """Author a documented synthetic contract, never used for client data."""
    threshold = amount_threshold(threshold)
    if type(output_column) is not int or not 2 <= output_column <= 16384:
        raise ValueError("Output column must leave a label column and fit Excel")
    workspace = Path(workspace)
    target = get_column_letter(output_column)
    label = get_column_letter(output_column - 1)
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name
    sheet["A1"] = (f"Use every source workbook and preserve every transaction without deduplication. "
                   f"Select records with Amount > {threshold}. Count them in {target}2 and sum Amount in {target}3. "
                   "Source row 1 contains the Record ID and Amount headings, not a transaction.")
    sheet[f"{label}2"] = "Number of selected transactions"
    sheet[f"{label}3"] = "Total amount of selected transactions"
    sheet[f"{label}4"] = "Mean amount of selected transactions"
    for row in (2, 3):
        sheet[f"{target}{row}"].fill = PatternFill("solid", fgColor="E8F3ED")
    sheet[f"{target}4"] = f"={target}3/{target}2"
    template = workspace / "Current_Master.xlsx"
    book.save(template)
    book.close()
    inventory = inspect_template(template)
    declarations, tasks = [], []
    for row, metric in ((2, "count"), (3, "sum")):
        cell = f"{target}{row}"
        refs = [{"sheet": sheet_name, "cell": "A1"},
                {"sheet": sheet_name, "cell": f"{label}{row}"}]
        declarations.append({"sheet": sheet_name, "target": cell, "metric": metric,
                             "description": f"Current selected transaction {metric}", "refs": refs})
        operation = {"type": "aggregate", "aggregate": metric,
                     "relation": {"type": "family", "family_id": schema_family_id(
                         {"columns": ["Record ID", "Amount"]})},
                     "filters": [{"field": "Amount", "op": "gt", "value": str(threshold)}],
                     "deduplicate": False}
        if metric == "sum":
            operation["field"] = "Amount"
        tasks.append({"id": f"{sheet_name}!{cell}", "sheet": sheet_name, "target": cell,
                      "kind": "aggregate", "depends_on": [], "requirement_refs": refs,
                      "operation": operation})
    manifest = make_manifest(inventory, declarations)
    for task in tasks:
        cited = []
        for requirement in manifest["requirements"]:
            if requirement["sheet"] == task["sheet"] and requirement["target"] == task["target"]:
                for reference in requirement["refs"]:
                    if reference not in cited:
                        cited.append(reference)
        task["requirement_refs"] = cited
        task["operation"]["relation"]["header"] = fixture_header(next(ref for ref in cited if ref.get("cell") == "A1"))
    targets = {task["target"]: task["id"] for task in tasks}
    cells = []
    for cell in inventory["sheets"][0]["cells"]:
        address = cell["address"]
        item = {"sheet": sheet_name, "cell": address,
                "kind": "static" if cell.get("value") not in (None, "") else "blank",
                "reason": "Preserve the current synthetic template."}
        if address in targets:
            item.update(kind="output", task_id=targets[address], reason="Current declared output.")
        if cell.get("formula"):
            item.update(kind="unresolved", reason="Retained formula must be independently evaluated.")
        cells.append(item)
    plan = {"version": 1, "template_sha256": inventory["sha256"],
            "scope": {"company": None, "aliases": [], "branches": [], "metadata": {}},
            "cells": cells, "tasks": tasks, "issues": [], "requirement_manifest": manifest}
    path = workspace / "authored-benchmark-plan.json"
    atomic_json(path, plan)
    return {"template_path": str(template), "source_path": str(workspace / "SOURCE"),
            "output_dir": str(workspace / "Reports"), "plan_path": str(path),
            "demonstration": True}, manifest


def verify_run(workspace, record, files, rows, threshold, *, sheet_name, output_column):
    """Read raw physical source XML and saved output independently of task math."""
    workspace, threshold = Path(workspace), amount_threshold(threshold)
    if record.get("status") != "verified" or record.get("issues"):
        raise AssertionError("The complete financial audit did not verify: " + json.dumps(record.get("issues", [])))
    if record.get("requirements_origin") != "independently_authored" or record.get("model_acceptance"):
        raise AssertionError("Benchmark provenance must retain its authored-plan boundary")
    reports = record.get("reports", [])
    branches = record.get("completed_branches", [])
    if len(reports) != 1 or len(branches) != 1 or branches[0].get("report") != reports[0]:
        raise AssertionError("The benchmark must publish exactly its requested unpartitioned report")
    if branches[0].get("status") != "verified" or branches[0].get("issues"):
        raise AssertionError("The saved branch did not pass its financial gate")
    run_dir = workspace / "app-data" / "runs" / record["run_id"]
    inventory = json.loads((run_dir / "source-inventory.json").read_text(encoding="utf-8"))
    source_proof = _verify(inventory, workspace / "SOURCE", files, rows)
    selected_count, selected_total = 0, Decimal(0)
    for path in sorted((workspace / "SOURCE").rglob("*.xlsx")):
        for _, _, amount in raw_records(path):
            if amount > threshold:
                selected_count += 1
                selected_total += amount
    if not selected_count:
        raise AssertionError("This mean benchmark requires a nonempty selected population")
    expected_mean = selected_total / selected_count
    saved = _read(reports[0])
    sheets = {sheet["name"]: sheet for sheet in saved["sheets"]}
    if set(sheets) != {sheet_name}:
        raise AssertionError("Published worksheet structure differs from the current template")
    target = get_column_letter(output_column)
    values = {}
    for row, expected in ((2, Decimal(selected_count)), (3, selected_total), (4, expected_mean)):
        address = f"{target}{row}"
        cell = sheets[sheet_name]["cells"].get(address, {})
        value = cell.get("value", {})
        if value.get("type") != "number" or Decimal(value["value"]) != expected:
            raise AssertionError(f"Saved financial value differs from raw source accounting at {address}")
        if row == 4 and (not cell.get("formula") or cell["formula"][2] != f"{target}3/{target}2"):
            raise AssertionError("The original dependency formula was not preserved")
        values[address] = str(expected)
    ledgers = list(Path(record["output_dir"]).glob("*-accountability.json"))
    if len(ledgers) != 1:
        raise AssertionError("The complete cell accountability ledger is missing or ambiguous")
    accountability = json.loads(ledgers[0].read_text(encoding="utf-8"))
    if accountability.get("status") != "verified" or accountability.get("issues"):
        raise AssertionError("Saved accountability is not verified")
    accounted = {(cell["sheet"], cell["cell"]): cell["status"] for cell in accountability["cells"]}
    if any(accounted.get((sheet_name, address)) != "verified" for address in values):
        raise AssertionError("A financial output lacks verified saved accountability")
    if set(branches[0].get("attempts", {}).values()) != {1}:
        raise AssertionError("The known-answer workload unexpectedly required repair")
    summary = record.get("summary", {})
    if summary.get("source_files") != files or summary.get("source_tables") != files:
        raise AssertionError("The ordinary application omitted a physical source workbook")
    return {"source_accounting": source_proof, "selected_records": selected_count,
            "selected_decimal_total": str(selected_total), "selected_decimal_mean": str(expected_mean),
            "saved_values": values, "saved_report_sha256": saved["sha256"],
            "saved_report": str(Path(reports[0]).relative_to(workspace)),
            "required_outputs": len(values), "all_outputs_verified": True,
            "source_population_complete": True, "repairs": summary.get("repairs"), "passed": True}


def benchmark(workspace, files, rows=2, *, threshold="0", sheet_name="Measured outputs",
              output_column=4, workers=2, timeout=600, reserve_bytes=GIB, progress=None):
    _positive(files, "Workbook count")
    _positive(rows, "Rows per workbook")
    _positive(workers, "Workers")
    _positive(timeout, "Run timeout")
    threshold = amount_threshold(threshold)
    if threshold >= Decimal(files * rows) / 100:
        raise ValueError("The selected threshold would leave the mean without a population")
    workspace = Path(workspace).resolve()
    implementation = implementation_identity()
    preflight = storage_preflight(workspace.parent, files, rows, reserve_bytes=reserve_bytes)
    if not preflight["storage_estimate_fits"]:
        raise ValueError("Requested source workload exceeds observed storage reserve: " + json.dumps(preflight))
    folder, generation = generate_corpus(workspace, files, rows, reserve_bytes=reserve_bytes, progress=progress)
    paths, manifest = create_case(workspace, threshold, sheet_name=sheet_name, output_column=output_column)
    app = Application(workspace / "app-data")
    started = time.monotonic()
    try:
        settings = app.store.get()
        settings.update(worker_selection="manual", max_workers=workers,
                        run_timeout_seconds=timeout, task_timeout_seconds=timeout)
        app.store.save(settings)
        identity = app.start(paths, authored_requirements=manifest)["run_id"]
        deadline = time.monotonic() + timeout + 35
        while identity in app.active:
            if time.monotonic() > deadline:
                app.cancel(identity)
                raise TimeoutError("Application supervisor exceeded the measured audit deadline")
            time.sleep(0.05)
        record = app.record(identity)
        elapsed = time.monotonic() - started
    finally:
        app.shutdown()
    proof_started = time.monotonic()
    proof = verify_run(workspace, record, files, rows, threshold,
                       sheet_name=sheet_name, output_column=output_column)
    proof_elapsed = time.monotonic() - proof_started
    if implementation_identity() != implementation:
        raise RuntimeError("The measured implementation changed during the benchmark; rerun against stable source")
    return {"schema": 1, "measured_at": datetime.now(timezone.utc).isoformat(),
            "engine_version": __version__, "run_id": identity,
            "implementation": implementation,
            "measurement": "Complete explicitly authored synthetic financial audit and independent saved-report reconciliation",
            "interpretation_mode": "independently_authored_plan", "live_model_evaluation": False,
            "excluded_from_measurement": ["AI requirement interpretation", "live-provider financial accuracy",
                                          "other computers", "GPU inference", "actual client audit acceptance"],
            "workload": {"physical_unique_xlsx_files": files, "rows_per_file": rows,
                         "physical_records": files * rows, "threshold": str(threshold),
                         "sheet_name": sheet_name, "output_column": output_column},
            "platform": platform.platform(), "python": platform.python_version(),
            "hardware": discover_hardware(workspace), "preflight": preflight,
            "generation_seconds": round(generation, 6), "application_seconds": round(elapsed, 6),
            "independent_oracle_seconds": round(proof_elapsed, 6),
            "controller_peak_rss_bytes": _peak_rss(),
            "memory_measurement_scope": "Controller process only; spawned worker peak memory is not measured",
            "source_footprint": footprint(folder), "application_footprint": footprint(workspace / "app-data"),
            "verification": proof, "passed": proof["passed"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--files", type=int, default=1000)
    parser.add_argument("--rows-per-file", type=int, default=2)
    parser.add_argument("--threshold", default="0")
    parser.add_argument("--sheet-name", default="Measured outputs")
    parser.add_argument("--output-column", type=int, default=4)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--reserve-bytes", type=int, default=GIB)
    args = parser.parse_args(argv)
    if args.report.resolve().is_relative_to((args.workspace / "SOURCE").resolve()):
        parser.error("The receipt must be outside SOURCE")
    try:
        result = benchmark(args.workspace, args.files, args.rows_per_file, threshold=args.threshold,
                           sheet_name=args.sheet_name, output_column=args.output_column,
                           workers=args.workers, timeout=args.timeout, reserve_bytes=args.reserve_bytes,
                           progress=lambda value: print(json.dumps(value), flush=True))
    except Exception as exc:
        result = {"schema": 1, "passed": False, "error": str(exc), "error_type": type(exc).__name__,
                  "measurement": "Complete synthetic financial audit did not pass", "live_model_evaluation": False}
    atomic_json(args.report, result)
    print(json.dumps(result, indent=2))
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
