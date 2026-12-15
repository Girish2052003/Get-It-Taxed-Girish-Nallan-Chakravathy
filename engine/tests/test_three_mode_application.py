"""Actual spawned audit runs and saved reports; the loopback AI is a protocol fixture.

Expected financial values are authored from the three physical input rows. The
fixture is not evidence about the quality of any real language model.
"""

import copy
import json
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

import getittaxed.service as service
from getittaxed.config import DEFAULTS
from getittaxed.planning import TemplatePlanner
from getittaxed.providers import ProviderGateway
from getittaxed.service import Application


def isolated_deterministic_worker(data_dir, run_id, cancel, events):
    counts = {"agent_construction": 0, "provider_request": 0}
    def reject_agent(*args, **kwargs):
        counts["agent_construction"] += 1
        raise AssertionError("An agent was constructed inside deterministic execution")
    def reject_provider(*args, **kwargs):
        counts["provider_request"] += 1
        raise AssertionError("A provider was invoked inside deterministic execution")
    try:
        with patch.object(TemplatePlanner, "__init__", reject_agent), patch.object(ProviderGateway, "prepare_json_request", reject_provider):
            service._run_process(data_dir, run_id, cancel, events)
    finally:
        (Path(data_dir) / "runs" / run_id / "isolation-observation.json").write_text(json.dumps(counts))


@contextmanager
def fixture_provider(*, unavailable=False, request_tool=False, interrupt_first_review=False, repair=None):
    state = {"requests": [], "tool_requested": False}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = json.loads(body["messages"][-1]["content"])
            state["requests"].append(data)
            if interrupt_first_review and "proposal" in data and not state.get("interrupted"):
                state["interrupted"] = True
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "200")
                self.end_headers()
                self.wfile.write(b'{"choices":[')
                self.close_connection = True
                return
            if unavailable:
                self.send_response(503)
                self.end_headers()
                return
            if "candidate_calculations" in data.get("decision_context", {}) and "proposal" not in data:
                answer = {}
                for number, task in data["decision_context"]["candidate_calculations"].items():
                    count = task["target"] == "B6"
                    answer["measure_" + number] = "count" if count else "sum"
                    answer["column_" + number] = ("all selected rows" if count else
                                                  "Status" if repair == "wrong" else "Amount")
            elif "proposal" in data:
                answer = {"accepted": True, "issues": []}
                if repair == "reject" and "candidate_calculations" in data.get("decision_context", {}):
                    answer["accepted"] = False
            elif repair and "input" not in data:
                # A later task repair has no independent support in this rejection test.
                answer = {"operation": {"type": "unresolved", "category": "ambiguous",
                                        "reason": "The mapping still needs review."}}
            elif data["input"]["phase"] == "inventory":
                refs = {(page["name"], record["cell"]["address"]): {"ref_id": record["ref_id"]}
                        for page in data["input"]["workbook"] for record in page["entries"] if "cell" in record}
                answer = {"scope": {}, "requirements": [
                    {"sheet": "Summary", "target": target, "metric": metric, "description": text,
                     "refs": [refs["Summary", address]]}
                    for address, target, metric, text in (("A1", "B5", "sum", "Sum the Amount column."),
                                                        ("A2", "B6", "count", "Count all source rows."))], "issues": []}
                if ("Summary", "A3") in refs:
                    answer["requirements"].append({"sheet": "Summary", "target": "B7", "metric": "sum",
                        "description": "Sum Amount for Status approved.", "refs": [refs["Summary", "A3"]]})
            else:
                requirements = data["input"]["requirements"]
                if repair:
                    # The model names the right output but sends a string for the operation.
                    answer = {"tasks": [{"sheet": "Summary", "target": "B5", "id": "m",
                                         "depends_on": [], "operation": "sum"}], "cells": [], "issues": []}
                elif request_tool and not state["tool_requested"]:
                    state["tool_requested"] = True
                    answer = {"deterministic": {"action": "compile", "requirement_id": requirements[0]["id"]},
                              "notes": "Request a current-source declarative candidate for independent review."}
                else:
                    families = data["input"]["sources"]["family_index"]["entries"]
                    table_id = next(item["table_id"] for item in families if {"Amount", "Status"} <= set(item["columns"]))
                    tasks, cells = [], []
                    for requirement in requirements:
                        target = requirement["target"]
                        operation = {"type": "aggregate", "table_id": table_id,
                                     "aggregate": "count" if target == "B6" else "sum"}
                        if target != "B6":
                            operation["field"] = "Amount"
                        if target == "B7":
                            operation["filters"] = [{"field": "Status", "op": "eq", "value": "approved"}]
                        identity = "Summary!" + target
                        tasks.append({"id": identity, "sheet": "Summary", "target": target, "kind": "aggregate",
                                      "depends_on": [], "requirement_refs": requirement["refs"], "operation": operation})
                        cells.append({"sheet": "Summary", "cell": target, "kind": "output", "task_id": identity,
                                      "reason": "Assigned current requirement."})
                    answer = {"tasks": tasks, "cells": cells, "issues": []}
            wire = json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


class ThreeModeApplicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        (self.source / "renamed-input.json").write_text(json.dumps([
            {"Amount": "4.50", "Status": "approved"},
            {"Amount": "2.25", "Status": "pending"},
            {"Amount": "4.50", "Status": "approved"}]))
        self.template = self.root / "current.xlsx"
        self.book = Workbook()
        self.book.active.title = "Summary"
        self.book.active["A1"] = "Write sum of Amount in B5"
        self.book.active["A2"] = "Write count of rows in B6"

    def run_mode(self, mode, port=None, *, isolated=False):
        self.book.save(self.template)
        app = Application(self.root / (mode + "-app"))
        self.addCleanup(app.shutdown)
        settings = {**copy.deepcopy(DEFAULTS), "max_workers": 1, "adaptive_concurrency": False,
                    "task_timeout_seconds": 20, "run_timeout_seconds": 120}
        if port:
            settings["profiles"] = [{"id": "fixture", "name": "Protocol fixture", "protocol": "openai_chat",
                "base_url": f"http://127.0.0.1:{port}/v1", "model": "fixture", "max_output_tokens": 8192,
                "capabilities": {"structured_output": False, "reasoning_efforts": []}}]
            settings["roles"] = dict.fromkeys(("planner", "verifier", "repair"), "fixture")
        app.store.save(settings)
        if isolated:
            with patch.object(service, "_run_process", isolated_deterministic_worker):
                started = app.start({"template_path": str(self.template), "source_path": str(self.source),
                                     "output_dir": str(self.root / (mode + "-reports")), "execution_mode": mode, "guided_output": True})
                record = self.wait(app, started["run_id"])
        else:
            started = app.start({"template_path": str(self.template), "source_path": str(self.source),
                                 "output_dir": str(self.root / (mode + "-reports")), "execution_mode": mode, "guided_output": True})
            record = self.wait(app, started["run_id"])
        self.assertEqual(mode, record["execution_mode"])
        return app, record

    def wait(self, app, run_id):
        deadline = time.monotonic() + 120
        while run_id in app.active and time.monotonic() < deadline:
            time.sleep(.025)
        if run_id in app.active:
            app.cancel(run_id)
            self.fail("The actual audit did not finish inside its bounded acceptance deadline")
        return app.record(run_id)

    def values(self, record):
        self.assertTrue(record["reports"], record)
        book = load_workbook(record["reports"][0], data_only=True)
        try:
            values = [book["Summary"][cell].value for cell in ("B5", "B6", "B7")]
            self.assertEqual([record["result_workbook"]], record["filled_templates"])
            delivered = load_workbook(record["result_workbook"], data_only=True)
            self.assertEqual(values, [delivered["Summary"][cell].value for cell in ("B5", "B6", "B7")])
            self.assertTrue(delivered["Audit status"]["B1"].value.lower().startswith(record["status"]))
            delivered.close()
            return values
        finally:
            book.close()

    def test_equivalent_saved_reports_and_actual_deterministic_isolation(self):
        outputs = {}
        for mode in ("deterministic", "hybrid", "agentic"):
            with self.subTest(mode=mode), fixture_provider(request_tool=mode == "agentic") as (port, observed):
                app, record = self.run_mode(mode, port, isolated=mode == "deterministic")
                self.assertEqual("verified", record["status"], record.get("issues"))
                outputs[mode] = self.values(record)
                self.assertEqual([11.25, 3, None], outputs[mode])
                if mode != "agentic":
                    self.assertEqual([], observed["requests"])
                else:
                    compact = app.dispatch("audit.status", {"run_id": record["run_id"], "compact": True})
                    self.assertTrue(any(event["summary"].get("requirements") == 2 for event in compact["usage"]["events"]))
                    self.assertTrue(any(event["summary"].get("accepted") is True for event in compact["usage"]["events"]))
                    self.assertNotIn("Sum the Amount column", json.dumps(compact["usage"]))
                    self.assertTrue(observed["tool_requested"])
                    self.assertTrue(observed["requests"])
                directory = app._run_path(record["run_id"])
                advice = [json.loads(path.read_text())["advice"] for path in (directory / "intelligence-context").glob("*.json")]
                self.assertTrue(advice, "All modes must invoke the existing AICL service")
                self.assertTrue(any(action.get("status") == "executed" for item in advice for action in item.get("actions", [])))
                if mode == "deterministic":
                    self.assertEqual({"agent_construction": 0, "provider_request": 0},
                                     json.loads((directory / "isolation-observation.json").read_text()))
                    attempts = sum(event["kind"] == "attempt.started" for event in app.ledger.events(record["run_id"]))
                    app.resume(record["run_id"])
                    self.assertEqual("verified", self.wait(app, record["run_id"])["status"])
                    self.assertEqual(attempts, sum(event["kind"] == "attempt.started" for event in app.ledger.events(record["run_id"])))
                app.shutdown()
        self.assertEqual(outputs["deterministic"], outputs["agentic"])

    def test_real_http_disconnect_during_review_finishes_in_both_ai_modes(self):
        self.book.active["A3"] = "Write sum of Amount for the approved cohort in B7"
        for mode in ("agentic", "hybrid"):
            with self.subTest(mode=mode), fixture_provider(interrupt_first_review=True) as (port, observed):
                app, record = self.run_mode(mode, port)
                self.assertTrue(observed["interrupted"])
                requests = observed["requests"]
                first = next(i for i, body in enumerate(requests) if "proposal" in body)
                self.assertEqual(requests[first], requests[first + 1])
                self.assertEqual("verified", record["status"], str(record["issues"])[:500])
                self.assertEqual([11.25, 3, 9], self.values(record))
                receipt = app.dispatch("audit.status", {"run_id": record["run_id"], "compact": True})
                self.assertEqual(len(requests), receipt["usage"]["requests"])
                self.assertEqual(len(requests) - 1, receipt["usage"]["responses"])

    def test_invalid_operation_can_be_repaired_by_checking_the_compiled_source_choices(self):
        with fixture_provider(repair="select") as (port, observed):
            app, record = self.run_mode("agentic", port)
        self.assertEqual("verified", record["status"], str(record.get("issues"))[:400])
        self.assertEqual([11.25, 3, None], self.values(record))
        guided = [item for item in observed["requests"] if "candidate_calculations" in item.get("decision_context", {})]
        self.assertEqual(len(guided), 2)
        self.assertEqual(guided[0]["attempt"], 2)
        self.assertIn("operation must be an object", guided[0]["previous_failure"])
        self.assertIn("proposal", guided[1])
        state = json.loads((app._run_path(record["run_id"]) / "planning-checkpoints.json").read_bytes())["plan:page:1"]
        self.assertTrue(state["accepted"])
        self.assertEqual(state["attempts"], 2)
        self.assertCountEqual(state["decisions"].values(), ["sum", "count", "Amount", "all selected rows"])

    def check_rejected_choice(self, repair):
        with fixture_provider(repair=repair) as (port, observed):
            app, record = self.run_mode("agentic", port)
        self.assertNotEqual("verified", record["status"])
        self.assertEqual(record.get("summary", {}).get("verified_cells", 0), 0)
        guided = [r for r in observed["requests"] if "candidate_calculations" in r.get("decision_context", {})]
        self.assertEqual(len(guided), 1 if repair == "wrong" else 2)
        state = json.loads((app._run_path(record["run_id"]) / "planning-checkpoints.json").read_bytes())["plan:page:1"]
        self.assertFalse(state.get("accepted"))
        self.assertEqual(state["attempts"], 4)

    def test_wrong_column_cannot_approve_compiled_calculation(self):
        self.check_rejected_choice("wrong")

    def test_reviewer_can_reject_compiled_calculation(self):
        self.check_rejected_choice("reject")

    def test_hybrid_escalates_only_unclear_requirement(self):
        self.book.active["A3"] = "Write sum of Amount for the approved cohort in B7"
        with fixture_provider() as (port, observed):
            app, record = self.run_mode("hybrid", port)
        self.assertEqual("verified", record["status"], record.get("issues"))
        self.assertEqual([11.25, 3, 9], self.values(record))
        plans = [item["input"] for item in observed["requests"] if item.get("input", {}).get("phase") == "plan"]
        self.assertEqual(1, len(plans))
        self.assertEqual(["B7"], [item["target"] for item in plans[0]["requirements"]])
        plan = json.loads((app._run_path(record["run_id"]) / "plan.json").read_text())
        self.assertTrue(all(task.get("deterministic") for task in plan["tasks"] if task["target"] in {"B5", "B6"}))

    def test_hybrid_provider_failure_keeps_verified_local_financial_work(self):
        self.book.active["A3"] = "Write sum of Amount for the approved cohort in B7"
        with fixture_provider(unavailable=True) as (port, observed):
            app, record = self.run_mode("hybrid", port)
        self.assertEqual("partial", record["status"], record.get("issues"))
        self.assertEqual([11.25, 3, None], self.values(record))
        self.assertGreater(record["summary"]["unresolved_cells"], 0)
        self.assertTrue(observed["requests"])


if __name__ == "__main__":
    unittest.main()
