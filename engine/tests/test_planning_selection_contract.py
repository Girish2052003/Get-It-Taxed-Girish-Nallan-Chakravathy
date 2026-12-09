"""A measured selection cannot cross a generation change before checkpoints exist."""

import copy
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from getittaxed import planning
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import fingerprint
from getittaxed.planning_selection import initial_inventory_requests, retained_planning_selection
from getittaxed.providers import ProviderGateway
from getittaxed.shared_budget import SharedBudget


class PlanningSelectionContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.template = {"sha256": "a" * 64, "metadata": {}, "sheets": [
            {"name": "Current audit", "cells": [{"address": "A1", "value": "Count all current rows.",
             "formula": None, "kind": "text"}], "merged_ranges": [], "instructions": []}]}
        profile = {"id": "local", "protocol": "openai_chat", "model": "review-model",
                   "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 701,
                   "capabilities": {"structured_output": True}}
        self.settings = {**copy.deepcopy(DEFAULTS), "planning_page_selection": "automatic",
                         "max_tool_calls": 1000, "max_tokens_per_run": 100000000,
                         "profiles": [profile], "roles": {"planner": "local", "verifier": "local"}}
        self.commitment = {"template_sha256": self.template["sha256"],
                           "inventory_file_sha256": "synthetic-source-snapshot"}
        atomic_json(self.root / "input-commitment.json", self.commitment)
        self.budget = SharedBudget(self.root / "model-budget.sqlite", 1000, 100000000)
        self.counted = []

    def measured_gateway(self):
        def endpoint(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "review-model", "owned_by": "llamacpp",
                                                         "meta": {"n_ctx": 100000}}]})
            self.counted.append(fingerprint(json.loads(request.content)))
            # A controlled counter oracle isolates request identity. These
            # values are not real model token-capacity acceptance evidence.
            return httpx.Response(200, json={"input_tokens": 1000})

        return ProviderGateway(copy.deepcopy(self.settings), budget=self.budget,
                               transport=httpx.MockTransport(endpoint))

    def historical_measurement(self):
        fixtures = Path(__file__).parent / "fixtures"
        source = fixtures / "historical_planning_selection.py"
        contract = json.loads((fixtures / "historical_inventory_contract.json").read_text(encoding="utf-8"))
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), contract["selection_source_sha256"])
        spec = importlib.util.spec_from_file_location("getittaxed._historical_selection_fixture", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Run the actual retained-selection source from before this change,
        # with its historical wording and preserved legacy wire-schema API.
        # No fabricated measurement receipt or hand-edited hash creates the gap.
        with patch.object(planning, "INVENTORY_LANGUAGE", contract["inventory_language"]):
            return module.retained_planning_selection(self.measured_gateway(), self.template, self.root, self.commitment)

    def retained_bytes(self):
        return {name: (self.root / name).read_bytes() for name in
                ("planning-page-selection.json", "input-commitment.json")}

    def test_actual_historical_measurement_without_checkpoint_pauses_before_changed_request_dispatch(self):
        measured = self.historical_measurement()
        self.assertEqual(measured["status"], "measured")
        self.assertEqual([row["request_sha256"] for row in measured["checked_requests"]], self.counted)
        self.assertNotIn("generation_contract_sha256", measured)
        self.assertFalse((self.root / "planning-checkpoints.json").exists())
        before, spent = self.retained_bytes(), self.budget.snapshot()
        self.assertEqual(spent["calls"], 2)
        dispatched = []

        def endpoint(request):
            dispatched.append(request)
            return httpx.Response(400, json={"error": "Stop after unintended inference dispatch"})

        gateway = ProviderGateway(copy.deepcopy(self.settings), budget=self.budget,
                                  transport=httpx.MockTransport(endpoint))
        current = next(initial_inventory_requests(gateway, self.template, measured["selected_page_bytes"]))[2]
        self.assertNotEqual(fingerprint(current["body"]), measured["checked_requests"][0]["request_sha256"])
        for _ in range(2):
            with self.assertRaises(planning.PlanningContractIncompatible) as caught:
                resumed = retained_planning_selection(gateway, self.template, self.root, self.commitment)
                gateway.settings["planning_page_bytes"] = resumed["selected_page_bytes"]
                planning.TemplatePlanner(gateway, self.root).inventory_requirements(self.template)
            self.assertEqual(caught.exception.details["checkpoint"], "planning-page-selection")
            self.assertEqual(self.retained_bytes(), before)
            self.assertEqual(self.budget.snapshot(), spent)
            self.assertFalse((self.root / "planning-checkpoints.json").exists())
        self.assertEqual(dispatched, [])

    def test_same_generation_reuses_captured_layout_without_recount_across_profile_changes(self):
        measured = retained_planning_selection(self.measured_gateway(), self.template, self.root, self.commitment)
        self.assertEqual(len(measured.get("generation_contract_sha256", "")), 64)
        before, spent = self.retained_bytes(), self.budget.snapshot()
        for changed_model in (False, True):
            selected = copy.deepcopy(self.settings)
            selected["planning_page_bytes"] = 2048
            if changed_model:
                selected["profiles"][0]["model"] = "another-selected-model"
            gateway = ProviderGateway(selected, budget=self.budget, transport=httpx.MockTransport(
                lambda request: self.fail("Same-generation retained layout must not recount or dispatch.")))
            resumed = retained_planning_selection(gateway, self.template, self.root, self.commitment)
            self.assertEqual(resumed, measured)
            self.assertEqual(self.retained_bytes(), before)
            self.assertEqual(self.budget.snapshot(), spent)
            self.assertFalse((self.root / "planning-checkpoints.json").exists())

    def test_recorded_but_changed_generation_contract_pauses_without_overwriting_measurement(self):
        measured = retained_planning_selection(self.measured_gateway(), self.template, self.root, self.commitment)
        before, spent = self.retained_bytes(), self.budget.snapshot()
        gateway = ProviderGateway(copy.deepcopy(self.settings), budget=self.budget, transport=httpx.MockTransport(
            lambda request: self.fail("Changed-generation guard must run before any network request.")))
        with patch.object(planning, "INVENTORY_LANGUAGE", planning.INVENTORY_LANGUAGE + "\nA changed response contract."):
            with self.assertRaises(planning.PlanningContractIncompatible) as caught:
                retained_planning_selection(gateway, self.template, self.root, self.commitment)
        self.assertEqual(caught.exception.details["retained_fingerprint"], measured["generation_contract_sha256"])
        self.assertEqual(self.retained_bytes(), before)
        self.assertEqual(self.budget.snapshot(), spent)
        self.assertFalse((self.root / "planning-checkpoints.json").exists())


if __name__ == "__main__":
    unittest.main()
