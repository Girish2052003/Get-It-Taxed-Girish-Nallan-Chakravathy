"""Synthetic inventory recovery on provider stops and interrupted requests."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import (
    PlanningBudgetInsufficient, PlanningContractIncompatible, PlanningPaused,
    ScopeDeclarationsAmbiguous, TemplatePlanner, inventory_inputs,
)
from getittaxed.planning_context import (
    PlanningDocuments, entry_count, expand_sheet_entry, inventory_window, wire_size,
)
from getittaxed.planning_selection import retained_planning_selection
from getittaxed.providers import (
    ModelOutputCapacityExceeded, ModelResponseIncomplete, ProviderBudgetExhausted, ProviderGateway, ProviderUnavailable,
)
from getittaxed.shared_budget import SharedBudget


def workbook(size=16):
    cells = [{"address": f"A{n}", "value": f"Count current records for region 海 {n} in B{n}."}
             for n in range(1, size + 1)]
    sheets = [{"name": "Moved instructions Ω", "cells": cells}]
    return {"sheets": sheets, "sha256": fingerprint(sheets)}


def originals(pages):
    return [record for page in pages for entry in page["entries"] for record in expand_sheet_entry(entry)]


def inventory(pages):
    return {"scope": {}, "issues": [], "requirements": [
        {"sheet": page["name"], "target": "B" + item["cell"]["address"][1:], "metric": "count",
         "description": item["cell"]["value"], "refs": [{"ref_id": item["ref_id"]}]}
        for page in pages for item in originals([page]) if "cell" in item]}


class CapacityRecovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.checkpoint = self.directory / "planning-checkpoints.json"
        self.template = workbook()
        self.cancel = threading.Event()
        self.settings = {**copy.deepcopy(DEFAULTS), "max_tokens_per_run": 3000000,
                         "profiles": [{"id": role, "protocol": "openai_responses",
                                       "base_url": "http://127.0.0.1:11111/v1",
                                       "model": role, "max_output_tokens": 16384}
                                      for role in ("planner", "verifier")],
                         "roles": {"planner": "planner", "verifier": "verifier"}}
        self.calls, self.progress = [], []
        self.limit = 8
        self.fail_review = False
        self.conflicting_scopes = False
        self.trigger_cancel = False
        self.bad_proposals = False
        self.reason = "max_output_tokens"

    def endpoint(self, request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        body = json.loads(request.content)
        payload = json.loads(body["input"])
        self.calls.append((body["model"], payload, body["max_output_tokens"]))
        pages = payload.get("input", payload.get("requirements_and_evidence"))["workbook"]
        if "proposal" in payload:
            limited = self.fail_review
            result = {"accepted": True, "issues": []}
        else:
            limited = sum("ref_id" in item for item in originals(pages)) > self.limit
            result = inventory(pages)
            if self.conflicting_scopes:
                first = result["requirements"][0]
                result["scope"] = {"company": first["description"].strip("."),
                                   "metadata": {"requirement_refs": first["refs"]}}
            if self.bad_proposals and not limited:
                result["requirements"][0]["target"] = "invalid"
        response = {"status": "completed", "output": [{"type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": json.dumps(result)}]}]}
        if limited:
            # Even a complete prefix must never enter a checkpoint.
            response.update(status="incomplete", incomplete_details={"reason": self.reason})
            response["output"][0]["content"][0]["text"] = '{"secret":"discard-me"}'
            if self.trigger_cancel:
                self.cancel.set()
        return httpx.Response(200, json=response)

    def planner(self):
        self.budget = SharedBudget.for_run(self.directory / "quota.sqlite", self.settings)
        gateway = ProviderGateway(self.settings, budget=self.budget, transport=httpx.MockTransport(self.endpoint))
        return TemplatePlanner(gateway, self.directory, self.progress.append, self.cancel)

    def state(self):
        return json.loads(self.checkpoint.read_text(encoding="utf-8"))["inventory:page:1"]

    def interrupt_reads(self, *positions):
        complete = self.endpoint
        self.limit = 20
        sent = []

        def delayed(request):
            sent.append(json.loads(json.loads(request.content)["input"]))
            if len(sent) in positions:
                raise httpx.ReadTimeout("private-network-message", request=request)
            return complete(request)

        self.endpoint = delayed
        return sent

    def test_timeout_keeps_affordable_original_with_no_room_for_an_extra_review(self):
        self.settings["max_tool_calls"] = 4
        sent = self.interrupt_reads(1)
        with patch.object(self.cancel, "wait", return_value=False):
            manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual((16, []), (len(manifest["requirements"]), issues))
        self.assertEqual(4, self.budget.snapshot()["calls"])
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(sent[1]["input"], sent[2]["requirements_and_evidence"])
        self.assertEqual("blind_verifier", sent[3]["input"]["inventory_origin"])
        self.assertNotIn("inventory_sections", self.state())
        self.assertEqual(1, self.state()["interrupt_retries"])

    def test_one_page_timeout_cannot_commit_five_unaffordable_output_reservations(self):
        self.settings["max_tokens_per_run"] = 205000
        for profile in self.settings["profiles"]:
            profile["max_output_tokens"] = 32768
        sent = self.interrupt_reads(1)
        with patch.object(self.cancel, "wait", return_value=False):
            manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual((16, []), (len(manifest["requirements"]), issues))
        self.assertEqual(4, self.budget.snapshot()["calls"])
        self.assertLessEqual(self.budget.snapshot()["reserved_tokens"], 205000)
        self.assertEqual(sent[0], sent[1])
        self.assertNotIn("inventory_sections", self.state())
        self.assertEqual([32768] * 3, [limit for _, _, limit in self.calls])

    def test_nested_timeout_does_not_spend_the_budget_on_a_new_partition(self):
        self.settings["max_tool_calls"] = 7
        sent = self.interrupt_reads(1, 4)
        with patch.object(self.cancel, "wait", return_value=False):
            manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual((16, []), (len(manifest["requirements"]), issues))
        self.assertEqual(7, self.budget.snapshot()["calls"])
        self.assertEqual(2, len(self.state()["inventory_sections"]))
        self.assertEqual(2, self.state()["interrupt_retries"])
        self.assertEqual(sent[3], sent[4])
        self.assertEqual(originals(sent[0]["input"]["workbook"]),
                         originals(sent[1]["input"]["workbook"]) + originals(sent[4]["input"]["workbook"]))
        self.assertEqual([sent[i]["input"] for i in (1, 4)], [sent[i]["requirements_and_evidence"] for i in (2, 5)])
        self.assertEqual("blind_verifier", sent[6]["input"]["inventory_origin"])

    def test_unfunded_timeout_retries_do_not_change_checkpoints_or_consume_repair_slots(self):
        self.settings["max_tool_calls"] = 3
        sent = self.interrupt_reads(1)
        for _ in range(2):
            with self.assertRaises(PlanningBudgetInsufficient) as failure:
                self.planner().inventory_requirements(self.template)
            self.assertEqual(3, failure.exception.details["minimum_inventory_requests"])
            self.assertNotIn("inventory_sections", self.state())
            self.assertNotIn("interrupt_retries", self.state())
            self.assertEqual(1, self.budget.snapshot()["calls"])
            self.assertEqual(1, len(sent))

    def test_connection_and_upload_failures_pause_once_without_partitioning_or_losing_review(self):
        complete = self.endpoint
        self.limit = 20
        errors = [httpx.ConnectTimeout, httpx.PoolTimeout, httpx.WriteTimeout, httpx.WriteError]
        for during_review in (False, True):
            for error in errors:
                with self.subTest(during_review=during_review, error=error):
                    def interrupt(request):
                        if during_review and "proposal" not in json.loads(json.loads(request.content)["input"]):
                            return complete(request)
                        raise error("private-network-message", request=request)

                    self.endpoint = interrupt
                    prior = self.budget.snapshot()["calls"] if hasattr(self, "budget") else 0
                    with self.assertRaisesRegex(PlanningPaused, "connection|upload") as failure:
                        self.planner().inventory_requirements(self.template)
                    self.assertEqual(prior + 1 + int(during_review and error == errors[0]),
                                     self.budget.snapshot()["calls"])
                    self.assertEqual(during_review, "proposal" in self.state())
                    self.assertNotIn("inventory_sections", self.state())
                    self.assertNotIn("interrupt_retries", self.state())
                    self.assertNotIn("private-network-message", str(failure.exception) + self.checkpoint.read_text())
        self.endpoint = complete
        self.planner().inventory_requirements(self.template)
        self.assertEqual(["planner", "verifier", "verifier"], [model for model, _, _ in self.calls])

    def test_stop_with_completed_reply_preserves_each_paid_step_across_cold_restarts(self):
        complete = self.endpoint
        self.settings["max_tool_calls"] = 3
        self.limit = 20
        def stop_after_reply(request):
            response = complete(request)
            self.cancel.set()
            return response

        self.endpoint = stop_after_reply
        for index in range(1, 4):
            with self.assertRaisesRegex(PlanningPaused, "cancelled"):
                self.planner().inventory_requirements(self.template)
            self.assertEqual(index, self.budget.snapshot()["calls"])
            self.assertEqual(index == 1, "proposal" in self.state())
            self.assertEqual(index >= 2, self.state().get("accepted", False))
            self.cancel.clear()
        manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual((16, []), (len(manifest["requirements"]), issues))
        self.assertEqual(["planner", "verifier", "verifier"], [model for model, _, _ in self.calls])
        self.assertIn("proposal", self.calls[1][1])
        self.assertEqual("blind_verifier", self.calls[2][1]["input"]["inventory_origin"])

    def test_stop_with_review_rejection_never_accepts_or_repeats_that_review(self):
        complete = self.endpoint
        self.limit = 20
        def reject_then_stop(request):
            response = complete(request)
            if "proposal" not in self.calls[-1][1]:
                return response
            body = response.json()
            body["output"][0]["content"][0]["text"] = json.dumps({"accepted": False, "issues": []})
            self.cancel.set()
            return httpx.Response(200, json=body)

        self.endpoint = reject_then_stop
        with self.assertRaisesRegex(PlanningPaused, "cancelled"):
            self.planner().inventory_requirements(self.template)
        self.assertNotIn("proposal", self.state())
        self.assertNotIn("accepted", self.state())
        self.assertFalse(self.state()["in_flight"])
        self.assertEqual(1, self.state()["attempts"])
        self.cancel.clear()
        self.endpoint = complete
        self.planner().inventory_requirements(self.template)
        self.assertEqual(2, self.calls[2][1]["attempt"])
        self.assertEqual("planner", self.calls[2][0])
        self.assertEqual(5, self.budget.snapshot()["calls"])

    def test_transport_timeout_splits_only_interrupted_inventory_with_full_coverage(self):
        original = self.endpoint
        failures = []

        def delayed(request):
            if not failures:
                failures.append(1)
                raise httpx.ReadTimeout("secret-canary", request=request)
            return original(request)

        self.limit = 20
        self.endpoint = delayed
        with patch.object(self.cancel, "wait", return_value=False):
            manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual(16, len(manifest["requirements"]))
        self.assertEqual([], issues)
        self.assertEqual(2, len(self.state()["inventory_sections"]))
        self.assertEqual(1, self.state()["interrupt_retries"])
        self.assertEqual(len(self.calls) + 1, self.budget.snapshot()["calls"])
        self.assertNotIn("secret-canary", self.checkpoint.read_text() + str(self.progress))
        self.assertTrue(any("smaller sections" in p["message"] for p in self.progress))

    def test_interruptions_are_bounded_and_charged_after_restart(self):
        self.endpoint = lambda req: httpx.Response(502, content=b"secret-canary")
        with patch.object(self.cancel, "wait", return_value=False) as wait:
            with self.assertRaisesRegex(PlanningPaused, "HTTP 502"):
                self.planner().inventory_requirements(self.template)
            self.assertEqual([1, 2, 4], [x.args[0] for x in wait.call_args_list])
            self.assertEqual(4, self.budget.snapshot()["calls"])
            with self.assertRaisesRegex(PlanningPaused, "Automatic retries stopped"):
                self.planner().inventory_requirements(self.template)
            self.assertEqual(5, self.budget.snapshot()["calls"])  # one explicit resume
            self.assertEqual(3, self.state()["interrupt_retries"])
            self.assertNotIn("secret-canary", self.checkpoint.read_text())

    def test_permissions_spending_controls_and_retry_after_do_not_auto_retry(self):
        for code in (401, 403, 429, 500, 503, 502):
            headers = {"Retry-After": "60"} if code == 502 else {}
            self.endpoint = lambda req: httpx.Response(code, headers=headers)
            with self.assertRaisesRegex(PlanningPaused, f"HTTP {code}"):
                self.planner().inventory_requirements(self.template)
            self.assertNotIn("interrupt_retries", self.state())
        self.assertEqual(6, self.budget.snapshot()["calls"])

    def test_interruption_never_bypasses_the_remaining_budget(self):
        self.settings["max_tool_calls"] = 3
        self.endpoint = lambda req: httpx.Response(200, content=b"{")
        with self.assertRaises(PlanningBudgetInsufficient):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(1, self.budget.snapshot()["calls"])
        self.assertNotIn("proposal", self.state())

    def test_explicit_stop_splits_both_passes_and_preserves_every_original_and_review(self):
        before = copy.deepcopy(self.settings)
        manifest, scope, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual(len(manifest["requirements"]), 16)
        self.assertEqual((scope, issues), ({}, []))
        self.assertEqual(self.settings, before)
        self.assertEqual(self.budget.snapshot()["calls"], 8)
        self.assertEqual(len(self.calls), 8)
        self.assertTrue(all(limit == 16384 for _, _, limit in self.calls))
        self.assertNotIn("discard-me", self.checkpoint.read_text())
        self.assertTrue(any("smaller sections" in p["message"] for p in self.progress))
        self.assertIn("Reading workbook requirements, page 1 of 1", self.progress[0]["message"])
        self.assertTrue(any("independently, page 1 of 1, section 2 of 2" in p["message"] for p in self.progress))
        self.assertEqual(self.state()["attempts"], 1)
        primary, reviews, blind = ([body for role, body, _ in self.calls if role == "planner"],
                                   [body for _, body, _ in self.calls if "proposal" in body],
                                   [body for _, body, _ in self.calls if body.get("input", {}).get("inventory_origin")])
        self.assertEqual([body["input"] for body in primary[1:]], [body["requirements_and_evidence"] for body in reviews])
        for batch in (primary, blind):
            full = batch[0]["input"]["workbook"]
            self.assertEqual(len(batch), 3)
            self.assertEqual(originals(full), [r for part in batch[1:] for r in originals(part["input"]["workbook"])])
            self.assertTrue(all(wire_size(part["input"]) < wire_size(batch[0]["input"]) for part in batch[1:]))
        self.assertEqual(self.planner().inventory_requirements(self.template)[0], manifest)
        self.assertEqual(len(self.calls), 8)

    def test_retained_original_capacity_stop_resumes_at_smaller_section_without_sending_original(self):
        self.trigger_cancel = True
        with self.assertRaisesRegex(PlanningPaused, "cancelled"):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), 1)
        # Reconstruct a retained 0.8.1 checkpoint prior to section recovery.
        before = json.loads(self.checkpoint.read_text())
        state = before["inventory:page:1"]
        state.pop("capacity_profile")
        state.pop("capacity_stage")
        self.checkpoint.write_text(json.dumps(before))
        self.trigger_cancel = False
        self.cancel.clear()
        self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), 8)
        self.assertIn("record_window", self.calls[1][1]["input"]["workbook"][0])
        self.assertEqual(self.state()["fingerprint"], state["fingerprint"])
        self.assertEqual(self.state()["attempts"], 1)

    def test_unknown_context_fallback_keeps_the_captured_layout_for_many_pages(self):
        self.settings.update(planning_page_selection="automatic", planning_page_bytes=2048,
                             max_tokens_per_run=10000000)
        self.template = workbook(60)
        planner = self.planner()
        commitment = {"template_sha256": self.template["sha256"]}
        selection = retained_planning_selection(planner.gateway, self.template, self.directory, commitment)
        self.assertEqual(selection["status"], "unknown")
        self.assertEqual(selection["selected_page_bytes"], 2048)
        prior = (self.directory / "planning-page-selection.json").read_bytes()
        manifest, _, _ = planner.inventory_requirements(self.template)
        self.assertEqual(len(manifest["requirements"]), 60)
        self.assertGreater(len(self.calls[0][1]["input"]["workbook"]), 1)
        self.assertEqual(len(self.calls[1][1]["input"]["workbook"]), 1)
        self.assertEqual(prior, (self.directory / "planning-page-selection.json").read_bytes())
        spent = len(self.calls)
        self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), spent)

    def application_run(self):
        from openpyxl import Workbook
        from getittaxed import service

        source = self.directory / "source"
        source.mkdir()
        (source / "records.csv").write_text("Region,Count\nExample,1\n", encoding="utf-8")
        book = Workbook()
        sheet = self.template["sheets"][0]
        book.active.title = sheet["name"]
        for cell in sheet["cells"]:
            book.active[cell["address"]] = cell["value"]
        path = self.directory / "current.xlsx"
        book.save(path)
        app = service.Application(self.directory / "app")
        self.addCleanup(app.shutdown)
        self.settings["roles"]["repair"] = "planner"
        self.settings["planning_page_selection"] = "automatic"
        app.store.save(self.settings)
        with patch.object(app, "_launch"):
            run = app.start({"execution_mode": "agentic", "template_path": str(path),
                             "source_path": str(source), "output_dir": str(self.directory / "reports")})["run_id"]
        return app, run

    def test_application_reports_review_interruption_and_resumes_with_explicit_timeout_only(self):
        from getittaxed import audit_activity, service

        self.settings["profiles"][1]["timeout_seconds"] = 120
        self.limit = 20
        app, run = self.application_run()
        directory = app._run_path(run)
        reviews = []

        def endpoint(request):
            if request.method == "POST":
                body = json.loads(json.loads(request.content)["input"])
                if body.get("input", {}).get("phase") == "plan":
                    raise ProviderUnavailable("Synthetic stop after inventory.")
                if "proposal" in body:
                    reviews.append((body, request.extensions["timeout"]["read"]))
                    if len(reviews) <= 2:
                        raise httpx.ReadTimeout("private-network-message", request=request)
            return self.endpoint(request)

        def factory(settings, credentials=None, **options):
            return ProviderGateway(settings, transport=httpx.MockTransport(endpoint), **options)

        with patch.object(service, "ProviderGateway", side_effect=factory), patch.object(service, "run_tasks") as tasks:
            with patch.object(self.cancel, "wait", return_value=False):
                app._run(run, self.cancel)
            record = app.record(run)
            self.assertEqual("waiting", record["status"])
            issue = record["issues"][0]
            self.assertEqual(("model_interrupted", "timeout", "verifier", "review", 120, 1),
                             tuple(issue[k] for k in ("category", "interruption", "role", "stage",
                                                      "timeout_seconds", "interrupt_retries")))
            view = audit_activity.snapshot(record, directory, False)
            self.assertEqual({"category": "model_interrupted"}, view["pause"])
            self.assertEqual(3, view["usage"]["requests"])
            self.assertNotIn("private-network-message", str(issue) + str(view))
            self.assertNotIn("proposal", issue)
            self.assertNotIn("requirements_and_evidence", str(view))
            self.assertEqual([], record["reports"])
            self.assertFalse((directory / "requirement-manifest.json").exists())
            updated = copy.deepcopy(self.settings)
            updated["profiles"][1]["timeout_seconds"] = 240
            with patch.object(app, "_launch"):
                app.reconfigure(run, updated)
            app._run(run, self.cancel)
            tasks.assert_not_called()
        self.assertEqual([120, 120, 240], [timeout for _, timeout in reviews])
        self.assertEqual([reviews[0][0]] * 3, [body for body, _ in reviews])
        self.assertEqual(["planner", "verifier", "verifier"], [model for model, _, _ in self.calls])
        manifest = json.loads((directory / "requirement-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(16, len(manifest["requirements"]))

    def test_application_unknown_context_recovers_inventory_before_the_next_audit_phase(self):
        from getittaxed import service

        app, run = self.application_run()

        def endpoint(request):
            if request.method == "POST":
                body = json.loads(json.loads(request.content)["input"])
                if body.get("input", {}).get("phase") == "plan":
                    raise ProviderUnavailable("Synthetic stop after inventory.")
            return self.endpoint(request)

        def factory(settings, credentials=None, **options):
            return ProviderGateway(settings, transport=httpx.MockTransport(endpoint), **options)

        with patch.object(service, "ProviderGateway", side_effect=factory), patch.object(service, "run_tasks") as tasks:
            for _ in range(2):
                app._run(run, threading.Event())
                record = app.record(run)
                self.assertEqual(record["status"], "waiting", record["issues"])
                self.assertIn("Synthetic stop after inventory", record["issues"][0]["reason"])
                self.assertEqual(record["planning_selection"]["status"], "unknown")
                self.assertEqual(len(self.calls), 8)
                self.assertEqual(record["reports"], [])
            tasks.assert_not_called()
        manifest = json.loads((app._run_path(run) / "requirement-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["requirements"]), len(self.template["sheets"][0]["cells"]))

    def test_nested_stops_keep_the_same_attempt_and_understand_the_completed_prefix(self):
        self.limit = 4
        self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.state()["inventory_sections"]), 4)
        self.assertEqual(self.state()["attempts"], 1)
        self.assertEqual(len(self.calls), 18)
        self.assertEqual(len(self.state()["value"]["requirements"]), 16)

    def test_conflicting_section_scopes_block_the_inventory_without_repeating_the_review(self):
        self.conflicting_scopes = True
        for _ in range(2):
            with self.assertRaises(ScopeDeclarationsAmbiguous):
                self.planner().inventory_requirements(self.template)
            self.assertFalse((self.directory / "requirement-manifest.json").exists())
            self.assertEqual(len(self.calls), 5)

    def test_explicit_limit_increase_on_a_retained_single_record_can_resume_once(self):
        self.template = workbook(1)
        self.limit = 0
        self.trigger_cancel = True
        with self.assertRaises(PlanningPaused):
            self.planner().inventory_requirements(self.template)
        saved = json.loads(self.checkpoint.read_text())
        saved["inventory:page:1"].pop("capacity_profile")
        self.checkpoint.write_text(json.dumps(saved))
        self.cancel.clear()
        self.settings["profiles"][0]["max_output_tokens"] = 32768
        self.limit = 1
        self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.state()["attempts"], 1)
        self.assertEqual(self.calls[1][2], 32768)

    def test_unchanged_terminal_resume_sends_nothing_then_explicit_model_change_resumes(self):
        self.limit = 0
        for _ in range(2):
            with self.assertRaisesRegex(ModelOutputCapacityExceeded, "Resume alone") as failure:
                self.planner().inventory_requirements(self.template)
            self.assertEqual(failure.exception.details["inventory_sections"], 4)
            self.assertTrue(failure.exception.details["requires_model_change"])
            self.assertEqual(len(self.calls), 4)
            self.assertEqual(self.state()["attempts"], 1)
            self.assertTrue(self.state()["in_flight"])
            self.assertFalse((self.directory / "requirement-manifest.json").exists())
        self.settings["profiles"][0]["max_output_tokens"] = 32768
        self.limit = 9999
        self.planner().inventory_requirements(self.template)
        self.assertEqual(self.calls[4][-1], 32768)
        self.assertEqual(self.state()["attempts"], 1)
        self.assertNotIn("waiting_details", self.state())
        self.assertEqual(self.budget.snapshot()["calls"], 13)

    def test_incomplete_review_retains_proposal_and_does_not_repeat_planning(self):
        self.fail_review = True
        for _ in range(2):
            with self.assertRaisesRegex(ModelOutputCapacityExceeded, "review"):
                self.planner().inventory_requirements(self.template)
            self.assertIn("proposal", self.state())
            self.assertEqual(len(self.calls), 3)
        self.settings["profiles"][1]["model"] = "replacement"
        self.fail_review = False
        self.planner().inventory_requirements(self.template)
        self.assertEqual(self.calls[3][0], "replacement")
        self.assertEqual(self.calls[3][1]["proposal"], self.calls[2][1]["proposal"])
        self.assertEqual(sum(role == "planner" for role, *_ in self.calls), 3)

    def test_rebudget_after_split_stops_before_an_unaffordable_section(self):
        self.settings["max_tool_calls"] = 5
        for _ in range(2):
            with self.assertRaises(PlanningBudgetInsufficient) as failure:
                self.planner().inventory_requirements(self.template)
            self.assertEqual(failure.exception.details["minimum_inventory_requests"], 5)
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.budget.snapshot()["calls"], 1)
            self.assertEqual(self.state()["attempts"], 1)
            self.assertNotIn("inventory_sections", self.state())
            self.assertEqual(ModelOutputCapacityExceeded.category, self.state()["waiting_category"])
        # A user-selected model with greater capacity may still handle the
        # original page within the same request ledger.
        self.settings["profiles"][0]["max_output_tokens"] = 32768
        self.limit = 20
        manifest, _, issues = self.planner().inventory_requirements(self.template)
        self.assertEqual((16, []), (len(manifest["requirements"]), issues))
        self.assertEqual(4, self.budget.snapshot()["calls"])
        self.assertEqual(self.calls[0][1], self.calls[1][1])

    def test_token_quota_failure_preserves_completed_section_and_charged_attempt(self):
        self.settings["max_tokens_per_run"] = 130000
        with self.assertRaises(ProviderBudgetExhausted):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(self.state()["attempts"], 1)
        self.assertIn("value", self.state()["inventory_sections"][0])
        initial = self.budget.snapshot()
        with self.assertRaises(ProviderBudgetExhausted):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(self.budget.snapshot(), initial)

    def test_cost_ceiling_denies_the_split_without_refunding_the_stop(self):
        self.settings.update(max_run_cost_usd="0.05", max_usd_per_million_tokens="1")
        for _ in range(2):
            with self.assertRaises(PlanningBudgetInsufficient) as failure:
                self.planner().inventory_requirements(self.template)
            self.assertEqual(5 * 16384, failure.exception.details["minimum_inventory_reserved_tokens"])
            self.assertNotIn("inventory_sections", self.state())
            self.assertEqual(len(self.calls), 1)
            spent = self.budget.snapshot()
            self.assertEqual(spent["effective_max_tokens_per_run"], 50000)
            self.assertLessEqual(spent["reserved_tokens"], 50000)
            self.assertGreater(spent["reserved_tokens"], 16384)

    def test_cost_ceiling_denies_the_first_recovery_call_without_refunding_the_stop(self):
        self.settings.update(max_run_cost_usd="0.05", max_usd_per_million_tokens="1")
        self.trigger_cancel = True
        with self.assertRaisesRegex(PlanningPaused, "cancelled"):
            self.planner().inventory_requirements(self.template)
        spent = self.budget.snapshot()
        self.cancel.clear()
        self.settings["profiles"][0]["model"] = "replacement"
        for _ in range(2):
            with self.assertRaises(ProviderBudgetExhausted):
                self.planner().inventory_requirements(self.template)
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(spent, self.budget.snapshot())
            self.assertEqual(self.state()["attempts"], 1)

    def test_rejected_answers_exhaust_the_original_four_attempts(self):
        self.bad_proposals = True
        with self.assertRaises(PlanningPaused):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(self.state()["attempts"], 4)
        self.assertFalse(self.state()["in_flight"])
        self.assertEqual([call["attempt"] for role, call, _ in self.calls if role == "planner"], [1, 1, 2, 3, 4])

    def test_filter_is_not_capacity_and_never_admits_a_split(self):
        self.reason = "content_filter"
        with self.assertRaises(ModelResponseIncomplete):
            self.planner().inventory_requirements(self.template)
        self.assertNotIn("inventory_sections", self.state())
        self.assertEqual(len(self.calls), 1)

    def test_changed_section_commitment_is_rejected_before_provider_dispatch(self):
        self.planner().inventory_requirements(self.template)
        saved = json.loads(self.checkpoint.read_text())
        saved["inventory:page:1"]["inventory_sections"][0]["stop"] -= 1
        self.checkpoint.write_text(json.dumps(saved))
        with self.assertRaises(PlanningContractIncompatible):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), 8)

    def test_aggregate_cannot_be_substituted_after_section_review(self):
        self.planner().inventory_requirements(self.template)
        saved = json.loads(self.checkpoint.read_text())
        saved["inventory:page:1"]["value"]["requirements"].pop()
        self.checkpoint.write_text(json.dumps(saved))
        with self.assertRaises(PlanningContractIncompatible):
            self.planner().inventory_requirements(self.template)
        self.assertEqual(len(self.calls), 8)

    def test_compact_geometry_preserves_actual_rows_and_hidden_handles_stay_unavailable(self):
        source = workbook(950)
        for cell in source["sheets"][0]["cells"]:
            cell.update(number_format_style=1, number_format_id=3, number_format_status="resolved",
                        number_format_source="cell", number_format="0.00")
        source["sha256"] = fingerprint(source["sheets"])
        docs = PlanningDocuments(source, {})
        page = next(iter(inventory_inputs(docs)))["workbook"][0]
        self.assertTrue(any("rows" in e for e in page["entries"]))
        count = entry_count(page)
        left = inventory_window(page, 0, count // 2)
        right = inventory_window(page, count // 2, count)
        self.assertEqual(originals([page]), originals([left, right]))
        proposal = inventory([right])
        with self.assertRaisesRegex(PlanError, "complete original"):
            docs.resolve_inventory_references(proposal, [left], [])
        docs.resolve_inventory_references(proposal, [left], [(page["document"], page["page"])])
        altered = copy.deepcopy(right)
        altered["entries"][0]["shared"]["cell.number_format"] = "altered"
        with self.assertRaisesRegex(PlanError, "differs from"):
            docs.resolve_inventory_references(proposal, [altered], [])


if __name__ == "__main__":
    unittest.main()
