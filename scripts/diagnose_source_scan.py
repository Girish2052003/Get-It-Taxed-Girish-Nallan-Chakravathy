"""Bounded native diagnostics for source metadata hints, never release acceptance.

Canonical hash inputs are observed without changing them. Fresh path-stat and
enumeration snapshots are collected after a failure so pre-scanning cannot warm
the metadata cache before the production operation being observed.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import sysconfig
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))

from getittaxed.intelligence.alia import operational_runtime as operations
from windows_runtime import native_process, require_execution


def demand(value, reason):
    if not value:
        raise ValueError(reason)


def metadata(value):
    return {name: getattr(value, name, None) for name in (
        "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns", "st_birthtime_ns",
        "st_file_attributes", "st_reparse_tag", "st_dev", "st_ino")}


def snapshot(root, maximum=128):
    """Record both observations without following a link or reparse directory."""
    rows, pending = [], [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            ordered = []
            for entry in entries:
                demand(len(rows) + len(ordered) < maximum, "Failure snapshot reached its entry budget.")
                ordered.append(entry)
        for entry in sorted(ordered, key=lambda entry: entry.name):
            demand(len(rows) < maximum, "Failure snapshot reached its entry budget.")
            row = {"relative_path": str(Path(entry.path).relative_to(root))}
            rows.append(row)
            try:
                row["enumeration_stat"] = metadata(entry.stat(follow_symlinks=False))
            except OSError as error:
                row["enumeration_error"] = {"category": type(error).__name__, "message": str(error)}
            try:
                fresh = os.stat(entry.path, follow_symlinks=False)
                row["fresh_path_stat"] = metadata(fresh)
                if not stat.S_ISLNK(fresh.st_mode) and not getattr(fresh, "st_file_attributes", 0) & 0x400:
                    if stat.S_ISDIR(fresh.st_mode):
                        pending.append(Path(entry.path))
            except OSError as error:
                row["fresh_path_error"] = {"category": type(error).__name__, "message": str(error)}
    return rows


def scan(root, phase, observations, deadline):
    row = {"phase": phase, "canonical_inputs": []}
    observations.append(row)
    original = operations.canonical

    def observe(value):
        encoded = original(value)
        row["canonical_inputs"].append(json.loads(encoded))
        return encoded

    try:
        with patch.object(operations, "canonical", side_effect=observe):
            row["hint"] = operations._tree_signature(root, 128, cancelled=lambda: time.monotonic() >= deadline)
        demand(time.monotonic() < deadline, "Native scan diagnostic exceeded its elapsed-time budget.")
        return row["hint"]
    except Exception as error:
        row["failure"] = {"category": type(error).__name__, "message": str(error)}
        raise


def exercise(workspace, iterations, seconds, result):
    """Never retry a failed comparison, including the first scan of a new tree."""
    deadline = time.monotonic() + seconds
    result.update(iterations_completed=0, repeatability_checks=0, mutation_checks=0,
                  symlink_checks=0, symlink_support=None)
    for iteration in range(iterations):
        demand(time.monotonic() < deadline, "Native scan diagnostic reached its elapsed-time budget.")
        root = workspace / str(iteration) / "selected-source"
        nested = root / "nested"
        nested.mkdir(parents=True)
        source = root / "records.csv"
        source.write_text("Category,Value\nsynthetic,7\n", encoding="utf-8")
        (nested / "extra.txt").write_text("synthetic", encoding="utf-8")
        observations = []
        mutation = None
        try:
            initial = scan(root, "initial", observations, deadline)
            repeated = scan(root, "repeat", observations, deadline)
            demand(initial == repeated, "Consecutive unchanged source scans produced different metadata hints.")
            result["repeatability_checks"] += 1

            before = os.stat(source, follow_symlinks=False)
            demand(stat.S_ISREG(before.st_mode) and not getattr(before, "st_file_attributes", 0) & 0x400
                   and before.st_ino != 0,
                   "Timestamp mutation requires the probe's identified regular non-reparse fixture file.")
            # Windows Python cannot pass follow_symlinks=False to utime. This
            # is our freshly created private file, before any fixture link is
            # created; verify its identity again after the supported mutation.
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
            after = os.stat(source, follow_symlinks=False)
            mutation = {"relative_path": "records.csv", "before": metadata(before), "after": metadata(after)}
            demand(stat.S_ISREG(after.st_mode) and not getattr(after, "st_file_attributes", 0) & 0x400
                   and (after.st_dev, after.st_ino, after.st_mode) == (before.st_dev, before.st_ino, before.st_mode),
                   "Timestamp mutation changed the synthetic fixture file identity or type.")
            demand(after.st_mtime_ns != before.st_mtime_ns and after.st_size == before.st_size,
                   "The real same-size timestamp mutation was not observed on this filesystem.")
            changed = scan(root, "metadata_changed", observations, deadline)
            demand(changed["sha256"] != initial["sha256"], "A real same-size metadata change was ignored.")
            demand(changed == scan(root, "metadata_changed_repeat", observations, deadline),
                   "Consecutive scans after the observed metadata change differ.")
            result["mutation_checks"] += 1
            result["repeatability_checks"] += 1

            if result["symlink_support"] is not False:
                outside = workspace / str(iteration) / "outside-selection"
                outside.mkdir()
                for number in range(8):
                    (outside / (str(number) + ".txt")).write_text("outside-only" * 32, encoding="utf-8")
                try:
                    (root / "external").symlink_to(outside, target_is_directory=True)
                except OSError as error:
                    if (getattr(error, "winerror", None) not in {1, 5, 50, 1314}
                            and error.errno not in {errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP}):
                        raise
                    demand(result["symlink_support"] is None,
                           "Symlink creation failed after native support was established.")
                    result["symlink_support"] = False
                    result["symlink_unavailable"] = {"category": type(error).__name__, "winerror": getattr(error, "winerror", None),
                                                     "errno": error.errno, "message": str(error)}
                else:
                    result["symlink_support"] = True
                    linked = scan(root, "external_link_added", observations, deadline)
                    demand(linked["bytes"] == changed["bytes"] and linked["entries"] == changed["entries"] + 1,
                           "The source hint followed the link outside the selected synthetic folder.")
                    result["symlink_checks"] += 1
            result["iterations_completed"] += 1
            result["last_iteration_hints"] = [{"phase": row["phase"], "hint": row.get("hint")} for row in observations]
        except Exception:
            result["failure_context"] = {"iteration": iteration, "observed_production_calls": observations,
                                         "real_metadata_mutation": mutation}
            try:
                result["failure_context"]["post_failure_metadata"] = snapshot(root)
            except Exception as error:
                result["failure_context"]["snapshot_error"] = {"category": type(error).__name__, "message": str(error)}
            raise
    demand(result["iterations_completed"] == iterations, "The requested bounded iteration count did not finish.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x64", "arm64", "x86"), required=True)
    parser.add_argument("--iterations", type=int, default=128)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--focused-tests-outcome", choices=("success", "failure", "skipped", "cancelled"), required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    if not (1 <= args.iterations <= 256 and 1 <= args.seconds <= 180):
        parser.error("Iterations must be 1..256 and seconds 1..180")
    started = time.monotonic()
    result = {"schema_version": 1, "kind": "native_source_scan_diagnostic", "diagnostic_only": True,
              "release_acceptance": False, "production_publication_allowed": False, "passed": False,
              "original_ci_failure_field_established": False, "platform": "win-" + args.architecture,
              "focused_tests_outcome": args.focused_tests_outcome, "iterations_requested": args.iterations,
              "elapsed_time_budget_seconds": args.seconds, "synthetic_only": True,
              "production_hash_inputs_modified": False, "failed_assertions_retried": False,
              "python": {"version": sys.version, "implementation": sys.implementation.name,
                         "abi": sys.implementation.cache_tag, "soabi": sysconfig.get_config_var("SOABI"),
                         "pointer_bits": struct.calcsize("P") * 8, "executable": sys.executable}}
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=10).strip()
        demand(re.fullmatch(r"[a-f0-9]{40}", commit), "The diagnostic needs an exact candidate commit.")
        demand(not os.environ.get("GITHUB_SHA") or os.environ["GITHUB_SHA"] == commit,
               "The diagnostic checkout differs from the triggering source commit.")
        result["source_commit"] = commit
        result["source_sha256"] = {}
        for name in ("scripts/diagnose_source_scan.py", "engine/getittaxed/intelligence/alia/operational_runtime.py",
                     "engine/tests/test_alia_source_scan.py", "engine/tests/test_alia_runtime_operations.py"):
            observed = (ROOT / name).read_text(encoding="utf-8")
            committed = subprocess.check_output(["git", "show", commit + ":" + name], cwd=ROOT, timeout=10).decode("utf-8")
            demand(observed == committed.replace("\r\n", "\n").replace("\r", "\n"),
                   "A diagnostic source file differs from its declared Git commit: " + name)
            result["source_sha256"][name] = hashlib.sha256(observed.encode("utf-8")).hexdigest()
        demand(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12)
               and (args.architecture != "x86" or sys.version_info[:3] == (3, 12, 10)),
               "The diagnostic Python ABI differs from the matching mandatory Windows build.")
        result["runtime_architecture"] = native_process()
        result["execution_mode"] = require_execution(result["runtime_architecture"], args.architecture,
                                                     allow_emulation=args.architecture == "x86")
        with tempfile.TemporaryDirectory(prefix="getittaxed-source-scan-diagnostic-") as temporary:
            exercise(Path(temporary), args.iterations, args.seconds, result)
        demand(args.focused_tests_outcome == "success", "The affected regression tests did not pass; diagnostic scans cannot replace them.")
        result["passed"] = True
    except Exception as error:
        result["failure"] = {"category": type(error).__name__, "message": str(error)}
    result["elapsed_seconds"] = time.monotonic() - started
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result.get(key) for key in ("passed", "source_commit", "platform", "diagnostic_only", "iterations_completed", "failure")}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
