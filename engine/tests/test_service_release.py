"""Release regressions through the service, actual workers and saved workbooks."""
import copy
import json
import shutil
import threading
import time
import tempfile
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

import getittaxed.service as service
from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError
from getittaxed.demo import create_demo
from getittaxed import expressions
from getittaxed.execution import build_cell_input_policy, execute_task, final_formula_issues, formula_result, validate_task_grounding
from getittaxed.planning import TemplatePlanner, attach_formula_dependencies, structural_plan_check
from getittaxed.service import Application, discover_scopes, final_accountability
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template, write_report


def wait_for(app, run_id, timeout=30):
    until = time.monotonic() + timeout
    while run_id in app.active and time.monotonic() < until:
        time.sleep(.025)
    if run_id in app.active:
        try:
            # Failure-only observation: do not import or inspect anything on a
            # successful wait, and retain the original deadline/cancellation.
            from scripts.diagnose_service_release import snapshot
            observed = snapshot(app, run_id, "before_original_cancel", time.monotonic() - (until - timeout))
            # Keep the pending phase before the bounded parent-stack tail.
            ordered = {key: observed[key] for key in (
                "phase", "elapsed_wait_seconds", "observed_before_original_cancel", "run",
                "planning_checkpoints", "active_owner", "parent") if key in observed}
            detail = json.dumps(ordered, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
            if len(detail) > 65536:
                detail = detail[:65500] + "... [diagnostic truncated at 64 KiB]"
        except Exception as error:
            detail = "Diagnostic unavailable: " + type(error).__name__
        finally:
            app.cancel(run_id)
        raise AssertionError("Audit supervisor failed to settle within the test deadline\nPre-cancel state: " + detail)
    return app.record(run_id)


def model_settings(port, **overrides):
    settings = copy.deepcopy(DEFAULTS)
    settings.update(overrides)
    settings["profiles"] = [{"id": "test-local", "name": "Deterministic local test", "protocol": "openai_chat",
                             "base_url": f"http://127.0.0.1:{port}/v1", "model": "fixture-model", "max_output_tokens": 8192,
                             "capabilities": {"structured_output": False, "reasoning_efforts": []}}]
    settings["roles"] = {role: "test-local" for role in ("planner", "verifier", "repair")}
    return settings


@contextmanager
def planner_server(plan):
    state = {"requests": [], "fail_next": False, "blocked": False, "entered": threading.Event(), "release": threading.Event()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = json.loads(body["messages"][-1]["content"])
            state["requests"].append(data)
            state["entered"].set()
            if state["blocked"]:
                state["release"].wait(15)
            if state["fail_next"]:
                state["fail_next"] = False
                self.send_response(503)
                self.end_headers()
                return
            if "proposal" in data:
                answer = {"accepted": True, "issues": []}
            elif data["input"]["phase"] == "inventory":
                # These are independently authored fixture expectations. They do
                # not come from the task proposal or its classifications.
                declarations = [("Selected transactions", "A3", "table", "A1"),
                                ("Summary", "B1", "count", "A1"), ("Summary", "B2", "sum", "A2"),
                                ("Summary", "B4", "observation", "A4")]
                rules = "Scope and instructions"
                refs = {(page["name"], record["cell"]["address"]): {"ref_id": record["ref_id"]}
                        for page in data["input"]["workbook"] for record in page["entries"] if "cell" in record}
                answer = {"scope": {**plan["scope"], "metadata": {
                    "requirement_refs": [refs[rules, "B2"]],
                    "period_refs": [refs[rules, "B3"]]}}, "requirements": [
                    {"sheet":s, "target":t, "metric":m, "description":f"Compute the requested {m}.",
                     "refs":[refs[s, c], refs[rules, "B4"]]}
                    for s,t,m,c in declarations], "issues":[]}
                answer["requirements"][0]["output_columns"] = [
                    {"heading":heading, "role":"value","refs":[refs["Selected transactions", loc]]}
                    for loc,heading in (("A2","Reference"),("B2","Units"),("C2","Net value"))]
            else:
                requirements = data["input"]["requirements"]
                assigned = {r["sheet"] + "!" + r["target"]: r for r in requirements}
                answer = {"cells": [copy.deepcopy(c) for c in plan["cells"] if c.get("task_id") in assigned],
                          "tasks": [copy.deepcopy(t) for t in plan["tasks"] if t["id"] in assigned], "issues": []}
                families = data["input"]["sources"]["family_index"]["entries"]
                for task in answer["tasks"]:
                    task["requirement_refs"] = assigned[task["id"]]["refs"]
                    if task["operation"].get("table_id") == "@synthetic-transactions":
                        expected = set(task["operation"].pop("expected_columns"))
                        task["operation"]["table_id"] = next(f["table_id"] for f in families if expected <= set(f["columns"]))
            wire = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(wire)))
                self.end_headers()
                self.wfile.write(wire)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, state
    finally:
        state["release"].set()
        server.shutdown()
        server.server_close()
        thread.join(2)


def slow_index_worker(data_dir, run_id, cancel, events):
    original = service.index_sources
    def delayed(*args, **kwargs):
        time.sleep(10)
        return original(*args, **kwargs)
    with patch.object(service, "index_sources", delayed):
        service._run_process(data_dir, run_id, cancel, events)


def slow_copy_worker(data_dir, run_id, cancel, events):
    original = service.shutil.copyfile
    def delayed(*args, **kwargs):
        time.sleep(10)
        return original(*args, **kwargs)
    with patch.object(service.shutil, "copyfile", delayed):
        service._run_process(data_dir, run_id, cancel, events)


def slow_branch_worker(data_dir, run_id, cancel, events):
    original = service.run_tasks
    def delayed(*args, **kwargs):
        time.sleep(1)
        return original(*args, **kwargs)
    with patch.object(service, "run_tasks", delayed):
        service._run_process(data_dir, run_id, cancel, events)


class ServiceReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = Application(self.root / "app")
        self.addCleanup(self.app.shutdown)

    def fixture(self, *, empty=False, stale_tail=False):
        root = self.root / "fixture"
        root.mkdir()
        source = root / "SOURCE"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([{"X": "2", "Y": "4"}]), encoding="utf-8")
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        sheet["A1"] = "Write source values X and Y in B2:C2 and double C2 in E2. Select X > 9 when no records are expected." if empty else "Write source values X and Y in B2:C2 and double C2 in E2."
        sheet["B2"] = 777 if empty else 0
        sheet["C2"] = 777 if empty else 0
        if not empty:
            sheet["E2"] = "=C2*2"
        if stale_tail:
            sheet["B3"] = 777
            sheet["C3"] = 777
        template_path = root / "template.xlsx"
        book.save(template_path)
        snapshot = inspect_template(template_path)
        inventory = index_sources(source, root / "initial-index")
        task = {"id": "T", "sheet": "Audit", "target": "B2", "kind": "table", "depends_on": [],
                "operation": {"type": "table", "table_id": inventory["tables"][0]["id"], "include_headers": False,
                              "columns": [{"heading": field, "field": field, "value_type": "decimal"} for field in ("X", "Y")]},
                "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": sheet["A1"].value}]}
        if empty:
            task["operation"]["filters"] = [{"field": "X", "op": "gt", "value": "9"}]
        cells = []
        for cell in snapshot["sheets"][0]["cells"]:
            address = cell["address"]
            kind = "static" if address == "A1" else "unresolved" if cell.get("formula") else "output"
            entry = {"sheet": "Audit", "cell": address, "kind": kind, "reason": "Fixture requirement"}
            if kind == "output":
                entry["task_id"] = "T"
            cells.append(entry)
        plan = {"version": 1, "template_sha256": snapshot["sha256"], "scope": {}, "cells": cells, "tasks": [task], "issues": []}
        from getittaxed.requirements import make_manifest
        plan["requirement_manifest"] = make_manifest(snapshot, [{"sheet": "Audit", "target": "B2", "metric": "table",
            "description": "Copy the requested X and Y evidence columns.",
            "output_columns":[{"heading":name,"role":"value","refs":[{"sheet":"Audit","cell":"A1"}]} for name in ("X","Y")], "refs": [{"sheet":"Audit","cell":"A1","text":sheet["A1"].value}]}])
        plan_path = root / "plan.json"
        plan_path.write_text(json.dumps(plan))
        return {"template_path": str(template_path), "source_path": str(source), "output_dir": str(root / "Reports"), "plan_path": str(plan_path)}, plan, snapshot, inventory

    def test_table_nonanchor_formula_and_shorter_output_are_published_consistently(self):
        paths, plan, snapshot, _ = self.fixture(stale_tail=True)
        attach_formula_dependencies(plan, snapshot)
        formula = next(t for t in plan["tasks"] if t["target"] == "E2")
        self.assertIn("T", formula["depends_on"])
        self.assertEqual(formula["operation"]["variables"]["v0"], {"task": "T", "sheet": "Audit", "cell": "C2"})
        run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        book = load_workbook(record["reports"][0], data_only=True)
        self.assertEqual(book["Audit"]["C2"].value, 4)
        self.assertEqual(book["Audit"]["E2"].value, 8)
        self.assertIsNone(book["Audit"]["B3"].value)
        self.assertIsNone(book["Audit"]["C3"].value)
        book.close()

    def test_zero_match_table_clears_previous_values_and_records_owned_absence(self):
        paths, plan, _, _ = self.fixture(empty=True)
        run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        book = load_workbook(record["reports"][0], data_only=True)
        self.assertIsNone(book["Audit"]["B2"].value)
        self.assertIsNone(book["Audit"]["C2"].value)
        book.close()
        accountability = json.loads(next(Path(record["output_dir"]).glob("*-accountability.json")).read_text())
        entries = {c["cell"]: c for c in accountability["cells"]}
        self.assertEqual(entries["B2"]["status"], "no_matching_records")
        self.assertEqual(entries["C2"]["task_id"], "T")

    def test_normal_model_path_uses_cross_sheet_requirements_and_namespaced_checkpoints(self):
        paths = create_demo(self.root / "model-demo")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with planner_server(plan) as (port, state):
            self.app.store.save(model_settings(port))
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
            record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        self.assertEqual(record["summary"]["branches"], 2)
        self.assertEqual(record["summary"]["repairs"], 0)
        self.assertEqual(len(state["requests"]), 5)
        checkpoint = json.loads((self.app._run_path(run) / "planning-checkpoints.json").read_text())
        self.assertIn("inventory:page:1", checkpoint)
        self.assertIn("plan:page:1", checkpoint)
        self.assertEqual({value["attempts"] for value in checkpoint.values()}, {1})
        totals = set()
        for report in record["reports"]:
            book = load_workbook(report, data_only=True)
            totals.add(str(book["Summary"]["B2"].value))
            self.assertEqual(book["Summary"]["B1"].value, 2)
            book.close()
        self.assertEqual(totals, {"300.3", "550.55"})

    def test_unavailable_planning_pauses_and_resumes_same_attempt(self):
        paths = create_demo(self.root / "unavailable-demo")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with planner_server(plan) as (port, state):
            state["fail_next"] = True
            self.app.store.save(model_settings(port))
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
            record = wait_for(self.app, run)
            self.assertEqual(record["status"], "waiting", record["issues"])
            self.assertFalse((self.app._run_path(run) / "plan.json").exists())
            self.assertEqual(len(state["requests"]), 1)
            self.app.resume(run)
            record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        checkpoint = json.loads((self.app._run_path(run) / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoint["inventory:page:1"]["attempts"], 1)
        self.assertEqual(len(state["requests"]), 6)

    def test_cancellation_of_blocking_model_call_is_bounded_and_resumable(self):
        paths = create_demo(self.root / "cancel-demo")
        plan = json.loads(Path(paths.pop("plan_path")).read_text())
        with planner_server(plan) as (port, state):
            state["blocked"] = True
            self.app.store.save(model_settings(port))
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
            self.assertTrue(state["entered"].wait(10))
            start = time.monotonic()
            self.app.cancel(run)
            record = wait_for(self.app, run, 5)
            self.assertLess(time.monotonic()-start, 3)
            self.assertEqual(record["status"], "cancelled")
            self.assertFalse((self.app._run_path(run) / "plan.json").exists())
            state["blocked"] = False
            state["release"].set()
            # Resume must depend on retained evidence, not mutable originals.
            shutil.rmtree(paths["source_path"])
            self.app.resume(run)
            record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        checkpoint = json.loads((self.app._run_path(run) / "planning-checkpoints.json").read_text())
        self.assertEqual(checkpoint["inventory:page:1"]["attempts"], 1)

    def test_total_deadline_covers_indexing_and_more_branches_than_workers(self):
        for target in (slow_copy_worker, slow_index_worker, slow_branch_worker):
            with self.subTest(target=target.__name__):
                paths = create_demo(self.root / target.__name__)
                self.app.store.save({**DEFAULTS, "max_workers": 1, "run_timeout_seconds": 1.8})
                self.app._process_target = target
                start = time.monotonic()
                run = self.app.start(paths, authored_requirements=json.loads(Path(paths["plan_path"]).read_text())["requirement_manifest"])["run_id"]
                record = wait_for(self.app, run, 8)
                self.assertLess(time.monotonic()-start, 4)
                self.assertEqual(record["status"], "failed", record["issues"])
                self.assertIn("timeout", {issue["category"] for issue in record["issues"]})
                self.assertGreaterEqual(record["elapsed_seconds"], 1.8)
                self.app.resume(run)
                again = wait_for(self.app, run)
                self.assertEqual(again["status"], "failed")
                self.assertLess(again["elapsed_seconds"], 1.9)

    def test_resume_rehashes_retained_evidence_before_reusing_verified_receipts(self):
        paths, plan, _, _ = self.fixture()
        with patch.object(self.app, "_launch", lambda run: None):
            run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        with patch.object(service, "write_report", side_effect=RuntimeError("Simulated report failure")):
            self.app._run(run, threading.Event())
        self.assertEqual(self.app.record(run)["status"], "partial")
        inventory = json.loads((self.app._run_path(run) / "source-inventory.json").read_text())
        Path(inventory["files"][0]["snapshot_path"]).write_text("Storage corruption")
        self.app.resume(run)
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "failed", record["issues"])
        self.assertIn("integrity", record["issues"][0]["reason"])
        self.assertEqual(record["reports"], [])

    def test_resume_applies_current_offline_policy_to_new_requests(self):
        paths = create_demo(self.root / "privacy-demo")
        paths.pop("plan_path")
        settings = model_settings(1, network_mode="online", allow_remote_ai=True)
        settings["profiles"][0]["base_url"] = "https://model.example.invalid/v1"
        self.app.store.save(settings)
        with patch.object(self.app, "_launch", lambda run: None):
            run = self.app.start({**paths, "execution_mode": "agentic"})["run_id"]
        self.app._update(run, status="cancelled")
        self.app.store.save({**settings, "network_mode": "offline", "allow_remote_ai": False})
        self.app.resume(run)
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "waiting", record["issues"])
        self.assertIn("offline", record["issues"][0]["reason"].lower())
        self.assertFalse((self.app._run_path(run) / "plan.json").exists())

    def test_branch_failure_does_not_change_healthy_sibling_or_hide_manifest(self):
        for delay_failed in (False, True):
            with self.subTest(delay_failed=delay_failed):
                paths = create_demo(self.root / f"siblings-{delay_failed}")
                with patch.object(self.app, "_launch", lambda run: None):
                    run = self.app.start(paths, authored_requirements=json.loads(Path(paths["plan_path"]).read_text())["requirement_manifest"])["run_id"]
                original = service.write_report
                attempted_references = []

                def sometimes_fails(template, target, writes, **kwargs):
                    reference = next(write["value"] for write in writes
                                     if write["sheet"] == "Selected transactions" and write["cell"] == "A3")
                    attempted_references.append(reference)
                    if reference == "E-002":
                        if delay_failed:
                            time.sleep(.5)
                        raise RuntimeError("Synthetic branch publication failure")
                    if not delay_failed:
                        time.sleep(.5)
                    return original(template, target, writes, **kwargs)
                with patch.object(service, "write_report", sometimes_fails):
                    self.app._run(run, threading.Event())
                record = self.app.record(run)
                self.assertEqual(record["status"], "partial", record["issues"])
                self.assertEqual(len(record["reports"]), 1)
                self.assertIn("West-VERIFIED", record["reports"][0])
                self.assertEqual(attempted_references.count("E-002"), 4)
                self.assertEqual(attempted_references.count("W-001"), 1)
                manifest = json.loads((Path(record["output_dir"]) / "run-manifest.json").read_text())
                self.assertEqual(len(manifest["branches"]), 2)
                self.assertEqual([b["status"] for b in manifest["branches"]], ["failed", "verified"])

    def test_scope_discovery_excludes_other_periods_and_normalizes_branches(self):
        paths = create_demo(self.root / "scope-demo")
        plan = json.loads(Path(paths["plan_path"]).read_text())
        csv_path = next(Path(paths["source_path"]).rglob("*.csv"))
        with csv_path.open("a", encoding="utf-8") as handle:
            handle.write("Example Trading,Old only,2025-05-01,OLD,50,5.00\n")
            handle.write("Example Trading, east ,2026-05-01,CASE,50,5.00\n")
            handle.write("Example Trading,Unknown date,not-a-date,UNKNOWN,50,5.00\n")
        inventory = index_sources(paths["source_path"], self.root / "scope-index")
        context = {"template_path": paths["template_path"]}
        issues = []
        scopes = discover_scopes(plan, inventory, issues, context=context)
        self.assertEqual([s["branch"] for s in scopes], ["East", "West"])
        self.assertEqual([issue["category"] for issue in issues], ["scope_ambiguous"])
        alternate = self.root / "date-format"
        alternate.mkdir()
        (alternate / "records.csv").write_text("Company,Branch,Date,Transaction,Quantity,Amount\nExample Trading,North,15/05/2026,N-1,50,5.00\n")
        alternate_inventory = index_sources(alternate, self.root / "date-format-index")
        alternate_plan = copy.deepcopy(plan)
        for task in alternate_plan["tasks"]:
            if task["operation"].get("relation"):
                task["operation"]["relation"]["date_format"] = "%d/%m/%Y"
        self.assertEqual([scope["branch"] for scope in discover_scopes(alternate_plan, alternate_inventory, context=context)], ["North"])
        plan["scope"]["companies"] = [{"company": "Example Trading"}, {"company": "example trading"}]
        with self.assertRaisesRegex(PlanError, "overlapping"):
            discover_scopes(plan, inventory, context=context)

    def test_precision_failure_never_promotes_a_published_cell_to_verified(self):
        paths, _, _, _ = self.fixture()
        (Path(paths["source_path"]) / "records.json").write_text(json.dumps([{"X": "12345678901234567", "Y": "4"}]))
        # Source identities are content-addressed, so update the declarative
        # source mapping after changing the test evidence.
        inventory = index_sources(paths["source_path"], self.root / "precision-index")
        plan = json.loads(Path(paths["plan_path"]).read_text())
        plan["tasks"][0]["operation"]["table_id"] = inventory["tables"][0]["id"]
        Path(paths["plan_path"]).write_text(json.dumps(plan))
        run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "partial", record["issues"])
        self.assertEqual(record["summary"]["verified_cells"], 0)
        self.assertIn("excel_precision", {issue["category"] for issue in record["issues"]})
        accountability = json.loads(next(Path(record["output_dir"]).glob("*-accountability.json")).read_text())
        self.assertEqual(next(c for c in accountability["cells"] if c["cell"] == "B2")["status"], "unresolved")

    def test_repair_keeps_prior_precision_diagnosis_only_on_the_affected_cell(self):
        _, plan, template, _ = self.fixture()
        check = {"sheet": "Audit", "cell": "B2", "category": "excel_precision",
                 "precision_code": "significant_digits", "exact": "12345678901234567.89"}
        failure = {"task_id": "T", "category": "repair_failed", "reason": "Operation changed.",
                   "evidence_attempt": 1, "evidence": {"publication_checks": [check]}}
        outcome = {"results": {}, "attempts": {"T": 4}, "issues": [failure]}
        entries, writes, issues, summary = final_accountability(plan, template, outcome)
        cells = {c["cell"]: c for c in entries}
        self.assertIn("Attempt 1", cells["B2"]["reason"])
        self.assertIn("15 significant digits", cells["B2"]["reason"])
        self.assertIn(failure["reason"], cells["B2"]["reason"])
        self.assertNotIn(check["exact"], cells["B2"]["reason"])
        self.assertEqual(failure["reason"], cells["C2"]["reason"])
        self.assertEqual("repair_failed", next(i for i in issues if i.get("cell") == "B2")["category"])
        self.assertEqual(0, summary["verified_cells"])
        self.assertTrue(all(w["value"] is None for w in writes if w["kind"] == "value"))
        for invalid in ([{**check, "sheet": "Other"}], [{**check, "precision_code": "numeric_range"}],
                        [None], None, {}, "malformed"):
            failure["evidence"]["publication_checks"] = invalid
            entries = final_accountability(plan, template, outcome)[0]
            self.assertEqual(failure["reason"], next(c for c in entries if c["cell"] == "B2")["reason"])
        failure["evidence"]["publication_checks"] = [check]
        failure["evidence_attempt"] = 4
        entries = final_accountability(plan, template, outcome)[0]
        self.assertEqual(failure["reason"], next(c for c in entries if c["cell"] == "B2")["reason"])

    def test_final_gate_rejects_writes_to_intentionally_preserved_cells(self):
        _, plan, template, _ = self.fixture()
        receipt = {"status": "computed", "value": [["changed"]], "evidence": {"matching_records": 1},
                   "writes": [{"sheet": "Audit", "cell": "A1", "kind": "value", "value": "changed"}]}
        entries, writes, issues, summary = final_accountability(plan, template, {"results": {"T": receipt}, "issues": []})
        self.assertEqual(writes, [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": None},
                                  {"sheet": "Audit", "cell": "C2", "kind": "value", "value": None},
                                  {"sheet": "Audit", "cell": "E2", "kind": "formula", "value": "=C2*2"}])
        self.assertFalse(any(write["cell"] == "A1" for write in writes))
        self.assertTrue(any(i["category"] == "output_ownership" for i in issues))
        self.assertEqual(next(c for c in entries if c["cell"] == "A1")["status"], "preserved")
        self.assertEqual(summary["verified_cells"], 0)

    def test_ui_backpressure_cannot_disable_the_audit_deadline(self):
        paths = create_demo(self.root / "slow-ui")
        self.app.store.save({**DEFAULTS, "run_timeout_seconds": 1.8})
        self.app._process_target = slow_index_worker
        blocked = threading.Event()
        self.app.emit = lambda event: blocked.wait(8)
        try:
            run = self.app.start(paths)["run_id"]
            record = wait_for(self.app, run, 5)
            self.assertEqual(record["status"], "failed")
            self.assertIn("timeout", {issue["category"] for issue in record["issues"]})
        finally:
            blocked.set()

    def test_unresolved_template_operand_cannot_supply_a_verified_formula_value(self):
        source = self.root / "empty-SOURCE"
        source.mkdir()
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        sheet["A1"] = "Calculate the current invoice total in C2 from source records; E2 doubles it."
        sheet["C2"] = 777
        sheet["E2"] = "=C2*2"
        original = self.root / "uncached.xlsx"
        template_path = self.root / "cached-template.xlsx"
        book.save(original)
        write_report(original, template_path, [{"sheet": "Audit", "cell": "E2", "kind": "formula", "value": "=C2*2", "cached_value": "1554", "value_type": "decimal"}])
        template = inspect_template(template_path)
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "tasks": [], "issues": [],
                "cells": [{"sheet": "Audit", "cell": "A1", "kind": "static", "reason": "Instruction"},
                          {"sheet": "Audit", "cell": "C2", "kind": "unresolved", "reason": "No current source records establish this required output."},
                          {"sheet": "Audit", "cell": "E2", "kind": "formula", "reason": "Double the required output"}]}
        plan_path = self.root / "unresolved-plan.json"
        plan_path.write_text(json.dumps(plan))
        run = self.app.start({"template_path": str(template_path), "source_path": str(source), "output_dir": str(self.root / "Reports"), "plan_path": str(plan_path)})["run_id"]
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "partial", record["issues"])
        self.assertEqual(record["summary"]["verified_cells"], 0)
        accountability = json.loads(next(Path(record["output_dir"]).glob("*-accountability.json")).read_text())
        self.assertEqual(next(c for c in accountability["cells"] if c["cell"] == "E2")["status"], "unresolved")
        self.assertEqual(accountability["tasks"]["results"], {})
        saved = load_workbook(record["reports"][0], data_only=True)
        self.assertIsNone(saved["Audit"]["E2"].value)
        saved.close()
        saved = load_workbook(record["reports"][0], data_only=False)
        self.assertEqual(saved["Audit"]["E2"].value, "=C2*2")
        saved.close()

    def test_mutable_template_constant_and_numeric_citation_are_rejected(self):
        source = self.root / "constant-SOURCE"
        source.mkdir()
        (source / "records.json").write_text(json.dumps([{"Amount": "4"}]))
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        sheet["A1"] = "Calculate the current invoice total in C2 from source records; copy its current value into E2."
        sheet["C2"] = 777
        sheet["E2"] = 0
        template_path = self.root / "constant-template.xlsx"
        book.save(template_path)
        template = inspect_template(template_path)
        requirement = [{"sheet": "Audit", "cell": "A1", "text": sheet["A1"].value}]
        source_task = {"id": "Audit!C2", "sheet": "Audit", "target": "C2", "kind": "aggregate", "depends_on": [], "requirement_refs": requirement,
                       "operation": {"type": "aggregate", "aggregate": "sum", "field": "Amount", "table_id": "@synthetic-transactions", "expected_columns": ["Amount"]}}
        for variant in ("named_constant", "numeric_citation"):
            with self.subTest(variant=variant):
                task = {"id": "Audit!E2", "sheet": "Audit", "target": "E2", "kind": "expression", "depends_on": [], "requirement_refs": requirement,
                        "operation": {"type": "expression", "expression": "n", "constants": {"n": "777"},
                                      "constant_refs": [{"name": "n", "sheet": "Audit", "cell": "C2", "value": "777"}]}}
                if variant == "numeric_citation":
                    task["operation"] = {"type": "expression", "expression": "777"}
                    task["requirement_refs"] = [{"sheet": "Audit", "cell": "C2", "text": "777"}]
                plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "issues": [], "tasks": [copy.deepcopy(source_task), task],
                        "cells": [{"sheet": "Audit", "cell": "A1", "kind": "static", "reason": "Instruction"},
                                  {"sheet": "Audit", "cell": "C2", "kind": "output", "task_id": "Audit!C2", "reason": "Current source total"},
                                  {"sheet": "Audit", "cell": "E2", "kind": "output", "task_id": "Audit!E2", "reason": "Copy current total"}]}
                plan_path = self.root / (variant + ".json")
                from getittaxed.requirements import make_manifest
                manifest = make_manifest(template, [
                    {"sheet":"Audit","target":"C2","metric":"sum","description":"Current invoice total","refs":requirement},
                    {"sheet":"Audit","target":"E2","metric":"expression","description":"Copy current total","refs":task["requirement_refs"]}])
                plan_path.write_text(json.dumps(plan))
                run = self.app.start({"template_path": str(template_path), "source_path": str(source), "output_dir": str(self.root / "Reports"), "plan_path": str(plan_path)}, authored_requirements=manifest)["run_id"]
                record = wait_for(self.app, run)
                self.assertEqual(record["status"], "failed", record["issues"])
                self.assertEqual(record["reports"], [])
                self.assertIn("verified task result", record["issues"][0]["reason"])

    def test_executor_and_final_gate_independently_enforce_compiled_input_purposes(self):
        paths, plan, template, _ = self.fixture()
        # B2/C2 are current table outputs; original values are only placeholders.
        policy = build_cell_input_policy(plan, template)
        formula = {"id": "Audit!E2", "sheet": "Audit", "target": "E2", "kind": "expression", "depends_on": [],
                   "operation": {"type": "expression", "excel_formula": "=C2*2"},
                   "requirement_refs": [{"sheet": "Audit", "cell": "E2", "text": "=C2*2"}]}
        context = {"template_path": paths["template_path"], "cell_input_policy": policy, "scope": {}, "upstream": {}}
        with self.assertRaisesRegex(ValueError, "preserved static input"):
            formula_result(formula, context, expressions.evaluate)
        stale = {"status": "computed", "value": "0", "evidence": {"fixture": True},
                 "writes": [{"sheet": "Audit", "cell": "E2", "kind": "formula", "value": "=C2*2", "cached_value": "0", "value_type": "decimal"}]}
        issues = final_formula_issues(paths["template_path"], {formula["id"]: stale}, [formula], cell_policy=policy)
        self.assertEqual([issue["category"] for issue in issues], ["final_formula_mismatch"])
        constant = {"id": "Audit!E2", "sheet": "Audit", "target": "E2", "kind": "expression", "depends_on": [],
                    "operation": {"type": "expression", "expression": "n", "constants": {"n": "0"}, "constant_refs": [{"name": "n", "sheet": "Audit", "cell": "C2", "value": "0"}]},
                    "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": template["sheets"][0]["cells"][0]["value"]}]}
        with self.assertRaisesRegex(ValueError, "verified task result"):
            validate_task_grounding(constant, context)
        issues = final_formula_issues(paths["template_path"], {constant["id"]: {"status": "computed", "value": "0", "writes": [{"sheet": "Audit", "cell": "E2", "kind": "value", "value": "0", "value_type": "decimal"}]}}, [constant], cell_policy=policy)
        self.assertEqual([issue["category"] for issue in issues], ["final_input_provenance"])

    def test_instruction_text_in_an_output_cell_remains_a_template_requirement(self):
        paths, plan, _, _ = self.fixture()
        book = load_workbook(paths["template_path"])
        instruction = "Write source columns X and Y for rows with X > 1 in B2:C2."
        book["Audit"]["C2"] = instruction
        book.save(paths["template_path"])
        book.close()
        plan["template_sha256"] = inspect_template(paths["template_path"])["sha256"]
        plan["tasks"][0]["operation"]["filters"] = [{"field": "X", "op": "gt", "value": "1"}]
        plan["tasks"][0]["requirement_refs"] = [{"sheet": "Audit", "cell": "C2", "text": instruction}]
        from getittaxed.requirements import make_manifest
        plan["requirement_manifest"] = make_manifest(inspect_template(paths["template_path"]), [{"sheet":"Audit", "target":"B2", "metric":"table",
            "description":"Copy requested source rows",
            "output_columns":[{"heading":name,"role":"value","refs":[{"sheet":"Audit","cell":"C2"}]} for name in ("X","Y")], "refs":[{"sheet":"Audit","cell":"C2","text":instruction}]}])
        Path(paths["plan_path"]).write_text(json.dumps(plan))
        run = self.app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        record = wait_for(self.app, run)
        self.assertEqual(record["status"], "verified", record["issues"])
        book = load_workbook(record["reports"][0], data_only=True)
        self.assertEqual(book["Audit"]["C2"].value, 4)
        self.assertEqual(book["Audit"]["E2"].value, 8)
        book.close()


class ServiceWaitDiagnostics(unittest.TestCase):
    def test_timeout_preserves_selected_state_before_cancelling(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        run_id = "a" * 32
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "runs" / run_id
            directory.mkdir(parents=True)
            path = directory / "run.json"
            path.write_text(json.dumps({"status": "planning", "progress": {"message": "Interpreting fixture"},
                                        "settings": {"api_key": "DO_NOT_EXPORT"}, "reports": [], "issues": []}))
            (directory / "planning-checkpoints.json").write_text(json.dumps({
                "plan:page:1": {"attempts": 1, "in_flight": True, "proposal": {"secret": "DO_NOT_EXPORT"}}}))
            owner = threading.current_thread()
            app = SimpleNamespace(data_dir=root, active={run_id: (None, owner)}, lock=threading.RLock(),
                                  foreground_leases={}, supervisors={owner}, supervisor_failures={}, record=Mock())
            def cancel(identity):
                self.assertEqual(identity, run_id)
                path.write_text(json.dumps({"status": "cancelled"}))
                app.active.clear()
            app.cancel = Mock(side_effect=cancel)
            self.assertEqual(wait_for.__defaults__, (30,))
            with patch.object(time, "monotonic", side_effect=[10, 41, 41.25]), patch.object(time, "sleep") as sleep:
                with self.assertRaisesRegex(AssertionError, "Audit supervisor failed to settle within the test deadline") as raised:
                    wait_for(app, run_id)
            detail = str(raised.exception).split("\nPre-cancel state: ", 1)[1]
            observed = json.loads(detail)
            self.assertEqual(observed["run"]["status"], "planning")
            self.assertEqual(observed["run"]["progress"]["message"], "Interpreting fixture")
            self.assertEqual(observed["planning_checkpoints"]["plan:page:1"], {"attempts": 1, "in_flight": True})
            self.assertTrue(observed["observed_before_original_cancel"])
            self.assertEqual(observed["elapsed_wait_seconds"], 31.25)
            self.assertTrue(observed["active_owner"]["present"])
            self.assertEqual(observed["parent"]["scope"], "parent_process_only")
            self.assertNotIn("DO_NOT_EXPORT", detail)
            self.assertLessEqual(len(detail), 65536)
            self.assertEqual(json.loads(path.read_text())["status"], "cancelled")
            app.cancel.assert_called_once_with(run_id)
            app.record.assert_not_called()
            sleep.assert_not_called()

    def test_observation_errors_still_cancel_and_fail(self):
        import builtins
        from types import SimpleNamespace
        from unittest.mock import Mock
        import scripts.diagnose_service_release as diagnostics
        original_import = builtins.__import__
        run_id = "a" * 32
        for boundary, category in (("import", "ImportError"), ("snapshot", "RuntimeError"), ("encoding", "TypeError")):
            with self.subTest(boundary=boundary):
                app = SimpleNamespace(active={run_id: None}, cancel=Mock(), record=Mock())
                def import_module(name, *args, **kwargs):
                    if boundary == "import" and name == "scripts.diagnose_service_release":
                        raise ImportError("Injected observation import failure")
                    return original_import(name, *args, **kwargs)
                observation = patch.object(diagnostics, "snapshot", return_value={"phase": "before_original_cancel"},
                    side_effect=RuntimeError("Injected observation failure") if boundary == "snapshot" else None)
                original_encoder = json.dumps
                def encode(*args, **kwargs):
                    if boundary == "encoding":
                        raise TypeError("Injected diagnostic encoding failure")
                    return original_encoder(*args, **kwargs)
                with observation, patch.object(builtins, "__import__", side_effect=import_module), \
                        patch.object(json, "dumps", side_effect=encode), \
                        patch.object(time, "monotonic", side_effect=[10, 41, 41.25]):
                    with self.assertRaisesRegex(AssertionError, "Audit supervisor failed to settle within the test deadline") as raised:
                        wait_for(app, run_id)
                self.assertIn("Diagnostic unavailable: " + category, str(raised.exception))
                app.cancel.assert_called_once_with(run_id)
                app.record.assert_not_called()

    def test_successful_wait_returns_original_record_without_diagnostic_import(self):
        import builtins
        from types import SimpleNamespace
        from unittest.mock import Mock
        original_import = builtins.__import__
        def import_module(name, *args, **kwargs):
            if name == "scripts.diagnose_service_release":
                raise AssertionError("A successful wait must not import diagnostics")
            return original_import(name, *args, **kwargs)
        record = {"status": "verified"}
        app = SimpleNamespace(active={}, cancel=Mock(), record=Mock(return_value=record))
        with patch.object(builtins, "__import__", side_effect=import_module), patch.object(time, "monotonic", return_value=10), \
                patch.object(time, "sleep") as sleep:
            self.assertIs(wait_for(app, "a" * 32), record)
        app.record.assert_called_once_with("a" * 32)
        app.cancel.assert_not_called()
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
