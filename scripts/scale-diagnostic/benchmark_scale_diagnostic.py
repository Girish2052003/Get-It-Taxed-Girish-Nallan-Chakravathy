"""Linux scale observations around the unchanged, source-pinned financial benchmark.

This diagnostic does not interpret a template or replace a financial check. Its
child calls the original benchmark main(), including that benchmark's independent
source-population and saved-output verification. Timing wrappers forward calls
unchanged. Their overhead makes these instrumented timings, not pristine speed
measurements. The default experiment is 100,000 unique XLSX files, one worker.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import importlib
import json
import math
import os
import platform
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


BASELINE = "28c7a50b2e544f67f2f6c8f811f1b1609768e8f5"
SOURCE_ENV = "GETITTAXED_SCALE_OBSERVER_SOURCE"
EVENT_ENV = "GETITTAXED_SCALE_OBSERVER_EVENTS"
TARGET_ENV = "GETITTAXED_SCALE_OBSERVER_TARGET"
CASE_ENV = "GETITTAXED_SCALE_OBSERVER_CASE"
PARENT_FD_ENV = "GETITTAXED_SCALE_OBSERVER_PARENT_FD"
SOURCE_PATHS = ("engine/getittaxed", "engine/requirements.txt",
                "scripts/benchmark_financial_execution.py", "scripts/benchmark_unique_workbooks.py")
_hooked = False
_event_lock = threading.Lock()
_event_number = 0
_event_local = threading.local()
_event_error_reported = False
_process_identity = None


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".diagnostic-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def source_identity(root, expected_commit):
    root = Path(root).resolve()
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        raise ValueError("An exact lowercase 40-character source commit is required")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE, timeout=15)

    commit = git("rev-parse", "HEAD").decode().strip()
    if commit != expected_commit:
        raise ValueError("The benchmark checkout does not match the requested source commit")
    if git("status", "--porcelain", "--untracked-files=normal", "--", *SOURCE_PATHS).strip():
        raise ValueError("The benchmark engine, requirements or source-generation scripts have local changes")
    files = []
    for name in sorted(git("ls-files", "-z", "--", *SOURCE_PATHS).decode().split("\0")):
        if name:
            path = root / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("A source-bound benchmark input is not a regular file")
            files.append({"path": name, "sha256": sha256(path), "bytes": path.stat().st_size})
    if not files:
        raise ValueError("The source checkout has no benchmark files")
    return {"commit": commit, "files": files,
            "manifest_sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


def _stage_event(value):
    """Observability failure cannot change the wrapped calculation or exception."""
    global _event_error_reported, _process_identity
    try:
        if _process_identity is None or _process_identity[0] != os.getpid():
            _process_identity = (os.getpid(), parse_proc_stat(
                Path("/proc/self/stat").read_text(), os.sysconf("SC_PAGE_SIZE"))["started_ticks"])
        directory = Path(os.environ[EVENT_ENV])
        directory.mkdir(parents=True, exist_ok=True)
        value = {"at_utc": utc(), "monotonic_seconds": time.monotonic(), "pid": os.getpid(),
                 "ppid": os.getppid(), "thread": threading.get_ident(),
                 "process_started_ticks": _process_identity[1],
                 "case": os.environ.get(CASE_ENV, "driver"), **value}
        line = (json.dumps(value, separators=(",", ":")) + "\n").encode()
        with _event_lock:
            descriptor = os.open(directory / f"{os.getpid()}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(descriptor, line)
            finally:
                os.close(descriptor)
    except Exception:
        if not _event_error_reported:
            _event_error_reported = True
            with contextlib.suppress(Exception):
                print(json.dumps({"diagnostic_event": "stage_journal_unavailable", "pid": os.getpid()}),
                      file=sys.stderr, flush=True)


def observed_call(name, function, *, case_function=False):
    @functools.wraps(function)
    def call(*args, **kwargs):
        global _event_number
        previous_case = os.environ.get(CASE_ENV)
        if case_function:
            workspace = Path(args[0] if args else kwargs["workspace"]).resolve()
            os.environ[CASE_ENV] = "target" if workspace == Path(os.environ[TARGET_ENV]).resolve() else "pilot"
        with _event_lock:
            _event_number += 1
            identity = f"{os.getpid()}:{_event_number}"
        stack = getattr(_event_local, "stack", [])
        parent = stack[-1] if stack else None
        _event_local.stack = [*stack, identity]
        started = time.monotonic()
        outcome, error_type = "returned", None
        _stage_event({"event": "start", "id": identity, "parent": parent, "stage": name})
        try:
            return function(*args, **kwargs)
        except BaseException as exc:
            outcome, error_type = "raised", type(exc).__name__
            raise
        finally:
            _stage_event({"event": "end", "id": identity, "parent": parent, "stage": name,
                          "outcome": outcome, "error_type": error_type,
                          "elapsed_seconds": time.monotonic() - started})
            _event_local.stack = stack
            if case_function:
                if previous_case is None:
                    os.environ.pop(CASE_ENV, None)
                else:
                    os.environ[CASE_ENV] = previous_case
    return call


def install_stage_observers(root):
    """Also runs when spawn imports this driver as __mp_main__; it never runs main."""
    global _hooked
    if _hooked:
        return
    root = Path(root).resolve()
    sys.path[:0] = [str(root / "engine"), str(root / "scripts")]
    names = ("getittaxed.sources", "getittaxed.catalog_proof", "getittaxed.planning",
             "getittaxed.service", "getittaxed.execution", "getittaxed.relations",
             "benchmark_financial_execution")
    modules = {name: importlib.import_module(name) for name in names}
    for name, module in list(sys.modules.items()):
        if name == "getittaxed" or name.startswith("getittaxed.") or name in {
                "benchmark_financial_execution", "benchmark_unique_workbooks"}:
            if not Path(module.__file__).resolve().is_relative_to(root):
                raise RuntimeError("An observed benchmark module came from outside the pinned checkout")
    targets = (
        ("source_index", "getittaxed.sources", "index_sources"),
        ("inventory_integrity", "getittaxed.sources", "verify_inventory_integrity"),
        ("catalog_verification", "getittaxed.catalog_proof", "verify_catalog"),
        ("structural_plan_check", "getittaxed.planning", "structural_plan_check"),
        ("scope_discovery", "getittaxed.service", "discover_scopes"),
        ("financial_execution", "getittaxed.execution", "execute_task"),
        ("financial_verification", "getittaxed.execution", "verify_task"),
        ("relation_selection", "getittaxed.relations", "select_relation"),
        ("final_accountability", "getittaxed.service", "final_accountability"),
        ("independent_benchmark_verification", "benchmark_financial_execution", "verify_execution"),
        ("complete_benchmark_case", "benchmark_financial_execution", "execute_case"),
    )
    # Imported aliases must receive the same observer. Spawn callbacks in service
    # and workers are deliberately not targets and remain their original functions.
    for stage, module_name, attribute in targets:
        original = getattr(modules[module_name], attribute)
        wrapped = observed_call(stage, original, case_function=stage == "complete_benchmark_case")
        for module in modules.values():
            for name, value in list(vars(module).items()):
                if value is original:
                    setattr(module, name, wrapped)
    application = modules["getittaxed.service"].Application
    application._publish_workbook = observed_call("saved_workbook_publication", application._publish_workbook)
    _hooked = True
    _stage_event({"event": "observer_ready", "stages": [x[0] for x in targets] + ["saved_workbook_publication"]})


def parse_proc_stat(text, page_bytes):
    before, _, after = text.rpartition(")")
    pid, _, name = before.partition(" (")
    fields = after.split()
    return {"pid": int(pid), "name": name, "state": fields[0], "ppid": int(fields[1]),
            "process_group": int(fields[2]), "session": int(fields[3]),
            "user_ticks": int(fields[11]), "system_ticks": int(fields[12]),
            "started_ticks": int(fields[19]), "rss_bytes": int(fields[21]) * page_bytes}


def process_tree(root_pid, known=None, *, proc_root=Path("/proc")):
    known = dict(known or {})
    found, errors = {}, []
    page_bytes = os.sysconf("SC_PAGE_SIZE")
    for item in proc_root.iterdir():
        if not item.name.isdecimal():
            continue
        try:
            value = parse_proc_stat((item / "stat").read_text(), page_bytes)
            found[value["pid"]] = value
        except (FileNotFoundError, ProcessLookupError):
            continue
        except (OSError, ValueError, IndexError):
            errors.append(int(item.name))
    selected = {pid for pid, row in found.items() if pid == root_pid or row["session"] == root_pid
                or known.get(pid) == row["started_ticks"]}
    while True:
        expanded = selected | {pid for pid, row in found.items() if row["ppid"] in selected}
        if expanded == selected:
            break
        selected = expanded
    rows = [found[pid] for pid in sorted(selected)]
    return {"processes": rows, "sum_rss_bytes": sum(row["rss_bytes"] for row in rows) if rows else None,
            "unreadable_proc_entries": len(errors)}, {row["pid"]: row["started_ticks"] for row in rows}


def available_memory(path=Path("/proc/meminfo")):
    try:
        for line in path.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                _, value, unit = line.split()
                if unit != "kB":
                    return None
                return int(value) * 1024
    except (OSError, ValueError):
        pass
    return None


def cgroup_location(pid):
    """Locate a readable v2 memory controller; unknown is not a zero counter."""
    try:
        cgroup = next(line.split(":", 2)[2] for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                      if line.startswith("0::"))
        for line in Path(f"/proc/{pid}/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            if right.split()[0] != "cgroup2":
                continue
            fields = left.split()
            decode = lambda value: re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)
            mount_root, mount = PurePosixPath(decode(fields[3])), Path(decode(fields[4]))
            group = PurePosixPath(cgroup)
            if ".." in group.parts:
                continue
            relative = PurePosixPath(".") if group == PurePosixPath("/") else group.relative_to(mount_root)
            candidate = mount / str(relative)
            if (candidate / "memory.events").is_file():
                return candidate
    except (OSError, ValueError, StopIteration, IndexError):
        pass
    return None


def cgroup_sample(directory):
    if directory is None:
        return {"available": False, "reason": "A readable cgroup v2 memory controller was not established"}
    result = {"available": True, "scope": "The observed cgroup can include processes outside this benchmark"}
    for name in ("memory.current", "memory.peak", "memory.max", "memory.events", "memory.events.local"):
        try:
            text = (directory / name).read_text()
            if len(text) > 65536:
                raise ValueError("Unexpected cgroup counter size")
            if name.startswith("memory.events"):
                result[name] = {key: int(value) for key, value in (line.split() for line in text.splitlines())}
            else:
                result[name] = int(text.strip()) if text.strip().isdecimal() else text.strip()
        except (OSError, ValueError):
            result[name] = None
    return result


def counter_deltas(before, after):
    return {name: ({key: value - before[name][key] for key, value in after[name].items()
                    if key in before[name]} if isinstance(before.get(name), dict)
                   and isinstance(after.get(name), dict) else None)
            for name in ("memory.events", "memory.events.local")}


def parent_watchdog():
    """The supervised child session cannot outlive an abruptly killed supervisor."""
    descriptor = int(os.environ[PARENT_FD_ENV])
    if os.getpgrp() != os.getpid():
        raise RuntimeError("The benchmark wrapper does not own its expected process session")

    def watch():
        try:
            while os.read(descriptor, 1):
                pass
        finally:
            # Only this child session was created by the supervising Popen.
            os.killpg(os.getpid(), signal.SIGKILL)

    threading.Thread(target=watch, daemon=True).start()


def clean_descendants(root_pid, known, grace_seconds, *, terminate):
    """Keep tracking children after their leader exits; never target a reused PID."""
    end = time.monotonic() + grace_seconds
    signalled = set()
    survivors = []
    while True:
        tree, observed = process_tree(root_pid, known)
        known.update(observed)
        survivors = [row for row in tree["processes"] if row["pid"] != root_pid and row["state"] != "Z"]
        if not survivors or time.monotonic() >= end:
            break
        if terminate:
            for row in survivors:
                identity = row["pid"], row["started_ticks"]
                if identity not in signalled:
                    with contextlib.suppress(FileNotFoundError, ProcessLookupError):
                        current = parse_proc_stat(Path(f"/proc/{row['pid']}/stat").read_text(), os.sysconf("SC_PAGE_SIZE"))
                        if current["started_ticks"] == row["started_ticks"]:
                            os.kill(row["pid"], signal.SIGTERM)
                    signalled.add(identity)
        time.sleep(.05)
    for row in survivors:
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            current = parse_proc_stat(Path(f"/proc/{row['pid']}/stat").read_text(), os.sysconf("SC_PAGE_SIZE"))
            if current["started_ticks"] == row["started_ticks"]:
                os.kill(row["pid"], signal.SIGKILL)
    return [{"pid": row["pid"], "started_ticks": row["started_ticks"]} for row in survivors]


def _stream_stdout(pipe, path, observations):
    pending = b""
    with pipe, path.open("wb") as output:
        while chunk := pipe.read1(65536):
            output.write(chunk)
            output.flush()
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if len(line) > 65536:
                    continue
                try:
                    value = json.loads(line)
                    if isinstance(value, dict) and ("phase" in value or "diagnostic_event" in value):
                        observations.put_nowait(value)
                except (ValueError, queue.Full):
                    pass
            if len(pending) > 65536:
                pending = b""


def supervise(command, cwd, environment, output, *, wall_seconds, interval, grace_seconds=10):
    """Run only the explicitly supplied child session; tests exercise interruption."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    stopped = {"reason": None, "signal": None}
    prior_handlers = {}

    def requested(signum, frame):
        if stopped["reason"] is None:
            stopped.update(reason="signal", signal=signal.Signals(signum).name)

    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            prior_handlers[sig] = signal.signal(sig, requested)
    process, reader = None, None
    start = time.monotonic()
    observations = queue.Queue(maxsize=1024)
    known, peak, minimum_available, samples, last_progress = {}, None, None, 0, None
    before, after = {}, {}
    deadline_sent = None
    metrics_errors = []
    transitions = []
    prior_phase = None
    diagnostics = []
    parent_read, parent_write = os.pipe()

    def consume(now):
        nonlocal last_progress, prior_phase
        while True:
            try:
                value = observations.get_nowait()
            except queue.Empty:
                break
            if "diagnostic_event" in value:
                if value not in diagnostics:
                    diagnostics.append(value)
                continue
            last_progress = value
            phase = (value.get("phase"), value.get("status"))
            if phase != prior_phase:
                transitions.append({"observed_elapsed_seconds": now - start, **value})
                prior_phase = phase

    try:
        child_environment = {**environment, PARENT_FD_ENV: str(parent_read)}
        process = subprocess.Popen(command, cwd=cwd, env=child_environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                   pass_fds=(parent_read,))
        os.close(parent_read)
        parent_read = None
        reader = threading.Thread(target=_stream_stdout,
                                  args=(process.stdout, output / "benchmark.log", observations), daemon=True)
        reader.start()
        controller = cgroup_location(process.pid)
        before = cgroup_sample(controller)
        atomic_json(output / "supervisor-start.json", {"started_at": utc(), "pid": process.pid,
                    "wall_limit_seconds": wall_seconds, "cgroup_before": before})
        with (output / "memory-samples.jsonl").open("w", encoding="utf-8") as journal:
            while process.poll() is None:
                now = time.monotonic()
                if now - start >= wall_seconds and stopped["reason"] is None:
                    stopped["reason"] = "wall_deadline"
                if stopped["reason"] is not None and deadline_sent is None:
                    atomic_json(output / "interruption.json", {"at_utc": utc(), **stopped,
                                "elapsed_seconds": now - start, "financial_completion_established": False})
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                    deadline_sent = now
                elif deadline_sent is not None and now - deadline_sent >= grace_seconds:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                try:
                    tree, known = process_tree(process.pid, known)
                except OSError as exc:
                    tree = {"processes": [], "sum_rss_bytes": None, "error_type": type(exc).__name__}
                    if type(exc).__name__ not in metrics_errors:
                        metrics_errors.append(type(exc).__name__)
                memory = available_memory()
                group = cgroup_sample(controller)
                sample = {"at_utc": utc(), "elapsed_seconds": now - start, **tree,
                          "visible_mem_available_bytes": memory, "cgroup": group}
                journal.write(json.dumps(sample, separators=(",", ":")) + "\n")
                journal.flush()
                samples += 1
                if tree["sum_rss_bytes"] is not None:
                    peak = max(peak or 0, tree["sum_rss_bytes"])
                if memory is not None:
                    minimum_available = memory if minimum_available is None else min(memory, minimum_available)
                consume(now)
                if samples == 1 or int((now - start) / 10) != int((now - start - interval) / 10):
                    atomic_json(output / "supervisor-progress.json", {"at_utc": utc(), "elapsed_seconds": now - start,
                                "financial_completion_established": False, "samples": samples,
                                "peak_process_tree_rss_bytes": peak, "last_progress": last_progress,
                                "stop": stopped, "cgroup_latest": group})
                time.sleep(min(interval, .1 if deadline_sent is not None else interval))
        process.wait(timeout=grace_seconds + 1)
        survivors = clean_descendants(process.pid, known, grace_seconds,
                                      terminate=stopped["reason"] is not None or process.returncode != 0)
        if survivors:
            stopped["reason"] = stopped["reason"] or "descendants_required_cleanup"
        reader.join(timeout=2)
        if reader.is_alive():
            stopped["reason"] = stopped["reason"] or "child_output_did_not_close"
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            reader.join(timeout=2)
        consume(time.monotonic())
        after = cgroup_sample(controller)
        return {"exit_code": process.returncode, "elapsed_seconds": time.monotonic() - start,
                "stop": stopped, "samples": samples, "peak_process_tree_rss_bytes": peak,
                "minimum_visible_mem_available_bytes": minimum_available,
                "cgroup_before": before, "cgroup_after": after, "cgroup_event_deltas": counter_deltas(before, after),
                "observed_stage_transitions": transitions, "last_progress": last_progress,
                "metrics_errors": metrics_errors, "diagnostic_events": diagnostics,
                "descendants_force_killed": survivors,
                "measurement_limits": ["RSS sums can double-count shared pages; they are not cgroup usage.",
                    "MemAvailable describes the visible /proc host view, not a dedicated allocation.",
                    "Cgroup counters can include other processes; changes do not identify a cancellation actor or prove this child was OOM-killed.",
                    "memory.peak is cumulative for the observed cgroup and may predate this diagnostic.",
                    "Sampling can miss a shorter memory peak."]}
    finally:
        if process is not None:
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=grace_seconds + 1)
            with contextlib.suppress(OSError):
                clean_descendants(process.pid, known, 0, terminate=True)
        if parent_read is not None:
            os.close(parent_read)
        os.close(parent_write)
        for sig, previous in prior_handlers.items():
            signal.signal(sig, previous)


def stage_summary(directory):
    starts, ends, stages, ready, invalid = {}, {}, {}, set(), 0
    for path in sorted(Path(directory).glob("*.jsonl")):
        for line in path.read_text().splitlines():
            try:
                value = json.loads(line)
                if value["event"] == "observer_ready":
                    ready.add(value["pid"])
                elif value["event"] == "start":
                    starts[value["id"]] = value
                elif value["event"] == "end":
                    ends[value["id"]] = value
                    key = value["case"] + ":" + value["stage"]
                    item = stages.setdefault(key, {"completed_calls": 0, "inclusive_seconds": 0, "max_seconds": 0, "raised_calls": 0})
                    item["completed_calls"] += 1
                    item["inclusive_seconds"] += value["elapsed_seconds"]
                    item["max_seconds"] = max(item["max_seconds"], value["elapsed_seconds"])
                    item["raised_calls"] += value["outcome"] == "raised"
            except (ValueError, KeyError, TypeError):
                invalid += 1
    return {"observer_processes": sorted(ready), "stages": stages,
            "incomplete_calls": [{k: v for k, v in value.items() if k != "thread"}
                                 for ident, value in starts.items() if ident not in ends],
            "invalid_event_lines": invalid,
            "timing_limit": "Nested and concurrent inclusive durations overlap; do not sum them as elapsed wall time."}


def missing_stage_observations(summary):
    # These are measurements of the existing benchmark, not additional financial
    # tasks or replacements for its independent verification. An empty journal
    # cannot be described as a complete stage observation.
    expected = ("complete_benchmark_case", "source_index", "inventory_integrity", "catalog_verification",
                "structural_plan_check", "scope_discovery", "financial_execution", "financial_verification",
                "relation_selection", "final_accountability", "saved_workbook_publication",
                "independent_benchmark_verification")
    return [f"{case}:{name}" for case in ("pilot", "target") for name in expected
            if summary["stages"].get(f"{case}:{name}", {}).get("completed_calls", 0)
            < (3 if name in {"financial_execution", "financial_verification"} else 1)]


def validate_benchmark_result(result, args, supervisor):
    return (supervisor["exit_code"] == 0 and supervisor["stop"]["reason"] is None
            and result.get("passed") is True
            and result.get("code_identity", {}).get("git_head") == args.source_commit
            and result.get("workload", {}).get("physical_xlsx_files") == args.files
            and result.get("workload", {}).get("distinct_semantic_contents") == args.files
            and result.get("workload", {}).get("rows_per_file") == args.rows_per_file
            and result.get("workload", {}).get("detail_records") == args.files * args.rows_per_file
            and result.get("execution_settings", {}).get("max_workers") == args.workers
            and result.get("application_status") == "verified"
            and result.get("verified_tasks") == 3 and result.get("published_reports") == 1
            and result.get("model_requests") == 0)


def run_diagnostic(args):
    output = args.output_dir.resolve()
    workspace = args.workspace.resolve()
    root = args.source_root.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("The diagnostic output directory must be new or empty")
    if output.is_relative_to(root) or workspace.is_relative_to(root):
        raise ValueError("Diagnostic outputs and generated workbooks must be outside the frozen source checkout")
    if output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ValueError("Use separate, non-nested workspace and diagnostic output directories")
    output.mkdir(parents=True, exist_ok=True)
    receipt = {"schema": 1, "kind": "instrumented_synthetic_financial_scale_diagnostic", "started_at": utc(),
               "passed": False, "financial_completion_established": False,
               "requested": {"files": args.files, "rows_per_file": args.rows_per_file,
                             "workers": args.workers, "pilot_files": args.pilot_files},
               "observer_sha256": sha256(__file__), "python": platform.python_version(),
               "limits": ["The original independently authored synthetic benchmark supplies every arithmetic, population and saved-output check.",
                          "No live AI, actual client audit, v18 source-contract or universal hardware acceptance is measured.",
                          "Timing observers add overhead but do not change call arguments, return values, selection or verification.",
                          "Runner or host loss can prevent even this incomplete receipt from being retained."]}
    atomic_json(output / "diagnostic-receipt.json", receipt)
    try:
        before = source_identity(root, args.source_commit)
        atomic_json(output / "source-before.json", before)
        report = output / "benchmark-result.json"
        benchmark_args = ["--workspace", str(workspace), "--report", str(report), "--files", str(args.files),
                          "--rows-per-file", str(args.rows_per_file), "--pilot-files", str(args.pilot_files),
                          "--workers", str(args.workers), "--reserve-bytes", str(args.reserve_bytes),
                          "--timeout-seconds", str(args.timeout_seconds), "--task-timeout-seconds", str(args.task_timeout_seconds)]
        env = os.environ.copy()
        env.update({SOURCE_ENV: str(root), EVENT_ENV: str(output / "stage-events"), TARGET_ENV: str(workspace),
                    "PYTHONDONTWRITEBYTECODE": "1"})
        command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--internal-benchmark", *benchmark_args]
        receipt["source_commit"] = args.source_commit
        receipt["benchmark_arguments"] = benchmark_args
        receipt["supervisor"] = supervise(command, root, env, output, wall_seconds=args.wall_timeout_seconds,
                                            interval=args.sample_interval, grace_seconds=args.termination_grace_seconds)
        after = source_identity(root, args.source_commit)
        atomic_json(output / "source-after.json", after)
        receipt["source_unchanged"] = before == after
        receipt["observer_unchanged"] = sha256(__file__) == receipt["observer_sha256"]
        receipt["stage_timings"] = stage_summary(output / "stage-events")
        receipt["missing_stage_observations"] = missing_stage_observations(receipt["stage_timings"])
        receipt["stage_telemetry_complete"] = (not receipt["supervisor"]["diagnostic_events"]
                and not receipt["stage_timings"]["invalid_event_lines"]
                and not receipt["stage_timings"]["incomplete_calls"]
                and bool(receipt["stage_timings"]["observer_processes"])
                and not receipt["missing_stage_observations"])
        receipt["process_telemetry_available"] = (receipt["supervisor"]["samples"] > 0
                and receipt["supervisor"]["peak_process_tree_rss_bytes"] is not None
                and receipt["supervisor"]["minimum_visible_mem_available_bytes"] is not None)
        if report.is_file():
            result = json.loads(report.read_text())
            receipt["benchmark_receipt_sha256"] = sha256(report)
            receipt["benchmark_passed"] = result.get("passed") is True
            receipt["financial_completion_established"] = bool(receipt["source_unchanged"] and receipt["observer_unchanged"]
                                      and validate_benchmark_result(result, args, receipt["supervisor"]))
            receipt["passed"] = bool(receipt["financial_completion_established"]
                                      and receipt["stage_telemetry_complete"] and receipt["process_telemetry_available"])
        else:
            receipt["benchmark_passed"] = None
            receipt["incomplete_reason"] = "The unchanged benchmark did not return a final independent-verification receipt"
    except BaseException as exc:
        receipt.update(passed=False, financial_completion_established=False,
                       error_type=type(exc).__name__, error=str(exc))
    finally:
        receipt["finished_at"] = utc()
        atomic_json(output / "diagnostic-receipt.json", receipt)
    print(json.dumps({"diagnostic_receipt": str(output / "diagnostic-receipt.json"),
                      "passed": receipt["passed"], "error_type": receipt.get("error_type")}), flush=True)
    return 0 if receipt["passed"] else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--internal-benchmark"]:
        if SOURCE_ENV not in os.environ or not _hooked:
            raise RuntimeError("Internal benchmark mode requires the supervising diagnostic")
        benchmark = sys.modules["benchmark_financial_execution"]
        sys.argv = [str(Path(os.environ[SOURCE_ENV]) / "scripts/benchmark_financial_execution.py"), *argv[1:]]
        return benchmark.main()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--source-commit", default=BASELINE)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--rows-per-file", type=int, default=2)
    parser.add_argument("--pilot-files", type=int, default=1000)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    parser.add_argument("--reserve-bytes", type=int, default=2 * 1024 ** 3)
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--task-timeout-seconds", type=int, default=1200)
    parser.add_argument("--wall-timeout-seconds", type=int, default=2400)
    parser.add_argument("--sample-interval", type=float, default=1)
    parser.add_argument("--termination-grace-seconds", type=float, default=10)
    args = parser.parse_args(argv)
    if sys.platform != "linux":
        parser.error("This observer measures Linux /proc and cgroup telemetry only")
    if not (1 <= args.files <= 100000 and 1 <= args.pilot_files <= args.files and args.rows_per_file == 2):
        parser.error("Use 1–100,000 workbooks, two rows each, and a pilot no larger than the requested workload")
    if (args.reserve_bytes < 0 or min(args.timeout_seconds, args.task_timeout_seconds, args.wall_timeout_seconds) <= 0
            or not math.isfinite(args.sample_interval) or not .2 <= args.sample_interval <= 60
            or not math.isfinite(args.termination_grace_seconds) or not 0 < args.termination_grace_seconds <= 60):
        parser.error("Resource limits must be positive; sampling must be 0.2–60 seconds and termination grace at most 60 seconds")
    return run_diagnostic(args)


if __name__ == "__main__" and os.environ.get(PARENT_FD_ENV) and os.environ.get(SOURCE_ENV):
    parent_watchdog()

if os.environ.get(SOURCE_ENV):
    install_stage_observers(os.environ[SOURCE_ENV])

if __name__ == "__main__":
    raise SystemExit(main())
