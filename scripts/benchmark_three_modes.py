"""Measure actual identical synthetic audits through all three execution modes.

The loopback provider is an authored protocol fixture. It measures the real
gateway, planner, worker and publication path, not an external model's quality.
Each mode runs in a separate process with its own data and reports, while the
original template and SOURCE bytes are shared and checked for mutation.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "engine/tests")]

from openpyxl import Workbook, load_workbook
from source_identity import capture, sha256
from getittaxed.config import DEFAULTS
from getittaxed.service import Application
import getittaxed.service as service
from test_three_mode_application import fixture_provider, isolated_deterministic_worker


def one(mode, workspace, template, source):
    workspace.mkdir(parents=True, exist_ok=False)
    before_cpu, started = os.times(), time.perf_counter()
    with fixture_provider(request_tool=mode == "agentic") as (port, observed):
        app = Application(workspace / "state")
        try:
            settings = {**copy.deepcopy(DEFAULTS), "max_workers": 1, "adaptive_concurrency": False,
                        "task_timeout_seconds": 20, "run_timeout_seconds": 120,
                        "profiles": [{"id": "fixture", "name": "Synthetic protocol fixture", "protocol": "openai_chat",
                                      "base_url": f"http://127.0.0.1:{port}/v1", "model": "authored-fixture", "max_output_tokens": 8192,
                                      "capabilities": {"structured_output": False, "reasoning_efforts": []}}],
                        "roles": dict.fromkeys(("planner", "verifier", "repair"), "fixture")}
            app.store.save(settings)
            boundary = patch.object(service, "_run_process", isolated_deterministic_worker) if mode == "deterministic" else None
            if boundary:
                boundary.start()
            try:
                run = app.start({"template_path": str(template), "source_path": str(source),
                                 "output_dir": str(workspace / "reports"), "execution_mode": mode})
                deadline = time.monotonic() + 120
                while run["run_id"] in app.active and time.monotonic() < deadline:
                    time.sleep(.025)
                if run["run_id"] in app.active:
                    app.cancel(run["run_id"])
                    raise ValueError("The complete measured audit exceeded its deadline")
            finally:
                if boundary:
                    boundary.stop()
            record = app.record(run["run_id"])
            if record["status"] != "verified" or len(record["reports"]) != 1:
                raise ValueError("Measured audit did not publish one verified report: " + json.dumps(record.get("issues", [])))
            report = Path(record["reports"][0])
            book = load_workbook(report, data_only=True)
            try:
                actual = [str(book["Summary"][cell].value) for cell in ("B5", "B6")]
            finally:
                book.close()
            # Independently derive the expected values from the original JSON,
            # without using the operation compiler, source index or reducer.
            raw = json.loads((source / "renamed-input.json").read_text())
            expected = [str(sum((Decimal(row["Amount"]) for row in raw), Decimal(0))), str(len(raw))]
            financial = all(Decimal(a) == Decimal(b) for a, b in zip(actual, expected))
            directory = app._run_path(record["run_id"])
            advice = [json.loads(path.read_text())["advice"] for path in (directory / "intelligence-context").glob("*.json")]
            real_ml = any(action.get("status") == "executed" for item in advice for action in item.get("actions", []))
            isolation = json.loads((directory / "isolation-observation.json").read_text()) if mode == "deterministic" else None
            events = app.ledger.events(record["run_id"])
            elapsed = time.perf_counter() - started
            after_cpu = os.times()
            cpu = (after_cpu.user + after_cpu.system + after_cpu.children_user + after_cpu.children_system
                   - before_cpu.user - before_cpu.system - before_cpu.children_user - before_cpu.children_system)
            memory = {"measurement": "unavailable", "cohort_peak_rss_bytes": None}
            if os.name == "posix":
                import resource
                factor = 1 if sys.platform == "darwin" else 1024
                # Each mode has a new observer process. These are separate
                # maxima, not a simultaneous sum of a live process tree.
                memory = {"measurement": "OS getrusage maxima in this mode's fresh process",
                          "observer_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * factor,
                          "largest_reaped_child_peak_rss_bytes": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * factor,
                          "simultaneous_tree_peak_measured": False}
            return {"mode": mode, "run_id": record["run_id"], "status": record["status"], "financial_correct": financial,
                    "actual_values": actual, "independent_expected_values": expected, "source_rows": len(raw),
                    "report_sha256": sha256(report), "input_template_sha256": sha256(template),
                    "input_source_sha256": sha256(source / "renamed-input.json"), "report_bytes": report.stat().st_size,
                    "wall_seconds": elapsed, "cpu_seconds_self_and_reaped_children": cpu, "memory": memory,
                    "provider_requests": len(observed["requests"]), "provider_token_consumption": None, "provider_cost": None,
                    "provider_measurement": "Local authored protocol fixture, not a billable external model",
                    "agent_requested_controlled_deterministic_tool": observed["tool_requested"],
                    "deterministic_isolation": isolation, "real_shared_ml_execution": real_ml,
                    "attempts_started": sum(event["kind"] == "attempt.started" for event in events),
                    "repairs": record["summary"].get("repairs"), "unresolved_cells": record["summary"].get("unresolved_cells"),
                    "limits": {key: settings[key] for key in ("max_workers", "task_timeout_seconds", "run_timeout_seconds")}}
        finally:
            app.shutdown()


def benchmark(workspace):
    identity = capture()
    source = workspace / "SOURCE"
    source.mkdir(parents=True)
    (source / "renamed-input.json").write_text(json.dumps([
        {"Amount": "4.50", "Status": "approved"}, {"Amount": "2.25", "Status": "pending"},
        {"Amount": "4.50", "Status": "approved"}]), encoding="utf-8")
    book = Workbook()
    book.active.title = "Summary"
    book.active["A1"] = "Write sum of Amount in B5"
    book.active["A2"] = "Write count of rows in B6"
    template = workspace / "current.xlsx"
    book.save(template)
    book.close()
    original = (sha256(template), sha256(source / "renamed-input.json"))
    results = []
    for mode in ("deterministic", "hybrid", "agentic"):
        output = workspace / (mode + ".json")
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--case", mode, "--workspace", str(workspace / mode),
                        "--template", str(template), "--source", str(source), "--output", str(output)], check=True, timeout=180)
        results.append(json.loads(output.read_text()))
    criteria = {"all_three_actual_saved_reports_verified": all(row["status"] == "verified" and row["financial_correct"] for row in results),
                "identical_retained_input_bytes": all((row["input_template_sha256"], row["input_source_sha256"]) == original for row in results),
                "all_modes_use_actual_shared_ml": all(row["real_shared_ml_execution"] for row in results),
                "zero_deterministic_agent_and_provider_invocations": results[0]["deterministic_isolation"] == {"agent_construction": 0, "provider_request": 0}
                    and results[0]["provider_requests"] == 0,
                "fully_local_hybrid_needs_no_provider": results[1]["provider_requests"] == 0,
                "agentic_protocol_and_controlled_tool_executed": results[2]["provider_requests"] > 0 and results[2]["agent_requested_controlled_deterministic_tool"],
                "actual_time_and_resource_observations": all(row["wall_seconds"] > 0 and row["cpu_seconds_self_and_reaped_children"] >= 0 for row in results),
                "inputs_and_source_unchanged": original == (sha256(template), sha256(source / "renamed-input.json")) and identity == capture()}
    return {"schema_version": 1, "status": "passed" if all(criteria.values()) else "failed", "synthetic": True,
            "identity": identity, "host": {"platform": platform.platform(), "python": platform.python_version()},
            "acceptance": criteria, "modes": results,
            "limits": ["One identical small synthetic financial population per mode; no real client report or external model reasoning quality is established.",
                       "Wall/CPU/RSS observations describe this host and workload, not a universal performance advantage.",
                       "Provider requests are counted; paid token usage, monetary cost and human-effort savings are not measured.",
                       "Memory fields are separate OS lifetime maxima, not simultaneous aggregate RAM consumption.",
                       "Dedicated1000/10000-workbook and100k/1M-source benchmarks establish separate scale boundaries."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--case", choices=("deterministic", "hybrid", "agentic"))
    parser.add_argument("--template", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    if args.case:
        result = one(args.case, args.workspace, args.template, args.source)
    elif args.workspace:
        args.workspace.mkdir(parents=True, exist_ok=False)
        result = benchmark(args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="getittaxed-three-mode-measurement-") as temporary:
            result = benchmark(Path(temporary))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("mode", "status", "wall_seconds", "provider_requests") if key in result}))
    return 0 if result["status"] in {"passed", "verified"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
