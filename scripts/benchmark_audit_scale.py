"""Run an authored population audit through the ordinary application pipeline.

This consumes benchmark_unique_workbooks.py's distinct XLSX corpus. It measures
indexing, scope discovery, persisted scheduling, independent task verification,
formula dependencies, and final report publication together. Its tiny template,
plan and separate acceptance manifest are authored synthetic fixtures, not a
model-generated interpretation or evidence of acceptance of a customer audit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sqlite3
import sys
import threading
import time
import zipfile
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "scripts"))

from benchmark_unique_workbooks import NS, _positive, _source_path, footprint, raw_records, fixture_header, HEADER_CELLS
from getittaxed import __version__
from getittaxed.config import atomic_json
from getittaxed.ledger import task_receipt
from getittaxed.relations import schema_family_id
from getittaxed.requirements import make_manifest
from getittaxed.service import Application
from getittaxed.workbooks import inspect_template
from openpyxl import Workbook
from openpyxl.styles import PatternFill


SHEET = "Population reconciliation"
COUNT_TASK, SUM_TASK, MEAN_TASK = (f"{SHEET}!B{row}" for row in (2, 3, 4))
BOUNDARY = (
    "Authored synthetic plan and independently authored requirement manifest; "
    "ordinary Application indexing, scheduling, verification and workbook publication. "
    "No live model planning, customer financial acceptance, or performance at an "
    "unmeasured scale or on another computer is inferred from this workload."
)


def read_corpus(corpus):
    corpus = Path(corpus).resolve()
    marker = json.loads((corpus / "unique-workbook-corpus.json").read_text(encoding="utf-8"))
    files = _positive(marker.get("physical_files"), "Physical workbook count")
    rows = _positive(marker.get("rows_per_file"), "Rows per workbook")
    if marker != {"schema": 1, "format": "xlsx", "physical_files": files,
                  "distinct_semantic_contents": files, "rows_per_file": rows,
                  "generation_complete": True}:
        raise ValueError("A completed, genuinely unique XLSX benchmark corpus is required")
    source = corpus / "SOURCE"
    if not source.is_dir() or source.is_symlink():
        raise ValueError("The corpus SOURCE must be an existing regular directory")
    return source, files, rows


def source_oracle(source, files, rows, database):
    """Independent XML arithmetic and disk-backed exact population identity.

    This does not call the engine's source reader, selector or arithmetic. The
    manifest stays on disk instead of keeping a second million-file map in RAM.
    """
    started = time.perf_counter()
    raw_count, raw_total = 0, Decimal(0)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE original_files(path TEXT PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, "
                   "rows INTEGER NOT NULL, table_id TEXT UNIQUE, indexed INTEGER NOT NULL DEFAULT 0)")
        for ordinal in range(files):
            path = _source_path(source, ordinal)
            if path.is_symlink() or not path.is_file():
                raise AssertionError("An expected physical workbook is missing or is a link")
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            count = 0
            for source_row, identity, amount in raw_records(path):
                if (source_row != count + 2 or identity != f"txn-{ordinal}-{count}"
                        or amount * 100 != ordinal * rows + count + 1):
                    raise AssertionError("A source workbook differs from its synthetic transaction population")
                raw_count += 1
                count += 1
                raw_total += amount
            if count != rows:
                raise AssertionError("A source workbook lost or repeated detail records")
            try:
                db.execute("INSERT INTO original_files(path,sha256,rows) VALUES(?,?,?)",
                           (path.relative_to(source).as_posix(), digest, count))
            except sqlite3.IntegrityError as exc:
                raise AssertionError("The corpus repeats a physical path or workbook content") from exc
        physical = 0
        for parent, directories, filenames in os.walk(source, followlinks=False):
            if any((Path(parent) / name).is_symlink() for name in directories):
                raise AssertionError("Source corpus contains a directory link")
            for name in filenames:
                path = Path(parent) / name
                if path.is_symlink() or not db.execute("SELECT 1 FROM original_files WHERE path=?",
                        (path.relative_to(source).as_posix(),)).fetchone():
                    raise AssertionError("Source corpus contains an unexpected physical file")
                physical += 1
        expected_count = files * rows
        expected_total = Decimal(expected_count * (expected_count + 1)) / 200
        if physical != files or raw_count != expected_count or raw_total != expected_total:
            raise AssertionError("Independent XML arithmetic disagrees with the closed-form corpus oracle")
    return {"physical_files": files, "distinct_source_hashes": files, "detail_records": raw_count,
            "decimal_sum": str(raw_total), "decimal_mean": str(raw_total / raw_count),
            "raw_xml_seconds": time.perf_counter() - started,
            "manifest": str(database), "passed": True}


def prepare_workload(workspace, source):
    """Keep the acceptance obligations separate from executable task construction."""
    template = workspace / "Population_Master.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET
    sheet["A1"] = ("Include every transaction in every SOURCE workbook; preserve every record without deduplication. "
                   "Source row 1 contains the Record ID and Amount headings, not a transaction.")
    sheet["A2"] = "Count of all source transactions"
    sheet["A3"] = "Sum of all source Amount values"
    sheet["A4"] = "Mean Amount for the complete population"
    sheet["B4"] = "=B3/B2"
    for cell in ("B2", "B3", "B4"):
        sheet[cell].fill = PatternFill("solid", fgColor="E8F3ED")
        sheet[cell].number_format = "0.0000"
    workbook.save(template)
    workbook.close()
    inspected = inspect_template(template)
    references = {cell: {"sheet": SHEET, "cell": cell, "text": sheet[cell].value}
                  for cell in ("A1", "A2", "A3")}

    # These are independent fixture obligations, not inferred from task output.
    manifest = make_manifest(inspected, [
        {"sheet": SHEET, "target": "B2", "metric": "count", "description": references["A2"]["text"],
         "refs": [references["A1"], references["A2"]]},
        {"sheet": SHEET, "target": "B3", "metric": "sum", "description": references["A3"]["text"],
         "refs": [references["A1"], references["A3"]]},
    ])
    relation = {"type": "family", "family_id": schema_family_id({"columns": ["Record ID", "Amount"]}),
                "header": fixture_header(references["A1"])}
    tasks = []
    for target, metric, instruction in (("B2", "count", "A2"), ("B3", "sum", "A3")):
        operation = {"type": "aggregate", "relation": relation, "aggregate": metric,
                     "filters": [], "scope_fields": {}, "deduplicate": False}
        if metric == "sum":
            operation["field"] = "Amount"
        tasks.append({"id": f"{SHEET}!{target}", "sheet": SHEET, "target": target,
                      "kind": "aggregate", "depends_on": [], "operation": operation,
                      "requirement_refs": [references["A1"], references[instruction]]})
    targets = {task["target"]: task["id"] for task in tasks}
    cells = []
    for cell in inspected["sheets"][0]["cells"]:
        address = cell["address"]
        item = {"sheet": SHEET, "cell": address,
                "kind": "static" if cell.get("value") not in (None, "") else "blank",
                "reason": "Preserve the authored workload's original instructions and formatting."}
        if address in targets:
            item.update(kind="output", task_id=targets[address], reason="Source-backed population output.")
        if cell.get("formula"):
            item.update(kind="unresolved", reason="The application must compile the original formula dependencies.")
        cells.append(item)
    plan = {"version": 1, "template_sha256": inspected["sha256"], "scope": {}, "tasks": tasks,
            "cells": cells, "issues": []}
    plan_path = workspace / "authored-plan.json"
    atomic_json(plan_path, plan)
    atomic_json(workspace / "independent-requirements.json", manifest)
    return {"template_path": str(template), "source_path": str(source),
            "output_dir": str(workspace / "Reports"), "plan_path": str(plan_path),
            "demonstration": True}, manifest


def _process_tree_rss():
    """Sample this harness and descendants on Linux; never invent other-host data."""
    if not Path("/proc/self/status").is_file():
        return None
    entries = {}
    for directory in Path("/proc").iterdir():
        if not directory.name.isdigit():
            continue
        try:
            status = dict(line.split(":", 1) for line in (directory / "status").read_text().splitlines())
            entries[int(directory.name)] = (int(status["PPid"]), int(status.get("VmRSS", "0 kB").split()[0]) * 1024)
        except (OSError, KeyError, ValueError):
            continue
    included = {os.getpid()}
    while True:
        found = {pid for pid, (parent, _) in entries.items() if parent in included}
        if found <= included:
            break
        included.update(found)
    return sum(entries[pid][1] for pid in included if pid in entries)


def engine_digest():
    value = hashlib.sha256()
    for path in sorted((ROOT / "engine" / "getittaxed").rglob("*.py")):
        value.update(path.relative_to(ROOT / "engine").as_posix().encode() + b"\0" + path.read_bytes())
    return value.hexdigest()


def verify_inventory(inventory, database, files, rows):
    if inventory.get("errors") or len(inventory["files"]) != files or len(inventory["tables"]) != files:
        raise AssertionError("Application catalog omitted a source, repeated a table, or reported extraction errors")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE original_files SET indexed=0,table_id=NULL")
        for item in inventory["files"]:
            updated = db.execute("UPDATE original_files SET indexed=1 WHERE path=? AND sha256=? AND indexed=0",
                                 (item["path"], item["sha256"])).rowcount
            if updated != 1:
                raise AssertionError("Application source inventory differs from the independent physical-file manifest")
        for table in inventory["tables"]:
            if (table["sheet"] != "Transactions" or table["row_count"] != rows + 1
                    or set(table["columns"]) != {"Record ID", "Amount"}):
                raise AssertionError("Application transaction table differs from the independent source shape")
            updated = db.execute("UPDATE original_files SET table_id=? WHERE path=? AND sha256=? AND table_id IS NULL",
                                 (table["id"], table["path"], table["sha256"])).rowcount
            if updated != 1:
                raise AssertionError("Application table provenance repeats or omits a physical source")
        if db.execute("SELECT COUNT(*) FROM original_files WHERE indexed=1 AND table_id IS NOT NULL").fetchone()[0] != files:
            raise AssertionError("Application inventory has incomplete independent source coverage")


def verify_population_evidence(evidence, database, files, rows):
    count = files * rows
    if (evidence.get("source_count") != count + files or evidence.get("matching_records") != count
            or evidence.get("relation_count") != count or evidence.get("selected_count") != count
            or len(evidence.get("inputs", [])) != files or len(evidence.get("selected_rows", [])) != count
            or any(evidence.get("excluded_rows", {}).values()) or evidence.get("population_exclusions")):
        raise AssertionError("A financial receipt does not account for the complete requested population")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TEMP TABLE selected(table_id TEXT,row INTEGER,PRIMARY KEY(table_id,row))")
        db.execute("CREATE TEMP TABLE source_inputs(table_id TEXT PRIMARY KEY)")
        for item in evidence["inputs"]:
            original = db.execute("SELECT path,sha256,rows FROM original_files WHERE table_id=?", (item["id"],)).fetchone()
            if (original != (item["path"], item["sha256"], item["row_count"] - 1)
                    or item["sheet"] != "Transactions" or item["selected_rows"] != list(range(2, rows + 2))
                    or item["excluded_rows"] != {"source_header": [1]} or item.get("detail_key_exclusions")):
                raise AssertionError("A receipt input changed source identity, row inclusion, or exclusions")
            decisions = item.get("header_decisions", [])
            if (len(decisions) != 1 or decisions[0]["row"] != 1 or decisions[0]["mode"] != "header"
                    or decisions[0]["cells"] != HEADER_CELLS):
                raise AssertionError("A receipt changed the exactly authored synthetic heading exclusion")
            try:
                db.execute("INSERT INTO source_inputs VALUES(?)", (item["id"],))
            except sqlite3.IntegrityError as exc:
                raise AssertionError("A receipt counted the same source input twice") from exc
        for refs in evidence["selected_rows"]:
            if not isinstance(refs, list) or len(refs) != 1 or len(refs[0]) != 2:
                raise AssertionError("The union receipt changed original row provenance")
            table, row = refs[0]
            if type(row) is not int or not 2 <= row < rows + 2 or not db.execute(
                    "SELECT 1 FROM source_inputs WHERE table_id=?", (table,)).fetchone():
                raise AssertionError("The union receipt refers to an unknown original record")
            try:
                db.execute("INSERT INTO selected VALUES(?,?)", (table, row))
            except sqlite3.IntegrityError as exc:
                raise AssertionError("A receipt repeats an original selected record") from exc


def verify_saved_report(path, oracle, template_path=None):
    """Inspect the published OOXML directly, including its original formula cache."""
    with zipfile.ZipFile(path) as package:
        root = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
    cells = {cell.attrib["r"]: cell for cell in root.iter(f"{{{NS}}}c")}
    expected = {"B2": Decimal(oracle["detail_records"]), "B3": Decimal(oracle["decimal_sum"]),
                "B4": Decimal(oracle["decimal_mean"])}
    for location, value in expected.items():
        raw = cells.get(location)
        cached = raw.find(f"{{{NS}}}v") if raw is not None else None
        if cached is None or cached.text is None or Decimal(cached.text) != value:
            raise AssertionError(f"Published {location} differs from the independent source oracle")
    formula = cells["B4"].find(f"{{{NS}}}f")
    if formula is None or formula.text != "B3/B2":
        raise AssertionError("Published mean does not preserve the original dependency formula")
    originals = {}
    if template_path is not None:
        with zipfile.ZipFile(template_path) as package:
            source = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
        originals = {cell.attrib["r"]: cell for cell in source.iter(f"{{{NS}}}c")}
    for location in ("A1", "A2", "A3", "A4"):
        if location not in cells or cells[location].find(f"{{{NS}}}is/{{{NS}}}t") is None:
            raise AssertionError("Published report lost an original instruction")
        if originals and ([node.text for node in cells[location].iter(f"{{{NS}}}t")]
                          != [node.text for node in originals[location].iter(f"{{{NS}}}t")]):
            raise AssertionError("Published report changed the original instruction wording")
    return {"count": str(expected["B2"]), "sum": str(expected["B3"]), "mean": str(expected["B4"]),
            "preserved_formula": formula.text, "passed": True}


def verify_run(record, data_dir, oracle):
    files, rows = oracle["physical_files"], oracle["detail_records"] // oracle["physical_files"]
    if record.get("status") != "verified" or record.get("issues") or len(record.get("reports", [])) != 1:
        raise AssertionError(f"Ordinary application did not complete one clean audit: {record.get('status')}; {record.get('issues')}")
    if (record.get("demonstration") is not True or record.get("model_acceptance") is not False
            or record.get("requirements_origin") != "independently_authored"):
        raise AssertionError("The authored workload lost its explicit demonstration and requirement-provenance boundary")
    summary = record["summary"]
    if (summary.get("source_files") != files or summary.get("source_tables") != files
            or summary.get("verified_cells") != 3 or summary.get("required_cells") != 3
            or summary.get("unresolved_cells") != 0 or summary.get("repairs") != 0):
        raise AssertionError("Application summary differs from the independently authored obligations")
    output = Path(record["output_dir"])
    inventory = json.loads((output / "source-inventory.json").read_text(encoding="utf-8"))
    verify_inventory(inventory, oracle["manifest"], files, rows)
    with closing(sqlite3.connect(Path(data_dir) / "audit.db")) as db, db:
        db.row_factory = sqlite3.Row
        tasks = [{**dict(row), "receipt": task_receipt(db, row)} for row in db.execute(
            "SELECT run,branch,logical,task_id,state,attempts,receipt FROM audit_tasks WHERE run=?", (record["run_id"],))]
        publications = list(db.execute("SELECT state,attempts FROM audit_publication WHERE run=?", (record["run_id"],)))
    if {task["task_id"] for task in tasks} != {COUNT_TASK, SUM_TASK, MEAN_TASK} or len(tasks) != 3:
        raise AssertionError("Persisted scheduler did not execute exactly the independently expected tasks")
    for task in tasks:
        receipt = json.loads(task["receipt"] or "{}")
        checks = receipt.get("verification", {})
        if (task["state"] != "verified" or task["attempts"] != 1 or checks.get("passed") is not True
                or not checks.get("checks") or any(c.get("passed", c.get("ok")) is not True for c in checks["checks"])):
            raise AssertionError("A persisted task receipt lacks its initial independently verified execution")
        if task["task_id"] in {COUNT_TASK, SUM_TASK}:
            verify_population_evidence(receipt["result"]["evidence"], oracle["manifest"], files, rows)
    if len(publications) != 1 or publications[0]["state"] != "verified" or publications[0]["attempts"] != 1:
        raise AssertionError("Final workbook publication lacks its own verified durable receipt")
    plan = json.loads((output / "audit-plan.json").read_text(encoding="utf-8"))
    formula_task = next(task for task in plan["tasks"] if task["id"] == MEAN_TASK)
    if set(formula_task["depends_on"]) != {COUNT_TASK, SUM_TASK}:
        raise AssertionError("The application did not compile the original cross-cell dependencies")
    saved = verify_saved_report(record["reports"][0], oracle, record["snapshot_path"])
    return {"source_inventory_sha256": inventory["sha256"], "verified_tasks": 3,
            "persisted_attempts": {task["task_id"]: task["attempts"] for task in tasks},
            "complete_population_receipts": 2, "verified_publications": 1, "saved_workbook": saved,
            "passed": True}


def benchmark(corpus, workspace, *, workers=1, task_timeout=300, run_timeout=1800, progress=None):
    _positive(workers, "Worker count")
    original_engine = engine_digest()
    source, files, rows = read_corpus(corpus)
    workspace = Path(workspace).resolve()
    if workspace == source or source in workspace.parents or workspace in source.parents:
        raise ValueError("The audit workspace must be separate from the source corpus")
    if workspace.exists() and any(workspace.iterdir()):
        raise ValueError("Use an empty audit workspace; existing run evidence is never overwritten")
    workspace.mkdir(parents=True, exist_ok=True)
    atomic_json(workspace / "audit-scale-workload.json", {"version": 1, "corpus": str(source),
                "files": files, "rows_per_file": rows, "acceptance_scope": BOUNDARY})
    oracle = source_oracle(source, files, rows, workspace / "independent-source-manifest.sqlite")
    if progress:
        progress({"phase": "independent_source_oracle", "files": files, "records": oracle["detail_records"]})
    params, manifest = prepare_workload(workspace, source)
    data_dir = workspace / "application-data"
    with ExitStack() as resources:
        events = resources.enter_context((workspace / "application-events.jsonl").open("w", encoding="utf-8"))
        event_lock = threading.Lock()
        def emit(event):
            with event_lock:
                events.write(json.dumps(event, ensure_ascii=False) + "\n")
                events.flush()
        application = Application(data_dir, emit=emit)
        resources.callback(application.shutdown)
        application.store.save({**application.store.get(), "network_mode": "offline", "allow_remote_ai": False,
                                "worker_selection": "manual", "max_workers": workers,
                                "task_timeout_seconds": task_timeout, "run_timeout_seconds": run_timeout})
        peak_rss = _process_tree_rss()
        started = time.perf_counter()
        run_id = application.start(params, authored_requirements=manifest)["run_id"]
        last_status, last_progress = None, 0.0
        while True:
            record = application.dispatch("audit.status", {"run_id": run_id})
            now = time.perf_counter()
            observed_rss = _process_tree_rss()
            if observed_rss is not None:
                peak_rss = max(peak_rss or 0, observed_rss)
            if progress and (record["status"] != last_status or now - last_progress >= 20):
                progress({"phase": "application", "elapsed_seconds": now - started,
                          "status": record["status"], "progress": record.get("progress"),
                          "sampled_tree_rss_bytes": observed_rss})
                last_status, last_progress = record["status"], now
            if not record["invocation_active"]:
                break
            if now - started > run_timeout + 30:
                raise TimeoutError("Application supervisor exceeded the benchmark's run deadline allowance")
            time.sleep(.25)
        elapsed = time.perf_counter() - started
    verification_started = time.perf_counter()
    checked = verify_run(record, data_dir, oracle)
    if engine_digest() != original_engine:
        raise AssertionError("Engine source changed during this measurement; rerun from an unchanged checkout or snapshot")
    result = {"version": 1, "passed": True, "recorded_utc": datetime.now(timezone.utc).isoformat(),
              "acceptance_scope": BOUNDARY, "engine_version": __version__,
              "engine_python_tree_sha256": original_engine, "engine_source_unchanged_during_measurement": True,
              "benchmark_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "host": {"system": platform.system(), "machine": platform.machine(),
                       "python": platform.python_version(), "logical_cpus": os.cpu_count()},
              "workload": {"physical_unique_xlsx_files": files, "rows_per_file": rows,
                           "detail_records": oracle["detail_records"], "output_tasks": 3,
                           "model_planning": False, "authored_requirements": True},
              "application_seconds": elapsed, "application_cache": "initially empty, fresh data directory",
              "configured_workers": workers, "task_timeout_seconds": task_timeout,
              "run_timeout_seconds": run_timeout, "run_id": run_id, "reports": record["reports"],
              "sampled_process_tree_peak_rss_bytes": peak_rss,
              "memory_measurement": "250 ms Linux process-tree RSS samples; includes shared pages more than once; unavailable on other systems",
              "independent_source_oracle": oracle, "pipeline_verification": checked,
              "independent_post_run_verification_seconds": time.perf_counter() - verification_started,
              "retained_workload_storage": footprint(workspace)}
    atomic_json(workspace / "result.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True, help="Completed unique-XLSX benchmark corpus (read only)")
    parser.add_argument("--workspace", type=Path, required=True, help="New empty directory for the ordinary application run")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--task-timeout", type=float, default=300)
    parser.add_argument("--run-timeout", type=float, default=1800)
    args = parser.parse_args(argv)
    def progress(item):
        print(json.dumps(item, ensure_ascii=False), flush=True)
    try:
        result = benchmark(args.corpus, args.workspace, workers=args.workers,
                           task_timeout=args.task_timeout, run_timeout=args.run_timeout, progress=progress)
    except Exception as error:
        progress({"passed": False, "error_type": type(error).__name__, "reason": str(error)})
        return 1
    progress(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
