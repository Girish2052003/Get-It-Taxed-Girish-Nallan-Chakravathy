"""Lossless inventory batches must fit native envelopes and retained budgets."""

import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import (
    BLIND_INVENTORY_LANGUAGE, INVENTORY_LANGUAGE, READ_LANGUAGE, READ_SCHEMA,
    SECURITY, PlanningBudgetInsufficient, PlanningPaused, TemplatePlanner, inventory_inputs,
)
from getittaxed.planning_context import PlanningDocuments, REQUEST_BYTES, wire_size
from getittaxed.planning_schemas import inventory_request_schema
from getittaxed.providers import ProviderUnavailable
from getittaxed.shared_budget import SharedBudget


def template(count=160):
    cells = [{"address": f"A{number}", "value": "Original contextual wording Ω " * 24}
             for number in range(1, count + 1)]
    sheets = [{"name": "Relocated current instructions", "cells": cells}]
    return {"sha256": fingerprint(sheets), "sheets": sheets}


class Counter:
    def __init__(self):
        self.calls = 0

    def snapshot(self):
        return {"calls": self.calls, "reserved_tokens": 0}


class InventoryGateway:
    def __init__(self, *, limit=1000, pause_blind=False, pause_review=False):
        self.settings = {"planning_page_bytes": 22000, "max_tool_calls": limit}
        self.budget = Counter()
        self.pause_blind = pause_blind
        self.pause_review = pause_review
        self.requests = []

    def request_json(self, role, system, body, schema):
        self.budget.calls += 1
        self.requests.append((role, system, copy.deepcopy(body), copy.deepcopy(schema)))
        if "proposal" in body:
            if self.pause_review:
                self.pause_review = False
                raise ProviderUnavailable("The review endpoint disconnected.")
            return {"accepted": True, "issues": []}
        if self.pause_blind and body["input"].get("inventory_origin") == "blind_verifier":
            self.pause_blind = False
            raise ProviderUnavailable("The independent endpoint disconnected.")
        return {"requirements": [], "scope": {}, "issues": []}


class InventoryCapacity(unittest.TestCase):
    def test_allowed_large_pages_are_split_before_native_prompt_ceiling_without_losing_originals(self):
        source = template()
        before = copy.deepcopy(source)
        documents = PlanningDocuments(source, {}, 22000)
        raw_batches = list(documents.workbook_pages())
        inputs = list(inventory_inputs(documents))
        self.assertEqual([p for batch in raw_batches for p in batch],
                         [p for item in inputs for p in item["workbook"]])
        for data in inputs:
            body = {"input": {**data, "inventory_origin": "blind_verifier"},
                    "previous_failure": None, "attempt": 1}
            prompt = SECURITY + INVENTORY_LANGUAGE + BLIND_INVENTORY_LANGUAGE + READ_LANGUAGE
            schema = inventory_request_schema(READ_SCHEMA, (sheet["name"] for sheet in documents.workbook))
            size = len(prompt.encode("utf-8")) + wire_size(body) + wire_size(schema) + 70
            self.assertLessEqual(size, REQUEST_BYTES)
        gateway = InventoryGateway()
        with tempfile.TemporaryDirectory() as directory:
            manifest, _, issues = TemplatePlanner(gateway, directory).inventory_requirements(source)
        self.assertEqual([], issues)
        self.assertEqual([], manifest["requirements"])
        self.assertEqual(3 * len(inputs), len(gateway.requests))
        self.assertEqual(before, source)

    def test_many_current_worksheet_names_are_counted_in_lossless_native_batching(self):
        sheets = [{"name": f"Current output {number:03d} ".ljust(31, "Z"), "cells": [
            {"address": "A1", "value": "Current evidence. " + "x" * 600}]} for number in range(100)]
        source = {"sha256": fingerprint(sheets), "sheets": sheets}
        before = copy.deepcopy(source)
        documents = PlanningDocuments(source, {}, 22000)
        original_pages = [page for batch in documents.workbook_pages() for page in batch]
        batches = list(inventory_inputs(documents))
        self.assertEqual(original_pages, [page for data in batches for page in data["workbook"]])
        schema = inventory_request_schema(READ_SCHEMA, (sheet["name"] for sheet in documents.workbook))
        prompt = SECURITY + INVENTORY_LANGUAGE + BLIND_INVENTORY_LANGUAGE + READ_LANGUAGE
        for data in batches:
            body = {"input": {**data, "inventory_origin": "blind_verifier"},
                    "previous_failure": None, "attempt": 1}
            self.assertLessEqual(len(prompt.encode("utf-8")) + wire_size(body) + wire_size(schema) + 70,
                                 REQUEST_BYTES)
        gateway = InventoryGateway()
        with tempfile.TemporaryDirectory() as directory:
            manifest, _, issues = TemplatePlanner(gateway, directory).inventory_requirements(source)
        self.assertEqual([], manifest["requirements"])
        self.assertEqual([], issues)
        self.assertEqual(3 * len(batches), len(gateway.requests))
        self.assertTrue(all(body["attempt"] == 1 for _, _, body, _ in gateway.requests if "input" in body))
        self.assertEqual(source, before)

    def test_generated_contract_that_cannot_fit_one_original_page_spends_no_attempt_or_call(self):
        sheets = [{"name": f"Current output {number:03d} ".ljust(31, "Z"), "cells": [
            {"address": "A1", "value": "Current original context."}]} for number in range(400)]
        source = {"sha256": fingerprint(sheets), "sheets": sheets}
        gateway = InventoryGateway()
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(gateway, directory)
            with self.assertRaisesRegex(PlanError, "original inventory document page.*native request limit"):
                planner.inventory_requirements(source)
            self.assertFalse((Path(directory) / "planning-checkpoints.json").exists())
        self.assertEqual(gateway.requests, [])
        self.assertEqual(gateway.budget.calls, 0)
        self.assertEqual(gateway.settings["planning_page_bytes"], 22000)

    def test_large_worksheet_enum_is_counted_before_dispatching_either_inventory_pass(self):
        sheets = [{"name": "帳" * 22 + str(number),
                   "cells": [{"address": "A1", "value": "Original context." * 50}]} for number in range(32)]
        source = {"sha256": fingerprint(sheets), "sheets": sheets}
        documents = PlanningDocuments(source, {}, 22000)
        full_schema = inventory_request_schema(READ_SCHEMA, (sheet["name"] for sheet in sheets))
        self.assertGreater(wire_size(full_schema), wire_size(inventory_request_schema(READ_SCHEMA)))
        gateway = InventoryGateway()
        with tempfile.TemporaryDirectory() as directory:
            TemplatePlanner(gateway, directory).inventory_requirements(source)
        original_pages = [page for group in documents.workbook_pages() for page in group]
        for role in ("planner", "verifier"):
            pages = []
            for sent_role, system, body, schema in gateway.requests:
                if sent_role != role or "proposal" in body:
                    continue
                self.assertEqual(full_schema, schema)
                self.assertLessEqual(len(system.encode("utf-8")) + wire_size(body) + wire_size(schema) + 70,
                                     REQUEST_BYTES)
                pages.extend(body["input"]["workbook"])
            self.assertEqual(original_pages, pages)

    def test_inadequate_request_budget_pauses_before_spending_or_creating_checkpoints(self):
        gateway = InventoryGateway(limit=2)
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(gateway, directory)
            with self.assertRaisesRegex(PlanningBudgetInsufficient, "at least 3.*only 2") as failure:
                planner.inventory_requirements(template(1))
            self.assertEqual([], gateway.requests)
            self.assertEqual(0, gateway.budget.calls)
            self.assertFalse((Path(directory) / "planning-checkpoints.json").exists())
            self.assertFalse((Path(directory) / "requirement-manifest.json").exists())
            self.assertEqual(2, gateway.settings["max_tool_calls"])
            receipt = json.loads((Path(directory) / "inventory-capacity.json").read_text())
            self.assertEqual("planning_budget_insufficient", failure.exception.category)
            self.assertEqual(3, receipt["minimum_inventory_requests"])
            self.assertEqual(2, receipt["remaining_model_requests"])
            self.assertEqual(0, receipt["used_model_requests"])
            self.assertFalse(receipt["later_planning_retrieval_and_repairs_included"])

    def test_capacity_uses_spent_calls_and_accepted_checkpoints_on_resume(self):
        gateway = InventoryGateway(limit=4, pause_blind=True)
        with tempfile.TemporaryDirectory() as directory:
            planner = TemplatePlanner(gateway, directory)
            with self.assertRaisesRegex(PlanningPaused, "disconnected"):
                planner.inventory_requirements(template(1))
            self.assertEqual(3, gateway.budget.calls)
            state = json.loads((Path(directory) / "planning-checkpoints.json").read_text())
            self.assertTrue(state["inventory:page:1"]["accepted"])
            TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            self.assertEqual(4, gateway.budget.calls)
            self.assertEqual(4, gateway.settings["max_tool_calls"])
            # Both successful phases replay at an exhausted run request budget.
            TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            self.assertEqual(4, gateway.budget.calls)

    def test_retained_proposal_requires_only_review_and_blind_discovery(self):
        gateway = InventoryGateway(limit=4, pause_review=True)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(PlanningPaused, "review endpoint disconnected"):
                TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            self.assertEqual(2, gateway.budget.calls)
            saved = json.loads((Path(directory) / "planning-checkpoints.json").read_text())
            self.assertIn("proposal", saved["inventory:page:1"])
            TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            receipt = json.loads((Path(directory) / "inventory-capacity.json").read_text())
            self.assertEqual(2, receipt["minimum_inventory_requests"])
            self.assertEqual(4, gateway.budget.calls)
            self.assertEqual(1, sum(role == "planner" for role, *_ in gateway.requests))

    def test_insufficient_resume_preserves_spent_calls_and_pending_checkpoint(self):
        gateway = InventoryGateway(limit=3, pause_blind=True)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(PlanningPaused):
                TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            checkpoint = Path(directory) / "planning-checkpoints.json"
            before = checkpoint.read_bytes()
            with self.assertRaisesRegex(PlanningBudgetInsufficient, "at least 1.*only 0"):
                TemplatePlanner(gateway, directory).inventory_requirements(template(1))
            self.assertEqual(before, checkpoint.read_bytes())
            self.assertEqual(3, gateway.budget.calls)
            self.assertEqual(3, len(gateway.requests))
            self.assertEqual(3, gateway.settings["max_tool_calls"])

    def test_service_records_structured_capacity_issue_and_retains_budget_on_resume(self):
        from getittaxed import service

        profile = {"id": "local-test", "protocol": "openai_chat", "model": "synthetic-model",
                   "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 256}
        selected = {**copy.deepcopy(DEFAULTS), "max_tool_calls": 3, "profiles": [profile],
                    "roles": {role: "local-test" for role in ("planner", "verifier", "repair")}}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            source = directory / "source"
            source.mkdir()
            (source / "current.csv").write_text("Company,Amount\nCurrent,1\n", encoding="utf-8")
            book = Workbook()
            book.active["A1"] = "Count current source records and put the result in B1."
            path = directory / "template.xlsx"
            book.save(path)
            app = service.Application(directory / "app")
            try:
                app.store.save(selected)
                with patch.object(app, "_launch"):
                    run = app.start({"execution_mode": "agentic", "template_path": str(path), "source_path": str(source),
                                     "output_dir": str(directory / "reports")})["run_id"]
                captured = copy.deepcopy(app.record(run)["settings"])
                run_dir = app._run_path(run)
                budget = SharedBudget(run_dir / "model-budget.sqlite", 3, selected["max_tokens_per_run"])
                budget.reserve("An earlier request remains spent on resume.", 0)
                spent = budget.snapshot()
                with patch.object(service.ProviderGateway, "request_json") as request, \
                     patch.object(service, "run_tasks") as dispatch:
                    for _ in range(2):
                        app._run(run, threading.Event())
                        record = app.record(run)
                        self.assertEqual("waiting", record["status"], record["issues"])
                        issue = record["issues"][0]
                        self.assertEqual("planning_budget_insufficient", issue["category"])
                        self.assertEqual(3, issue["minimum_inventory_requests"])
                        self.assertEqual(2, issue["remaining_model_requests"])
                        self.assertEqual(3, issue["configured_max_model_requests"])
                        self.assertEqual(1, issue["used_model_requests"])
                        self.assertEqual(captured, record["settings"])
                        self.assertEqual(spent, budget.snapshot())
                        self.assertEqual([], record["reports"])
                    request.assert_not_called()
                    dispatch.assert_not_called()
                for name in ("planning-checkpoints.json", "requirement-manifest.json", "plan.json", "publication-policy.json"):
                    self.assertFalse((run_dir / name).exists(), name)
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
