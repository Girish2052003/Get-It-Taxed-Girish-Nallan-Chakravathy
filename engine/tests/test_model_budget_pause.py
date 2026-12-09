"""A refused model reservation is not a new rejected financial proposal."""

import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import fingerprint
from getittaxed.planning import PlanningBudgetInsufficient, TemplatePlanner
from getittaxed.providers import Budget, ProviderBudgetExhausted, ProviderError, ProviderGateway, ProviderUnavailable
from getittaxed.shared_budget import SharedBudget


class ModelBudgetPause(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        sheets = [{"name": "Present instructions", "cells": [
            {"address": "A1", "value": "Count the current transactions."}]}]
        self.template = {"sha256": fingerprint(sheets), "sheets": sheets}
        profile = {"id": "selected", "protocol": "openai_chat",
                   "base_url": "http://127.0.0.1:12345/v1", "model": "selected-model",
                   "max_output_tokens": 701, "capabilities": {"structured_output": True}}
        self.settings = {**copy.deepcopy(DEFAULTS), "profiles": [profile],
                         "roles": {"planner": "selected", "verifier": "selected"}}

    def test_refused_run_limits_preserve_unsent_attempt_and_spent_budget_on_resume(self):
        for durable in (False, True):
            for kind, calls, tokens in (("calls", 1, 1000000), ("tokens", 100, 5)):
                with self.subTest(durable=durable, exhausted=kind):
                    directory = self.root / f"{durable}-{kind}"
                    budget_path = directory / "model-budget.sqlite"
                    budget = SharedBudget(budget_path, calls, tokens) if durable else Budget(calls, tokens)
                    budget.reserve("used", 1)
                    before = budget.snapshot()
                    transport_calls = []

                    def unexpected_request(request):
                        transport_calls.append(request)
                        raise AssertionError("An exhausted run must not contact the endpoint.")

                    gateway = ProviderGateway(self.settings, budget=budget,
                                              transport=httpx.MockTransport(unexpected_request))
                    paused = PlanningBudgetInsufficient if kind == "calls" else ProviderBudgetExhausted
                    with self.assertRaises(paused):
                        TemplatePlanner(gateway, directory).inventory_requirements(self.template)
                    checkpoint_path = directory / "planning-checkpoints.json"
                    checkpoint = checkpoint_path.read_bytes() if checkpoint_path.exists() else None
                    if kind == "calls":
                        self.assertIsNone(checkpoint, "Inventory capacity preflight runs before any attempt")
                    else:
                        state = json.loads(checkpoint)["inventory:page:1"]
                        self.assertEqual(state["attempts"], 0)
                        self.assertFalse(state["in_flight"])
                        self.assertEqual(state["waiting_category"], "model_budget_exhausted")
                        self.assertNotIn("failure", state)
                        self.assertNotIn("accepted", state)
                    self.assertEqual(budget.snapshot(), before)
                    if durable:
                        budget = SharedBudget(budget_path, calls, tokens)
                    resumed = ProviderGateway(self.settings, budget=budget,
                                              transport=httpx.MockTransport(unexpected_request))
                    with self.assertRaises(paused):
                        TemplatePlanner(resumed, directory).inventory_requirements(self.template)
                    self.assertEqual(checkpoint_path.read_bytes() if checkpoint_path.exists() else None, checkpoint)
                    self.assertEqual(budget.snapshot(), before)
                    self.assertEqual(transport_calls, [])
                    self.assertFalse((directory / "requirement-manifest.json").exists())

    def test_durable_run_refusal_does_not_commit_a_task_level_reservation(self):
        path = self.root / "shared.sqlite"
        budget = SharedBudget(path, 0, 1000)
        with self.assertRaises(ProviderUnavailable):
            budget.reserve("request", 1, attempt_key="current-task:1", attempt_limit=2)
        self.assertEqual(budget.snapshot()["calls"], 0)
        with closing(sqlite3.connect(path)) as database:
            row = database.execute("SELECT calls FROM model_attempt_calls WHERE id=?",
                                   ("current-task:1",)).fetchone()
        self.assertIn(row, (None, (0,)))

    def test_task_level_exhaustion_keeps_its_existing_failure_classification(self):
        budget = SharedBudget(self.root / "task.sqlite", 10, 10000)
        with self.assertRaises(ProviderError) as caught:
            budget.reserve("request", 1, attempt_key="current-task:1", attempt_limit=0)
        self.assertNotIsInstance(caught.exception, ProviderUnavailable)
        self.assertEqual(budget.snapshot()["calls"], 0)


if __name__ == "__main__":
    unittest.main()
