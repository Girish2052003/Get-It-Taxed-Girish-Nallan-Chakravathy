"""Synthetic sales, forecast and no-plan financial checks using a pinned public GGUF.

No provider, endpoint, customer paths or credentials can be supplied. A separate
process and a fresh application directory are required for every model. Only
the bounded JSON receipt is retained, including negative outcomes. Workspace
success verifies routing and separate deterministic computations. Both models
also retry the full audit, which has its own independent acceptance criteria.
"""
from __future__ import annotations

import argparse
import calendar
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
from getittaxed.providers import Budget, ProviderGateway, _response_metadata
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
          "task_timeout_seconds": 780, "run_timeout_seconds": 1500}
INFERENCE = {"max_output_tokens": 8192, "timeout_seconds": 720, "temperature": 0,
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


def _rejections(checkpoint):
    """Export only bounded stage and field codes, never free-text failures."""
    events = checkpoint.get("rejections", [])
    safe = []
    for event in events[:4] if isinstance(events, list) else ():
        if (not isinstance(event, dict) or type(event.get("attempt")) is not int
                or not 1 <= event["attempt"] <= 4 or not isinstance(event.get("fields"), list)
                or event.get("stage") not in ("proposal", "decision", "expansion", "validation", "review")):
            continue
        safe.append({"attempt": event["attempt"], "stage": event["stage"],
                     "fields": [field for field in event["fields"][:32] if isinstance(field, str)
                                and re.fullmatch(r"company_cell|period_cell|branches|comparison|duplicates|"
                                                 r"source_row|company|branch|date|(?:output|column)_[1-9]\d{0,5}", field)]})
    return safe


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
                 "in_flight": bool(item.get("in_flight")), "rejections": _rejections(item)}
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


WORKSPACE_TIMEOUT = 90
WORKSPACE_LIMITS = {"max_tool_calls": 1, "max_tokens_per_run": 4096, "run_timeout_seconds": 120}
SALES_DIGEST = "1339e1cdb7f83fd4e47ab3446e46b2d1ed7fdc0de32cc1b533511d629d2336cb"
QUESTIONS = {
    "analytics": "Analyze total sales by region.",
    "forecast": "Forecast sales for the next 3 months.",
}
# These synonyms fall outside the deterministic grammar. The untouched hybrid
# dispatcher must ask the provider to classify them. Never inject an answer.
FALLBACK = {"analytics": "Calculate revenue for each region.", "forecast": "Estimate future revenue."}


def sales_source(folder):
    source = folder / "sales.csv"
    with source.open("x", encoding="utf-8", newline="") as stream:
        stream.write("Date,Region,Sales\n")
        for i in range(48):
            year, month = 2021 + i // 12, 1 + i % 12
            stamp = f"{year}-{month:02d}"
            stream.write(f"{stamp}-01,East,{90 + 3*i}.15\n")
            stream.write(f"{stamp}-{calendar.monthrange(year, month)[1]},West,{120 + 6*i}.45\n")
    require(sha256(source) == SALES_DIGEST, "wrong_synthetic_sales_source")
    return source


def score_workspace(source, report, response, action):
    """Independent CSV, workbook and holdout comparison using Decimal only."""
    require(sha256(source) == SALES_DIGEST and not source.is_symlink(), "changed_sales_source")
    require(response.get("status") == "ok" and response.get("action") == action and
            response.get("export_path") == str(report) and report.is_file() and not report.is_symlink(),
            "missing_or_wrong_workspace_result")
    groups, monthly = Counter(), Counter()
    regional_history = defaultdict(list)
    region_refs, month_refs = [], []
    with source.open(encoding="utf-8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream), 2):
            date = row["Date"][:7] + "-01"
            amount = Decimal(row["Sales"])
            groups[row["Region"]] += amount
            regional_history[row["Region"]].append(amount)
            monthly[date] += amount
            region_refs.append((row["Region"], f"S1:{i}"))
            month_refs.append((date, f"S1:{i}"))
    series = sorted(monthly.items())
    analytics = response["analytics"]
    total = sum(groups.values())
    checks = {"verified": analytics["verified"] and analytics["verification"]["passed"],
              "total": analytics["lines"] == len(month_refs) and Decimal(analytics["total"]) == total,
              "history": [(p["date"], Decimal(p["value"])) for p in analytics["series"]] == series}
    score = {"checks": checks, "report_sha256": sha256(report), "selected_total": str(total),
             "regions": {k: str(v) for k, v in groups.items()}, "months": len(monthly)}
    with closing(load_workbook(report, read_only=True, data_only=False)) as book:
        def data(title):
            rows = list(book[title].values)
            return rows[1:]

        checks["source_commitment"] = [r[3 if action == "analytics" else 2] for r in data("Sources")] == [SALES_DIGEST]
        if action == "analytics":
            overview = dict(row for row in data("Overview") if len(row) == 2)
            checks["saved_total"] = (overview["Metric"] == "Sales" and int(overview["Selected lines"]) == len(region_refs)
                                     and Decimal(overview["Selected total"]) == total)
            checks["group_amounts"] = sorted((r[0], r[1], int(r[3]), Decimal(r[4])) for r in data("Breakdowns")) == sorted(
                ("Region", key, 48, value) for key, value in groups.items())
            refs = data("Evidence")
            checks["evidence"] = (Counter((r[1], r[3]) for r in refs if r[0] == "Region") == Counter(region_refs)
                                  and Counter((r[1], r[3]) for r in refs if r[0] == "Series") == Counter(month_refs))
            checks["saved_history"] = [(r[0], Decimal(r[1])) for r in data("Time series")] == series
            # The pinned CSV covers four complete calendar years. Calculate
            # the last two independently, including both regional populations.
            annual, refs_by_year = Counter(), Counter()
            last_year = int(series[-1][0][:4])
            with source.open(encoding="utf-8", newline="") as stream:
                for i, row in enumerate(csv.DictReader(stream), 2):
                    age = last_year - int(row["Date"][:4])
                    if age in (0, 1):
                        side = ("current", "previous")[age]
                        annual[row["Region"], side] += Decimal(row["Sales"])
                        refs_by_year["Region", row["Region"], "False", "YoY", side, f"S1:{i}"] += 1
            saved = [r for r in data("Group comparisons") if r[3] == "YoY"]
            checks["group_years"] = sorted((r[0], r[1], Decimal(r[4]), Decimal(r[5])) for r in saved) == sorted(
                ("Region", k, annual[k, "current"], annual[k, "previous"]) for k in groups)
            checks["group_year_evidence"] = Counter(r for r in data("Group evidence") if r[3] == "YoY") == refs_by_year
        else:
            projection = response["forecast"]
            checks["verified_forecast"] = (projection["verification"]["passed"] and
                projection["verification"]["forecast_is_audit_evidence"] is False and
                projection["model"] == dict(data("Method and limits"))["model"] == "moving_average")
            checks["saved_history"] = [(r[0], Decimal(r[1])) for r in data("Observed")] == series
            checks["evidence"] = Counter(data("Source rows")) == Counter(month_refs)

            def estimate(origin):
                return sum(v for _, v in series[origin - 3:origin]) / 3

            holdout = [(series[i-1][0], series[i][0], estimate(i), series[i][1], series[i-1][1]) for i in range(42, 48)]
            checks["held_out"] = [(t, d, Decimal(v), Decimal(a), Decimal(b)) for t, d, v, a, b in data("Held out")] == holdout
            mae = sum(abs(v - a) for _, _, v, a, _ in holdout) / len(holdout)
            naive = sum(abs(b - a) for _, _, _, a, b in holdout) / len(holdout)
            metrics = projection["evaluation"]
            checks["holdout_errors"] = (mae == Decimal(metrics["mae"]) == Decimal(data("Errors by lead")[0][2])
                                        and naive == Decimal(metrics["naive_mae"]))
            score.update(holdout_mae=str(mae), naive_mae=str(naive))
            # The linear history gives identical calibration errors for a given lead.
            point = estimate(len(series))
            expected = []
            for lead in range(1, 4):
                errors = {abs(series[i + lead - 1][1] - estimate(i)) for i in range(30, 43-lead)}
                require(len(errors) == 1, "changed_calibration_population")
                radius = errors.pop()
                expected.append((f"2025-{lead:02d}-01", point, point - radius, point + radius))
            saved = [(d, Decimal(v), Decimal(lo), Decimal(hi)) for d, v, lo, hi in data("Forecast")]
            live = [(p["date"], Decimal(p["value"]), Decimal(p["lower"]), Decimal(p["upper"]))
                    for p in projection["predictions"]]
            checks["predictions_and_bounds"] = saved == live == expected
            regional = {key: sum(values[-3:]) / 3 for key, values in regional_history.items()}
            checks["regional_predictions"] = sorted(
                (r[0], r[1], r[2], r[3], Decimal(r[4])) for r in data("Group forecasts")
            ) == sorted(("Region", k, "moving_average", date, value)
                        for k, value in regional.items() for date, *_ in expected)
            checks["bottom_up"] = (sum(regional.values()) == point and
                [(dim, d, Decimal(v), Decimal(diff)) for dim, d, v, diff in data("Bottom up")] ==
                [("Region", d, point, 0) for d, *_ in expected])
            score["regional_estimates_per_month"] = {k: str(v) for k, v in regional.items()}
            score["saved_forecast"] = [list(map(str, row)) for row in saved]
    score["passed"] = all(checks.values())
    return score


def workspace_case(app, source, mode, action, fallback=False):
    """Observe the synchronous router passively. Do not patch providers or alter answers."""
    prompt = (FALLBACK if fallback else QUESTIONS)[action]
    report = source.parent / f"{mode}-{action}-{int(fallback)}.xlsx"
    params = dict(mode=mode, action="ask", prompt=prompt, source=str(source), export_path=str(report),
                  metric="Sales", dimension="Region", frequency="monthly", horizon=3, date_column="Date",
                  model="moving_average", moving_window=3, backtest_windows=6, calibration_windows=12,
                  selection_windows=6, confidence="0.8")
    receipt = {"mode": mode, "action": action, "prompt": prompt, "hybrid_fallback": fallback,
               "bound_requests": [], "budget": [], "responses": [], "passed": False}
    settings = app.store.get()
    profile, = settings["profiles"]
    started = time.monotonic()

    def observe(frame, event, value):
        if event != "return":
            return
        if frame.f_code is ProviderGateway.prepare_json_request.__code__ and isinstance(value, dict):
            receipt["bound_requests"].append(
                value["protocol"] == "ollama" and value["profile"]["id"] == profile["id"]
                and value["body"]["model"] == profile["model"]
                and value["url"] == profile["base_url"] + "/api/chat"
                and not value["profile"].get("api_key") and value["output_tokens"] == 48)
        elif frame.f_code is Budget.reserve.__code__ and type(value) is int:
            receipt["budget"].append(frame.f_locals["self"].snapshot())
        elif frame.f_code is _response_metadata.__code__ and isinstance(value, dict):
            receipt["responses"].append(value)

    try:
        prior = sys.getprofile()
        sys.setprofile(observe)
        try:
            response = app.dispatch("workspace.run", params)
        finally:
            sys.setprofile(prior)
        receipt["selected_action"] = response.get("action")
        routing = response["routing"]
        receipt["routing"] = routing["method"]
        if mode == "agentic" or fallback:
            require(routing["method"] == "agent_classification" and routing["agent_attempted"]
                    and receipt["bound_requests"] == [True] and routing["profile"] == settings["roles"]["planner"]
                    and receipt["budget"] == [routing["budget"]] and routing["budget"]["calls"] == 1
                    and 0 < routing["budget"]["reserved_tokens"] <= WORKSPACE_LIMITS["max_tokens_per_run"]
                    and len(receipt["responses"]) == 1 and model_response_observed(receipt)
                    and receipt["responses"][0]["role"] == "planner"
                    and receipt["responses"][0]["completion_state"] == "complete", "missing_model_classification")
        else:
            require(routing == {"method": "local", "agent_attempted": False} and not receipt["budget"]
                    and not receipt["bound_requests"] and not receipt["responses"], "unexpected_agent_activity")
        require(response["mode"] == mode, "changed_workspace_mode")
        receipt["independent_check"] = score_workspace(source, report, response, action)
        receipt["passed"] = receipt["independent_check"]["passed"]
    except DiagnosticError as error:
        receipt["error"] = str(error)
    except Exception as error:
        receipt["error_type"] = type(error).__name__
    receipt["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return receipt


def observe_loaded(manager, runtime, name, digest, host):
    loaded = manager._http("GET", "/api/ps", timeout=10).get("models", [])
    require(len(loaded) == 1 and loaded[0]["name"] == name
            and loaded[0]["digest"] == digest, "loaded_model_identity_mismatch")
    runners = [native_process(runtime, pid, host) for pid in child_processes(manager.process.pid, "Linux")]
    require(runners, "no_native_runner_observed")
    return {k: loaded[0].get(k) for k in ("name", "digest", "size", "size_vram", "context_length")}, runners


def exercise_workspace(app, result, runtime, name, host):
    result["phase"] = "workspace"
    settings = app.store.get()
    manager, server = app.local_models, app.local_models.process
    short = app.store.get()
    short["profiles"][0].update(timeout_seconds=WORKSPACE_TIMEOUT, max_output_tokens=48)
    short.update(WORKSPACE_LIMITS)
    app.store.save(short)
    report = result["workspace"] = {"cases": [], "source_sha256": SALES_DIGEST,
        "limits_per_case": WORKSPACE_LIMITS, "max_output_tokens": 48,
        "request_timeout_seconds": WORKSPACE_TIMEOUT, "passed": False,
        "scope": "Models classify intent only. Local workers compute sales, estimates and held-out errors."}
    try:
        profile = app.store.get()
        source = sales_source(app.data_dir.parent)
        for mode, fallback in (("deterministic", False), ("hybrid", False), ("agentic", False), ("hybrid", True)):
            for action in QUESTIONS:
                case = workspace_case(app, source, mode, action, fallback)
                report["cases"].append(case)
                require(manager.process is server and server.poll() is None and app.store.get() == profile,
                        "workspace_profile_changed")
        report["loaded_model"], report["native_runners"] = observe_loaded(manager, runtime, name, result["manifest_digest"], host)
        report["passed"] = all(c["passed"] for c in report["cases"]) and len(report["cases"]) == 8
    except DiagnosticError as error:
        report["error"] = str(error)
    except Exception as error:
        report["error_type"] = type(error).__name__
    finally:
        app.store.save(settings)
        require(app.store.get() == settings, "audit_profile_restore_failed")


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
    exercise_workspace(app, result, runtime, name, host)
    try:
        retry_audit(app, result, runtime, name, host)
    except DiagnosticError as error:
        result["audit_error"] = str(error)
    except Exception as error:
        result["audit_error_type"] = type(error).__name__


def retry_audit(app, result, runtime, name, host):
    manager = app.local_models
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
    result["loaded_model"], result["native_runners"] = observe_loaded(manager, runtime, name, result["manifest_digest"], host)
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
    result["workspace_acceptance"] = bool(result["owned_runtime_stopped"] and result["workspace"]["passed"])
    if result["phase"] == "evaluated":
        result["financial_acceptance"] = accepted(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=sorted(MODELS), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix != ".json":
        parser.error("Choose a fresh JSON receipt path.")
    result = {"schema": 2, "kind": "optional_local_financial_diagnostic", "synthetic_only": True,
              "started_utc": datetime.now(timezone.utc).isoformat(), "model": MODELS[args.model],
              "runtime_pin": RUNTIME, "limits": LIMITS, "inference_settings": INFERENCE,
              "setup_seconds": SETUP_SECONDS, "financial_acceptance": False, "workspace_acceptance": False, "phase": "preflight"}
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
    print(json.dumps({k: result[k] for k in ("phase", "error", "error_type", "audit_error", "audit_error_type",
                                            "financial_acceptance", "workspace_acceptance") if k in result}))
    return 0 if result["workspace_acceptance"] and result["financial_acceptance"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
