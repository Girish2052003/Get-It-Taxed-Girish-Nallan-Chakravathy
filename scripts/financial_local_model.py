"""Optional Linux-only financial diagnostic using one pinned public GGUF and the stock model sample.

No provider, endpoint, customer paths or credentials can be supplied. A separate
process and a fresh application directory are required for every model. Only
the bounded JSON receipt is retained, including negative outcomes.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from getittaxed.architecture import architecture_info, matching_environment
from getittaxed.config import DEFAULTS
from getittaxed.service import Application
from scripts.source_identity import capture, require_current, sha256
from scripts.verify_managed_runtime_posix import TEST_MODEL, child_processes, measured_process

# Source pins are independently checked against the historical receipts by
# scripts.test_financial_local_model. Neither runtime nor weights ship in the app.
RUNTIME = {
    "url": "https://github.com/ollama/ollama/releases/download/v0.40.21/ollama-linux-amd64.tar.zst",
    "sha256": "cd138f8e33433ad7d5c227859e7dc04f6333e69fb1ad1729da5d972602064d7b",
    "version": "0.40.21",
}
MODELS = {
    "qwen3-0.6b": dict(TEST_MODEL),
    "qwen3-4b": {
        "repository": "Qwen/Qwen3-4B-GGUF", "revision": "bc640142c66e1fdd12af0bd68f40445458f3869b",
        "filename": "Qwen3-4B-Q4_K_M.gguf",
        "url": "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
        "sha256": "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
        "bytes": 2497280256, "test_only": True, "app_default": False,
    },
}
STOCK_CSV = "3f61fa21691c46e087274fd78fad0475957352ab793c688ce16b38c0b60a8be0"
SETUP_SECONDS = 600
LIMITS = {"max_workers": 1, "worker_selection": "manual", "planning_page_selection": "manual",
          "planning_page_bytes": 11000, "max_tool_calls": 24, "max_tokens_per_run": 1_000_000,
          "task_timeout_seconds": 360, "run_timeout_seconds": 1200}
INFERENCE = {"max_output_tokens": 8192, "timeout_seconds": 300, "temperature": 0,
             "extra_body": {"think": False, "keep_alive": 180, "options": {
                 "num_ctx": 32768, "num_gpu": 0, "num_thread": 4, "seed": 42}}}


class DiagnosticError(RuntimeError):
    """Only fixed diagnostic labels from this module may reach the receipt."""


def require(condition, label):
    if not condition:
        raise DiagnosticError(label)


def _number(value):
    return Decimal(str(value)) if type(value) in (float, int, Decimal) else None


def _stock_population(source):
    # Derive the oracle independently from the fixed public source. No engine
    # extraction, authored plan, model response or saved total feeds this code.
    path = source / "nested/exports/transactions.csv"
    require([p for p in source.rglob("*") if p.is_file()] == [path]
            and not path.is_symlink() and sha256(path) == STOCK_CSV, "unexpected_sample_source")
    groups = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if (row["Company"] == "Example Trading" and "2026-04-01" <= row["Date"] <= "2026-06-30"
                    and int(row["Quantity"]) > 25):
                groups[row["Branch"]].append((row["Transaction"], int(row["Quantity"]), Decimal(row["Amount"])))
    return groups


def score_saved(record):
    """Independent post-run check, kept separate from any claims of real inference."""
    require(record.get("model_acceptance") is True and record.get("demonstration") is False
            and record.get("execution_mode") == "agentic" and record.get("imported_plan_path") is None
            and record.get("requirements_origin") != "independently_authored", "ineligible_sample_run")
    expected = _stock_population(Path(record["source_path"]))
    output = Path(record["output_dir"]).resolve()
    branch_scores = []
    for branch in record.get("completed_branches", []):
        if not branch.get("report"):
            continue
        scope = branch["scope"]
        name = scope.get("branch")
        if scope.get("company") != "Example Trading" or name not in expected:
            branch_scores.append({"branch": "unrecognized", "passed": False})
            continue
        report = Path(branch["report"])
        receipt = branch["accountability"]
        ledger = output / receipt["name"]
        require(all(p.resolve().parent == output and p.is_file() and not p.is_symlink() for p in (ledger, report))
                and report.name.endswith("-MODEL-SAMPLE.xlsx"), "unexpected_publication_path")
        require(sha256(ledger) == receipt["sha256"], "changed_accountability")
        evidence = json.loads(ledger.read_text(encoding="utf-8"))
        cells = {(c["sheet"], c["cell"]): c["status"] for c in evidence["cells"]}
        targets = [("Summary", f"B{i}") for i in range(1, 5)] + [
            ("Selected transactions", f"{col}{row}") for row in (3, 4) for col in "ABC"]
        details = expected[name]
        total = sum(v for _, _, v in details)
        with closing(load_workbook(report, read_only=True, data_only=True)) as book:
            summary = book["Summary"]
            actual = [_number(summary[f"B{i}"].value) for i in (1, 2, 3)]
            note = summary["B4"].value
            rows = [r for r in book["Selected transactions"].iter_rows(min_row=3, values_only=True)
                    if any(v is not None for v in r)]
            population = all(len(r) >= 3 and all(v is None for v in r[3:]) for r in rows) and (
                Counter((r[0], _number(r[1]), _number(r[2])) for r in rows) == Counter(details))
        with closing(load_workbook(report, read_only=True, data_only=False)) as book:
            formula = book["Summary"]["B3"].value == "=B2/B1"
        checks = {"scope": evidence["scope"] == scope,
                  "ledger": evidence["status"] == branch["status"] == "verified" and not evidence["issues"]
                  and all(cells.get(pos) == "verified" for pos in targets) and "unresolved" not in cells.values(),
                  "population": population, "observation_present": isinstance(note, str) and bool(note.strip()),
                  "formula_preserved": formula, "count_total_mean": actual == [len(details), total, total / len(details)]}
        branch_scores.append({"branch": name, "checks": checks, "passed": all(checks.values()),
                              "expected_total": str(total), "observed_total": str(actual[1]) if actual[1] is not None else None,
                              "report_sha256": sha256(report), "accountability_sha256": receipt["sha256"]})
    summary = record.get("summary", {})
    paths = [b["report"] for b in record.get("completed_branches", []) if b.get("report")]
    passed = (record["status"] == "verified" and not record["issues"] and summary.get("unresolved_cells") == 0
              and summary.get("branches") == len(expected) == len(record["completed_branches"]) == 2
              and len(set(paths)) == 2 and sorted(paths) == sorted(record["reports"])
              and Counter(b["branch"] for b in branch_scores) == Counter(expected.keys())
              and all(b["passed"] for b in branch_scores))
    return {"branches": branch_scores, "stock_csv_sha256": STOCK_CSV, "passed": passed}


def audit_evidence(app, run_id):
    """Distinguish charged requests from actual responses, including rejected proposals."""
    record = app.record(run_id)
    folder = app.data_dir / "runs" / run_id
    receipts = []
    spend = {}
    path = folder / "model-budget.sqlite"
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            spend = dict(db.execute("SELECT max_calls,max_tokens,calls,tokens AS reserved_tokens FROM model_budget WHERE id=1").fetchone())
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='model_response_events'").fetchone():
                receipts = [json.loads(row[0]) for row in db.execute("SELECT metadata FROM model_response_events ORDER BY id")]
    checkpoints = folder / "planning-checkpoints.json"
    saved = json.loads(checkpoints.read_text(encoding="utf-8")) if checkpoints.exists() else {}
    attempts = [{"phase": key if re.fullmatch(r"(?:inventory(?::blind)?|plan|graph):page:[0-9]{1,6}", key) else "other",
                 "attempts": item["attempts"], "accepted": bool(item.get("accepted")),
                 "in_flight": bool(item.get("in_flight"))}
                for key, item in saved.items() if isinstance(item, dict) and type(item.get("attempts")) is int]
    categories = Counter()
    for issue in record.get("issues", []):
        category = str(issue.get("category", "unknown"))
        categories[category if re.fullmatch(r"[a-z_]{1,80}", category) else "unknown"] += 1
    return {"run_id": run_id, "status": record["status"], "engine_version": record["engine_version"],
            "template_sha256": record.get("snapshot_sha256"), "elapsed_seconds": record.get("elapsed_seconds"),
            "summary": record.get("summary"), "issue_categories": dict(categories), "planning_attempts": attempts,
            "audit_budget": spend, "responses": receipts, "independent_check": score_saved(record)}


def model_response_observed(audit):
    return any(item["protocol"] == "ollama" and item["usage"].get("output_tokens", 0) > 0
               for item in audit["responses"])


def accepted(result):
    audit = result["audit"]
    completed = {e["role"] for e in audit["responses"] if e["protocol"] == "ollama"
                 and e["completion_state"] == "complete" and e["usage"].get("output_tokens", 0) > 0}
    charges = audit["audit_budget"]
    stages = {p["phase"].split(":page:")[0] for p in audit["planning_attempts"]
              if p["accepted"] and not p["in_flight"] and 1 <= p["attempts"] <= 4}
    return bool(result.get("owned_runtime_stopped") and result.get("native_runners") and result.get("loaded_model")
                and result.get("server") and result.get("bound_profile")
                and audit["status"] == "verified" and audit["independent_check"]["passed"]
                and {"inventory", "inventory:blind", "plan"} <= stages
                and charges.get("max_calls") == LIMITS["max_tool_calls"]
                and charges.get("max_tokens") == LIMITS["max_tokens_per_run"]
                and {"planner", "verifier"} <= completed and len(audit["responses"]) <= charges.get("calls", 0) <= LIMITS["max_tool_calls"]
                and 0 < charges.get("reserved_tokens", 0) <= LIMITS["max_tokens_per_run"])


def job(manager, action, params, deadline):
    require(time.monotonic() < deadline, "setup_timeout")
    identifier = manager.dispatch("models.local." + action, params)["job_id"]
    while time.monotonic() < deadline:
        state = manager.status(probe=False)["job"]
        require(state["id"] == identifier, "job_replaced")
        if state["state"] != "running":
            require(state["state"] == "completed" and not state.get("cleanup_error"), action + "_failed")
            return state["result"]
        time.sleep(.25)
    manager.dispatch("models.local.cancel", {})
    raise DiagnosticError("setup_timeout")


def native_process(runtime, pid, host):
    executable = (Path("/proc") / str(pid) / "exe").resolve(strict=True)
    relative = executable.relative_to(Path(runtime["directory"]).resolve()).as_posix()
    identity = measured_process(pid, executable, host)
    expected = next((f["sha256"] for f in runtime["files"] if f["path"] == relative), None)
    require(expected == identity["executable_sha256"] and identity["process_arch"] == "x64", "unverified_native_executable")
    return {"executable": relative, **identity}


def configure(app, key, result, host, deadline):
    manager = app.local_models
    model = MODELS[key]
    app.store.save({**DEFAULTS, **LIMITS, "network_mode": "online", "allow_remote_ai": False})
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = "http://127.0.0.1:" + str(sock.getsockname()[1])
    manager.configure_endpoint(endpoint)
    result["phase"] = "install_pinned_runtime"
    runtime = job(manager, "runtime.download", {k: RUNTIME[k] for k in ("url", "sha256")}, deadline)["runtime"]
    require(runtime["publisher_checksum_supplied"] and runtime["archive_sha256"] == RUNTIME["sha256"]
            and runtime["platform"] == "linux-x64", "runtime_pin_mismatch")
    result["verified_runtime_archive_sha256"] = runtime["archive_sha256"]
    result["phase"] = "download_pinned_weights"
    path = app.data_dir / model["filename"]
    manager._download(model["url"], path, model["sha256"], max_bytes=model["bytes"])
    require(path.stat().st_size == model["bytes"] and sha256(path) == model["sha256"], "weight_pin_mismatch")
    app.store.save({**app.store.get(), "network_mode": "offline", "allow_remote_ai": False})
    result["phase"] = "start_offline_server"
    job(manager, "start", {}, deadline)
    state = manager.status()
    require(state["managed_running"] and state["reachable"] and state["server_version"] == RUNTIME["version"]
            and not state["models"] and state["endpoint"] == endpoint, "unclean_or_unverified_server")
    result["server"] = native_process(runtime, manager.process.pid, host)
    require(result["server"]["executable"] == runtime["executable"], "server_identity_mismatch")
    result["phase"] = "import_model"
    name = "financial-diagnostic:" + key
    imported = job(manager, "import", {"paths": [str(path)], "model": name}, deadline)
    blob = manager.directory / "models" / "blobs" / ("sha256-" + model["sha256"])
    require(imported["method"] == "gguf_import" and imported["files"][0]["sha256"] == model["sha256"]
            and sha256(blob) == model["sha256"], "installed_weights_mismatch")
    result["verified_gguf_blob_sha256"] = imported["files"][0]["sha256"]
    installed = manager.status()["models"]
    require(len(installed) == 1 and installed[0]["name"] == name and re.fullmatch(r"[a-f0-9]{64}", installed[0]["digest"]),
            "installed_model_identity_mismatch")
    result["manifest_digest"] = installed[0]["digest"]
    manager.dispatch("models.local.use", {"model": name})
    settings = app.store.get()
    profile, = settings["profiles"]
    require(settings["roles"] == dict.fromkeys(("planner", "verifier", "repair"), profile["id"])
            and profile["managed_local"] and profile["model"] == name and profile["protocol"] == "ollama"
            and not profile["has_api_key"] and profile["base_url"] == endpoint
            and settings["network_mode"] == "offline" and not settings["allow_remote_ai"], "unsafe_profile")
    profile.update(INFERENCE)
    app.store.save(settings)
    return runtime, name


def execute(app, key, result, host):
    manager = app.local_models
    deadline = time.monotonic() + SETUP_SECONDS
    guard = threading.Timer(SETUP_SECONDS, manager.cancelled.set)
    guard.daemon = True
    guard.start()
    try:
        runtime, name = configure(app, key, result, host, deadline)
        require(time.monotonic() < deadline, "setup_timeout")
    finally:
        guard.cancel()
    result["phase"] = "stock_financial_audit"
    expected = app.store.get()
    server = manager.process
    run_id = app.dispatch("models.acceptance.start", {})["run_id"]
    until = time.monotonic() + LIMITS["run_timeout_seconds"] + 45
    while app.dispatch("audit.status", {"run_id": run_id})["invocation_active"]:
        if time.monotonic() >= until:
            app.cancel(run_id)
            raise DiagnosticError("audit_supervisor_timeout")
        time.sleep(.5)
    result["phase"] = "independent_check"
    result["audit"] = audit_evidence(app, run_id)
    record = app.record(run_id)
    settings = record["settings"]
    require(all(settings[k] == expected[k] for k in ("roles", "profiles", "network_mode", "allow_remote_ai", *LIMITS))
            and not record["configuration_revisions"], "execution_profile_changed")
    result["bound_profile"] = True
    result["phase"] = "verify_loaded_runner"
    require(manager.process is server and server.poll() is None, "managed_runtime_lost")
    loaded = manager._http("GET", "/api/ps", timeout=10).get("models", [])
    require(len(loaded) == 1 and loaded[0]["name"] == name
            and loaded[0]["digest"] == result["manifest_digest"], "loaded_model_identity_mismatch")
    result["loaded_model"] = {k: loaded[0].get(k) for k in ("name", "digest", "size", "size_vram", "context_length")}
    result["native_runners"] = [native_process(runtime, pid, host) for pid in child_processes(server.pid, "Linux")]
    require(result["native_runners"], "no_native_runner_observed")
    require(model_response_observed(result["audit"]), "no_financial_response_observed")
    result["phase"] = "evaluated"


def run(key, result):
    host = architecture_info()
    require(host["system"] == "Linux" and matching_environment(host, "linux-x64"), "requires_native_linux_x64")
    result["host"] = host
    identity = capture()
    commit = os.environ.get("GITHUB_SHA", identity["git_head"])
    require(identity["git_head"] == commit, "source_commit_mismatch")
    result["source"] = {k: identity[k] for k in ("git_head", "bundle_sha256")}
    with tempfile.TemporaryDirectory(prefix="financial-diagnostic-") as directory:
        # CLI-only process. Give both the worker and the vendor server a fresh
        # home and an allowlisted environment, including no proxy or access keys.
        os.environ.clear()
        os.environ.update(PATH=os.defpath, LANG="C.UTF-8", HOME=directory, TMPDIR=directory,
                          PYTHONPATH=str(ROOT / "engine"), PYTHONDONTWRITEBYTECODE="1",
                          LD_LIBRARY_PATH=str(Path(sys.base_prefix) / "lib"), OLLAMA_NO_CLOUD="1",
                          OLLAMA_NUM_PARALLEL="1", OLLAMA_CONTEXT_LENGTH="32768", OLLAMA_MAX_LOADED_MODELS="1",
                          OMP_NUM_THREADS="4")
        tempfile.tempdir = directory
        app = Application(Path(directory) / "state")
        try:
            execute(app, key, result, host)
        finally:
            manager = app.local_models
            server = manager.process
            app.shutdown()
            # The manager terminates the owned process group. Check the
            # parent's exit and the loopback listener independently.
            with socket.socket() as probe:
                probe.settimeout(1)
                port = int(manager.state["endpoint"].rsplit(":", 1)[1])
                closed = probe.connect_ex(("127.0.0.1", port)) != 0 if server else False
            result["owned_runtime_stopped"] = bool(server and server.poll() is not None and not app.active
                                                    and closed and not (manager.thread and manager.thread.is_alive()))
    require_current(identity, commit=commit)
    result["financial_acceptance"] = accepted(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=sorted(MODELS), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix != ".json":
        parser.error("Choose a fresh JSON receipt path.")
    result = {"schema": 1, "kind": "optional_local_financial_diagnostic", "synthetic_only": True,
              "started_utc": datetime.now(timezone.utc).isoformat(), "model": MODELS[args.model],
              "runtime_pin": RUNTIME, "limits": LIMITS, "inference_settings": INFERENCE,
              "setup_seconds": SETUP_SECONDS, "financial_acceptance": False, "phase": "preflight"}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as stream:
        try:
            run(args.model, result)
        except DiagnosticError as error:
            result["error"] = str(error)
        except Exception as error:
            result["error_type"] = type(error).__name__
        finally:
            result["finished_utc"] = datetime.now(timezone.utc).isoformat()
            json.dump(result, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
    print(json.dumps({k: result[k] for k in ("phase", "error", "error_type", "financial_acceptance") if k in result}))
    return 0 if result["financial_acceptance"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
