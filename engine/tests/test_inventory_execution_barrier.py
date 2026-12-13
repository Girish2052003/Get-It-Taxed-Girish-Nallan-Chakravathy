"""Incomplete global requirements must not become repairable financial work."""

import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

import getittaxed.service as service
from getittaxed.contracts import PlanError
from getittaxed.planning import TemplatePlanner
from getittaxed.service import Application

if __package__:
    from .test_service_release import model_settings, wait_for
else:
    from test_service_release import model_settings, wait_for


def forbid_financial_dispatch(data_dir, run_id, cancel, events):
    def forbidden(*args, **kwargs):
        (Path(data_dir) / "runs" / run_id / "unexpected-financial-dispatch").write_text("called")
        raise AssertionError("Unresolved global requirements cannot dispatch or repair financial tasks")

    with patch.object(service, "run_tasks", forbidden):
        service._run_process(data_dir, run_id, cancel, events)


def fail_before_complete_inventory(data_dir, run_id, cancel, events):
    def failed(*args, **kwargs):
        raise PlanError("The complete original workbook inventory could not be prepared.")

    with patch.object(TemplatePlanner, "build", failed):
        forbid_financial_dispatch(data_dir, run_id, cancel, events)


@contextmanager
def inventory_endpoint(mode):
    requests = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            data = json.loads(body["messages"][-1]["content"])
            requests.append(data)
            if "proposal" in data:
                result = {"accepted": True, "issues": []}
            else:
                original = data["input"]
                pages = original["workbook"]
                ids = {(page["name"], record["cell"]["address"]): {"ref_id": record["ref_id"]}
                       for page in pages for record in page["entries"] if "cell" in record}
                refs = [ids["Totals", "A1"]] if ("Totals", "A1") in ids else []
                requirements = [{"sheet": "Totals", "target": "B2", "metric": "sum",
                                 "description": "Sum the requested current amount.", "refs": refs}]
                scope = {}
                if mode == "incomplete":
                    requirements = requirements if any(page["name"] == "Totals" for page in pages) else []
                    if any(page["name"] == "Global rules" and page["page"] == 1 for page in pages):
                        # The model repeatedly misidentifies the company on
                        # the global instruction page. Later pages are valid.
                        scope = {"company": "Invented identity", "metadata": {
                            "requirement_refs": [ids["Global rules", "A1"]]}}
                else:
                    period_cell = "A4" if original.get("inventory_origin") == "blind_verifier" else "A3"
                    scope = {"companies": [{"company": "Copper Supply", "metadata": {
                        "requirement_refs": [ids["Totals", "A2"]],
                        "period_refs": [ids["Totals", period_cell]]}}]}
                result = {"scope": scope, "requirements": requirements, "issues": []}
            wire = json.dumps({"choices": [{"message": {"content": json.dumps(result)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


class InventoryExecutionBarrier(unittest.TestCase):
    def run_case(self, mode):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        source = root / "sources"
        source.mkdir()
        (source / "current.csv").write_text(
            "Company,Date,Amount\nCopper Supply,2027-02-01,10.00\n"
            "Copper Supply,2027-05-01,20.00\nOther Company,2027-02-01,90.00\n", encoding="utf-8")
        book = Workbook()
        sheet = book.active
        if mode == "incomplete":
            sheet.title = "Global rules"
            sheet["A1"] = "Company Copper Supply is the only requested audit company."
            for row in range(2, 12):
                sheet.cell(row, 1, "Additional current instructions. " * 30)
            sheet = book.create_sheet("Totals")
        else:
            sheet.title = "Totals"
            sheet["A2"] = "Company Copper Supply"
            sheet["A3"] = "2027-01-01 to 2027-03-31"
            sheet["A4"] = "2027-01-01 to 2027-06-30"
        sheet["A1"] = "Sum Amount for the requested company and audit period."
        sheet["B2"] = 777
        path = root / "master.xlsx"
        book.save(path)
        app = Application(root / "application")
        app._process_target = fail_before_complete_inventory if mode == "preparation" else forbid_financial_dispatch
        self.addCleanup(app.shutdown)
        with inventory_endpoint(mode) as (port, requests):
            app.store.save(model_settings(port, planning_page_bytes=2048,
                                          max_tool_calls=1000, max_tokens_per_run=10000000))
            run = app.start({"execution_mode": "agentic", "template_path": str(path), "source_path": str(source),
                             "output_dir": str(root / "reports")})["run_id"]
            record = wait_for(app, run)
            directory = app._run_path(run)
            self.assertFalse((directory / "unexpected-financial-dispatch").exists(),
                             "The service attempted financial execution from incomplete global requirements")
            self.assertEqual(record["status"], "waiting", record["issues"])
            self.assertEqual(record["reports"], [])
            self.assertFalse((directory / "plan.json").exists())
            self.assertFalse((directory / "publication-policy.json").exists())
            self.assertFalse((directory / "requirement-manifest.json").exists())
            progress = (json.loads((directory / "inventory-progress.json").read_text())
                        if mode != "preparation" else {"complete": False})
            self.assertFalse(progress["complete"])
            checkpoint_path = directory / "planning-checkpoints.json"
            checkpoints = checkpoint_path.read_bytes() if checkpoint_path.exists() else b"{}"
            calls = len(requests)
            app.resume(run)
            again = wait_for(app, run)
            self.assertEqual(again["status"], "waiting", again["issues"])
            self.assertEqual(checkpoint_path.read_bytes() if checkpoint_path.exists() else b"{}", checkpoints)
            self.assertEqual(len(requests), calls)
            self.assertFalse((directory / "unexpected-financial-dispatch").exists())
        return record, json.loads(checkpoints), progress

    def test_incomplete_global_page_retains_later_discovery_without_executable_recovery(self):
        record, checkpoints, progress = self.run_case("incomplete")
        self.assertEqual(record["issues"][0]["category"], "requirement_inventory_incomplete")
        self.assertEqual(checkpoints["inventory:page:1"]["attempts"], 4)
        self.assertTrue(any(value.get("accepted") and any(
            requirement["sheet"] == "Totals" for requirement in value["value"]["requirements"])
            for value in checkpoints.values()))
        self.assertTrue(any(outcome["status"] == "exhausted" for outcome in progress["outcomes"]))

    def test_conflicting_company_periods_cannot_repair_using_the_first_period(self):
        record, checkpoints, _ = self.run_case("conflict")
        self.assertEqual(record["issues"][0]["category"], "scope_ambiguous")
        self.assertTrue(all(value.get("accepted") for value in checkpoints.values()))

    def test_generic_preinventory_failure_cannot_enter_the_partial_financial_recovery_path(self):
        record, checkpoints, _ = self.run_case("preparation")
        self.assertEqual(record["issues"][0]["category"], "requirement_inventory_incomplete")
        self.assertEqual(checkpoints, {})


if __name__ == "__main__":
    unittest.main()
