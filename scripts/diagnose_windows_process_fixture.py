"""Repeat only the failed native Windows process-observation fixture."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from run_engine_checks import RecordedResult
from source_identity import ROOT, capture
from windows_runtime import native_process, require_execution


SELECTOR = "engine.tests.test_managed_runtime_windows_gate"
NATIVE_CASE = SELECTOR + ".NativeWindowsProcessTests.test_actual_child_process_identity_parent_inventory_and_exit_handle"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architecture", choices=("x64", "arm64", "x86"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    observed = native_process()
    execution = require_execution(observed, args.architecture, allow_emulation=args.architecture == "x86")
    if observed["python_version"] != "3.12.10" or sys.implementation.name != "cpython":
        raise ValueError("The focused check requires its declared CPython version")
    subprocess.run(["git", "diff", "--exit-code", "HEAD", "--"], cwd=ROOT, check=True)
    before = capture()
    if before["git_head"] != os.environ["GITHUB_SHA"]:
        raise ValueError("Diagnostic source differs from the dispatched commit")
    started = time.monotonic()
    suite = unittest.defaultTestLoader.loadTestsFromName(NATIVE_CASE)
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult).run(suite)
    stable = before == capture()
    complete = (result.testsRun == 1 and len(result.records) == result.testsRun
                and len({item["id"] for item in result.records}) == result.testsRun)
    native_passed = any(item["id"] == NATIVE_CASE and item["status"] == "passed"
                        for item in result.records)
    all_passed = complete and all(item["status"] == "passed" for item in result.records)
    passed = result.wasSuccessful() and stable and native_passed and all_passed
    receipt = {
        "schema_version": 1,
        "kind": "windows_process_fixture_diagnostic",
        "diagnostic_only": True,
        "scope": "one_native_fixture_case",
        "boundary_module_repeated": False,
        "package_or_deployment_tested": False,
        "original_denied_process_identified": False,
        "run_id": int(os.environ["GITHUB_RUN_ID"]),
        "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "status": "passed" if passed else "failed",
        "source": before,
        "source_unchanged": stable,
        "native_process": observed,
        "execution_mode": execution,
        "selector": NATIVE_CASE,
        "native_fixture_case_passed": native_passed,
        "all_cases_passed": all_passed,
        "records_complete": complete,
        "tests_run": result.testsRun,
        "skipped": len(result.skipped),
        "seconds": round(time.monotonic() - started, 6),
        "tests": result.records,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
