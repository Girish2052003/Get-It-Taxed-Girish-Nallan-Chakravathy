"""An explicit unfinished native response cannot establish complete inventory.

The workbook requests two independent outputs. The controlled endpoint returns
a valid JSON prefix containing only one, so ordinary JSON validation alone must
not override its explicit refusal, failure, or unfinished-response status.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from openpyxl import Workbook
from openpyxl.styles import PatternFill

from getittaxed.config import DEFAULTS
from getittaxed.planning import TemplatePlanner
from getittaxed.planning_context import PlanningDocuments
from getittaxed.providers import ProviderGateway, ProviderUnavailable
from getittaxed.shared_budget import SharedBudget
from getittaxed.workbooks import inspect_template


class IncompleteProviderInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Audit"
        sheet["A1"] = "Count every current transaction."
        sheet["A2"] = "Sum every current transaction Amount."
        for address in ("B1", "B2"):
            sheet[address].fill = PatternFill("solid", fgColor="FFFF00")
        template_path = self.root / "master.xlsx"
        workbook.save(template_path)
        self.template = inspect_template(template_path)
        documents = PlanningDocuments(self.template, {})
        ids = {record["cell"]["address"]: record["ref_id"]
               for record in documents.read("sheet:Audit", 1)["entries"] if "cell" in record}
        self.requirements = [
            {"sheet": "Audit", "target": target, "metric": metric,
             "description": sheet[location].value,
             "refs": [{"ref_id": ids[location]}]}
            for target, metric, location in (("B1", "count", "A1"), ("B2", "sum", "A2"))
        ]

    def planner(self, protocol, state, *, partial):
        directory = self.root / (protocol + "-" + state)
        directory.mkdir()
        calls = []

        def endpoint(request):
            body = json.loads(request.content)
            calls.append(body)
            if protocol == "openai_responses":
                system = body["instructions"]
            elif protocol == "anthropic":
                system = body["system"]
            elif protocol == "gemini":
                system = body["systemInstruction"]["parts"][0]["text"]
            else:
                system = body["messages"][0]["content"]
            proposal = {"requirements": self.requirements[:1] if partial else self.requirements,
                        "scope": {}, "issues": []}
            if "Independently verify the original evidence" in system:
                proposal = {"accepted": True, "issues": []}
            content = json.dumps(proposal)
            if protocol == "openai_responses":
                wire = {"status": "incomplete" if state == "content_filter" else state,
                        "output": [{"content": [{"type": "output_text", "text": content}]}]}
                if state == "content_filter":
                    wire["incomplete_details"] = {"reason": "content_filter"}
            elif protocol == "openai_chat":
                choice = {"message": {"content": content}}
                if state != "missing_marker":
                    choice["finish_reason"] = state
                wire = {"choices": [choice]}
            elif protocol == "anthropic":
                wire = {"stop_reason": state, "content": [{"type": "text", "text": content}]}
            elif protocol == "gemini":
                wire = {"candidates": [{"finishReason": state,
                                         "content": {"parts": [{"text": content}]}}]}
            else:
                wire = {"done": state != "not_done", "message": {"content": content}}
                if state != "not_done":
                    wire["done_reason"] = state
            return httpx.Response(200, json=wire)

        profile = {"id": "selected", "protocol": protocol, "model": "synthetic-review",
                   "base_url": "http://127.0.0.1:12345/v1", "max_output_tokens": 2000}
        settings = {**copy.deepcopy(DEFAULTS), "profiles": [profile],
                    "roles": {"planner": "selected", "verifier": "selected"},
                    "max_tool_calls": 20, "max_tokens_per_run": 1000000}
        budget = SharedBudget(directory / "model-budget.sqlite", 20, 1000000)
        gateway = ProviderGateway(settings, budget=budget, transport=httpx.MockTransport(endpoint))
        return TemplatePlanner(gateway, directory), directory, budget, calls

    def test_explicit_noncomplete_envelopes_cannot_accept_a_partial_inventory(self):
        cases = (("openai_responses", "failed"), ("openai_responses", "in_progress"),
                 ("openai_responses", "content_filter"), ("openai_chat", "content_filter"),
                 ("gemini", "SAFETY"), ("anthropic", "refusal"),
                 ("anthropic", "pause_turn"), ("ollama", "not_done"))
        for protocol, state in cases:
            with self.subTest(protocol=protocol, state=state):
                planner, directory, budget, calls = self.planner(protocol, state, partial=True)
                with self.assertRaises(ProviderUnavailable):
                    planner.inventory_requirements(self.template)
                self.assertFalse((directory / "requirement-manifest.json").exists())
                progress = directory / "inventory-progress.json"
                if progress.exists():
                    self.assertFalse(json.loads(progress.read_text())["complete"])
                checkpoints = json.loads((directory / "planning-checkpoints.json").read_text())
                self.assertEqual({"inventory:page:1"}, set(checkpoints))
                primary = checkpoints["inventory:page:1"]
                self.assertEqual(1, primary["attempts"])
                self.assertTrue(primary["in_flight"])
                self.assertFalse(primary.get("accepted", False))
                self.assertNotIn("failure", primary)
                self.assertEqual(1, len(calls))
                self.assertEqual(1, budget.snapshot()["calls"])
                self.assertGreater(budget.snapshot()["reserved_tokens"], 2000)

    def test_normal_completion_and_missing_marker_compatibility_remain_supported(self):
        cases = (("openai_responses", "completed"), ("openai_chat", "stop"),
                 ("gemini", "STOP"), ("anthropic", "end_turn"),
                 ("ollama", "stop"), ("openai_chat", "missing_marker"))
        for protocol, state in cases:
            with self.subTest(protocol=protocol, state=state):
                planner, directory, budget, calls = self.planner(protocol, state, partial=False)
                manifest, scope, issues = planner.inventory_requirements(self.template)
                self.assertEqual(["B1", "B2"], sorted(r["target"] for r in manifest["requirements"]))
                self.assertEqual([], issues)
                self.assertTrue(json.loads((directory / "inventory-progress.json").read_text())["complete"])
                self.assertEqual(3, len(calls))
                self.assertEqual(3, budget.snapshot()["calls"])


if __name__ == "__main__":
    unittest.main()
