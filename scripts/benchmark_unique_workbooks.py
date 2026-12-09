"""Measure genuinely distinct XLSX sources with an independent worksheet oracle.

Each workbook contains different transaction identifiers AND different amounts.
Cold extraction and warm-cache indexing are recorded separately. This measures
source extraction/accounting on the machine that runs it; it does not pretend
that an AI planned an audit, published reports, or ran on Anna's computer.
"""

from __future__ import annotations

import argparse
import decimal
import hashlib
import io
import json
import math
import os
import platform
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from getittaxed import sources
from getittaxed.catalog_proof import verify_catalog
from getittaxed.hardware import discover_hardware


GIB = 1024 ** 3
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
SCHEMA = 1
HEADER_CELLS = [{"column": 1, "value": "Record ID"}, {"column": 2, "value": "Amount"}]


def fixture_header(requirement):
    """The synthetic author declares the generated source's exact first row."""
    return {"mode": "header", "row": 1, "cells": [dict(cell) for cell in HEADER_CELLS],
            "requirement": dict(requirement)}


def _positive(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _entry(name):
    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    return info


def workbook_bytes(ordinal, rows):
    """Deterministic minimal OOXML, without an Excel writer shared by the reader."""
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError("Workbook ordinal must be a nonnegative integer")
    _positive(rows, "Rows per workbook")
    if rows > 1_048_575:
        raise ValueError("Rows plus the heading exceed Excel's worksheet row limit")
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as package:
        package.writestr(_entry("[Content_Types].xml"),
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>')
        package.writestr(_entry("_rels/.rels"),
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>')
        package.writestr(_entry("xl/workbook.xml"),
            f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Transactions" sheetId="1" r:id="rId1"/></sheets></workbook>')
        package.writestr(_entry("xl/_rels/workbook.xml.rels"),
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>')
        with package.open(_entry("xl/worksheets/sheet1.xml"), "w") as sheet:
            sheet.write((f'<worksheet xmlns="{NS}"><sheetData>'
                '<row r="1"><c r="A1" t="inlineStr"><is><t>Record ID</t></is></c>'
                '<c r="B1" t="inlineStr"><is><t>Amount</t></is></c></row>').encode())
            for row in range(rows):
                address = row + 2
                cents = ordinal * rows + row + 1
                amount = f"{cents // 100}.{cents % 100:02}"
                sheet.write((f'<row r="{address}"><c r="A{address}" t="inlineStr"><is><t>'
                    f'txn-{ordinal}-{row}</t></is></c><c r="B{address}"><v>{amount}</v></c></row>').encode())
            sheet.write(b"</sheetData></worksheet>")
    return result.getvalue()


def raw_records(path):
    """Read the generated OOXML independently of Get It Taxed's source reader."""
    with zipfile.ZipFile(path) as package, package.open("xl/worksheets/sheet1.xml") as sheet:
        for event, row in ET.iterparse(sheet, events=("end",)):
            if row.tag != f"{{{NS}}}row":
                continue
            values = []
            for cell in row:
                text = cell.find(f"{{{NS}}}is/{{{NS}}}t")
                value = cell.find(f"{{{NS}}}v")
                values.append(text.text if text is not None else value.text if value is not None else None)
            if row.get("r") == "1":
                if values != ["Record ID", "Amount"]:
                    raise AssertionError("Generated worksheet headings changed")
            else:
                if len(values) != 2 or any(value is None for value in values):
                    raise AssertionError("Generated worksheet row is incomplete")
                yield int(row.attrib["r"]), values[0], decimal.Decimal(values[1])
            row.clear()


def footprint(directory):
    """Report actual logical and filesystem-allocated bytes, without following links."""
    count = logical = allocated = 0
    allocation_known = True
    if not directory.exists():
        return {"files": 0, "logical_bytes": 0, "allocated_bytes": 0}
    for parent, directories, filenames in os.walk(directory, followlinks=False):
        if any((Path(parent) / name).is_symlink() for name in directories):
            raise ValueError("Benchmark workspace contains a directory link")
        for name in filenames:
            path = Path(parent) / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("Benchmark workspace contains a nonregular file")
            stat = path.stat()
            count += 1
            logical += stat.st_size
            if hasattr(stat, "st_blocks"):
                allocated += stat.st_blocks * 512
            else:
                allocation_known = False
    return {"files": count, "logical_bytes": logical,
            "allocated_bytes": allocated if allocation_known else None}


def _peak_rss():
    try:
        import resource
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value * (1 if sys.platform == "darwin" else 1024))
    except ImportError:
        return None


def _source_path(folder, ordinal):
    return folder / f"batch-{ordinal // 1000:06}" / f"source-{ordinal:09}.xlsx"


def generate_corpus(workspace, files, rows, *, reuse=False, reserve_bytes=GIB, progress=None):
    _positive(files, "Workbook count")
    _positive(rows, "Rows per workbook")
    if type(reserve_bytes) is not int or reserve_bytes < 0:
        raise ValueError("Storage reserve must be a nonnegative integer")
    workspace = Path(workspace).resolve()
    marker = workspace / "unique-workbook-corpus.json"
    expected = {"schema": SCHEMA, "format": "xlsx", "physical_files": files,
                "distinct_semantic_contents": files, "rows_per_file": rows}
    if workspace.exists() and any(workspace.iterdir()):
        if not reuse or not marker.is_file():
            raise ValueError("Use an empty workspace, or explicitly reuse a completed benchmark corpus")
        stored = json.loads(marker.read_text(encoding="utf-8"))
        if stored != {**expected, "generation_complete": True}:
            raise ValueError("Existing corpus is incomplete or its parameters differ")
        return workspace / "SOURCE", 0.0
    if reuse:
        raise ValueError("There is no completed benchmark corpus to reuse")
    workspace.mkdir(parents=True, exist_ok=True)
    folder = workspace / "SOURCE"
    folder.mkdir()
    marker.write_text(json.dumps({**expected, "generation_complete": False}) + "\n", encoding="utf-8")
    started = time.monotonic()
    for ordinal in range(files):
        if ordinal % 1000 == 0:
            if shutil.disk_usage(workspace).free <= reserve_bytes:
                raise OSError("Benchmark stopped before consuming the configured free-storage reserve")
        path = _source_path(folder, ordinal)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(workbook_bytes(ordinal, rows))
        if progress and ((ordinal + 1) % 1000 == 0 or ordinal + 1 == files):
            progress({"phase": "generate", "physical_files": ordinal + 1})
    marker.write_text(json.dumps({**expected, "generation_complete": True}) + "\n", encoding="utf-8")
    return folder, time.monotonic() - started


def _verify(inventory, folder, files, rows):
    if inventory["errors"]:
        raise AssertionError({"extraction_errors": inventory["errors"][:10], "count": len(inventory["errors"])})
    if len(inventory["files"]) != files or len(inventory["tables"]) != files:
        raise AssertionError("A physical workbook or its transaction table was omitted")
    catalog_started = time.monotonic()
    verify_catalog(inventory)
    catalog_seconds = time.monotonic() - catalog_started
    started = time.monotonic()
    raw_count = indexed_count = 0
    raw_total = indexed_total = decimal.Decimal(0)
    paths, hashes = set(), set()
    for entry in inventory["files"]:
        relative = entry["path"]
        if relative in paths:
            raise AssertionError("A workbook path was repeated")
        paths.add(relative)
        ordinal = int(Path(relative).stem.removeprefix("source-"))
        if not 0 <= ordinal < files or _source_path(folder, ordinal) != folder / relative:
            raise AssertionError("A workbook is outside the expected generated corpus")
        path = folder / relative
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != entry["sha256"]:
            raise AssertionError("A physical workbook changed after indexing")
        hashes.add(digest)
        count = 0
        for source_row, identity, amount in raw_records(path):
            expected_identity = f"txn-{ordinal}-{count}"
            expected_cents = ordinal * rows + count + 1
            if source_row != count + 2 or identity != expected_identity or amount * 100 != expected_cents:
                raise AssertionError("The physical workbook differs from its synthetic transaction population")
            count += 1
            raw_total += amount
        if count != rows:
            raise AssertionError("A physical workbook lost or repeated detail records")
        raw_count += count
    if len(hashes) != files:
        raise AssertionError("The workload is not made of distinct workbook contents")
    for table in inventory["tables"]:
        ordinal = int(Path(table["path"]).stem.removeprefix("source-"))
        count = 0
        header_count = 0
        for record in sources.iter_records({"tables": [table]}, table["id"]):
            if record["row"] == 1:
                if (header_count or record["values"] != {"Record ID": "Record ID", "Amount": "Amount"}
                        or record["evidence"].get("row_role") != "ambiguous_header"):
                    raise AssertionError("The retained synthetic header differs from the original physical first row")
                header_count += 1
                continue
            if record["row"] != count + 2 or record["values"].get("Record ID") != f"txn-{ordinal}-{count}":
                raise AssertionError("The indexed record identity or source row differs")
            amount = decimal.Decimal(str(record["values"]["Amount"]))
            if amount * 100 != ordinal * rows + count + 1:
                raise AssertionError("An indexed amount differs from its physical transaction")
            indexed_total += amount
            count += 1
        if count != rows or header_count != 1 or table["row_count"] != rows + 1:
            raise AssertionError("An indexed workbook lost or repeated detail records")
        indexed_count += count
    expected_count = files * rows
    expected_total = decimal.Decimal(expected_count * (expected_count + 1)) / 200
    if raw_count != indexed_count or raw_count != expected_count or raw_total != indexed_total or raw_total != expected_total:
        raise AssertionError("Independent physical, indexed and closed-form totals do not reconcile")
    return {"raw_detail_records": raw_count, "indexed_detail_records": indexed_count,
            "retained_inferred_heading_rows": files,
            "raw_decimal_sum": str(raw_total), "indexed_decimal_sum": str(indexed_total),
            "expected_decimal_sum": str(expected_total), "distinct_source_hashes": len(hashes),
            "catalog_verification_seconds": round(catalog_seconds, 6),
            "independent_accounting_seconds": round(time.monotonic() - started, 6)}


def measure_phase(folder, cache, files, rows, *, phase, progress=None):
    if phase not in {"cold", "warm"}:
        raise ValueError("Phase must be cold or warm")
    before = footprint(cache)
    if phase == "cold" and before["files"]:
        raise ValueError("A cold extraction measurement requires an empty cache")
    if phase == "warm" and not before["files"]:
        raise ValueError("A warm-cache measurement requires an existing cache")
    began, cpu_began = time.perf_counter_ns(), time.process_time()

    def event(value):
        if progress and (value["completed"] % 1000 == 0 or value["completed"] == files):
            progress({"phase": phase, "physical_files": value["completed"], "status": value["status"]})

    inventory = sources.index_sources(folder, cache, emit=event)
    elapsed_ns, cpu = time.perf_counter_ns() - began, time.process_time() - cpu_began
    if elapsed_ns < 0:
        raise RuntimeError("The performance clock moved backwards during measurement")
    elapsed = elapsed_ns / 1_000_000_000
    clock = time.get_clock_info("perf_counter")
    peak = _peak_rss()
    proof = _verify(inventory, folder, files, rows)
    after = footprint(cache)
    return {"phase": phase, "cache_before": before, "cache_after": after,
            "index_seconds": round(elapsed, 6), "index_elapsed_nanoseconds": elapsed_ns,
            "index_cpu_seconds": round(cpu, 6),
            "index_files_per_second": round(files / elapsed, 3) if elapsed_ns else None,
            "index_timing_status": "measured" if elapsed_ns else "below_clock_resolution",
            "index_clock": {"name": "perf_counter_ns", "implementation": clock.implementation,
                            "resolution_seconds": clock.resolution, "monotonic": clock.monotonic},
            "process_peak_rss_bytes": peak,
            "source_inventory_sha256": inventory["sha256"], "index_version": inventory["index_version"],
            "row_store_files": len({table["data_path"] for table in inventory["tables"]}),
            "extraction_errors": len(inventory["errors"]), **proof, "passed": True}


def storage_preflight(parent, files, rows, *, pilot_files=4, reserve_bytes=GIB):
    """Measure a small real extraction before projecting the requested workload."""
    _positive(files, "Workbook count")
    _positive(rows, "Rows per workbook")
    _positive(pilot_files, "Pilot workbook count")
    pilot_files = min(files, pilot_files)
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="getittaxed-workbook-pilot-", dir=parent) as temporary:
        workspace = Path(temporary)
        folder, generation = generate_corpus(workspace, pilot_files, rows, reserve_bytes=reserve_bytes)
        phase = measure_phase(folder, workspace / "cache", pilot_files, rows, phase="cold")
        source_bytes = footprint(folder)
        cache_bytes = phase["cache_after"]
        measured_bytes = sum(max(value["logical_bytes"], value["allocated_bytes"] or 0)
                             for value in (source_bytes, cache_bytes))
    free = shutil.disk_usage(parent).free
    estimated = math.ceil(measured_bytes * files / pilot_files * 1.25)
    return {"pilot_files": pilot_files, "requested_files": files, "rows_per_file": rows,
            "pilot_generation_seconds": round(generation, 6), "pilot_cold_index_seconds": phase["index_seconds"],
            "pilot_source_footprint": source_bytes, "pilot_cache_footprint": cache_bytes,
            "estimated_workload_bytes": estimated, "storage_safety_multiplier": 1.25,
            "reserved_free_bytes": reserve_bytes, "observed_free_bytes": free,
            "storage_estimate_fits": estimated + reserve_bytes <= free,
            "estimate_scope": "Pilot extrapolation for source originals, retained snapshots and row stores; not a performance or memory guarantee.",
            "pilot_passed": phase["passed"]}


def benchmark(workspace, files, rows=2, *, phases="both", reuse=False, reserve_bytes=GIB,
              pilot_files=4, progress=None):
    if phases not in {"cold", "warm", "both"}:
        raise ValueError("Phases must be cold, warm or both")
    workspace = Path(workspace).resolve()
    preflight = storage_preflight(workspace.parent, files, rows, pilot_files=pilot_files, reserve_bytes=reserve_bytes)
    if not preflight["storage_estimate_fits"]:
        raise ValueError("The measured pilot projects more storage than the selected volume can safely hold: "
                         + json.dumps(preflight, sort_keys=True))
    folder, generation = generate_corpus(workspace, files, rows, reuse=reuse,
                                         reserve_bytes=reserve_bytes, progress=progress)
    cache = workspace / "cache"
    results = []
    for phase in (["cold", "warm"] if phases == "both" else [phases]):
        results.append(measure_phase(folder, cache, files, rows, phase=phase, progress=progress))
    return {"schema": SCHEMA, "measured_at": datetime.now(timezone.utc).isoformat(),
            "workload": {"format": "xlsx", "physical_files": files,
                         "distinct_semantic_contents": files, "rows_per_file": rows,
                         "generated_detail_records": files * rows},
            "measurement": "Actual distinct XLSX extraction, catalog integrity and independent transaction accounting",
            "excluded_from_measurement": ["AI planning", "task scheduling", "financial report publication",
                                          "other computers", "GPU inference performance"],
            "platform": platform.platform(), "python": platform.python_version(),
            "hardware": discover_hardware(workspace), "preflight": preflight,
            "generation_seconds": round(generation, 6), "source_footprint": footprint(folder),
            "phases": results, "passed": all(result["passed"] for result in results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--files", type=int, default=1000)
    parser.add_argument("--rows-per-file", type=int, default=2)
    parser.add_argument("--phases", choices=("cold", "warm", "both"), default="both")
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--pilot-files", type=int, default=4)
    parser.add_argument("--reserve-bytes", type=int, default=GIB)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    if args.report.resolve().is_relative_to((args.workspace / "SOURCE").resolve()):
        parser.error("The report must be outside the generated SOURCE folder")
    try:
        if args.preflight_only:
            result = {"measurement": "Storage preflight only; the requested workload was not executed", "passed": False,
                      "preflight": storage_preflight(args.workspace.parent, args.files, args.rows_per_file,
                                                    pilot_files=args.pilot_files, reserve_bytes=args.reserve_bytes)}
        else:
            result = benchmark(args.workspace, args.files, args.rows_per_file, phases=args.phases,
                               reuse=args.reuse, reserve_bytes=args.reserve_bytes, pilot_files=args.pilot_files,
                               progress=lambda value: print(json.dumps(value), flush=True))
    except Exception as exc:
        result = {"passed": False, "error": str(exc), "error_type": type(exc).__name__,
                  "measurement": "Distinct-workbook benchmark did not complete"}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result.get("passed") or args.preflight_only and "error" not in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
