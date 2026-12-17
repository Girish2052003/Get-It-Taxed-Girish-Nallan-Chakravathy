"""Run the mandatory engine suite once and retain each actual test outcome."""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import sys
import time
import unittest
from pathlib import Path

if __package__:
    from .source_identity import ROOT, capture
else:
    from source_identity import ROOT, capture

sys.path[:0] = [str(ROOT), str(ROOT / "engine")]


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records, self.current = [], {}

    def startTest(self, test):
        super().startTest(test)
        self.current[test.id()] = {"id": test.id(), "status": "running", "started": time.monotonic()}

    def record(self, test, status, detail=None):
        item = self.current.get(test.id())
        if item is not None:
            item["status"] = status
            if detail:
                item["detail"] = detail

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "passed")

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record(test, "failed", self._exc_info_to_string(error, test))

    def addError(self, test, error):
        super().addError(test, error)
        self.record(test, "error", self._exc_info_to_string(error, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "skipped", reason)

    def addExpectedFailure(self, test, error):
        super().addExpectedFailure(test, error)
        self.record(test, "expected_failure", self._exc_info_to_string(error, test))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.record(test, "unexpected_success")

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self.record(test, "failed", self._exc_info_to_string(error, subtest))

    def stopTest(self, test):
        item = self.current.pop(test.id())
        item["seconds"] = round(time.monotonic() - item.pop("started"), 6)
        self.records.append(item)
        super().stopTest(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--control-coverage", type=Path, help="Record control calls during this exact suite")
    parser.add_argument("--target-receipt", action="store_true", help="Include the interpreter ABI and checkout identity")
    args = parser.parse_args()
    before = capture()
    suite = unittest.defaultTestLoader.discover(str(ROOT / "engine/tests"), pattern="test*.py")
    started = time.monotonic()
    if args.control_coverage:
        from scripts.measure_control_coverage import Measurement, export
        with Measurement() as trace:
            result = unittest.TextTestRunner(verbosity=2, resultclass=trace.result_class(RecordedResult)).run(suite)
    else:
        result = unittest.TextTestRunner(verbosity=2, resultclass=RecordedResult).run(suite)
    after = capture()
    stable = before == after
    records_complete = len(result.records) == result.testsRun and all(item["status"] != "running" for item in result.records)
    passed = result.wasSuccessful() and stable and records_complete and result.testsRun > 0
    receipt = {"schema_version": 1, "status": "passed" if passed else "failed", "source": before,
               "completed_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "platform": platform.platform(), "python": platform.python_version(),
               "command": "python -m unittest discover -s engine/tests -v", "suite": "complete_engine_discovery",
               "source_unchanged": stable, "records_complete": records_complete,
               "seconds": round(time.monotonic() - started, 6), "tests_run": result.testsRun,
               "skipped": len(result.skipped), "tests": result.records}
    if args.target_receipt:
        from getittaxed.architecture import architecture_info
        from verify_platform_suites import checkout_identity
        receipt["measured_architecture"] = architecture_info()
        receipt["normalized_checkout_sha256"] = checkout_identity(after)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.control_coverage and not export(trace, receipt, args.control_coverage):
        return 1
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
