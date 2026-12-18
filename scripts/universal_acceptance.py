"""Randomized, independent saved-report challenges over the desktop stdio protocol.

Run with --output PATH and optionally --seed INTEGER to reproduce a challenge.
New layouts, names and populations are sampled after capturing release inputs.
The generator's grammar is public. This does not claim independent human blind
authorship, external language-model quality, or professional acceptance.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import queue
import random
import re
import secrets
import string
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

ROOT = Path(__file__).resolve().parents[1]
MODES = ("deterministic", "hybrid", "agentic")
MUTATIONS = ("base", "threshold", "comparator", "date", "measure", "position",
             "paraphrase", "permutation", "partition", "relocation", "source_order")


def check(ok, detail):
    if not ok:
        raise AssertionError(str(detail))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@contextmanager
def host(state):
    """Use a fresh private engine with real request correlation and time limits."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "engine"), env.get("PYTHONPATH", "")])
    process = subprocess.Popen(
        [sys.executable, "-B", "-X", "utf8", "-u", "-m", "getittaxed", "host", "--data-dir", str(state)],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", env=env)
    replies = queue.Queue()

    def reader():
        try:
            for line in process.stdout:
                replies.put(json.loads(line))
        finally:
            replies.put(None)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()

    def call(method, **params):
        key = secrets.token_hex(8)
        process.stdin.write(json.dumps({"id": key, "method": method, "params": params}, allow_nan=False) + "\n")
        process.stdin.flush()
        deadline = time.monotonic() + 90
        while True:
            try:
                reply = replies.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise TimeoutError(f"Sidecar request timed out for {method}") from None
            check(reply is not None, f"Sidecar stopped during {method}")
            if "event" in reply:
                continue
            check(reply.get("id") == key, f"Sidecar returned the wrong request id for {method}")
            if not reply.get("ok"):
                raise ValueError(f"{method} failed: {reply.get('error')}")
            return reply["result"]

    try:
        check(call("hello")["protocol"] == 1, "Unsupported stdio protocol")
        yield call
    finally:
        try:
            process.stdin.close()
            process.wait(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            thread.join(timeout=3)
            process.stdout.close()
        check(process.returncode == 0, f"Engine shutdown failed with exit {process.returncode}")


def configure(call, port=None, *, learning=False):
    settings = call("settings.get")["settings"]
    settings.update(max_workers=1, worker_selection="manual",
                    task_timeout_seconds=45, run_timeout_seconds=120, planning_page_selection="manual",
                    network_mode="offline", allow_remote_ai=False)
    if port:
        settings["profiles"] = [{"id": "local", "name": "Loopback protocol test", "protocol": "openai_chat",
                                 "base_url": f"http://127.0.0.1:{port}/v1", "model": "authored-fixture",
                                 "max_output_tokens": 8192,
                                 "capabilities": {"structured_output": False, "reasoning_efforts": []}}]
        settings["roles"] = dict.fromkeys(("planner", "verifier", "repair"), "local")
    call("settings.save", settings=settings)
    enabled = call("intelligence.configure", config={"enabled": learning, "auto_learn": learning,
                                                      "behavior_enabled": learning})["enabled"]
    check(enabled is learning, "Requested ML preference was not applied")


def save_template(book, path):
    """Normalize writer timestamps so identical challenges have identical SHA-256."""
    with io.BytesIO() as raw:
        book.save(raw)
        book.close()
        with zipfile.ZipFile(raw) as original, zipfile.ZipFile(path, "x") as target:
            for name in sorted(original.namelist()):
                part = original.read(name)
                if name == "docProps/core.xml":
                    part = re.sub(rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", b"2000-01-01T00:00:00Z", part)
                target.writestr(zipfile.ZipInfo(name), part)


def challenge(root, seed, variant):
    """Author source facts in integer minor units, independently of any app code."""
    check(variant in (*MUTATIONS, "modes"), "Unknown mutation")
    rng = random.Random(seed)

    def word():
        return "".join(rng.choices(string.ascii_lowercase, k=9)).capitalize()

    firm, alias, office, heading, alternate, units = (word() for _ in range(6))
    sheet = rng.choice(("Tidal", "Transit", "Canopy", "Kiln")) + " " + word()
    target = rng.choice("HIJKL") + str(rng.randrange(9, 40))
    second = "F" + str(rng.randrange(9, 40))
    start, stop = "1926-01-01", "2126-12-31"
    cutoff = rng.randrange(11, 18)
    # Force witnesses on each boundary and near-miss identities. Repeated
    # monetary amounts on different transaction ids must both count.
    facts = [
        (firm, office, start, cutoff, 525),
        (alias, office, stop, cutoff + 1, 525),
        (firm, office, "2024-02-29", cutoff + 2, 837),
        (firm, office, "2024-02-29", cutoff - 1, 792),
        (firm + "x", office, stop, cutoff + 2, 999999),
        (firm, office + "x", stop, cutoff + 2, 888888),
        (firm, office, "1925-12-31", cutoff + 2, 777777),
        (firm, office, "2127-01-01", cutoff + 2, 666666)]
    for _ in range(rng.randint(10, 55)):
        facts.append((rng.choice((firm, alias)), office, f"{rng.randint(1927, 2125)}-03-01",
                      rng.randint(cutoff - 3, cutoff + 3), rng.randint(-20000, 35000)))
    rows = []
    for index, (company, branch, date, quantity, cents) in enumerate(facts):
        row = {"Ticket": f"{index:05d}", heading: format(Decimal(cents).scaleb(-2), ".2f"),
               alternate: format(Decimal(cents + 9).scaleb(-2), ".2f"), units: str(quantity)}
        if variant != "modes":
            row.update(Company=company, Branch=branch, Date=date)
        rows.append(row)
    if variant == "permutation":
        random.Random(seed ^ 0xC0FFEE).shuffle(rows)
    elif variant == "source_order":
        rows = [dict(reversed(list(row.items()))) for row in rows]
    root.mkdir(parents=True)
    source = root / "input"
    location = source / ("moved/again" if variant == "relocation" else "raw")
    location.mkdir(parents=True)
    parts = 3 if variant == "partition" else 1
    for part in range(parts):
        (location / f"{word()}.json").write_text(json.dumps(rows[part::parts]), encoding="utf-8")

    declarations = {}
    if variant == "modes":
        declarations["A1"] = f"Write sum of {heading} in {target}"
        declarations["A2"] = f"Write count of rows in {second}"
        eligible = facts
        amount = sum(f[-1] for f in eligible)
    else:
        bound = "2126-12-30" if variant == "date" else stop
        limit = cutoff + (2 if variant == "threshold" else 0)
        comparator = ">" if variant == "comparator" else ">="
        field = alternate if variant == "measure" else heading
        verb = "Calculate" if variant == "paraphrase" else "Write"
        if variant == "position":
            target = "M" + target[1:]
        declarations.update({"C1": "Company: " + firm, "D2": "Company alias: " + alias,
                             "A3": "Branch: " + office, "F4": f"Period: {start} to {bound}",
                             "B5": f"{verb} sum of {field} where {units} {comparator} {limit} in {target}",
                             "A6": f"Write count of rows in {second}"})
        eligible = [row for row in facts if row[0] in {firm, alias} and row[1] == office and start <= row[2] <= bound]
        # Independent oracle uses the physical facts and named case. No
        # operation compiler, plan, index, workbook cache or arithmetic reuse.
        minimum = cutoff + {"threshold": 2, "comparator": 1}.get(variant, 0)
        amount = sum(row[4] + (9 if variant == "measure" else 0) for row in eligible if row[3] >= minimum)

    book = Workbook()
    book.active.title = sheet
    for address, instruction in declarations.items():
        book.active[address] = instruction
    if variant != "modes":
        book.active["N8"] = f"={target}*2"
    template = root / "design.xlsx"
    save_template(book, template)
    expected = {target: str(Decimal(amount).scaleb(-2)), second: str(len(eligible))}
    if variant != "modes":
        expected["N8"] = str(Decimal(amount * 2).scaleb(-2))
    return {"variant": variant, "seed": seed, "template": template, "source": source, "sheet": sheet,
            "heading": heading, "targets": [target, second], "declarations": declarations, "expected": expected}


def inputs(case):
    return {"template": digest(case["template"]),
            "sources": {p.relative_to(case["source"]).as_posix(): digest(p) for p in sorted(case["source"].rglob("*.json"))}}


def inspect_report(case, path):
    book = load_workbook(path, data_only=False)
    try:
        check(book.sheetnames == [case["sheet"]], "Published sheet set differs")
        for address, text in case["declarations"].items():
            check(book.active[address].value == text, f"Static input changed at {address}")
        if "N8" in case["expected"]:
            check(book.active["N8"].value == "=" + case["targets"][0] + "*2", "Formula text changed")
    finally:
        book.close()
    # Read numeric wire literals rather than coercing saved OOXML through
    # binary floating point. Additional or stale numeric cells also fail.
    with zipfile.ZipFile(path) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    actual = {}
    for cell in sheet.findall(".//{*}c"):
        value = cell.findtext("{*}v")
        if value and cell.get("t", "n") == "n":
            check(cell.get("r") not in actual, "Duplicated published coordinate")
            actual[cell.get("r")] = value
    expected = case["expected"]
    check(set(actual) == set(expected) and all(Decimal(actual[k]) == Decimal(v) for k, v in expected.items()),
          {"expected": expected, "actual": actual})
    return actual


def run_audit(call, case, output, mode):
    started = call("audit.start", template_path=str(case["template"]), source_path=str(case["source"]),
                   output_dir=str(output), execution_mode=mode)
    deadline = time.monotonic() + 150
    while True:
        record = call("audit.status", run_id=started["run_id"])
        if not record["invocation_active"]:
            break
        if time.monotonic() > deadline:
            call("audit.cancel", run_id=started["run_id"])
            raise TimeoutError("Synthetic audit exceeded the acceptance deadline")
        time.sleep(.075)
    return record


def run_case(call, case, output, mode="deterministic", *, outage=False):
    before = inputs(case)
    record = run_audit(call, case, output, mode)
    check(inputs(case) == before, "Audit mutated its evidence or template")
    check(record["execution_mode"] == mode, "Execution strategy unexpectedly changed")
    result = {"variant": case["variant"], "seed": case["seed"], "inputs": before, "mode": mode,
              "provider_outage": outage, "status": record["status"], "run_id": record["run_id"]}
    if outage:
        check(record["status"] == "waiting" and not record["reports"], record.get("issues"))
        return result
    check(record["status"] == "verified" and len(record["reports"]) == 1, record.get("issues"))
    report = Path(record["reports"][0])
    actual = inspect_report(case, report)
    return {**result, "expected": case["expected"], "actual": actual, "report_sha256": digest(report)}


def provider_answer(data, case):
    """Emit declarations and typed operations only. Never return numeric answers."""
    if "proposal" in data:
        return {"accepted": True, "issues": []}
    document = data["input"]
    if document["phase"] == "inventory":
        refs = {entry["cell"]["address"]: {"ref_id": entry["ref_id"]}
                for page in document["workbook"] for entry in page["entries"] if "cell" in entry}
        return {"scope": {}, "issues": [], "requirements": [
            {"sheet": case["sheet"], "target": target, "metric": metric,
             "description": case["declarations"][address], "refs": [refs[address]]}
            for target, metric, address in zip(case["targets"], ("sum", "count"), ("A1", "A2"), strict=True)]}
    families = document["sources"]["family_index"]["entries"]
    entry = next(entry for entry in families if case["heading"] in entry["columns"])
    source = ({"relation": {"type": "family", "family_id": entry["family_id"]}}
              if case.get("all_files") else {"table_id": entry["table_id"]})
    tasks, cells = [], []
    for obligation in document["requirements"]:
        sheet, target = obligation["sheet"], obligation["target"]
        key = sheet + "!" + target
        operation = {"type": "aggregate", **source, "aggregate": "count"}
        if target == case["targets"][0]:
            operation.update(aggregate="sum", field=case["heading"])
            if case.get("round_cents"):
                operation["rounding"] = {"places": 2, "mode": "half_up"}
        tasks.append({"id": key, "sheet": sheet, "target": target, "kind": "aggregate",
                      "depends_on": [], "requirement_refs": obligation["refs"], "operation": operation})
        cells.append({"sheet": sheet, "cell": target, "kind": "output", "task_id": key,
                      "reason": "The original template requests this value."})
    return {"tasks": tasks, "cells": cells, "issues": []}


@contextmanager
def local_provider(case=None):
    state = {"outage": False, "requests": 0, "errors": [], "action": "analytics", "forbidden": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            state["requests"] += 1
            if state["outage"]:
                self.send_error(503)
                return
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if case is None:
                    check(not any(token in json.dumps(payload) for token in state["forbidden"]),
                          "Source rows leaked to the workspace intent classifier")
                    proposal = {"action": state["action"]}
                else:
                    data = json.loads(payload["messages"][-1]["content"])
                    proposal = provider_answer(data, case)
                raw = json.dumps({"choices": [{"message": {"content": json.dumps(proposal)}}]}).encode()
            except Exception as exc:
                state["errors"].append(str(exc))
                self.send_error(500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, state
        finally:
            server.shutdown()
            thread.join(timeout=3)


def mode_cases(root, seed):
    case = challenge(root / "design", seed, "modes")
    results = []
    with local_provider(case) as (port, observed):
        for mode in MODES:
            previous = observed["requests"]
            with host(root / mode) as call:
                configure(call, port)
                result = run_case(call, case, root / (mode + "-out"), mode)
                requests = observed["requests"] - previous
                check((requests > 0) == (mode == "agentic"), "Unexpected provider routing")
                results.append({**result, "provider_requests": requests, "ml_enabled": False})
                if mode == "agentic":
                    observed["outage"] = True
                    previous = observed["requests"]
                    outcome = run_case(call, case, root / "outage", mode, outage=True)
                    check(observed["requests"] > previous, "Provider outage did not exercise the transport")
                    results.append({**outcome, "provider_requests": observed["requests"] - previous, "ml_enabled": False})
        check(not observed["errors"], observed["errors"])
    check(all(item["inputs"] == results[0]["inputs"] for item in results), "Mode inputs differ")
    return results


def mutation_cases(root, seed):
    results = []
    with host(root / "state") as call:
        configure(call)
        for variant in MUTATIONS:
            case = challenge(root / variant / "inputs", seed, variant)
            result = run_case(call, case, root / variant / "output")
            if variant in ("permutation", "partition", "relocation", "source_order", "paraphrase"):
                check(result["expected"] == results[0]["expected"], f"{variant} changed the expected population")
            results.append(result)
    return results


def business_data(root, seed):
    """Two years, two files, multiple products per invoice and formula-like text."""
    root.mkdir(parents=True)
    rng = random.Random(seed)
    products = ("=1+1", "Marine")
    totals = dict.fromkeys(products, 0)
    by_month = {}
    for year in (2025, 2026):
        with (root / f"{year}.csv").open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Date", "Product", "Amount", "Quantity", "Invoice", "Salesman",
                             "Customer", "Area", "Delivery Channel"])
            for month in range(1, 13):
                date = f"{year}-{month:02d}-01"
                by_month[date] = 0
                for index, product in enumerate(products):
                    cents = 10000 + index * 2000 + rng.randrange(100)
                    totals[product] += cents
                    by_month[date] += cents
                    writer.writerow([date, product, f"{cents // 100}.{cents % 100:02d}", index + 1,
                                     f"Invoice{year}{month}", "SellerFixture", "CustomerFixture",
                                     "ZoneFixture", "Agent pickup"])
    return totals, by_month


def as_cents(value):
    check(isinstance(value, str), "Financial values must use decimal wire strings")
    return Decimal(value) * 100


def inspect_export(path, *, literal_required):
    book = load_workbook(path, data_only=False, read_only=True)
    try:
        found = False
        for sheet in book:
            for row in sheet:
                for cell in row:
                    check(cell.data_type != "f", "Unexpected executable formula in an exported analytics workbook")
                    if cell.value == "=1+1":
                        found = True
        check(not literal_required or found, "Formula-like product name was dropped or altered")
    finally:
        book.close()


def profile_case(root):
    state = root / "state"
    with host(state) as call:
        settings = call("workspace.settings", mode="deterministic")
        factory = settings["defaults"]
        check(settings["effective"]["horizon"] == factory["horizon"], "Unexpected initial horizon")
        call("workspace.save", mode="deterministic", values={"horizon": 1200, "density": "compact"})
        call("workspace.save", mode="deterministic", company="Harbor", values={"horizon": 1201})
        try:
            call("workspace.save", mode="deterministic", values={"horizon": -1})
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid horizon accepted")
    with host(state) as call:
        restored = call("workspace.settings", mode="deterministic")["effective"]
        check(restored["horizon"] == 1200 and restored["density"] == "compact", "Profile did not survive restart")
        for mode in ("hybrid", "agentic"):
            check(call("workspace.settings", mode=mode)["effective"]["horizon"] == factory["horizon"],
                  "Mode setting leaked between profiles")
        local = call("workspace.settings", mode="deterministic", company="Harbor")["effective"]
        check(local["horizon"] == 1201, "Company override did not take precedence")
        check(call("workspace.settings", mode="deterministic", company="Pier")["effective"]["horizon"] == 1200,
              "Company override leaked into a different company")
        inherited = call("workspace.reset", mode="deterministic", company="Harbor", key="horizon")
        check(inherited["effective"]["horizon"] == 1200, "Company reset lost mode inheritance")
        reset = call("workspace.reset", mode="deterministic", category="Forecast")["effective"]
        check(reset["horizon"] == factory["horizon"] and reset["density"] == "compact", "Wrong category reset")
        review = call("workspace.reset", mode="deterministic", all_modes=True, preview=True)
        check(review["preview"]["token"] and review["preview"]["changes"], "Reset preview incomplete")
        all_modes = call("workspace.reset", mode="deterministic", all_modes=True, confirmation=review["preview"]["token"])
        check(all_modes["effective"]["density"] == factory["density"], "Factory reset left an override")
    return {"status": "verified", "variant": "workspace.settings", "persisted_horizon": restored["horizon"],
            "restored_horizon": reset["horizon"], "company_horizon": local["horizon"]}


def business_cases(root, seed):
    source = root / "data"
    totals, months = business_data(source, seed)
    hashes = {f.name: digest(f) for f in source.iterdir()}
    receipts = []
    with local_provider() as (port, observed), host(root / "state") as call:
        configure(call, port, learning=True)
        observed["forbidden"] = ["CustomerFixture", "SellerFixture", "Invoice2025", "ZoneFixture"]
        for mode in MODES:
            previous = observed["requests"]
            params = dict(mode=mode, source=str(source), metric="Amount", frequency="monthly")
            output = root / (mode + "-analysis.xlsx")
            observed["action"] = "analytics"
            response = call("workspace.run", **params, action="analytics", prompt="Analyze Amount by Product.",
                            dimension="Product", export_path=str(output))
            check(response.get("message"), "Missing analysis explanation")
            analysis = response["analytics"]
            rows = [r for r in analysis["rows"] if r["dimension"] == "Product"]
            actual = {r["group"]: as_cents(r["value"]) for r in rows}
            check(actual == totals and len(rows) == 2 and all(r["lines"] == 24 for r in rows),
                  "Two-year product count or arithmetic disagreed with the independent cents ledger")
            check("Delivery Channel" in analysis["dimensions"], "New dimension was lost")
            overview = analysis["overview"]
            check(overview["lines"] == 48 and overview["invoices"] == 24 and overview["customers"] == 1
                  and Decimal(overview["quantity"]) == 72 and overview["areas"] == 1
                  and overview["occasions"] is None and overview["coverage_pct"] is None
                  and overview["achievement_pct"] is None, "A metric used an invented denominator or visit")
            check({s["sha256"] for s in analysis["sources"]} == set(hashes.values()), "Source lineage disagrees")
            check(len(set(overview["evidence"])) == 48, "Missing or duplicated source evidence")
            series = {row["date"]: as_cents(row["value"]) for row in analysis["series"]}
            check(series == months, "Monthly population differs from the original sales rows")
            mom = next(r for r in analysis["comparisons"] if r["period"] == "MoM")
            check(as_cents(mom["current"]) == months["2026-12-01"] and
                  as_cents(mom["previous"]) == months["2026-11-01"], "MoM periods were incorrect")
            inspect_export(output, literal_required=True)
            observed["action"] = "forecast"
            outlook = root / (mode + "-outlook.xlsx")
            prediction = call("workspace.run", **params, action="forecast",
                              prompt="Forecast Amount monthly.", horizon=1200, export_path=str(outlook))["forecast"]
            check(prediction["status"] == "ok", prediction.get("warnings"))
            forecasts = prediction["predictions"]
            check(len(forecasts) == 1200 and forecasts[0]["date"] == "2027-01-01"
                  and forecasts[-1]["date"] == "2126-12-01", "Century calendar horizon was truncated")
            check(all(Decimal(r["lower"]) <= Decimal(r["value"]) <= Decimal(r["upper"]) for r in forecasts),
                  "Forecast escaped its own uncertainty interval")
            folds = prediction["backtest"]["folds"]
            check(folds and all(r["trained_through"] < r["date"] and as_cents(r["actual"]) == months[r["date"]]
                                for r in folds), "Missing, future-trained or mislabeled validation window")
            inspect_export(outlook, literal_required=False)
            check(not observed["errors"], observed["errors"])
            requests = observed["requests"] - previous
            if mode == "deterministic":
                check(requests == 0, "Deterministic business operation contacted a provider")
            if mode == "agentic":
                check(requests >= 2, "Agentic business operation skipped provider interpretation")
            check(hashes == {f.name: digest(f) for f in source.iterdir()}, "Source bytes changed during analysis")
            receipts.append({"variant": "workspace.run", "mode": mode, "seed": seed, "inputs": hashes,
                             "status": "verified", "expected_cents": totals, "actual_cents": {k: int(v) for k, v in actual.items()},
                             "predictions": len(forecasts), "through": forecasts[-1]["date"], "backtests": len(folds),
                             "provider_requests": requests, "analysis_sha256": digest(output), "forecast_sha256": digest(outlook)})
    return receipts


def failure_cases(root, seed):
    results = []
    with host(root / "state") as call:
        configure(call)
        for variant, category in (("missing", "missing"), ("corrupt", "processing_failure"),
                                  ("conflicting", "scope_ambiguous")):
            case = challenge(root / variant / "inputs", seed, "base")
            source = next(case["source"].rglob("*.json"))
            workbook = load_workbook(case["template"])
            if variant == "missing":
                rows = json.loads(source.read_text(encoding="utf-8"))
                for row in rows:
                    del row[case["heading"]]
                source.write_text(json.dumps(rows), encoding="utf-8")
            elif variant == "corrupt":
                source.write_text("{bad", encoding="utf-8")
            else:
                workbook.active["A1"] = "Company: Elsewhere"
            # Simulate reusing a client's previous report as the new template.
            target, count = case["targets"]
            workbook.active[target] = 9999
            case["template"].unlink()
            save_template(workbook, case["template"])
            before = inputs(case)
            record = run_audit(call, case, root / variant / "reports", "deterministic")
            check(inputs(case) == before, "Failure handling modified inputs")
            categories = sorted({issue["category"] for issue in record["issues"]})
            check(category in categories, f"Expected {category} for {variant}, received {categories}")
            if variant == "conflicting":
                check(record["status"] == "waiting" and not record["reports"], "Conflicting scope was executed")
            else:
                check(record["status"] == "partial" and len(record["reports"]) == 1, "Error incorrectly certified")
                book = load_workbook(record["reports"][0], data_only=True)
                try:
                    check(book.active[target].value is None and book.active["N8"].value is None,
                          "Stale money or dependent formula cache remained on a partial report")
                    known = int(case["expected"][count]) if variant == "missing" else None
                    check(book.active[count].value == known, "Independent result was lost or invented")
                finally:
                    book.close()
            results.append({"variant": variant, "seed": seed, "inputs": before, "run_id": record["run_id"],
                            "expected_category": category, "actual_categories": categories, "status": record["status"],
                            "reports": [digest(Path(p)) for p in record["reports"]]})
    return results


def financial_inputs(root):
    source = root / "financial-dumps"
    source.mkdir(parents=True)
    data = Workbook()
    data.remove(data.active)

    def table(name, headings, rows):
        sheet = data.create_sheet(name)
        sheet.append(["Company", "Branch", *headings])
        for row in rows:
            sheet.append(["Fern", "Vale", *row])
        sheet.append(["Fern", "Coast", *rows[0]])
        sheet.append(["Other", "Vale", *rows[0]])
        sheet.add_table(Table(displayName="Population" + str(len(data.worksheets)), ref=sheet.dimensions))

    date = "2026-09-30"
    records = [[date, name, f"line-{name}-{i}"] for name, count in zip("ABCDE", (25, 26, 50, 51, 72)) for i in range(count)]
    table("Activity", ["Date", "Account", "Event"], records + records[19:150] + [["2026-10-01", "C", "after"]])
    deals = [[date, f"T-{i:04d}", amount, 60 if amount >= 100 else 900] for i, amount in enumerate(
        [40, 60, 99, 100, 120, 150] + [120] * 1001)]
    table("Schemes", ["Date", "Ticket", "Difference units", "Billed units"], deals + deals[2:15])
    table("Sales facts", ["Sale date", "Item", "Quantity", "Gross"],
          [[date, "Alpha", 2, 200], [date,"Beta", 9, 400], [date,"Gamma", 9, 100],
           ["2026-10-01", "Alpha", 900, 99999]])
    table("Credit facts", ["Credit date", "Credit item", "Signed return"],
          [[date,"Alpha",-60],[date,"Beta",-100],[date,"Gamma",-29],["2026-03-31","Gamma",-8000]])
    table("Closing facts", ["Snapshot date", "Stock item", "Closing balance"],
          [[date,"Alpha",10],[date,"Beta",20],[date,"Gamma",30],["2026-10-29","Alpha",9876],
           ["2026-10-29","Gamma",999]])
    table("Claim lines", ["Date", "Document", "Claimed", "Credited", "Claim value", "Credit value", "Physical stock"],
          [[date,"C-A",10,4,150,60,502],[date,"C-B",100,100,100,100,902],[date,"C-C",5,0,65,0,0]])
    table("Batch facts", ["Snapshot date", "Batch", "Expiry", "Units", "Worth"],
          [[date,"B1","2026-09-30",7,91], [date,"B2","2026-10-01",8,80],
           [date,"B3","2026-12-30",10,110], [date,"B4","2026-12-31",8,95], [date,"B5","2027-01-01",8,96]])
    save_template(data, source / "evidence.xlsx")
    return source


def financial_book(path, threshold):
    book = Workbook()
    book.remove(book.active)

    def output(name, headings, instruction):
        sheet = book.create_sheet(name)
        sheet["A1"] = "List " + headings + " from " + instruction + " starting at B7"
        for col, value in enumerate(headings.split(", "),2):
            sheet.cell(6,col,value)

    output("Frequency", "Account, Frequency", "Activity; deduplicate by Account, Event; group by Account; "
           f"Calculate Frequency = COUNT(Event); having Frequency more than {threshold}")
    output("Rebates", "Ticket, Difference units", "Schemes; deduplicate by Ticket, Difference units; "
           "where Difference units at least 100")
    output("Reversals", "Item, Sale ratio, Closing balance", "Sales facts; "
           "inner join Credit facts on Item = Credit item as exact one to one; "
           "inner join Closing facts on Item = Stock item as exact one to one; "
           "date field for Sales facts: Sale date; date field for Credit facts: Credit date; "
           "date field for Closing facts: Snapshot date; date basis for Closing facts: snapshot end; "
           "Calculate Sale ratio = ABS([Signed return])/[Gross]; Sale ratio is a fraction; where Sale ratio more than 25%")
    output("Open credit", "Document, Pending quantity, Pending amount", "Claim lines; "
           "Calculate Pending quantity = [Claimed]-[Credited]; Calculate Pending amount = [Claim value]-[Credit value]; "
           "where Pending amount > 0")
    output("Dated batches", "Batch, Units, Worth", "Batch facts; date basis: snapshot end; "
           "where Expiry after period end; where Expiry on or before 3 months after period end")
    sheet = book.active
    sheet["B2"] = "Company: Fern"
    sheet["F2"] = "Branch: Vale"
    sheet["D3"] = "Period: 2026-04-01 to 2026-09-30"
    save_template(book, path)


def financial_cases(root):
    """Report-level checks for synthetic analogues of GIT-242/243/244/258/259.

    These are explicitly authored rules over independent public test data.
    They do not establish interpretation of any particular historical template.
    """
    source = financial_inputs(root)
    source_hash = digest(source / "evidence.xlsx")
    results = []
    with host(root / "state") as call:
        configure(call)
        for threshold in (25, 50):
            template = root / f"master-{threshold}.xlsx"
            financial_book(template, threshold)
            template_hash = digest(template)
            record = run_audit(call, {"source": source, "template": template}, root / f"out-{threshold}", "deterministic")
            check(digest(template) == template_hash and digest(source / "evidence.xlsx") == source_hash,
                  "Financial execution changed original inputs")
            check(record["status"] == "verified" and len(record["reports"]) == 1, record.get("issues"))
            report = Path(record["reports"][0])
            expected = {
                "Frequency": ([("B", 26), ("C", 50), ("D", 51), ("E", 72)]
                              if threshold == 25 else [("D", 51), ("E", 72)]),
                "Rebates": [("T-0003", 100), ("T-0004", 120), ("T-0005", 150)] +
                           [(f"T-{index:04d}", 120) for index in range(6, 1007)],
                "Reversals": [("Alpha", "0.3", 10), ("Gamma", "0.29", 30)],
                "Open credit": [("C-A", 6, 90), ("C-C", 5, 65)],
                "Dated batches": [("B2", 8, 80), ("B3", 10, 110)],
            }
            actual = {}
            book = load_workbook(report, data_only=True, read_only=True)
            try:
                check(book.sheetnames == list(expected), "Incorrect sheet set or order")
                for sheet in book:
                    rows = []
                    width = len(expected[sheet.title][0])
                    for values in sheet.iter_rows(min_row=7, values_only=True):
                        if not any(v is not None for v in values):
                            continue
                        check(values[0] is None and not any(v is not None for v in values[width + 1:]),
                              f"Unexpected output outside declared columns for {sheet.title}")
                        rows.append(tuple(map(str, values[1:width + 1])))
                    wanted = [tuple(map(str, row)) for row in expected[sheet.title]]
                    check(sorted(rows) == sorted(wanted), f"Incorrect membership, duplicate or wrong value on {sheet.title}")
                    actual[sheet.title] = sorted(rows)
            finally:
                book.close()
            reply = call("workspace.run", action="ask", mode="deterministic", run_id=record["run_id"],
                         prompt="Explain sheet Reversals B7")
            evidence = reply["evidence"]
            check(len(evidence) == 1 and evidence[0]["sheet"] == "Reversals" and evidence[0]["cell"] == "B7"
                  and evidence[0]["evidence_fields"], "Conversational evidence lost the exact sheet or cell")
            results.append({"variant": "financial", "threshold": threshold, "status": record["status"],
                            "run_id": record["run_id"], "report_sha256": digest(report),
                            "inputs": {"template": template_hash, "source": source_hash},
                            "row_counts": {tab: len(rows) for tab, rows in actual.items()},
                            "rows_sha256": hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest()})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New evidence receipt outside release inputs")
    parser.add_argument("--seed", type=int, help="Replay a specific synthetic fixture instead of sampling one")
    parser.add_argument("--frozen-commit", help="Require a clean checkout at this full candidate commit")
    args = parser.parse_args()
    from source_identity import capture
    identity = capture()
    if args.frozen_commit:
        check(identity["git_head"] == args.frozen_commit, "Source revision differs from frozen commit")
        check(not subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT),
              "Frozen acceptance must start with an unchanged candidate")
    seed = args.seed if args.seed is not None else secrets.randbits(64)
    print(f"Challenge seed {seed}, candidate {identity['bundle_sha256']}", flush=True)
    evidence = {"schema": 1, "source": identity, "seed": seed, "synthetic": True,
                "frozen_commit_required": args.frozen_commit, "sampled_after_capture": args.seed is None,
                "limits": ["Public randomized generator, not independent human blind authorship",
                           "Authored loopback provider, not a live model quality assessment",
                           "Child-process protocol, not an installed native desktop",
                           "Simulated future dates establish calendar support only",
                           "No private auditor-approved baseline was used"],
                "cases": [], "failures": []}
    with tempfile.TemporaryDirectory(prefix="git-acceptance-") as work:
        for group, runner in (("audit", mutation_cases), ("modes", mode_cases), ("failure", failure_cases),
                              ("financial", lambda root, _: financial_cases(root)),
                              ("profiles", lambda root, _: [profile_case(root)]), ("business", business_cases)):
            try:
                results = runner(Path(work) / group, seed)
                evidence["cases"].extend(results)
                print(f"{group} passed ({len(results)} checks)", flush=True)
            except Exception as exc:
                evidence["failures"].append({"group": group, "error": type(exc).__name__, "detail": str(exc)[:2048]})
                print(f"{group} failed ({type(exc).__name__})", flush=True)
    evidence["source_unchanged"] = identity == capture()
    success = evidence["source_unchanged"] and not evidence["failures"]
    evidence["status"] = "passed" if success else "failed"
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(evidence, file, indent=2, allow_nan=False)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
