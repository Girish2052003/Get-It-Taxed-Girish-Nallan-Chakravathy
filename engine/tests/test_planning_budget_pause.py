"""A denied reservation cannot masquerade as an exhausted model interpretation."""

import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import DEFAULTS
from getittaxed.demo import create_demo
from getittaxed.planning import PlanningBudgetInsufficient, TemplatePlanner
from getittaxed.providers import Budget, ProviderError, ProviderUnavailable
from getittaxed.shared_budget import SharedBudget


TEMPLATE = {"sha256": "a" * 64, "sheets": [{"name": "Current wording", "cells": [
    {"address": "A1", "value": "Original contextual instruction"}]}]}
PROPOSAL = {"requirements": [], "scope": {}, "issues": []}
REVIEW = {"accepted": True, "issues": []}


class Gateway:
    def __init__(self, budget, calls, responses):
        self.settings = {"planning_page_bytes": 22000, "max_tool_calls": calls}
        self.budget = budget
        self.responses = list(responses)
        self.sent = []

    def request_json(self, role, system, body, schema):
        self.budget.reserve("request", 0)
        self.sent.append(role)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)


class PlanningBudgetPause(unittest.TestCase):
    def cases(self, root, calls, tokens, responses):
        for name in ("memory", "durable"):
            directory = root / name
            directory.mkdir()
            budget = (Budget(calls, tokens) if name == "memory" else
                      SharedBudget(directory / "model-budget.sqlite", calls, tokens))
            yield name, directory, Gateway(budget, calls, responses)

    @staticmethod
    def state(directory):
        return json.loads((directory / "planning-checkpoints.json").read_text())

    def test_repairs_spend_remaining_calls_without_exhausting_never_sent_blind_work(self):
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 3, 1000000,
                    [ProviderError("invalid JSON"), PROPOSAL, REVIEW]):
                with self.subTest(budget=kind):
                    with self.assertRaises(ProviderUnavailable) as caught:
                        TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                    self.assertEqual("model_budget_exhausted", caught.exception.category)
                    self.assertEqual(["planner", "planner", "verifier"], gateway.sent)
                    saved = self.state(directory)
                    self.assertEqual(2, saved["inventory:page:1"]["attempts"])
                    self.assertTrue(saved["inventory:page:1"]["accepted"])
                    self.assertEqual(0, saved["inventory:blind:page:1"]["attempts"])
                    self.assertFalse(saved["inventory:blind:page:1"]["in_flight"])
                    self.assertFalse((directory / "requirement-manifest.json").exists())
                    checkpoint = (directory / "planning-checkpoints.json").read_bytes()
                    spent = gateway.budget.snapshot()
                    with self.assertRaises(PlanningBudgetInsufficient):
                        TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                    self.assertEqual(checkpoint, (directory / "planning-checkpoints.json").read_bytes())
                    self.assertEqual(spent, gateway.budget.snapshot())
                    self.assertEqual(3, len(gateway.sent))

    def test_token_quota_denies_first_request_without_consuming_an_attempt(self):
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 10, 0, []):
                with self.subTest(budget=kind):
                    for _ in range(2):
                        with self.assertRaises(ProviderUnavailable):
                            TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                        saved = self.state(directory)["inventory:page:1"]
                        self.assertEqual(0, saved["attempts"])
                        self.assertFalse(saved["in_flight"])
                        self.assertNotIn("failure", saved)
                    self.assertEqual([], gateway.sent)
                    self.assertEqual(0, gateway.budget.snapshot()["calls"])
                    self.assertEqual(0, gateway.budget.snapshot()["reserved_tokens"])

    def test_denied_correction_keeps_the_one_real_rejected_attempt(self):
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 10, 7,
                                                       [ProviderError("invalid JSON")]):
                with self.subTest(budget=kind):
                    for _ in range(2):
                        with self.assertRaises(ProviderUnavailable):
                            TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                        saved = self.state(directory)["inventory:page:1"]
                        self.assertEqual(1, saved["attempts"])
                        self.assertFalse(saved["in_flight"])
                        self.assertEqual("invalid JSON", saved["failure"])
                    self.assertEqual(["planner"], gateway.sent)
                    self.assertEqual(1, gateway.budget.snapshot()["calls"])

    def test_pending_review_keeps_its_valid_proposal_and_charged_attempt(self):
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 10, 7, [PROPOSAL]):
                with self.subTest(budget=kind):
                    for _ in range(2):
                        with self.assertRaises(ProviderUnavailable):
                            TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                        saved = self.state(directory)["inventory:page:1"]
                        self.assertEqual(1, saved["attempts"])
                        self.assertTrue(saved["in_flight"])
                        self.assertEqual(PROPOSAL, saved["proposal"])
                    self.assertEqual(["planner"], gateway.sent)
                    self.assertEqual(1, gateway.budget.snapshot()["calls"])

    def test_pending_retrieval_keeps_the_charged_attempt_and_original_cursor(self):
        read = {"read": {"document": "sheet:Current wording", "page": 1}, "notes": "Read current evidence."}
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 10, 7, [read]):
                with self.subTest(budget=kind):
                    for _ in range(2):
                        with self.assertRaises(ProviderUnavailable):
                            TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                        saved = self.state(directory)["inventory:page:1"]
                        self.assertEqual(1, saved["attempts"])
                        self.assertTrue(saved["in_flight"])
                        self.assertEqual(read["read"], saved["planner_retrieval"]["read"])
                    self.assertEqual(["planner"], gateway.sent)
                    self.assertEqual(1, gateway.budget.snapshot()["calls"])

    def test_transport_interruption_then_denied_resume_never_refunds_the_sent_attempt(self):
        with tempfile.TemporaryDirectory() as root:
            for kind, directory, gateway in self.cases(Path(root), 10, 7,
                                                       [ProviderUnavailable("transport interrupted")]):
                with self.subTest(budget=kind):
                    with self.assertRaisesRegex(ProviderUnavailable, "transport interrupted"):
                        TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                    with self.assertRaises(ProviderUnavailable):
                        TemplatePlanner(gateway, directory).inventory_requirements(TEMPLATE)
                    saved = self.state(directory)["inventory:page:1"]
                    self.assertEqual(1, saved["attempts"])
                    self.assertTrue(saved["in_flight"])
                    self.assertEqual(["planner"], gateway.sent)
                    self.assertEqual(1, gateway.budget.snapshot()["calls"])

    def test_service_records_token_quota_as_waiting_without_a_financial_fallback(self):
        from getittaxed import service

        profile = {"id": "local-test", "protocol": "openai_chat", "model": "synthetic-model",
                   "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 256}
        settings = {**copy.deepcopy(DEFAULTS), "max_tool_calls": 10, "max_tokens_per_run": 1,
                    "profiles": [profile], "roles": dict.fromkeys(("planner", "verifier", "repair"), "local-test")}
        with tempfile.TemporaryDirectory() as root:
            app = service.Application(Path(root) / "app")
            try:
                app.store.save(settings)
                paths = create_demo(Path(root) / "inputs")
                paths.pop("plan_path")
                with patch.object(app, "_launch"):
                    run = app.start({**paths, "execution_mode": "agentic"})["run_id"]
                captured = copy.deepcopy(app.record(run)["settings"])
                with patch.object(service.ProviderGateway, "_http") as outbound, \
                     patch.object(service, "run_tasks") as dispatch:
                    for _ in range(2):
                        app._run(run, threading.Event())
                        record = app.record(run)
                        self.assertEqual("waiting", record["status"], record["issues"])
                        issue = record["issues"][0]
                        self.assertEqual("model_budget_exhausted", issue["category"])
                        self.assertFalse(issue["request_sent"])
                        self.assertEqual("inventory:page:1", issue["checkpoint"])
                        self.assertEqual(0, issue["attempts"])
                        self.assertEqual(captured, record["settings"])
                        self.assertEqual([], record["reports"])
                    outbound.assert_not_called()
                    dispatch.assert_not_called()
                directory = app._run_path(run)
                budget = SharedBudget(directory / "model-budget.sqlite", 10, 1)
                self.assertEqual(0, budget.snapshot()["calls"])
                self.assertEqual(0, budget.snapshot()["reserved_tokens"])
                self.assertFalse((directory / "plan.json").exists())
                self.assertFalse((directory / "requirement-manifest.json").exists())
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
