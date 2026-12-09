"""Bounded tests for the standalone observer; the real workload is two XLSX files."""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "benchmark_scale_diagnostic.py"
BASELINE = Path(os.environ.get("GETITTAXED_DIAGNOSTIC_TEST_BASELINE", HERE / "baseline")).resolve()
spec = importlib.util.spec_from_file_location("scale_observer_under_test", SCRIPT)
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)


def alive(pid):
    try:
        value = observer.parse_proc_stat(Path(f"/proc/{pid}/stat").read_text(), os.sysconf("SC_PAGE_SIZE"))
        return value["state"] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


def wait_for_file(path, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.is_file() and path.stat().st_size:
            return path.read_text()
        time.sleep(.02)
    raise AssertionError(f"Child did not produce its readiness record: {path.name}")


class ObserverTests(unittest.TestCase):
    def test_journal_failure_preserves_return_and_original_exception(self):
        result = object()
        failure = ValueError("synthetic original failure")
        calls = []

        def good(value):
            calls.append(value)
            return result

        def bad():
            raise failure

        with tempfile.TemporaryDirectory() as folder:
            unavailable = Path(folder) / "not-a-directory"
            unavailable.write_text("synthetic")
            stderr = io.StringIO()
            with patch.dict(os.environ, {observer.EVENT_ENV: str(unavailable)}), \
                    patch.object(observer, "_event_error_reported", False), contextlib.redirect_stderr(stderr):
                self.assertIs(observer.observed_call("test_return", good)("original argument"), result)
                with self.assertRaises(ValueError) as raised:
                    observer.observed_call("test_exception", bad)()
            self.assertIs(raised.exception, failure)
            self.assertEqual(calls, ["original argument"])
            event = json.loads(stderr.getvalue())
            self.assertEqual(event["diagnostic_event"], "stage_journal_unavailable")
            self.assertNotIn("original argument", stderr.getvalue())
            self.assertNotIn("synthetic original failure", stderr.getvalue())

    def test_missing_observers_do_not_claim_complete_stage_telemetry(self):
        with tempfile.TemporaryDirectory() as folder:
            summary = observer.stage_summary(folder)
        missing = observer.missing_stage_observations(summary)
        self.assertIn("target:financial_verification", missing)
        self.assertIn("pilot:independent_benchmark_verification", missing)

    def test_unknown_memory_is_not_zero_and_counter_changes_keep_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meminfo"
            path.write_text("MemFree: 12 kB\n")
            self.assertIsNone(observer.available_memory(path))
            path.write_text("MemAvailable: 19 kB\n")
            self.assertEqual(observer.available_memory(path), 19 * 1024)
        self.assertFalse(observer.cgroup_sample(None)["available"])
        self.assertIsNone(observer.counter_deltas({}, {})["memory.events"])
        self.assertEqual(observer.counter_deltas({"memory.events": {"oom_kill": 4}},
                                               {"memory.events": {"oom_kill": 5}})["memory.events"],
                         {"oom_kill": 1})

    def test_timeout_cleans_a_child_after_its_leader_exits(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            pid_path = folder / "grandchild.pid"
            grandchild = (
                "import os,signal,time; from pathlib import Path; "
                "signal.signal(signal.SIGTERM,signal.SIG_IGN); "
                f"Path({str(pid_path)!r}).write_text(str(os.getpid())); time.sleep(20)"
            )
            leader = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1]]); time.sleep(20)"
            result = observer.supervise([sys.executable, "-I", "-B", "-c", leader, grandchild],
                                        folder, os.environ.copy(), folder / "observed",
                                        wall_seconds=.5, interval=.05, grace_seconds=.2)
            pid = int(wait_for_file(pid_path))
            try:
                end = time.monotonic() + 2
                while alive(pid) and time.monotonic() < end:
                    time.sleep(.02)
                self.assertFalse(alive(pid), "An owned SIGTERM-ignoring descendant survived the diagnostic")
                self.assertEqual(result["stop"]["reason"], "wall_deadline")
                self.assertTrue(result["descendants_force_killed"])
                self.assertFalse(json.loads((folder / "observed/interruption.json").read_text())[
                    "financial_completion_established"])
            finally:
                if alive(pid):
                    os.kill(pid, signal.SIGKILL)

    def test_parent_pipe_eof_kills_only_the_child_owned_session(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            child_ready, grandchild_ready = folder / "child.pid", folder / "grandchild.pid"
            child_code = "\n".join([
                "import importlib.util,os,subprocess,sys,time",
                "from pathlib import Path",
                "spec=importlib.util.spec_from_file_location('observer',sys.argv[1])",
                "observer=importlib.util.module_from_spec(spec); spec.loader.exec_module(observer)",
                "observer.parent_watchdog()",
                "subprocess.Popen([sys.executable,'-c',sys.argv[4]])",
                "Path(sys.argv[2]).write_text(str(os.getpid()))",
                "time.sleep(20)",
            ])
            grandchild_code = ("import os,time; from pathlib import Path; "
                               f"Path({str(grandchild_ready)!r}).write_text(str(os.getpid())); time.sleep(20)")
            read_fd, write_fd = os.pipe()
            process = None
            child_pid = grandchild_pid = None
            try:
                environment = {**os.environ, observer.PARENT_FD_ENV: str(read_fd)}
                environment.pop(observer.SOURCE_ENV, None)
                process = subprocess.Popen([sys.executable, "-I", "-B", "-c", child_code,
                                            str(SCRIPT), str(child_ready), str(grandchild_ready), grandchild_code],
                                           env=environment, pass_fds=(read_fd,), start_new_session=True,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                os.close(read_fd)
                read_fd = None
                child_pid = int(wait_for_file(child_ready))
                grandchild_pid = int(wait_for_file(grandchild_ready))
                os.close(write_fd)
                write_fd = None
                _, stderr = process.communicate(timeout=3)
                self.assertEqual(process.returncode, -signal.SIGKILL, stderr.decode())
                end = time.monotonic() + 2
                while alive(grandchild_pid) and time.monotonic() < end:
                    time.sleep(.02)
                self.assertFalse(alive(child_pid))
                self.assertFalse(alive(grandchild_pid))
                self.assertNotEqual(os.getpgrp(), child_pid)
            finally:
                for descriptor in (read_fd, write_fd):
                    if descriptor is not None:
                        os.close(descriptor)
                if process is not None and process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=3)
                for pid in (child_pid, grandchild_pid):
                    if pid is not None and alive(pid):
                        os.kill(pid, signal.SIGKILL)

    def test_receipt_requires_uninterrupted_exact_workload_and_original_verification(self):
        args = SimpleNamespace(source_commit=observer.BASELINE, files=2, rows_per_file=2, workers=1)
        result = {"passed": True, "code_identity": {"git_head": observer.BASELINE},
                  "workload": {"physical_xlsx_files": 2, "distinct_semantic_contents": 2,
                               "detail_records": 4, "rows_per_file": 2},
                  "execution_settings": {"max_workers": 1}, "application_status": "verified",
                  "verified_tasks": 3, "published_reports": 1, "model_requests": 0}
        supervisor = {"exit_code": 0, "stop": {"reason": None}}
        self.assertTrue(observer.validate_benchmark_result(result, args, supervisor))
        changes = [({"passed": False}, {}), ({"verified_tasks": 2}, {}),
                   ({"model_requests": 1}, {}), ({"application_status": "partial"}, {}),
                   ({"code_identity": {"git_head": "0" * 40}}, {}),
                   ({"workload": {**result["workload"], "physical_xlsx_files": 1}}, {}),
                   ({"workload": {**result["workload"], "distinct_semantic_contents": 1}}, {}),
                   ({"execution_settings": {"max_workers": 2}}, {}),
                   ({}, {"exit_code": 143}), ({}, {"stop": {"reason": "wall_deadline"}})]
        for result_change, supervisor_change in changes:
            with self.subTest(result_change=result_change, supervisor_change=supervisor_change):
                self.assertFalse(observer.validate_benchmark_result({**result, **result_change}, args,
                                                                    {**supervisor, **supervisor_change}))

    def test_timeout_keeps_atomic_incomplete_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            args = SimpleNamespace(output_dir=folder / "observed", workspace=folder / "work",
                                   source_root=BASELINE, source_commit=observer.BASELINE,
                                   files=2, rows_per_file=2, pilot_files=1, workers=1,
                                   reserve_bytes=0, timeout_seconds=30, task_timeout_seconds=10,
                                   wall_timeout_seconds=.35, sample_interval=.05, termination_grace_seconds=.2)
            real_supervise = observer.supervise

            def slow_child(command, cwd, environment, output, **kwargs):
                # Replace only the test process. No original benchmark result is supplied.
                return real_supervise([sys.executable, "-I", "-B", "-c", "import time; time.sleep(20)"],
                                      cwd, environment, output, **kwargs)

            with patch.object(observer, "supervise", slow_child), contextlib.redirect_stdout(io.StringIO()):
                status = observer.run_diagnostic(args)
            receipt = json.loads((args.output_dir / "diagnostic-receipt.json").read_text())
            self.assertEqual(status, 1)
            self.assertFalse(receipt["passed"])
            self.assertFalse(receipt["financial_completion_established"])
            self.assertEqual(receipt["supervisor"]["stop"]["reason"], "wall_deadline")
            self.assertIsNone(receipt["benchmark_passed"])
            self.assertTrue((args.output_dir / "source-before.json").is_file())
            self.assertTrue((args.output_dir / "memory-samples.jsonl").is_file())

    def test_real_two_workbook_benchmark_matches_plain_run_and_all_checks_remain(self):
        # This is intentionally tiny. No test creates the proposed 100k diagnostic.
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            plain_report = folder / "plain.json"
            plain_command = [sys.executable, "-I", "-B", str(BASELINE / "scripts/benchmark_financial_execution.py"),
                             "--workspace", str(folder / "plain-work"), "--report", str(plain_report),
                             "--files", "2", "--rows-per-file", "2", "--pilot-files", "1", "--workers", "1",
                             "--reserve-bytes", "33554432", "--timeout-seconds", "90", "--task-timeout-seconds", "30"]
            environment = os.environ.copy()
            for name in (observer.SOURCE_ENV, observer.EVENT_ENV, observer.TARGET_ENV, observer.PARENT_FD_ENV):
                environment.pop(name, None)
            plain = subprocess.run(plain_command, cwd=BASELINE, env=environment,
                                   capture_output=True, timeout=120)
            self.assertEqual(plain.returncode, 0, plain.stdout.decode()[-4000:] + plain.stderr.decode()[-2000:])
            observed = folder / "observed"
            command = [sys.executable, "-I", "-B", str(SCRIPT), "--source-root", str(BASELINE),
                       "--workspace", str(folder / "observed-work"), "--output-dir", str(observed),
                       "--files", "2", "--pilot-files", "1", "--workers", "1", "--reserve-bytes", "33554432",
                       "--timeout-seconds", "90", "--task-timeout-seconds", "30",
                       "--wall-timeout-seconds", "120", "--sample-interval", "0.2"]
            wrapped = subprocess.run(command, cwd=folder, env=environment, capture_output=True, timeout=150)
            self.assertEqual(wrapped.returncode, 0, wrapped.stdout.decode()[-4000:] + wrapped.stderr.decode()[-2000:])
            original = json.loads(plain_report.read_text())
            result = json.loads((observed / "benchmark-result.json").read_text())
            diagnostic = json.loads((observed / "diagnostic-receipt.json").read_text())
            for field in ("workload", "financial_values", "populations", "application_status", "verified_tasks",
                          "dependent_formula_tasks", "published_reports", "model_requests", "source_index_version"):
                self.assertEqual(original[field], result[field], field)
            for field in ("raw_detail_records", "indexed_detail_records", "raw_decimal_sum", "indexed_decimal_sum",
                          "expected_decimal_sum", "distinct_source_hashes"):
                self.assertEqual(original["independent_source_accounting"][field],
                                 result["independent_source_accounting"][field], field)
            self.assertEqual(result["financial_values"], {
                "B2": {"expected": "4", "saved": "4"},
                "B3": {"expected": "0.1", "saved": "0.1"},
                "B4": {"expected": "0.025", "saved": "0.025"},
            })
            self.assertTrue(diagnostic["passed"])
            self.assertTrue(diagnostic["source_unchanged"])
            self.assertTrue(diagnostic["observer_unchanged"])
            self.assertTrue(diagnostic["stage_telemetry_complete"])
            self.assertGreater(diagnostic["supervisor"]["samples"], 0)
            self.assertGreater(diagnostic["supervisor"]["peak_process_tree_rss_bytes"], 0)
            stages = diagnostic["stage_timings"]["stages"]
            for case in ("pilot", "target"):
                for name in ("complete_benchmark_case", "source_index", "catalog_verification",
                             "saved_workbook_publication", "independent_benchmark_verification"):
                    self.assertEqual(stages[f"{case}:{name}"]["completed_calls"], 1)
                self.assertEqual(stages[f"{case}:financial_execution"]["completed_calls"], 3)
                self.assertEqual(stages[f"{case}:financial_verification"]["completed_calls"], 3)
            events = [json.loads(line) for path in (observed / "stage-events").glob("*.jsonl")
                      for line in path.read_text().splitlines()]
            execution_processes = {event["pid"] for event in events if event.get("stage") == "financial_execution"}
            driver_processes = {event["pid"] for event in events if event.get("stage") == "complete_benchmark_case"}
            self.assertTrue(execution_processes)
            self.assertTrue(execution_processes.isdisjoint(driver_processes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
