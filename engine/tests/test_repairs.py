import copy
import json
import multiprocessing as mp
import tempfile
import threading
import unittest
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from getittaxed import workers
from getittaxed.contracts import empty_table_result
from getittaxed.ledger import Ledger
from getittaxed.providers import ProviderError
from getittaxed.scheduler import _attempt, run_tasks
from getittaxed.shared_budget import SharedBudget
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template
from openpyxl import Workbook


def reserve_concurrently(path):
    budget = SharedBudget(path, 5, 50)
    try:
        # Non-ASCII UTF-8 bytes count independently of Python string length.
        budget.reserve("ä", 8)
        return True
    except ProviderError:
        return False


class BudgetTests(unittest.TestCase):
    def test_multiple_processes_cannot_overspend_and_restart_does_not_refund(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "budget.sqlite")
            with ProcessPoolExecutor(
                max_workers=3, mp_context=mp.get_context("spawn")
            ) as pool:
                self.assertEqual(sum(pool.map(reserve_concurrently, [path] * 12)), 5)
            state = SharedBudget(path, 5, 50)
            self.assertEqual(state.snapshot()["calls"], 5)
            self.assertEqual(state.snapshot()["reserved_tokens"], 50)
            with self.assertRaises(ProviderError):
                state.reserve("", 0)
            with self.assertRaisesRegex(ProviderError, "immutable"):
                SharedBudget(path, 6, 51)

    def test_failed_reservation_leaves_the_smaller_remaining_request_available(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "budget.sqlite"
            budget = SharedBudget(path, 3, 10)
            budget.reserve("abcdef", 2)
            with self.assertRaises(ProviderError):
                budget.reserve("xx", 1)
            self.assertEqual(budget.reserve("xx", 0), 2)
            self.assertEqual(SharedBudget(path, 3, 10).snapshot()["calls"], 2)


class RepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        sources = self.root / "sources"
        sources.mkdir()
        (sources / "rows.json").write_text(
            json.dumps([{"Unit": "East", "Code": "X", "Amount": "6.20"},
                        {"Unit": "East", "Code": "Y", "Amount": "17.50"},
                        {"Unit": "West", "Code": "Y", "Amount": "80.90"}]),
            encoding="utf-8",
        )
        self.inventory = index_sources(str(sources), str(self.root / "index"))
        self.requirement = "Find the Amount for Code Y in the current branch."
        book = Workbook()
        book.active.title = "Summary"
        book.active["A1"] = self.requirement
        self.template_path = self.root / "template.xlsx"
        book.save(self.template_path)
        self.template = inspect_template(str(self.template_path))
        self.task = {
            "id": "Summary!B2",
            "sheet": "Summary",
            "target": "B2",
            "kind": "lookup",
            "depends_on": [],
            "operation": {
                "type": "lookup",
                "table_id": self.inventory["tables"][0]["id"],
                "field": "Amount",
                "scope_fields": {"branch": "Unit"},
            },
            "requirement_refs": [
                {"sheet": "Summary", "cell": "A1", "text": self.requirement}
            ],
        }
        self.proposal = {
            **self.task["operation"],
            "filters": [{"field": "Code", "op": "eq", "value": "Y"}],
        }
        self.plan = {
            "version": 1,
            "template_sha256": self.template["sha256"],
            "tasks": [self.task],
            "scope": {},
            "cells": [],
            "issues": [],
        }
        self.settings = {
            "network_mode": "offline",
            "max_tool_calls": 5,
            "max_tokens_per_run": 100000,
            "roles": {"repair": "repairer", "verifier": "auditor"},
            "repair_limit": 3,
            "task_timeout_seconds": 30,
            "max_workers": 1,
        }
        self.context = {
            "inventory": self.inventory,
            "scope": {"branch": "East"},
            "template_path": str(self.template_path),
            "template_sha256": self.template["sha256"],
            "settings": self.settings,
            "data_dir": str(self.root),
            "run_dir": str(self.root),
            "upstream": {},
            "attempt_number": 2,
            "previous_failure": {"category": "ambiguous", "reason": "Two rows match"},
            "max_tool_calls": 5,
        }

    def test_corrected_lookup_through_actual_spawn_and_loopback_provider(self):
        calls = []
        proposal = self.proposal

        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                posted = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                payload = json.loads(posted["messages"][1]["content"])
                calls.append((posted["model"], payload))
                reply = (
                    {"operation": proposal}
                    if posted["model"] == "repairer"
                    else {"accepted": True, "issues": []}
                )
                body = json.dumps(
                    {"choices": [{"message": {"content": json.dumps(reply)}}]}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.settings["profiles"] = [
            {
                "id": role,
                "protocol": "openai_chat",
                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "model": role,
                "max_output_tokens": 200,
            }
            for role in ("repairer", "auditor")
        ]
        budget = SharedBudget(self.root / "model-budget.sqlite", 5, 100000)
        budget.reserve("prior planner call", 40)
        ledger = Ledger(self.root / "ledger.sqlite")
        out = run_tasks(
            ledger,
            "run",
            self.plan,
            self.context,
            execute_task=workers.execute_task,
            verify_task=workers.verify_task,
        )
        self.assertEqual(out["status"], "verified", out["issues"])
        self.assertEqual(out["attempts"][self.task["id"]], 2)
        result = out["results"][self.task["id"]]
        self.assertEqual(result["value"], "17.50")
        self.assertEqual(result["repair_receipt"]["mode"], "model_reviewed")
        self.assertEqual([role for role, _ in calls], ["repairer", "auditor"])
        self.assertEqual(calls[0][1]["scope"], {"branch": "East"})
        self.assertEqual(calls[0][1]["previous_failure"]["category"], "ambiguous")
        self.assertNotIn("sample_records", str(calls[0][1]))
        self.assertEqual(budget.snapshot()["calls"], 3)
        self.assertTrue(workers.verify_task(self.task, result, self.context)["passed"])
        tampered = copy.deepcopy(result)
        tampered["effective_task"]["requirement_refs"][0]["text"] = (
            "Read a different branch"
        )
        self.assertFalse(
            workers.verify_task(self.task, tampered, self.context)["passed"]
        )
        self.assertFalse(
            workers.verify_task(
                self.task, result, {**self.context, "scope": {"branch": "West"}}
            )["passed"]
        )
        tampered = copy.deepcopy(result)
        tampered["effective_task"]["operation"]["filters"][0]["value"] = "X"
        self.assertFalse(
            workers.verify_task(self.task, tampered, self.context)["passed"]
        )
        (self.root / "repair-reviews.sqlite").unlink()
        self.assertFalse(workers.verify_task(self.task, result, self.context)["passed"])

    def test_proposal_shape_fields_scope_and_semantic_rejection(self):
        cases = [
            ({"id": "new", "operation": self.proposal}, "only an operation"),
            ({"operation": {**self.proposal, "field": "Invented"}}, "absent"),
            ({"operation": {**self.proposal, "scope_fields": {}}}, "scope"),
            ({"operation": {**self.proposal, "target": "A1"}}, "unsupported"),
            ({"operation": self.proposal}, "semantic review rejected"),
        ]
        for proposal, reason in cases:
            with (
                self.subTest(reason=reason),
                patch.object(
                    workers.ProviderGateway,
                    "request_json",
                    side_effect=[
                        proposal,
                        {"accepted": False, "issues": [{"category": "ambiguous"}]},
                    ],
                ) as request,
            ):
                out = workers.execute_task(self.task, self.context)
                self.assertEqual(out["status"], "unresolved")
                self.assertIn(reason, out["reason"])
                self.assertEqual(request.call_count, 2 if "semantic" in reason else 1)

    def test_reinspection_without_model_cannot_change_operations(self):
        self.settings["roles"] = {}
        original = {**self.task, "operation": self.proposal}
        with patch.object(workers.ProviderGateway, "request_json") as model:
            for n in (1, 2, 3, 4):
                ctx = {**self.context, "attempt_number": n}
                result = workers.execute_task(original, ctx)
                self.assertEqual(result["value"], "17.50")
                self.assertTrue(workers.verify_task(original, result, ctx)["passed"])
                if n == 1:
                    self.assertNotIn("repair_receipt", result)
                else:
                    self.assertEqual(
                        result["repair_receipt"]["mode"], "deterministic_reinspection"
                    )
                    altered = copy.deepcopy(result)
                    altered["effective_task"]["target"] = "C3"
                    self.assertFalse(
                        workers.verify_task(original, altered, ctx)["passed"]
                    )
            model.assert_not_called()

    def test_configured_initial_success_skips_models_and_each_repair_phase_is_distinct(
        self,
    ):
        corrected = {**self.task, "operation": self.proposal}
        with patch.object(workers.ProviderGateway, "request_json") as model:
            first = _attempt(
                corrected,
                {**self.context, "attempt_number": 1},
                workers.execute_task,
                workers.verify_task,
            )
            self.assertIn("verification", first)
            model.assert_not_called()
        for attempt, phase in [
            (2, "reinspect"),
            (3, "alternative_retrieval"),
            (4, "independent_reconstruction"),
        ]:
            with (
                self.subTest(attempt=attempt),
                patch.object(
                    workers.ProviderGateway,
                    "request_json",
                    side_effect=[
                        {"operation": self.proposal},
                        {"accepted": True, "issues": []},
                    ],
                ) as requests,
            ):
                context = {**self.context, "attempt_number": attempt}
                repaired = workers.execute_task(self.task, context)
                self.assertEqual(repaired["repair_receipt"]["phase"], phase)
                self.assertEqual(requests.call_args_list[0].args[2]["phase"], phase)
                self.assertTrue(
                    workers.verify_task(self.task, repaired, context)["passed"]
                )

    def test_global_no_refund_after_provider_transport_failure(self):
        self.settings["profiles"] = [
            {
                "id": "repairer",
                "model": "repairer",
                "protocol": "openai_chat",
                "base_url": "http://localhost:40805",
                "max_output_tokens": 50,
            }
        ]
        with patch.object(
            workers.ProviderGateway,
            "_http",
            side_effect=ProviderError("Unreachable endpoint"),
        ):
            failed = workers.execute_task(self.task, self.context)
        self.assertEqual(failed["status"], "unresolved")
        self.assertEqual(failed["tool_calls"], 1)
        self.assertEqual(
            SharedBudget(self.root / "model-budget.sqlite", 5, 100000).snapshot()[
                "calls"
            ],
            1,
        )

    def test_quota_and_missing_review_role_block_before_model_call(self):
        for changes in (
            {"max_tool_calls": 1},
            {"settings": {**self.settings, "roles": {"repair": "repairer"}}},
        ):
            with patch.object(workers.ProviderGateway, "request_json") as request:
                result = workers.execute_task(self.task, {**self.context, **changes})
                self.assertEqual(result["status"], "unresolved")
                request.assert_not_called()
        operation = {
            **self.task["operation"],
            "filters": [{"field": "Code", "op": "eq", "value": "Y"}],
        }
        with patch.object(
            workers.ProviderGateway,
            "request_json",
            return_value={"operation": operation},
        ):
            bad_ref = {
                **self.task,
                "requirement_refs": [
                    {"sheet": "Summary", "cell": "A1", "text": "Forged requirement"}
                ],
            }
            result = workers.execute_task(bad_ref, self.context)
        self.assertEqual(result["status"], "unresolved")
        self.assertIn("actual template", result["reason"])

    def test_zero_row_receipt_explicit_and_independently_reconciled(self):
        table = {
            **self.task,
            "kind": "table",
            "operation": {
                "type": "table",
                "table_id": self.inventory["tables"][0]["id"],
                "scope_fields": {"branch": "Unit"},
                "columns": [{"heading": "Amount", "field": "Amount"}],
                "include_headers": False,
                "filters": [{"field": "Code", "op": "eq", "value": "Z"}],
            },
        }
        ctx = {**self.context, "attempt_number": 1}
        payload = _attempt(table, ctx, workers.execute_task, workers.verify_task)
        self.assertIn("verification", payload, payload)
        self.assertTrue(empty_table_result(payload["result"]))
        self.assertFalse(empty_table_result({**payload["result"], "outcome": None}))
        self.assertFalse(
            empty_table_result(
                {
                    **payload["result"],
                    "evidence": {"matching_records": False, "selected_rows": []},
                }
            )
        )


if __name__ == "__main__":
    unittest.main()
