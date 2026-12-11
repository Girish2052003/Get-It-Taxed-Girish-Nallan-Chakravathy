"""Measure real physical-file inventory capacity; never substitutes row count for files.

Run outside the repository. The corpus contains generated synthetic CSVs only.
The benchmark intentionally measures indexing and catalog verification, not the
AI planner, task scheduler, full report generation or another computer's speed.
"""

import argparse
import decimal
import gc
import hashlib
import json
import os
import platform
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from getittaxed import sources
from getittaxed.catalog_proof import verify_catalog


def peak_memory_mb():
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 2)
    except ImportError:
        return None


def benchmark(workspace, file_count, groups, rows_per_file, reuse=False, progress=None):
    workspace = Path(workspace).resolve()
    marker = workspace / "benchmark-corpus.json"
    expected = {"physical_files": file_count, "content_groups": groups, "rows_per_file": rows_per_file}
    if not all(type(x) is int and x > 0 for x in (file_count, groups, rows_per_file)):
        raise ValueError("Benchmark sizes must be positive integers")
    if workspace.exists() and any(workspace.iterdir()) and not (reuse and marker.is_file()):
        raise ValueError("Use a new empty workspace, or --reuse an existing benchmark-owned corpus")
    workspace.mkdir(parents=True, exist_ok=True)
    folder, cache = workspace / "SOURCE", workspace / "cache"
    blobs = []
    for group in range(groups):
        value = format(decimal.Decimal(group + 1) / 100, "f")
        blobs.append(("ID,Amount\n" + "".join(f"{row:06},{value}\n" for row in range(rows_per_file))).encode())
    hashes = [hashlib.sha256(blob).hexdigest() for blob in blobs]
    started = time.monotonic()
    if reuse:
        if json.loads(marker.read_text()) != expected:
            raise ValueError("Existing benchmark parameters do not match")
    else:
        folder.mkdir()
        marker.write_text(json.dumps(expected))
        for i in range(file_count):
            directory = folder / f"batch-{i // 1000:06}"
            if i % 1000 == 0:
                directory.mkdir()
            (directory / f"source-{i:09}.csv").write_bytes(blobs[i % groups])
            if progress and (i + 1) % 50000 == 0:
                progress({"phase": "generate", "physical_files": i + 1})
    generation_seconds = time.monotonic() - started

    def event(value):
        if progress and value["completed"] % 10000 == 0:
            progress({"phase": "index", "physical_files": value["completed"], "status": value["status"]})

    gc.collect()
    started, cpu_started = time.perf_counter_ns(), time.process_time()
    inventory = sources.index_sources(folder, cache, emit=event)
    index_ns, cpu_seconds = time.perf_counter_ns() - started, time.process_time() - cpu_started
    if index_ns < 0:
        raise RuntimeError("The performance clock moved backwards during measurement")
    index_seconds = index_ns / 1_000_000_000
    clock = time.get_clock_info("perf_counter")
    index_peak = peak_memory_mb()
    if inventory["errors"]:
        raise AssertionError(inventory["errors"][:10])
    if len(inventory["files"]) != file_count or len(inventory["tables"]) != file_count:
        raise AssertionError("A physical file or source table was omitted")
    started = time.monotonic()
    verify_catalog(inventory)
    catalog_seconds = time.monotonic() - started
    started = time.monotonic()
    seen, physical_bytes, raw_rows, raw_total = set(), 0, 0, decimal.Decimal(0)
    for entry in inventory["files"]:
        path = entry["path"]
        if path in seen:
            raise AssertionError("Duplicated physical path")
        seen.add(path)
        ordinal = int(Path(path).stem.removeprefix("source-"))
        if ordinal >= file_count or entry["sha256"] != hashes[ordinal % groups]:
            raise AssertionError("Source identity does not match the independently generated corpus")
        raw = (folder / path).read_bytes()
        if raw != blobs[ordinal % groups]:
            raise AssertionError("A physical source changed or differs from the corpus")
        physical_bytes += len(raw)
        for line in raw.splitlines()[1:]:
            _identity, amount = line.decode("ascii").split(",")
            raw_rows += 1
            raw_total += decimal.Decimal(amount)
    del seen
    multiplicities, descriptors = Counter(), {}
    for table in inventory["tables"]:
        key = (table["data_path"], table.get("index_backend"), table.get("index_member"), table["table_no"])
        multiplicities[key] += 1
        descriptors[key] = table
    indexed_rows, indexed_total = 0, decimal.Decimal(0)
    for key, count in multiplicities.items():
        table = descriptors[key]
        records = list(sources.iter_records({"tables": [table]}, table["id"]))
        if (len(records) != rows_per_file + 1 or records[0]["row"] != 1
                or records[0]["values"] != {"ID": "ID", "Amount": "Amount"}
                or records[0]["evidence"].get("row_role") != "ambiguous_header"):
            raise AssertionError("The indexed first row differs from the explicit synthetic CSV heading")
        records = records[1:]
        indexed_rows += count * len(records)
        indexed_total += count * sum((decimal.Decimal(row["values"]["Amount"]) for row in records), decimal.Decimal(0))
    if raw_rows != indexed_rows or raw_total != indexed_total:
        raise AssertionError("Independent raw-source and indexed-catalog arithmetic differ")
    return {
        **expected,
        "measurement": "physical-file inventory, retained-source verification and indexed row accounting",
        "excluded_from_measurement": ["AI planning", "million-task scheduling", "financial report publication", "Anna's hardware"],
        "platform": platform.platform(),
        "python": platform.python_version(),
        "index_version": inventory["index_version"],
        "source_inventory_sha256": inventory["sha256"],
        "physical_source_bytes": physical_bytes,
        "retained_distinct_content": len(multiplicities),
        "generation_seconds": round(generation_seconds, 3),
        "index_seconds": round(index_seconds, 3),
        "index_elapsed_nanoseconds": index_ns,
        "index_cpu_seconds": round(cpu_seconds, 3),
        "index_files_per_second": round(file_count / index_seconds, 2) if index_ns else None,
        "index_timing_status": "measured" if index_ns else "below_clock_resolution",
        "index_clock": {"name": "perf_counter_ns", "implementation": clock.implementation,
                        "resolution_seconds": clock.resolution, "monotonic": clock.monotonic},
        "catalog_verification_seconds": round(catalog_seconds, 3),
        "independent_raw_check_seconds": round(time.monotonic() - started, 3),
        "index_process_peak_rss_mb": index_peak,
        "final_process_peak_rss_mb": peak_memory_mb(),
        "raw_detail_records": raw_rows,
        "indexed_detail_records": indexed_rows,
        "retained_inferred_heading_rows": file_count,
        "raw_decimal_sum": str(raw_total),
        "indexed_decimal_sum": str(indexed_total),
        "extraction_errors": 0,
        "passed": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--files", type=int, default=1000)
    parser.add_argument("--content-groups", type=int, default=16)
    parser.add_argument("--rows-per-file", type=int, default=2)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    from source_identity import capture
    before = capture()
    result = benchmark(args.workspace, args.files, args.content_groups, args.rows_per_file,
                       args.reuse, lambda record: print(json.dumps(record), flush=True))
    after = capture()
    if before != after:
        raise ValueError("Source benchmark inputs changed during execution")
    result["code_identity"] = before
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
