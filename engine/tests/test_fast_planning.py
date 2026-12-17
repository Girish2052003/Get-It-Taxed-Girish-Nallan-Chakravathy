"""Synthetic, offline planning throughput and evidence integrity checks."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import httpx
from openpyxl import Workbook

from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import PlanError, canonical
from getittaxed.planning import PlanningBudgetInsufficient, PlanningPaused, SHEET_SCHEMA, TemplatePlanner, inventory_inputs
from getittaxed.planning_context import PlanningDocuments, expand_sheet_entry
from getittaxed.planning_selection import retained_planning_selection
from getittaxed.providers import Budget, ProviderGateway, TransportInterrupted
from getittaxed.workbooks import inspect_template


def original_records(batch):
    for page in batch["workbook"]:
        for entry in page["entries"]:
            for record in expand_sheet_entry(entry):
                yield page["name"], record


def response(payload):
    if "proposal" in payload:
        return {"accepted": True, "issues": []}
    requirements = [
        {"sheet": sheet, "target": "B1", "metric": "count",
         "description": item["cell"]["value"], "refs": [{"ref_id": item["ref_id"]}]}
        for sheet, item in original_records(payload["input"]) if item.get("cell", {}).get("address") == "A1"
    ]
    return {"requirements": requirements, "scope": {}, "issues": []}


class FastPlanning(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.profile = {"id": "local", "protocol": "openai_chat", "base_url": "http://127.0.0.1:11111/v1",
                        "model": "test", "max_output_tokens": 8192, "timeout_seconds": 72}
        self.settings = {**copy.deepcopy(DEFAULTS), "max_tool_calls": 1000, "max_tokens_per_run": 10000000,
                         "planning_page_selection": "automatic", "roles": {"planner": "local", "verifier": "local"},
                         "profiles": [self.profile]}
        self.sent, self.counts, self.metadata, self.progress = [], [], [], []
        self.gateway = ProviderGateway(self.settings, transport=httpx.MockTransport(self.endpoint))

    def endpoint(self, request):
        if request.method == "GET":
            self.metadata.append(request.url)
            return httpx.Response(200, json={"data": [{"id": "test", "owned_by": "llamacpp", "meta": {"n_ctx": 100000}}]})
        body = json.loads(request.content)
        if request.url.path.endswith("/input_tokens"):
            self.counts.append(body)
            return httpx.Response(200, json={"input_tokens": 1200})
        self.sent.append(body)
        answer = response(json.loads(body["messages"][1]["content"]))
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
                             "message": {"role": "assistant", "content": json.dumps(answer)}}]})

    def workbook(self):
        book = Workbook()
        for i in range(7):
            sheet = book.create_sheet() if i else book.active
            sheet.title = f"Report {i} Ω"
            for row in range(1, 37):
                sheet[f"A{row}"] = "Count current records in B1" if row == 1 else f"Reference detail {row}"
                sheet[f"B{row}"].number_format = "0.00"
        path = self.directory / "template.xlsx"
        book.save(path)
        return inspect_template(path)

    def test_lossless_compaction_reduces_calls_with_exact_counts_and_keeps_review_and_blind_pass(self):
        template = self.workbook()
        before = copy.deepcopy(template)
        old = list(inventory_inputs(PlanningDocuments(template, {})))
        new = list(inventory_inputs(PlanningDocuments(template, {}, compact_inventory=True)))
        self.assertLess(len(new), len(old))
        self.assertEqual(canonical([r for b in old for r in original_records(b)]),
                         canonical([r for b in new for r in original_records(b)]))
        self.assertEqual(template, before)
        commitment = {"template_sha256": template["sha256"]}
        atomic_json(self.directory / "input-commitment.json", commitment)
        choice = retained_planning_selection(self.gateway, template, self.directory, commitment)
        self.assertEqual(choice["status"], "measured")
        self.assertEqual(len(self.metadata), 1)
        result = TemplatePlanner(self.gateway, self.directory, self.progress.append).inventory_requirements(template)
        self.assertEqual(len(result[0]["requirements"]), 7)
        self.assertEqual(len(self.sent), 3 * len(new))
        self.assertEqual(self.counts, [body for i, body in enumerate(self.sent) if i % 3 != 1])
        calls = self.gateway.budget.snapshot()
        self.assertEqual(retained_planning_selection(self.gateway, template, self.directory, commitment), choice)
        self.assertEqual(TemplatePlanner(self.gateway, self.directory).inventory_requirements(template), result)
        self.assertEqual(self.gateway.budget.snapshot(), calls)

    def test_legacy_checkpoint_keeps_layout_without_charging_new_attempts(self):
        template = self.workbook()
        self.gateway.settings["planning_page_selection"] = "manual"
        planner = TemplatePlanner(self.gateway, self.directory)
        original = planner.inventory_requirements(template)
        self.assertFalse(planner.documents.compact_inventory)
        calls = self.gateway.budget.snapshot()
        self.gateway.settings["planning_page_selection"] = "automatic"
        resumed = TemplatePlanner(self.gateway, self.directory)
        self.assertEqual(resumed.inventory_requirements(template), original)
        self.assertFalse(resumed.documents.compact_inventory)
        self.assertEqual(self.gateway.budget.snapshot(), calls)

    def test_impossible_multiple_page_reservation_pauses_before_spending(self):
        self.gateway.settings["planning_page_bytes"] = 2048
        self.gateway.budget = Budget(1000, 50000)
        data = {"sha256": "a" * 64, "sheets": [{"name": "Report", "cells": [
            {"address": f"A{i}", "value": "current context." * 80} for i in range(1, 13)]}]}
        with self.assertRaises(PlanningBudgetInsufficient) as failure:
            TemplatePlanner(self.gateway, self.directory).inventory_requirements(data)
        details = failure.exception.details
        self.assertGreater(details["minimum_inventory_reserved_tokens"], details["remaining_reserved_tokens"])
        self.assertEqual(self.gateway.budget.snapshot()["calls"], 0)
        self.assertEqual(self.sent, [])
        self.assertFalse((self.directory / "planning-checkpoints.json").exists())

    def test_required_pages_group_only_when_they_fit_and_count_only_after_delivery(self):
        self.gateway.settings["planning_page_bytes"] = 2048
        planner = TemplatePlanner(self.gateway, self.directory)
        planner._prepare({"sha256": "a" * 64, "sheets": [{"name": "Report", "cells": []}]}, {})
        planner.documents.add("source-families", [{"family_id": str(i), "columns": ["x" * 1250]} for i in range(3)])
        payload = {"input": {"phase": "plan", "requirements": [], "sources": planner.documents.sources()}}
        reply = {"cells": [], "tasks": [], "issues": []}
        self.gateway.request_json = Mock(return_value=reply)
        with self.assertRaisesRegex(PlanError, "before every required page was read"):
            planner._ask("planner", "Test", payload, SHEET_SCHEMA, {})
        self.gateway.settings["profiles"][0]["capabilities"] = {"max_context_tokens": 100000}
        planner.measured_input_limits = {"planner": {5000}}
        with self.assertRaisesRegex(PlanError, "before every required page was read"):
            planner._ask("planner", "Test", payload, SHEET_SCHEMA, {})
        planner.measured_input_limits = {}
        self.gateway.request_json = Mock(side_effect=[TransportInterrupted("timeout", "timeout"), reply])
        state = {}
        with self.assertRaises(TransportInterrupted):
            planner._ask("planner", "Test", payload, SHEET_SCHEMA, state)
        self.assertNotIn("delivered", state["planner_retrieval"])
        self.assertEqual(planner._ask("planner", "Test", payload, SHEET_SCHEMA, state), reply)
        body = self.gateway.request_json.call_args.args[2]
        self.assertEqual(body["required_pages_remaining"], 0)
        self.assertEqual([body["retrieved"], *body["additional_required_pages"]],
                         [planner.documents.read("source-families", n) for n in (1, 2, 3)])
        self.assertEqual(state["planner_retrieval"]["delivered"], [("source-families", n) for n in (1, 2, 3)])

    def test_lazy_source_details_keep_the_complete_catalogue_and_original_pages(self):
        data = {"sha256": "a" * 64, "sheets": [{"name": "Report", "cells": []}]}
        inventory = {"tables": [{"id": str(i), "columns": [f"Field {i}"], "data_path": "private-file",
                                 "metadata": {"header": "original-value " * 1200}} for i in range(3)]}
        eager = PlanningDocuments(data, inventory)
        planner = TemplatePlanner(self.gateway, self.directory)
        planner._prepare(data, inventory)
        documents = planner.documents
        self.assertEqual(documents.sources(), eager.sources())
        self.assertEqual(set(documents.lazy_tables), {"table:0", "table:1", "table:2"})
        for n in range(1, eager.read("table:1")["pages"] + 1):
            self.assertEqual(documents.read("table:1", n), eager.read("table:1", n))
        self.assertNotIn("private-file", str(documents.docs))
        self.assertEqual(set(documents.lazy_tables), {"table:0", "table:2"})

    def test_retry_events_report_interruption_and_real_profile_timeout(self):
        data = {"sha256": "a" * 64, "sheets": [{"name": "Report", "cells": [
            {"address": "A1", "value": "Count current records in B1"}]}]}
        invoke = self.gateway.request_json
        def interrupt_once(*args):
            self.gateway.request_json = invoke
            raise TransportInterrupted("timeout", "timeout")
        self.gateway.request_json = interrupt_once
        TemplatePlanner(self.gateway, self.directory, self.progress.append).inventory_requirements(data)
        events = [event for event in self.progress if event.get("interrupted")]
        self.assertEqual(len(events), 1)
        self.assertEqual({key: events[0][key] for key in ("phase", "page", "pages", "attempt", "max_attempts",
                                                          "timeout_seconds", "interrupted")},
                         {"phase": "planning", "page": 1, "pages": 1, "attempt": 1, "max_attempts": 4,
                          "timeout_seconds": 72, "interrupted": "timeout"})
        self.assertTrue(any(event.get("attempt") == 2 for event in self.progress))

    def test_identical_review_timeouts_pause_early_and_resume_from_retained_proposal(self):
        data = {"sha256": "a" * 64, "sheets": [{"name": "Report", "cells": [
            {"address": "A1", "value": "Count current records in B1"}]}]}
        reviews = []
        def delayed_review(request):
            payload = json.loads(json.loads(request.content)["messages"][1]["content"])
            if "proposal" in payload and len(reviews) < 2:
                reviews.append(payload["proposal"])
                raise httpx.ReadTimeout("private-network-message", request=request)
            return self.endpoint(request)

        gateway = ProviderGateway(self.settings, transport=httpx.MockTransport(delayed_review))
        planner = TemplatePlanner(gateway, self.directory, self.progress.append)
        with self.assertRaisesRegex(PlanningPaused, "same step timed out twice"):
            planner.inventory_requirements(data)
        state = planner.state["inventory:page:1"]
        self.assertEqual(reviews, [state["proposal"], state["proposal"]])
        self.assertEqual(gateway.budget.snapshot()["calls"], 3)
        self.assertEqual(state["interrupt_retries"], 1)
        self.assertNotIn("private-network-message", str(self.progress) + str(state))
        result = TemplatePlanner(gateway, self.directory).inventory_requirements(data)
        self.assertEqual(len(result[0]["requirements"]), 1)
        self.assertEqual(gateway.budget.snapshot()["calls"], 5)
