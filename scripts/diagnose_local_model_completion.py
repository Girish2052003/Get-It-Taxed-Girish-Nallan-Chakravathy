"""Run only the local-model lifecycle checks and retain exact native evidence."""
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


SELECTORS = (
    "engine.tests.test_local_models",
    "engine.tests.test_local_model_completion_ownership",
)
ORIGINAL_CASE = (
    "engine.tests.test_local_models.LocalModelTests."
    "test_real_managed_process_binds_loopback_isolates_weights_and_stops"
)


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
    suite = unittest.defaultTestLoader.loadTestsFromNames(SELECTORS)
    result = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult).run(suite)
    after = capture()
    stable = before == after
    records_complete = (len(result.records) == result.testsRun
                        and len({item["id"] for item in result.records}) == result.testsRun
                        and all(item["status"] != "running" for item in result.records))
    original_passed = any(item["id"] == ORIGINAL_CASE and item["status"] == "passed"
                          for item in result.records)
    new_regressions = [item for item in result.records if item["id"].startswith(SELECTORS[1] + ".")]
    regressions_passed = bool(new_regressions) and all(item["status"] == "passed" for item in new_regressions)
    passed = result.wasSuccessful() and stable and records_complete and original_passed and regressions_passed
    receipt = {
        "schema_version": 1,
        "kind": "local_model_completion_diagnostic",
        "diagnostic_only": True,
        "package_or_deployment_tested": False,
        "run_id": int(os.environ["GITHUB_RUN_ID"]),
        "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "status": "passed" if passed else "failed",
        "source": before,
        "source_unchanged": stable,
        "native_process": observed,
        "execution_mode": execution,
        "selectors": list(SELECTORS),
        "original_native_case_passed": original_passed,
        "new_regressions_passed": regressions_passed,
        "new_regression_count": len(new_regressions),
        "records_complete": records_complete,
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
