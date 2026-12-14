"""Small-model protocol doubles. These tests do not attest a live model's quality."""
from __future__ import annotations

import copy
import csv
import json
import tempfile
import threading
import unittest
from contextlib import contextmanager, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill

from getittaxed.config import DEFAULTS
from getittaxed.guided_planning import complete_layout
from getittaxed.planning import (
    PlanningContractIncompatible, PlanningPaused, RequirementInventoryIncomplete,
    TemplatePlanner, inventory_inputs,
)
from getittaxed.planning_context import PlanningDocuments
from getittaxed.providers import ProviderUnavailable
from getittaxed.service import Application
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template

if __package__:
    from .test_service_release import wait_for
else:
    from test_service_release import wait_for


def inspections(directory):
    """Different industry, order, coordinates, threshold, scope and field names."""
    template = directory / "inspections.xlsx"
    book = Workbook()
    summary = book.active
    summary.title = "Totals"
    fill = PatternFill("solid", fgColor="F4DDEA")
    for row, label in ((10, "Total hours"), (14, "Count of selected inspections"),
                       (17, "Mean hours"), (18, "Commentary")):
        summary.cell(row, 5, label)
        summary.cell(row, 6).fill = fill
    summary["F17"] = "=F10/F14"
    detail = book.create_sheet("Visits")
    detail["G5"] = "Inspections where Delay >= 17"
    for col, label in enumerate(("Hours", "Delay", "Ticket"), 7):
        detail.cell(6, col, label)
        detail.cell(7, col).fill = fill
    settings = book.create_sheet("Control")
    for row, (key, value) in enumerate((
        ("Branches", "Identify from current source"),
        ("Audit period", "2032-01-01 to 2032-02-29"),
        ("Selection", "Select inspections where Delay >= 17. Keep all records. Input row 1 has headings."),
        ("Organisation", "River Cooperative"),
    ), 11):
        settings.cell(row, 4, key)
        settings.cell(row, 5, value)
    book.save(template)
    book.close()
    source = directory / "readings"
    source.mkdir()
    with (source / "readings.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Posting date", "Hours", "Organisation", "Ticket", "Delay", "Branch name"])
        for row in [
            ("2032-01-01", "2.5", "River Cooperative", "K-1", 17, "Hill"),
            ("2032-01-01", "2.5", "River Cooperative", "K-1", 17, "Hill"),
            ("2032-02-29", "7", "River Cooperative", "K-2", 18, "Hill"),
            ("2032-02-28", "8", "River Cooperative", "R-1", 17, "Valley"),
            ("2032-03-01", "80", "River Cooperative", "K-3", 99, "Hill"),
            ("2032-02-29", "90", "Other Cooperative", "K-4", 20, "Hill"),
            ("2032-01-13", "99", "River Cooperative", "R-2", 16, "Valley"),
        ]:
            writer.writerow(row)
    return dict(template_path=str(template), source_path=str(source), output_dir=str(directory / "reports"),
                execution_mode="agentic")


INVENTORY = {"period_cell": "Control!E12", "company_cell": "Control!E14", "comparison": ">=",
             "duplicates": "preserve", "branches": "discover", "output_1": "sum", "output_2": "count",
             "output_3": "expression", "output_4": "observation", "output_5": "table"}
MAPPING = {"company": "Organisation", "date": "Posting date", "branch": "Branch name",
           "source_row": "header", "column_1": "Hours", "column_2": "Delay", "column_3": "Ticket"}


class LimitedModel:
    settings = {"execution_mode": "agentic", "execution_mode_contract": 1}

    def __init__(self):
        self.calls = []
        self.inventory = INVENTORY
        self.mapping = MAPPING
        self.review = {"accepted": True, "issues": []}

    def request_json(self, role, prompt, body, schema):
        self.calls.append((role, copy.deepcopy(body), schema))
        if "proposal" in body:
            if isinstance(self.review, Exception):
                raise self.review
            return copy.deepcopy(self.review)
        if "decision_context" not in body:
            # Even varying working notes cannot buy another attempt or run the
            # first retrieval loop through the entire model-call budget.
            return {"read": {"document": "workbook-index", "page": 1},
                    "notes": f"Reading index again on call {len(self.calls)}" if body.get("attempt") == 1
                    and body["input"]["phase"] == "inventory" else "Request index."}
        if body["input"]["phase"] == "inventory":
            return copy.deepcopy(self.inventory)
        return copy.deepcopy(self.mapping)


@contextmanager
def local_service(directory, model):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.loads(data["messages"][-1]["content"])
            answer = model.request_json(data["model"], data["messages"][0]["content"], body, data["format"])
            wire = json.dumps({"done": True, "done_reason": "stop",
                               "message": {"content": json.dumps(answer)}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)

    app = Application(directory)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        roles = ["planner", "verifier", "repair"]
        profiles = [{"id": role, "name": role, "model": role, "protocol": "ollama",
                     "base_url": f"http://127.0.0.1:{server.server_port}", "max_output_tokens": 8192}
                    for role in roles]
        try:
            app.store.save({**copy.deepcopy(DEFAULTS), "max_tool_calls": 24, "max_workers": 1,
                            "profiles": profiles, "roles": {role: role for role in roles}})
            yield app
        finally:
            app.shutdown()
            server.shutdown()
            thread.join(3)


class GuidedPlanning(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.params = inspections(self.directory)
        self.template = inspect_template(self.params["template_path"])
        self.inventory = index_sources(self.params["source_path"], self.directory / "cache")
        self.gateway = LimitedModel()
        self.root = self.directory / "run"
        self.root.mkdir()

    def build(self):
        return TemplatePlanner(self.gateway, self.root).build(self.template, self.inventory)

    def test_retrieval_loop_repaired_and_saved_by_actual_agentic_service(self):
        with local_service(self.directory / "state", self.gateway) as app:
            run_id = app.dispatch("audit.start", self.params)["run_id"]
            record = wait_for(app, run_id, timeout=60)
            self.assertEqual(record["status"], "verified", record.get("issues"))
            self.assertIsNone(record["imported_plan_path"])
            self.assertEqual(record["execution_mode"], "agentic")
            self.assertEqual(record["summary"]["repairs"], 0)
            originals = [("Hill", [("K-1", 2.5, 17), ("K-1", 2.5, 17), ("K-2", 7, 18)]),
                         ("Valley", [("R-1", 8, 17)])]
            branches = {b["scope"]["branch"]: b for b in record["completed_branches"]}
            self.assertEqual(set(branches), {name for name, _ in originals})
            for name, expected in originals:
                with closing(load_workbook(branches[name]["report"], read_only=True, data_only=True)) as book:
                    rows = list(book["Visits"].iter_rows(min_row=7, min_col=7, max_col=9, values_only=True))
                    self.assertEqual(rows, [(hours, delay, ticket) for ticket, hours, delay in expected])
                    output = book["Totals"]
                    self.assertEqual(output["F10"].value, sum(row[1] for row in expected))
                    self.assertEqual(output["F14"].value, len(expected))
                    self.assertEqual(output["F17"].value, sum(row[1] for row in expected) / len(expected))
                    self.assertIn("Selected row count", output["F18"].value)
            self.assertEqual(len(self.gateway.calls), 9)
            decisions = [(role, body) for role, body, _ in self.gateway.calls if "decision_context" in body]
            self.assertEqual([role for role, _ in decisions], ["planner", "verifier", "verifier", "planner", "verifier"])
            self.assertEqual(decisions[0][1]["input"]["workbook"], decisions[2][1]["input"]["workbook"])
            self.assertNotIn("proposal", decisions[2][1])
            self.assertEqual(decisions[2][1]["input"]["inventory_origin"], "blind_verifier")
            self.assertEqual(len(decisions[1][1]["proposal"]["requirements"]), 5)
            self.assertEqual(len(decisions[4][1]["proposal"]["tasks"]), 4)
            self.assertEqual(decisions[4][1]["decision_context"]["original_workbook"],
                             decisions[0][1]["input"]["workbook"])

    def test_rejected_both_passes_stay_paused_and_cannot_restart_attempts(self):
        self.gateway.inventory = {**INVENTORY, "comparison": ">"}
        with self.assertRaises(RequirementInventoryIncomplete):
            self.build()
        first = len(self.gateway.calls)
        state = json.loads((self.root / "planning-checkpoints.json").read_text())
        self.assertEqual([v["attempts"] for v in state.values()], [4, 4])
        self.assertTrue(all(not v.get("accepted") for v in state.values()))
        self.assertFalse((self.root / "requirement-manifest.json").exists())
        self.gateway.inventory = INVENTORY
        with self.assertRaises(RequirementInventoryIncomplete):
            self.build()
        self.assertEqual(len(self.gateway.calls), first)

    def test_completed_decisions_are_rechecked_before_reuse(self):
        first = self.build()
        calls = len(self.gateway.calls)
        self.assertEqual(self.build(), first)
        path = self.root / "planning-checkpoints.json"
        state = json.loads(path.read_text())
        state["plan:page:1"]["value"]["tasks"][0]["operation"]["field"] = "Delay"
        path.write_text(json.dumps(state), encoding="utf-8")
        with self.assertRaisesRegex(PlanningPaused, "accepted proposal"):
            self.build()
        self.assertEqual(len(self.gateway.calls), calls)

    def test_refused_semantic_review_cannot_complete_inventory(self):
        self.gateway.review = {"accepted": False, "issues": [{"reason": "The original selection is unclear."}]}
        planner = TemplatePlanner(self.gateway, self.root)
        planner._prepare(self.template, self.inventory)
        _, _, issues = planner.inventory_requirements(self.template, allow_partial=True, for_execution=True)
        self.assertFalse(planner.state["inventory:page:1"].get("accepted"))
        self.assertTrue(planner.state["inventory:blind:page:1"]["accepted"])
        self.assertIn("inventory_page_unresolved", {i["category"] for i in issues})
        self.assertFalse(json.loads((self.root / "inventory-progress.json").read_text())["complete"])

    def test_wrong_scope_uncertainty_and_incomplete_selection_cannot_turn_into_tasks(self):
        for i, decision in enumerate(({"company_cell": INVENTORY["period_cell"]}, {"branches": "named"},
                                      {"duplicates": "remove"}, {"output_4": "uncertain"},
                                      {"output_5": "sum"}, {"output_6": "expression"})):
            with self.subTest(decision=decision):
                self.root = self.directory / f"malformed{i}"
                self.root.mkdir()
                self.gateway = LimitedModel()
                self.gateway.inventory = {**INVENTORY, **decision}
                with self.assertRaises(RequirementInventoryIncomplete):
                    self.build()
                self.assertFalse(any("proposal" in data for _, data, _ in self.gateway.calls))

    def test_sample_retrieval_loop_and_aliases_reach_independent_saved_oracle(self):
        self.gateway.inventory = {
            "company_cell": "Scope and instructions!B2", "period_cell": "Scope and instructions!B3",
            "comparison": ">", "branches": "discover", "duplicates": "preserve", "output_1": "table",
            "output_2": "count", "output_3": "sum", "output_4": "expression", "output_5": "observation"}
        self.gateway.mapping = {"company": "Company", "branch": "Branch", "date": "Date",
                                "source_row": "header", "column_1": "Transaction", "column_2": "Quantity",
                                "column_3": "Amount"}
        with local_service(self.directory / "service", self.gateway) as app:
            run_id = app.dispatch("models.acceptance.start", {})["run_id"]
            record = wait_for(app, run_id, timeout=60)
            self.assertTrue(record["model_acceptance"])
            self.assertIsNone(record["imported_plan_path"])
            self.assertEqual(record["status"], "verified", record.get("issues"))
            self.assertEqual(record["summary"]["branches"], 2)
            self.assertEqual(record["summary"]["verified_cells"], 20)
            self.assertEqual(record["summary"]["unresolved_cells"], 0)
            self.assertNotIn("expected-results.json", json.dumps(self.gateway.calls))

    def test_unavailable_review_preserves_proposal_and_fingerprint(self):
        self.gateway.review = ProviderUnavailable("Review disconnected.")
        with self.assertRaises(PlanningPaused):
            self.build()
        receipt = self.root / "planning-checkpoints.json"
        before = receipt.read_bytes()
        checkpoint = json.loads(before)["inventory:page:1"]
        self.assertEqual(checkpoint["decisions"], INVENTORY)
        self.assertEqual(checkpoint["attempts"], 2)
        requests = len(self.gateway.calls)
        with patch("getittaxed.guided_planning.INVENTORY_PROMPT", "Changed response form"):
            with self.assertRaises(PlanningContractIncompatible):
                self.build()
        self.assertEqual(receipt.read_bytes(), before)
        self.assertEqual(len(self.gateway.calls), requests)
        self.gateway.review = {"accepted": True, "issues": []}
        plan = self.build()
        self.assertEqual(plan["issues"], [])
        self.assertEqual(self.gateway.calls[requests][1]["proposal"], checkpoint["proposal"])
        self.assertEqual(json.loads(receipt.read_bytes())["inventory:page:1"]["attempts"], 2)

    def test_unsupported_layout_or_unseen_evidence_uses_full_language(self):
        pages = next(inventory_inputs(PlanningDocuments(self.template, {})))["workbook"]
        self.assertIsNotNone(complete_layout(self.template, pages))
        self.assertIsNone(complete_layout(self.template, pages[:-1]))
        for mutation in ("extra_clause", "wrong_boundary", "note", "different_period", "merged"):
            with self.subTest(mutation=mutation):
                changed = copy.deepcopy(self.template)
                summary, detail, settings = changed["sheets"]
                fields = {c["address"]: c for c in settings["cells"]}
                if mutation == "extra_clause":
                    fields["E13"]["value"] += " Exclude cancellations."
                if mutation == "wrong_boundary":
                    detail["cells"][0]["value"] = "Inspections where Delay > 17"
                if mutation == "note":
                    summary["instructions"] = [{"kind": "comment", "cell": "F10", "text": "Use another entity."}]
                if mutation == "different_period":
                    fields["E12"]["value"] += " or last year"
                if mutation == "merged":
                    detail["merged_ranges"] = ["G5:I5"]
                original = next(inventory_inputs(PlanningDocuments(changed, {})))["workbook"]
                self.assertIsNone(complete_layout(changed, original))

    def test_changed_heading_or_role_cannot_be_authorized_by_model_approval(self):
        for i, decision in enumerate(({"column_1": "Ticket", "column_3": "Hours"},
                                      {"source_row": "record"}, {"branch": "Posting date"},
                                      {"column_3": "Hours"}, {"column_3": "not offered"})):
            with self.subTest(decision=decision):
                self.root = self.directory / f"case{i}"
                self.root.mkdir()
                self.gateway = LimitedModel()
                self.gateway.mapping = {**MAPPING, **decision}
                plan = self.build()
                self.assertTrue(all(t["kind"] == "unresolved" for t in plan["tasks"] if t["target"] != "F17"))
                self.assertFalse(any(c[1].get("proposal", {}).get("tasks") for c in self.gateway.calls))


if __name__ == "__main__":
    unittest.main()
