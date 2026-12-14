"""Secondary synthetic audit on frozen R12. Independent of mandatory stock acceptance."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
import provider_trial as native
from provider_trial import check, digest, HOST

R12 = "bb44664c00c86969d2c46880eae191dbf0ad9191"
BUNDLE = "f22a928d5fb7e921f5db8cc9a087594ec9a381a381030a0928ed92b3fae9dc68"
LAUNCHER = "60a07b0e099b32aecfaee79cc5311f7935d40d40ec0d1b498a1cc81920e83a41"
DATA = """Company,Branch,Date,Ticket,Fee
Tern Marine,Quay,2029-01-01,D-5,12.00
Tern Marine,Quay,2029-01-01,D-1,12.40
Tern Marine,Quay,2029-01-07,D-3,23.75
Tern Marine,Quay,2029-01-07,D-3,23.75
Tern Marine,Quay,2029-01-31,D-4,51.15
Tern Marine,Quay,2029-02-01,D-2,99.00
Beacon Survey,Quay,2029-01-03,D-6,80.00
Tern Marine,Quay,2029-01-04,D-7,-3.00
"""


def fixture(root, mode):
    source = root / "logs"
    source.mkdir(parents=True)
    (source / "dives.csv").write_bytes(DATA.encode())
    book = Workbook()
    summary = book.active
    summary.title = "Fees"
    detail = book.create_sheet("Dives")
    summary.append(["Company", "Tern Marine"])
    summary.append(["Period", "2029-01-01 to 2029-01-31"])
    summary.append(["Branches", "Discover from source"])
    if mode == "agentic":
        summary.append(["Rule", "Dives where Fee > 12. Keep all records. Source row 1 contains headers."])
        summary.append(["Sum of Fee"])
        summary.append(["Count of dives"])
        detail.append(["Dives where Fee > 12"])
    else:
        suffix = " where Fee > 12; source header row is 1"
        summary["A5"] = "Sum of Fee" + suffix
        summary["A6"] = "Count of rows" + suffix
        detail.append(["List Ticket, Fee" + suffix])
    detail.append(["Ticket", "Fee"])
    for cell in [summary["B5"], summary["B6"], detail["A3"]] + ([detail["B3"]] if mode == "agentic" else []):
        cell.fill = PatternFill("solid", fgColor="E6F3E9")
    template = root / "register.xlsx"
    book.save(template)
    book.close()
    return dict(template_path=str(template), source_path=str(source), output_dir=str(root / "reports"),
                execution_mode=mode)


def run_audit(app, params, timeout):
    run_id = app.dispatch("audit.start", params)["run_id"]
    deadline = time.monotonic() + timeout + 45
    while app.dispatch("audit.status", {"run_id": run_id})["invocation_active"]:
        if time.monotonic() >= deadline:
            app.cancel(run_id)
            raise native.Rejection("audit_supervisor_timeout")
        time.sleep(.5)
    return run_id, app.record(run_id)


CSV_SHA256 = "8f0e5d0ed2e042cfe57696a8d6de1a0a0d81c60afdb4866b66edfce9f12faba0"


def independent_oracle(path):
    check(path.is_file() and not path.is_symlink() and digest(path) == CSV_SHA256, "changed_source")
    with path.open(newline="", encoding="utf-8") as file:
        matching = [(r["Ticket"], Decimal(r["Fee"])) for r in csv.DictReader(file)
                    if r["Company"] == "Tern Marine" and r["Branch"] == "Quay"
                    and "2029-01-01" <= r["Date"] <= "2029-01-31" and Decimal(r["Fee"]) > Decimal(12)]
    check(matching == [("D-1", Decimal("12.40")), ("D-3", Decimal("23.75")),
                       ("D-3", Decimal("23.75")), ("D-4", Decimal("51.15"))], "oracle_population")
    total = sum(v for _, v in matching)
    check(total == Decimal("111.05"), "oracle_sum")
    return matching, total


def populated(path):
    with closing(load_workbook(path, read_only=True, data_only=False)) as book:
        check(book.sheetnames == ["Fees", "Dives"], "unexpected_sheet")
        return {(sheet.title, cell.coordinate): cell.value for sheet in book for row in sheet
                for cell in row if cell.value is not None}


def score(record, params, before):
    """Read the fixed original CSV and saved XLSX directly. Never evaluate an engine task."""
    mode = params["execution_mode"]
    source = Path(params["source_path"])
    csv_path = source / "dives.csv"
    template = Path(params["template_path"])
    check(list(source.iterdir()) == [csv_path] and digest(template) == before == record["snapshot_sha256"],
          "changed_fixture")
    matching, total = independent_oracle(csv_path)
    summary = record["summary"]
    check(record["status"] == "verified" and not record["issues"] and summary["branches"] == 1
          and summary["unresolved_cells"] == 0 and summary["verified_cells"] == summary["required_cells"] == 10,
          "incomplete_run")
    branch, = record["completed_branches"]
    check(record["reports"] == [branch["report"]] and branch["status"] == "verified", "incomplete_publication")
    output = Path(record["output_dir"]).resolve()
    report = Path(branch["report"])
    ledger = output / branch["accountability"]["name"]
    check(output.is_relative_to(Path(params["output_dir"]).resolve())
          and all(p.resolve().parent == output and p.is_file() and not p.is_symlink() for p in (ledger, report)),
          "publication_path")
    check(digest(ledger) == branch["accountability"]["sha256"]
          and digest(report) == branch["structure"]["sha256"], "publication_digests")
    evidence = json.loads(ledger.read_text())
    scope = branch["scope"]
    check(evidence["scope"] == scope and scope["company"] == "Tern Marine" and scope["branch"] == "Quay"
          and scope["period_start"] == "2029-01-01" and scope["period_end"] == "2029-01-31", "wrong_scope")
    targets = {("Fees", "B5"), ("Fees", "B6")} | {
        ("Dives", f"{col}{row}") for row in range(3, 7) for col in "AB"}
    cells = evidence["cells"]
    check(evidence["status"] == "verified" and not evidence["issues"]
          and all(c["status"] in {"verified", "preserved", "intentionally_blank"} for c in cells)
          and Counter((c["sheet"], c["cell"]) for c in cells if c["status"] == "verified") == Counter(targets)
          and all(c.get("evidence_ref") for c in cells if c["status"] == "verified"), "accountability")
    original, actual = populated(template), populated(report)
    check(set(actual) == set(original) | targets and not set(original).intersection(targets)
          and all(actual[k] == v for k, v in original.items()), "overwritten_inputs_or_extra_output")
    check(all(type(actual["Fees", key]) in (int, float) for key in ("B5", "B6"))
          and Decimal(str(actual["Fees", "B5"])) == total and actual["Fees", "B6"] == len(matching),
          "wrong_numeric_summary")
    # Local projection preserves CSV text. Guided projection converts the
    # filtered monetary measure to a decimal. Check both the type and value.
    for i, (ticket, fee) in enumerate(matching, 3):
        value = actual["Dives", f"B{i}"]
        check(actual["Dives", f"A{i}"] == ticket and (
            (type(value) in (int, float) and Decimal(str(value)) == fee) if mode == "agentic"
            else value == str(fee)), "incorrect_detail_or_duplicate")
    return {"passed": True, "verified_cells": len(targets), "matched_rows": len(matching),
            "saved_sum": str(actual["Fees", "B5"]), "expected_sum": str(total),
            "detail_type": "numeric" if mode == "agentic" else "exact CSV text",
            "report_sha256": digest(report), "ledger_sha256": digest(ledger)}


def model_evidence(folder):
    from scripts.financial_local_model import _rejections
    path = folder / "model-budget.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        budget = dict(db.execute("SELECT max_calls,max_tokens,calls,tokens FROM model_budget WHERE id=1").fetchone())
        events = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='model_response_events'").fetchone():
            events = [json.loads(r[0]) for r in db.execute("SELECT metadata FROM model_response_events ORDER BY id")]
    checkpoints = folder / "planning-checkpoints.json"
    saved = json.loads(checkpoints.read_text()) if checkpoints.exists() else {}
    phases = [{"phase": name if re.fullmatch(r"(?:inventory(?::blind)?|plan|graph):page:[0-9]{1,6}", name)
               else "other", "accepted": bool(entry.get("accepted")), "in_flight": bool(entry.get("in_flight")),
               "attempts": entry.get("attempts"), "rejections": _rejections(entry)}
              for name, entry in saved.items()]
    return {"budget": budget, "responses": events, "phases": phases}


def audit_case(app, root, mode, protocol, result):
    from scripts.financial_local_model import LIMITS
    trial = result["cases"][mode] = {"passed": False, "oracle": {"passed": False},
                                     "layout": "shared rule" if mode == "agentic" else "inline instructions"}
    started = time.monotonic()
    try:
        params = fixture(root / mode, mode)
        before = trial["template_sha256"] = digest(Path(params["template_path"]))
        profile = app.store.get()
        check(profile["network_mode"] == "offline" and not profile["allow_remote_ai"], "unsafe_profile")
        if mode == "deterministic":
            check(not profile["profiles"] and not profile["roles"], "expected_empty_profile")
        if mode == "agentic":
            check(len(profile["profiles"]) == 1 and profile["profiles"][0]["protocol"] == protocol,
                  "wrong_protocol")
        run_id, record = run_audit(app, params, LIMITS["run_timeout_seconds"])
        folder = app.data_dir / "runs" / run_id
        categories = Counter(str(item.get("category", "")) for item in record.get("issues", []))
        trial.update(status=record["status"], engine_version=record["engine_version"],
                     issue_categories={k: v for k, v in categories.items() if re.fullmatch("[a-z_]{1,80}", k)},
                     **model_evidence(folder))
        check(record["execution_mode"] == mode and record["settings"]["execution_mode"] == mode
              and record["initial_execution_settings"]["execution_mode"] == mode and not record["configuration_revisions"]
              and not record["demonstration"] and not record["model_acceptance"] and record["imported_plan_path"] is None
              and record.get("requirements_origin") != "independently_authored"
              and all(record["settings"][k] == profile[k] for k in ("roles", "profiles", "network_mode", "allow_remote_ai", *LIMITS))
              and app.store.get() == profile, "execution_profile_or_origin")
        trial["bound_profile"] = True
        events, budget = trial["responses"], trial["budget"]
        if mode == "agentic":
            completed = {e["role"] for e in events if e["completion_state"] == "complete"
                         and e["usage"].get("output_tokens", 0) > 0 and e["protocol"] == protocol}
            stages = {p["phase"] for p in trial["phases"] if p["accepted"] and not p["in_flight"]
                      and type(p["attempts"]) is int and 1 <= p["attempts"] <= 4}
            trial["live_roles_observed"] = {"planner", "verifier"} <= completed
            trial["routing_passed"] = (trial["live_roles_observed"] and all(e["protocol"] == protocol for e in events)
                and {"inventory:page:1", "inventory:blind:page:1", "plan:page:1"} <= stages
                and 0 < len(events) <= budget["calls"] <= budget["max_calls"] == LIMITS["max_tool_calls"]
                and 0 < budget["tokens"] <= budget["max_tokens"] == LIMITS["max_tokens_per_run"])
        else:
            local = (not events and not trial["phases"] and budget["calls"] == budget["tokens"] == 0)
            if mode == "hybrid":
                log = json.loads((folder / "hybrid-decisions.json").read_text())
                local = local and any(d["phase"] == "planning" and d["status"] == "deterministic"
                                      for d in log["decisions"])
            trial["routing_passed"] = local
        trial["oracle"] = score(record, params, before)
        trial["passed"] = trial["routing_passed"] and trial["oracle"]["passed"]
    except native.Rejection as error:
        trial["error"] = str(error)
    except Exception as error:
        trial["error_type"] = type(error).__name__
    trial["elapsed_seconds"] = round(time.monotonic() - started, 3)
    print(json.dumps({mode: {k: trial[k] for k in ("status", "passed", "error", "error_type") if k in trial}}),
          flush=True)


def stopped(app, server, port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return bool(server and server.poll() is not None and not app.active and port
                    and sock.connect_ex((HOST, port)) != 0)


def ollama(root, name, result):
    from getittaxed.service import Application
    from scripts import financial_local_model as managed

    result.update(runtime=managed.RUNTIME, inference=managed.INFERENCE)
    app = Application(root / "live-state")
    manager = app.local_models
    guard = threading.Timer(managed.SETUP_SECONDS, manager.cancelled.set)
    guard.daemon = True
    guard.start()
    try:
        try:
            deadline = time.monotonic() + managed.SETUP_SECONDS
            runtime, alias = managed.configure(app, name, result, result["host"], deadline)
            check(time.monotonic() < deadline, "managed_setup_timeout")
        finally:
            guard.cancel()
        server = manager.process
        result["phase"] = "run_marine_fee_audit"
        audit_case(app, root, "agentic", "ollama", result)
        result["phase"] = "attest_managed_model"
        try:
            check(manager.process is server and server.poll() is None, "managed_process_changed")
            result["loaded_model"], result["native_runners"] = managed.observe_loaded(
                manager, runtime, alias, result["manifest_digest"], result["host"])
            result["verified_runtime"] = bool(result["server"] and result["native_runners"]
                and result["loaded_model"]["digest"] == result["manifest_digest"]
                and result["verified_runtime_archive_sha256"] == managed.RUNTIME["sha256"]
                and result["verified_gguf_blob_sha256"] == result["model"]["sha256"])
        finally:
            audit_case(app, root, "hybrid", "ollama", result)
    finally:
        server = manager.process
        app.shutdown()
        port = int(manager.state["endpoint"].rsplit(":", 1)[1]) if server else None
        result["owned_runtime_stopped"] = stopped(app, server, port) and not (
            manager.thread and manager.thread.is_alive())


def llama_cpp(root, name, result):
    from getittaxed.service import Application

    result.update(inference=native.INFERENCE, native_args=native.NATIVE)
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    app = Application(root / "live-state")
    server = None
    try:
        native.bind(app, name, port)
        exe, weights, env = native.setup(root, result)
        result["phase"] = "launch_standalone_provider"
        server = subprocess.Popen([str(exe), "--host", HOST, "--port", str(port),
                                   "--alias", name, "-m", str(weights), *native.NATIVE],
                                  cwd=root, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        native.wait_ready(server, port)
        result["phase"] = "bind_native_provider"
        result["server_before"] = native.observe(server, port, exe, weights, name, result["host"])
        result["phase"] = "run_marine_fee_audit"
        audit_case(app, root, "agentic", "openai_chat", result)
        result["phase"] = "attest_live_provider"
        try:
            result["server_after"] = native.observe(server, port, exe, weights, name, result["host"])
            result["verified_runtime"] = bool(result["native_build_verified"]
                and result["server_before"] == result["server_after"]
                and result["verified_runtime_archive_sha256"] == native.ARCHIVE
                and digest(weights) == result["verified_gguf_blob_sha256"] == result["model"]["sha256"])
        finally:
            audit_case(app, root, "hybrid", "openai_chat", result)
    finally:
        try:
            app.shutdown()
        finally:
            if server is not None:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)
                result["owned_runtime_stopped"] = stopped(app, server, port)


def local_control(root, mode, result):
    from getittaxed.service import Application
    from getittaxed.config import DEFAULTS
    from scripts.financial_local_model import LIMITS

    app = Application(root / ("state-" + mode))
    try:
        app.store.save({**DEFAULTS, **LIMITS, "network_mode": "offline", "allow_remote_ai": False})
        audit_case(app, root, mode, "none", result)
    finally:
        app.shutdown()


def run(args, result):
    project = args.project.resolve(strict=True)
    check(digest(Path(native.__file__)) == LAUNCHER and native.R12 == R12 and native.BUNDLE == BUNDLE,
          "unexpected_native_launcher")
    native.clean_subject(project)
    sys.path[:0] = [str(project), str(project / "engine")]
    from scripts.source_identity import capture, require_current
    identity = capture(project)
    check(identity["git_head"] == R12 and identity["bundle_sha256"] == BUNDLE, "wrong_subject")
    result["source"] = {key: identity[key] for key in ("git_head", "bundle_sha256")}
    from getittaxed.architecture import architecture_info, matching_environment
    from scripts import financial_local_model as managed
    import getittaxed.service
    for module in (getittaxed.service, managed):
        check(Path(module.__file__).resolve().is_relative_to(project), "wrong_application_module")
    host = result["host"] = architecture_info()
    check(host["system"] == "Linux" and matching_environment(host, "linux-x64"), "linux_x64_required")
    result["limits"] = managed.LIMITS
    with tempfile.TemporaryDirectory(prefix="marine-fees-") as directory:
        os.environ.clear()
        os.environ.update(PATH=os.defpath, LANG="C.UTF-8", HOME=directory, TMPDIR=directory,
                          PYTHONPATH=str(project / "engine"), PYTHONDONTWRITEBYTECODE="1",
                          LD_LIBRARY_PATH=str(Path(sys.base_prefix) / "lib"), OMP_NUM_THREADS="4",
                          OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_CONTEXT_LENGTH="32768",
                          OLLAMA_MAX_LOADED_MODELS="1")
        tempfile.tempdir = directory
        root = Path(directory)
        try:
            result["phase"] = "offline_control"
            local_control(root, "deterministic", result)
            if args.check_only:
                local_control(root, "hybrid", result)
                result["phase"] = "offline_controls_only"
            else:
                result["model"] = managed.MODELS[args.model]
                if args.provider == "ollama":
                    ollama(root, args.model, result)
                else:
                    result["archive"], result["runtime"] = native.runtime_pins(project)
                    llama_cpp(root, args.model, result)
        finally:
            native.clean_subject(project)
            require_current(identity, commit=R12, root=project)
            result["subject_unchanged"] = True
    if not args.check_only:
        result["live_agentic_verified"] = bool(result.get("owned_runtime_stopped") and result.get("verified_runtime")
                                               and result["cases"]["agentic"]["passed"])
        result["all_transfer_modes_verified"] = result["live_agentic_verified"] and all(
            result["cases"][mode]["passed"] for mode in ("deterministic", "hybrid", "agentic"))
        result["phase"] = "evaluated"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--provider", choices=("ollama", "llama.cpp"))
    parser.add_argument("--model", choices=("qwen3-0.6b", "qwen3-4b"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if not args.check_only and not (args.provider and args.model):
        parser.error("Choose a supported provider and model for a live trial.")
    if args.output.suffix != ".json" or args.output.resolve().is_relative_to(args.project.resolve()):
        parser.error("Choose a fresh JSON result outside the measured checkout.")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    started = time.monotonic()
    result = {"schema": 1, "requirement": "GIT-440", "kind": "supplementary_marine_survey_fee_audit",
              "started_utc": datetime.now(timezone.utc).isoformat(), "synthetic_only": True, "cases": {},
              "provider": args.provider, "check_only": args.check_only, "csv_sha256": CSV_SHA256,
              "stock_acceptance": "separate mandatory diagnostic, unchanged and not evaluated here",
              "scope": "One branch, same raw CSV and oracle. Agentic uses shared rule and two styled detail cells. "
                       "Local modes use inline instructions and only the detail anchor styled. Hybrid compiles locally.",
              "limitation": "An extra styled second detail cell in the local layout produced an ownership conflict on R9.",
              "phase": "preflight", "live_agentic_verified": False, "all_transfer_modes_verified": False,
              "harness_sha256": digest(Path(__file__)), "native_helper_sha256": LAUNCHER}
    ref = os.environ.get("GITHUB_SHA", "")
    if re.fullmatch(r"[a-f0-9]{40}", ref):
        result["diagnostic_commit"] = ref
    with args.output.open("x", encoding="utf-8") as output:
        try:
            run(args, result)
        except (native.Rejection,) as error:
            result["error"] = str(error)
        except Exception as error:
            result["error_type"] = type(error).__name__
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        json.dump(result, output, ensure_ascii=True, indent=2)
        output.write("\n")
    print(json.dumps({key: result[key] for key in ("phase", "check_only", "live_agentic_verified",
                     "all_transfer_modes_verified", "error", "error_type") if key in result}))
    passed = result["all_transfer_modes_verified"] or (args.check_only and result.get("subject_unchanged")
        and result["phase"] == "offline_controls_only"
        and all(result["cases"][mode]["passed"] for mode in ("deterministic", "hybrid")))
    return 0 if passed and "error" not in result and "error_type" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
