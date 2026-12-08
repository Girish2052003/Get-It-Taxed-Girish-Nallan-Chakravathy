"""Large repair evidence and transport interruption through the real provider budget."""

import json
import unittest
from unittest.mock import patch

from getittaxed import workers
from getittaxed.planning_context import REQUEST_BYTES
from getittaxed.providers import ProviderUnavailable
from getittaxed.repair_context import RepairDocuments
from getittaxed.shared_budget import SharedBudget

if __package__:
    from . import test_repairs
else:
    import test_repairs


class RepairPaging(unittest.TestCase):
    def setUp(self):
        test_repairs.RepairTests.setUp(self)
        self.settings["max_tool_calls"] = 25
        self.settings["max_tokens_per_run"] = 800000
        self.settings["profiles"] = [
            {
                "id": name,
                "protocol": "openai_chat",
                "model": name,
                "max_output_tokens": 400,
                "base_url": "http://127.0.0.1:45330",
            }
            for name in ("auditor", "repairer")
        ]
        self.context["max_tool_calls"] = 12

    def model(self, handler):
        def http(method, url, profile, wire):
            prompt = wire["messages"][0]["content"] + wire["messages"][1]["content"]
            self.assertLessEqual(len(prompt.encode("utf-8")), REQUEST_BYTES)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                handler(profile["model"], json.loads(wire["messages"][1]["content"]))
                            )
                        }
                    }
                ]
            }

        return patch.object(workers.ProviderGateway, "_http", side_effect=http)

    def test_selected_upstream_data_and_schema_families_are_paged(self):
        tail = "SELECTED-END-EVIDENCE"
        values = [str(n) + "u" * 50 for n in range(5000)] + [tail]
        self.context["available_upstream"] = {
            "History!D4": {
                "status": "computed",
                "value": values,
                "writes": [],
                "evidence": {"rows": list(range(5001))},
            }
        }
        docs = RepairDocuments(self.task, self.context)
        directory = docs.input["verified_dependencies"]["entries"]
        target = directory[0]
        self.assertNotIn(tail, json.dumps(docs.input))
        n = 1
        while docs.read(target["values"], n)["has_more"]:
            n += 1
        self.assertGreater(n, 20)
        sequence = []

        def answer(role, prompt):
            sequence.append(role)
            if role == "auditor":
                return {"accepted": True, "issues": []}
            if "retrieved_documents" not in prompt:
                self.assertNotIn(tail, json.dumps(prompt))
                self.assertNotIn("sample_records", str(prompt))
                return {
                    "read_documents": [
                        {"document": target["values"], "page": n},
                        {"document": target["evidence"], "page": 1},
                    ],
                    "notes": "Check the final selected value and the first evidence page.",
                }
            results = prompt["retrieved_documents"]
            self.assertIn({"path": [len(values) - 1], "value": tail}, results[0]["entries"])
            self.assertTrue(results[1]["has_more"])
            return {"operation": self.proposal}

        with self.model(answer):
            result = workers.execute_task(self.task, self.context)
        self.assertEqual(result["value"], "17.50", result)
        self.assertEqual(sequence, ["repairer", "repairer", "auditor"])
        self.assertEqual(result["tool_calls"], 3)
        self.assertTrue(workers.verify_task(self.task, result, self.context)["passed"])

        synthetic = {
            "tables": [
                {"id": f"t{n}", "path": f"p{n}", "columns": [f"F{n}"], "metadata": {"index": n}}
                for n in range(1300)
            ]
        }
        context = RepairDocuments(self.task, {**self.context, "inventory": synthetic})
        family = context.input["sources"]["family_index"]
        self.assertFalse(family["inline"])
        self.assertLess(len(json.dumps(context.input)), 4000)
        self.assertEqual(
            context.read("table:t1299", 1)["entries"][-1], {"key": "metadata", "value": {"index": 1299}}
        )

    def test_interrupted_reviewer_resumes_candidate_and_page_without_replanning(self):
        calls = []
        table = "table:" + self.inventory["tables"][0]["id"]

        def answer(role, prompt):
            calls.append(role)
            if role == "repairer":
                return {"operation": self.proposal}
            if "retrieved_documents" not in prompt:
                return {"read_documents": [{"document": table, "page": 1}], "notes": "Inspect selected source."}
            if len(calls) == 3:
                raise ProviderUnavailable("test endpoint interrupted during review")
            self.assertEqual(prompt["retrieved_documents"][0]["document"], table)
            return {"accepted": True, "issues": []}

        with self.model(answer):
            first = workers.execute_task(self.task, self.context)
            self.assertEqual(first["category"], "repair_provider_unavailable", first)
            self.assertEqual(first["tool_calls"], 3)
            context = {**self.context, "attempt_number": 3, "previous_failure": {"category": first["category"]}}
            result = workers.execute_task(self.task, context)
        self.assertEqual(calls, ["repairer", "auditor", "auditor", "auditor"])
        self.assertEqual(result["tool_calls"], 1)
        self.assertEqual(result["value"], "17.50", result)
        self.assertTrue(workers.verify_task(self.task, result, context)["passed"])

    def test_interruption_after_approval_reuses_checked_operation(self):
        class WorkerStopped(BaseException):
            pass

        def answer(role, prompt):
            return {"operation": self.proposal} if role == "repairer" else {"accepted": True, "issues": []}

        with (
            self.model(answer),
            patch.object(workers.execution, "execute_task", side_effect=WorkerStopped),
            self.assertRaises(WorkerStopped),
        ):
            workers.execute_task(self.task, self.context)
        ctx = {**self.context, "attempt_number": 3, "previous_failure": {"category": "interrupted"}}
        with patch.object(
            workers.ProviderGateway, "request_json", side_effect=AssertionError("Approval should be reusable")
        ):
            result = workers.execute_task(self.task, ctx)
        self.assertEqual(result["value"], "17.50", result)
        self.assertTrue(workers.verify_task(self.task, result, ctx)["passed"])
        self.assertEqual(result["tool_calls"], 0)

    def test_durable_attempt_page_limit_not_refunded_after_transport_interruption(self):
        ctx = {**self.context, "attempt_number": 4, "max_tool_calls": 2}

        def answer(role, prompt):
            if role == "repairer":
                return {"operation": self.proposal}
            raise ProviderUnavailable("Interrupted final review")

        with self.model(answer) as http:
            first = workers.execute_task(self.task, ctx)
            self.assertEqual(first["category"], "repair_provider_unavailable")
            second = workers.execute_task(self.task, ctx)
            self.assertEqual(second["status"], "unresolved")
            self.assertIn("attempt's tool budget", second["reason"])
            self.assertEqual(http.call_count, 2)
        budget = SharedBudget(self.root / "model-budget.sqlite", 25, 800000)
        self.assertEqual(budget.snapshot()["calls"], 2)
