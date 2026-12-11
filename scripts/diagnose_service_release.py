"""Observe the unchanged service-release test; this is not release acceptance.

Each trial uses the original TestCase, synthetic fixture, worker target and every
assertion. The original wait_for retains its 30-second deadline. Its call to
cancel is observed before delegation, so a failed run's phase survives cleanup.
Only parent-process stacks are available here; child stacks are not claimed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "engine/tests"))

TEST_METHOD = "test_normal_model_path_uses_cross_sheet_requirements_and_namespaced_checkpoints"
TEST_SELECTOR = "test_service_release.ServiceReleaseTests." + TEST_METHOD
DEADLINE_SECONDS = 30
DIAGNOSTIC_SECONDS = 180
MAX_JSON_BYTES = 2 * 1024 * 1024


def demand(value, reason):
    if not value:
        raise ValueError(reason)


def scalar(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return value[:1024] if isinstance(value, str) else None


def selected(value, fields):
    return {key: scalar(value[key]) for key in fields if key in value} if isinstance(value, dict) else {}


def bounded_json(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_JSON_BYTES + 1)
        demand(len(data) <= MAX_JSON_BYTES, "Observed JSON exceeds the diagnostic's two-MiB read limit.")
        return json.loads(data)
    except Exception as error:
        return {"diagnostic_read_error": type(error).__name__}


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(value, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    demand(len(encoded) <= MAX_JSON_BYTES, "A bounded diagnostic receipt exceeded two MiB.")
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_bytes(encoded)
    pending.replace(path)


def frame_name(frame):
    path = Path(frame.f_code.co_filename)
    try:
        name = path.relative_to(ROOT).as_posix()
    except ValueError:
        name = path.name
    return {"file": name[:512], "function": frame.f_code.co_name[:128], "line": frame.f_lineno}


def parent_observations(app=None):
    """No arbitrary frame locals, source lines, credentials or child stack claims."""
    frames = sys._current_frames()
    threads = {thread.ident: thread for thread in threading.enumerate()}
    observed = {"scope": "parent_process_only", "pid": os.getpid(), "threads": [],
                "thread_count": len(frames), "threads_truncated": len(frames) > 48}
    try:
        for identity, current in list(frames.items())[:48]:
            thread = threads.get(identity)
            row = {"ident": identity, "name": thread.name[:128] if thread else None, "frames": []}
            observed["threads"].append(row)
            for _ in range(64):
                if current is None:
                    break
                row["frames"].append(frame_name(current))
                if (current.f_code.co_name == "_supervise_invocation"
                        and current.f_globals.get("__name__") == "getittaxed.service"
                        and current.f_locals.get("self") is app):
                    process = current.f_locals.get("process")
                    try:
                        observed["worker_process_from_parent_supervisor"] = {
                            "pid": process.pid, "exitcode": process.exitcode,
                            "name": process.name, "child_stack_observed": False}
                    except (AttributeError, ValueError, OSError) as error:
                        observed["worker_process_observation_error"] = type(error).__name__
                    observed["supervisor_phase"] = selected(current.f_locals, (
                        "reason", "remaining", "elapsed", "started", "cancelled_at", "optional_learning_stopped"))
                if (current.f_code.co_name == TEST_METHOD
                        and current.f_globals.get("__name__") == "test_service_release"):
                    state = current.f_locals.get("state", {})
                    requests = state.get("requests", [])
                    observed["synthetic_planner"] = {
                        "request_count": len(requests), "blocked": state.get("blocked"),
                        "request_phases": ["proposal_review" if "proposal" in request else
                                           scalar(request.get("input", {}).get("phase"))
                                           for request in requests[:16]],
                        "requests_truncated": len(requests) > 16}
                current = current.f_back
            row["frames_truncated"] = current is not None
    finally:
        del frames
    return observed


def snapshot(app, run_id, phase, elapsed):
    """Read bounded synthetic evidence without waiting for application locks."""
    row = {"phase": phase, "elapsed_wait_seconds": elapsed,
           "observed_before_original_cancel": phase == "before_original_cancel",
           "parent": parent_observations(app)}
    if app is None or not re.fullmatch(r"[a-f0-9]{32}", run_id or ""):
        return row
    root = app.data_dir / "runs" / run_id
    record = bounded_json(root / "run.json")
    row["run"] = selected(record, (
        "status", "elapsed_seconds", "invocation_started_at", "invocation_budget_seconds",
        "execution_completed_monotonic", "created_at", "updated_at", "diagnostic_read_error"))
    row["run"]["progress"] = selected(record.get("progress"), (
        "message", "phase", "completed", "total", "branch", "task", "sheet", "cell", "percent"))
    row["run"]["summary"] = selected(record.get("summary"), ("branches", "repairs", "verified_cells"))
    row["run"]["issues"] = [selected(issue, ("category", "reason")) for issue in record.get("issues", [])[:24]]
    row["run"]["report_count"] = len(record.get("reports", []))
    for field in ("learning", "experience_learning"):
        row["run"][field] = selected(record.get(field), ("learned", "recorded", "reason"))
    checkpoint = bounded_json(root / "planning-checkpoints.json")
    row["planning_checkpoints"] = {
        str(key)[:128]: selected(value, ("attempts", "in_flight", "accepted", "subset_accepted",
                                        "waiting_category", "waiting_reason", "failure"))
        for key, value in list(checkpoint.items())[:32]}
    if "diagnostic_read_error" in checkpoint:
        row["checkpoint_read_error"] = checkpoint["diagnostic_read_error"]
    acquired = app.lock.acquire(blocking=False)
    row["active_owner"] = {"application_lock_observed": acquired}
    if acquired:
        try:
            owner = app.active.get(run_id)
            lease = app.foreground_leases.get(run_id)
            row["active_owner"].update({
                "present": owner is not None,
                "supervisor_ident": owner[1].ident if owner else None,
                "supervisor_alive": owner[1].is_alive() if owner else None,
                "supervisor_registered": owner[1] in app.supervisors if owner else None,
                "foreground_lease_present": lease is not None,
                "foreground_lease_released": lease.released if lease is not None else None,
                "supervisor_failure": scalar(app.supervisor_failures.get(run_id))})
        finally:
            app.lock.release()
    return row


def run_trial(module, number, directory, current):
    row = {"trial": number, "test": TEST_SELECTOR, "passed": False, "observations": [],
           "fresh_test_case_and_application": True, "original_assertions_executed": False,
           "wait_deadline_seconds": DEADLINE_SECONDS, "cleanup_returned": False}
    path = directory / ("trial-%02d.json" % number)
    case = module.ServiceReleaseTests(TEST_METHOD)
    current.update(case=case, run_id=None, started=None)
    original_wait = module.wait_for

    def observed_wait(app, run_id, *args, **kwargs):
        demand((args[0] if args else kwargs.get("timeout", DEADLINE_SECONDS)) == DEADLINE_SECONDS,
               "The original test's 30-second wait contract changed.")
        started = time.monotonic()
        current.update(run_id=run_id, started=started)
        original_cancel = app.cancel

        def observed_cancel(requested_id):
            try:
                if requested_id == run_id:
                    row["observations"].append(snapshot(app, run_id, "before_original_cancel", time.monotonic() - started))
                    save(path, row)
            except Exception as error:
                # Instrumentation may not prevent the original cancellation.
                row["observation_error"] = {"category": type(error).__name__, "message": str(error)[:1024]}
            finally:
                original_result = original_cancel(requested_id)
            return original_result

        try:
            with patch.object(app, "cancel", observed_cancel):
                record = original_wait(app, run_id, *args, **kwargs)
        except BaseException:
            if not row["observations"]:
                row["observations"].append(snapshot(app, run_id, "original_wait_raised", time.monotonic() - started))
                save(path, row)
            raise
        row["observations"].append(snapshot(app, run_id, "original_wait_returned", time.monotonic() - started))
        save(path, row)
        return record

    started = time.monotonic()
    with patch.object(module, "wait_for", observed_wait):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([case]))
    row.update(elapsed_seconds=time.monotonic() - started, tests_run=result.testsRun,
               failure_count=len(result.failures), error_count=len(result.errors), skipped_count=len(result.skipped),
               failures=[{"test": str(test), "traceback": message[-16384:]}
                         for test, message in (result.failures + result.errors)[:4]],
               original_assertions_executed=(result.wasSuccessful() and result.testsRun == 1 and not result.skipped
                                             and not result.expectedFailures and not result.unexpectedSuccesses),
               cleanup_returned=True)
    row["passed"] = row["original_assertions_executed"] and "observation_error" not in row
    save(path, row)
    return row


def source_identity():
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=10).strip()
    demand(re.fullmatch(r"[a-f0-9]{40}", commit), "An exact source commit is required.")
    demand(not os.environ.get("GITHUB_SHA") or os.environ["GITHUB_SHA"] == commit,
           "The diagnostic checkout differs from the triggering candidate.")
    names = ["scripts/diagnose_service_release.py", ".github/workflows/service-release-diagnostic.yml",
             "scripts/windows_runtime.py", "engine/tests/test_service_release.py",
             "engine/requirements.txt", "engine/requirements-dev.txt"]
    names.extend(path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "engine/getittaxed").rglob("*.py")))
    # One Git batch avoids adding a fresh Windows process startup per module to
    # the diagnostic's elapsed-time ceiling. Exact blob bytes are still checked.
    committed_blobs = io.BytesIO(subprocess.check_output(["git", "cat-file", "--batch"], cwd=ROOT, timeout=30,
        input="".join(commit + ":" + name + "\n" for name in names).encode("utf-8")))
    digests = {}
    for name in names:
        actual = (ROOT / name).read_text(encoding="utf-8")
        header = committed_blobs.readline().split()
        demand(len(header) == 3 and header[1] == b"blob", "A committed diagnostic source blob is missing: " + name)
        size = int(header[2])
        demand(0 <= size <= MAX_JSON_BYTES, "A committed source blob exceeds its diagnostic size limit.")
        committed = committed_blobs.read(size).decode("utf-8")
        demand(committed_blobs.read(1) == b"\n", "The committed Git source batch is malformed.")
        demand(actual == committed.replace("\r\n", "\n").replace("\r", "\n"),
               "A diagnostic source file differs from its declared commit: " + name)
        digests[name] = hashlib.sha256(actual.encode("utf-8")).hexdigest()
    demand(committed_blobs.read() == b"", "The committed source batch has unexpected trailing data.")
    return {"source_commit": commit, "canonical_utf8_lf_sha256": digests}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5, choices=range(1, 6))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    current, stop = {}, threading.Event()
    result = {"schema_version": 1, "kind": "service_release_deadline_diagnostic", "passed": False,
              "diagnostic_only": True, "release_acceptance": False, "synthetic_only": True,
              "test": TEST_SELECTOR, "trials_requested": args.trials, "trials": [],
              "wait_deadline_seconds": DEADLINE_SECONDS, "elapsed_time_ceiling_seconds": DIAGNOSTIC_SECONDS,
              "failed_trials_retried": False, "child_stacks_observed": False,
              "worker_target_modified": False, "production_settings_modified": False,
              "platform": "win-x86", "python_version": sys.version, "pointer_bits": struct.calcsize("P") * 8}

    def watchdog():
        if stop.wait(DIAGNOSTIC_SECONDS):
            return
        try:
            failure = {"passed": False, "diagnostic_only": True, "release_acceptance": False,
                       "failure": "The diagnostic reached its 180-second ceiling; no later trial is accepted.",
                       "cleanup_completed": False}
            try:
                failure["parent"] = parent_observations(getattr(current.get("case"), "app", None))
            except Exception as error:
                failure["observation_error"] = type(error).__name__
            save(args.output / "diagnostic-ceiling.json", failure)
        finally:
            # The actual audit worker's production parent-sentinel watcher also
            # observes this process loss. Forced cleanup is not called accepted.
            os._exit(124)

    threading.Thread(target=watchdog, name="service-release-diagnostic-ceiling", daemon=True).start()
    try:
        result.update(source_identity())
        demand(sys.implementation.name == "cpython" and sys.version_info[:3] == (3, 12, 10),
               "The diagnostic requires the failed build's exact CPython 3.12.10 ABI.")
        from windows_runtime import native_process, require_execution
        result["runtime_architecture"] = native_process()
        result["execution_mode"] = require_execution(result["runtime_architecture"], "x86", allow_emulation=True)
        demand(result["execution_mode"] == "wow64_compatibility" and result["pointer_bits"] == 32,
               "This diagnostic must actually run x86 Python under WOW64 on x64 Windows.")
        import test_service_release as module
        demand(module.wait_for.__defaults__ == (DEADLINE_SECONDS,), "The original wait_for default changed.")
        for number in range(1, args.trials + 1):
            trial = run_trial(module, number, args.output, current)
            result["trials"].append({key: trial[key] for key in (
                "trial", "passed", "elapsed_seconds", "tests_run", "failure_count", "error_count", "skipped_count")})
            save(args.output / "summary.json", result)
            demand(trial["passed"], "The original service-release scenario failed; no replacement trial is run.")
        demand(time.monotonic() - started < DIAGNOSTIC_SECONDS, "The diagnostic exceeded its total elapsed-time ceiling.")
        result["passed"] = len(result["trials"]) == args.trials
    except Exception as error:
        result["failure"] = {"category": type(error).__name__, "message": str(error)[:2048]}
    finally:
        result["elapsed_seconds"] = time.monotonic() - started
        try:
            save(args.output / "summary.json", result)
        finally:
            stop.set()
    print(json.dumps({key: result.get(key) for key in ("passed", "source_commit", "trials", "failure")}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
