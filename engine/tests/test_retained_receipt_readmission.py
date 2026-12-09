"""Retained success must pass current bounded checks before it supplies values."""

import copy
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import execution, workers
import getittaxed.service as service
from getittaxed.contracts import canonical
from getittaxed.ledger import Ledger
from getittaxed.publication import receipt_issues
from getittaxed.requirements import make_manifest
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget
from getittaxed.sources import index_sources
from getittaxed.workbooks import inspect_template


_CURRENT_COERCE = execution.coerce


def historical_fold(value, mode, fmt=None):
    # The previously accepted rule treated a whitespace identity as a different
    # known company. Keep that old behavior solely in this synthetic fixture.
    return str(value).strip().casefold() if mode == "fold" else _CURRENT_COERCE(value, mode, fmt)


def historical_execute(task, context):
    with patch.object(execution, "coerce", historical_fold):
        return execution.execute_task(task, context)


def historical_verify(task, result, context):
    with patch.object(execution, "coerce", historical_fold):
        return execution.verify_task(task, result, context)


def forbidden_execution(task, context):
    (Path(context["run_dir"]) / "unexpected-execution").write_text(task["id"])
    raise AssertionError("Retained receipt admission must not execute a task")


def observed_verify(task, result, context):
    with (Path(context["run_dir"]) / "current-checks.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"task": task["id"], "attempt": context["attempt_number"],
                                 "upstream": sorted(context["upstream"]),
                                 "available": sorted(context["available_upstream"]),
                                 "tool_budget": context["max_tool_calls"]}) + "\n")
    return workers.verify_task(task, result, context)


def delayed_success(task, context):
    if context["attempt_number"] < context["fixture_success_at"]:
        return {"status": "unresolved", "category": "processing_failure", "reason": "Synthetic interrupted calculation"}
    return workers.execute_task(task, context)


def hanging_verify(task, result, context):
    (Path(context["run_dir"]) / "verifier-entered").write_text(str(os.getpid()))
    time.sleep(120)
    return workers.verify_task(task, result, context)


def crashed_verify(task, result, context):
    os._exit(7)


def malformed_verify(task, result, context):
    return {"passed": "yes", "checks": []}


def incomplete_negative_verify(task, result, context):
    return {"passed": False}


def unavailable_source_verify(task, result, context):
    with patch("getittaxed.relations.verify_catalog", side_effect=OSError("Synthetic source temporarily unavailable")):
        return workers.verify_task(task, result, context)


def unavailable_approval_verify(task, result, context):
    with patch.object(workers, "_approval", side_effect=sqlite3.OperationalError("Synthetic approval database unavailable")):
        return workers.verify_task(task, result, context)


class RetainedReceiptReadmissionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self, name="case", *, unknown=False, child=False):
        root = self.root / name
        root.mkdir()
        incoming = root / "incoming"
        incoming.mkdir()
        identity = "   " if unknown else "  acme  "
        # Explicit record fields keep receipt admission independent of inferred
        # spreadsheet/CSV header decisions in the source reader contract.
        (incoming / "records.json").write_text(json.dumps({"records": [
            {"Company": "ACME", "Branch": "East"}, {"Company": identity, "Branch": "East"}]}), encoding="utf-8")
        inventory = index_sources(incoming, root / "index")
        template_path = root / "template.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Audit"
        sheet["A1"] = "Count every source record for company ACME at branch East."
        sheet["B1"] = 777
        if child:
            sheet["A3"] = "Copy the verified count in B1 into B3."
            sheet["B3"] = 888
        book.save(template_path)
        book.close()
        template = inspect_template(template_path)
        count = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate", "depends_on": [],
                 "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": sheet["A1"].value}],
                 "operation": {"type": "aggregate", "aggregate": "count", "table_id": inventory["tables"][0]["id"],
                               "scope_fields": {"company": "Company", "branch": "Branch"}}}
        tasks = [count]
        if child:
            tasks.append({"id": "copy", "sheet": "Audit", "target": "B3", "kind": "expression", "depends_on": ["count"],
                          "requirement_refs": [{"sheet": "Audit", "cell": "A3", "text": sheet["A3"].value}],
                          "operation": {"type": "expression", "expression": "x", "variables": {"x": "count"}}})
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {"company": "ACME", "branches": ["East"]},
                "tasks": tasks, "cells": [], "issues": []}
        settings = {"max_workers": 2, "repair_limit": 3, "task_timeout_seconds": 2,
                    "run_timeout_seconds": 30, "max_tool_calls": 20, "roles": {}}
        context = {"inventory": inventory, "scope": {"company": "ACME", "branch": "East"},
                   "settings": settings, "execution_identity_settings": copy.deepcopy(settings),
                   "run_dir": str(root), "template_path": str(template_path)}
        ledger = Ledger(root / "ledger.sqlite")
        budget = SharedBudget(root / "model-budget.sqlite", 20, 100000)
        budget.reserve("Earlier controlled fixture request", 10)
        return ledger, plan, context, budget

    def run_tasks(self, fixture, *, execute=workers.execute_task, verify=workers.verify_task, cancel=None):
        ledger, plan, context, _ = fixture
        return run_tasks(ledger, "retained", plan, context, execute_task=execute, verify_task=verify, cancel=cancel)

    def history(self, ledger):
        with closing(sqlite3.connect(ledger.path)) as db:
            return db.execute("SELECT run,branch,logical,attempt,receipt FROM audit_receipts ORDER BY logical,attempt").fetchall()

    def observations(self, context):
        path = Path(context["run_dir"]) / "current-checks.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def assert_no_execution(self, context):
        self.assertFalse((Path(context["run_dir"]) / "unexpected-execution").exists())

    def initialize_without_execution(self, fixture):
        stop = threading.Event()
        stop.set()
        self.assertEqual("cancelled", self.run_tasks(fixture, execute=forbidden_execution, cancel=stop)["status"])

    def store_receipt(self, ledger, task, result, verification):
        logical = ledger.states("retained", "")[task["id"]]["logical"]
        attempt = ledger.claim("retained", "", logical, 4)
        ledger.complete_attempt("retained", "", logical, attempt, result=result, verification=verification)

    def test_old_whitespace_receipt_is_revoked_without_new_attempt_or_model_cost(self):
        fixture = self.fixture(unknown=True)
        ledger, plan, context, budget = fixture
        first = self.run_tasks(fixture, execute=historical_execute, verify=historical_verify)
        self.assertEqual("1", first["results"]["count"]["value"])
        self.assertFalse(execution.verify_task(plan["tasks"][0], first["results"]["count"], context)["passed"])
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertNotIn("count", resumed["results"], resumed)
        self.assertEqual({"count": 1}, resumed["attempts"])
        after = ledger.states("retained", "")
        self.assertEqual("failed", after["count"]["state"])
        self.assertEqual(states["count"]["receipt"], after["count"]["receipt"])
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(["count"], [event["task_id"] for event in ledger.events("retained") if event["kind"] == "acceptance.revoked"])
        self.assert_no_execution(context)

    def test_valid_cached_result_is_checked_without_execution_or_receipt_rewrite(self):
        fixture = self.fixture()
        ledger, _, context, budget = fixture
        first = self.run_tasks(fixture)
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertEqual([{"task": "count", "attempt": 1, "upstream": [], "available": [], "tool_budget": 0}], self.observations(context))
        self.assertEqual(first, resumed)
        self.assertEqual(states, ledger.states("retained", ""))
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assert_no_execution(context)

    def test_repaired_receipts_keep_their_actual_attempt_and_approval_checks(self):
        for attempt in (2, 3, 4):
            with self.subTest(attempt=attempt):
                fixture = self.fixture(str(attempt))
                ledger, _, context, budget = fixture
                context["fixture_success_at"] = attempt
                first = self.run_tasks(fixture, execute=delayed_success)
                self.assertEqual(attempt, first["attempts"]["count"])
                self.assertEqual("deterministic_reinspection", first["results"]["count"]["repair_receipt"]["mode"])
                history, spent = self.history(ledger), budget.snapshot()
                resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
                self.assertEqual([attempt], [row["attempt"] for row in self.observations(context)])
                self.assertEqual(first, resumed)
                self.assertEqual(history, self.history(ledger))
                self.assertEqual(spent, budget.snapshot())
                self.assert_no_execution(context)

    def test_rejected_parent_withholds_cached_descendant_without_claiming_it_was_checked(self):
        fixture = self.fixture(unknown=True, child=True)
        ledger, _, context, _ = fixture
        first = self.run_tasks(fixture, execute=historical_execute, verify=historical_verify)
        self.assertEqual({"count", "copy"}, set(first["results"]))
        states, history = ledger.states("retained", ""), self.history(ledger)
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertEqual({}, resumed["results"])
        self.assertEqual(first["attempts"], resumed["attempts"])
        self.assertEqual("dependency_blocked", next(i["category"] for i in resumed["issues"] if i["task_id"] == "copy"))
        self.assertEqual(["count"], [row["task"] for row in self.observations(context)])
        self.assertEqual(states["copy"], ledger.states("retained", "")["copy"])
        self.assertEqual(history, self.history(ledger))
        self.assert_no_execution(context)

    def approved_repair_fixture(self, name="case"):
        fixture = self.fixture(name, child=True)
        ledger, plan, context, budget = fixture
        count, dependent = plan["tasks"]
        dependent.update(kind="unresolved", depends_on=[], operation={
            "type": "unresolved", "category": "missing", "reason": "A declarative reconciliation is required."})
        plan["tasks"] = [dependent, count]  # The retained effective dependency supplies the order.
        context["settings"]["roles"] = {"repair": "fixture", "verifier": "fixture"}
        self.initialize_without_execution(fixture)
        local = {**context, "template_sha256": plan["template_sha256"], "attempt_number": 1,
                 "upstream": {}, "available_upstream": {}, "max_tool_calls": 20, "previous_failure": None}
        result = workers.execute_task(count, local)
        self.store_receipt(ledger, count, result, workers.verify_task(count, result, local))
        logical = ledger.states("retained", "")[dependent["id"]]["logical"]
        attempt = ledger.claim("retained", "", logical, 4)
        ledger.complete_attempt("retained", "", logical, attempt, category="missing", reason="An approved repair was needed.")
        local.update(attempt_number=2, available_upstream={"count": result})
        template = inspect_template(context["template_path"])
        effective = workers._check_effective(dependent, {
            "type": "expression", "expression": "x", "variables": {"x": "count"}}, local, template)
        # This is an independently authored approval fixture. No live model or
        # financial-interpretation acceptance is claimed by this scheduler test.
        approval = workers._receipt(dependent, effective, local, template, "model_reviewed")
        workers._approval(local, approval, record=True)
        repaired = execution.execute_task(effective, {**local, "upstream": {"count": result}})
        repaired.update(effective_task=effective, repair_receipt=approval)
        self.assertTrue(workers.verify_task(dependent, repaired, local)["passed"])
        self.store_receipt(ledger, dependent, repaired, workers.verify_task(dependent, repaired, local))
        return fixture

    def test_approved_repair_added_dependency_is_readmitted_before_its_dependent(self):
        fixture = self.approved_repair_fixture()
        ledger, _, context, budget = fixture
        history, spent = self.history(ledger), budget.snapshot()
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertEqual("verified", resumed["status"], resumed)
        self.assertEqual("2", resumed["results"]["copy"]["value"])
        self.assertEqual([("count", 1, []), ("copy", 2, ["count"])],
                         [(row["task"], row["attempt"], row["upstream"]) for row in self.observations(context)])
        self.assertEqual({"count": 1, "copy": 2}, resumed["attempts"])
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assert_no_execution(context)

    def test_approved_repair_keeps_authenticated_roles_after_routing_changes(self):
        for name, roles in (("replacement", {"repair": "replacement", "verifier": "replacement"}), ("disabled", {})):
            with self.subTest(routing=name):
                fixture = self.approved_repair_fixture(name)
                ledger, _, context, budget = fixture
                context["settings"]["roles"] = roles
                states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
                settings = copy.deepcopy(context["settings"])
                resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
                self.assertEqual("verified", resumed["status"], resumed)
                self.assertEqual("2", resumed["results"]["copy"]["value"])
                self.assertEqual({"count": 1, "copy": 2}, resumed["attempts"])
                self.assertEqual(states, ledger.states("retained", ""))
                self.assertEqual(history, self.history(ledger))
                self.assertEqual(spent, budget.snapshot())
                self.assertEqual(settings, context["settings"])
                self.assert_no_execution(context)

    def test_enabling_models_does_not_invalidate_an_unchanged_deterministic_repair(self):
        fixture = self.fixture()
        ledger, _, context, budget = fixture
        context["fixture_success_at"] = 2
        first = self.run_tasks(fixture, execute=delayed_success)
        context["settings"]["roles"] = {"repair": "newly-configured", "verifier": "newly-configured"}
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        settings = copy.deepcopy(context["settings"])
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertEqual(first, resumed)
        self.assertEqual(states, ledger.states("retained", ""))
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(settings, context["settings"])
        self.assert_no_execution(context)

    def test_readable_approval_store_without_the_exact_digest_cannot_authorize_roles(self):
        fixture = self.approved_repair_fixture()
        ledger, _, context, budget = fixture
        # A readable but altered store does not authenticate the retained role
        # names. Preserve that rejection even if current routing names differ.
        approval_path = Path(context["run_dir"]) / "repair-reviews.sqlite"
        with closing(sqlite3.connect(approval_path)) as db, db:
            db.execute("UPDATE approved SET digest=?", ("0" * 64,))
        context["settings"]["roles"] = {"repair": "replacement", "verifier": "replacement"}
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertNotIn("copy", resumed["results"])
        self.assertEqual("failed", ledger.states("retained", "")["copy"]["state"])
        self.assertEqual({"count": 1, "copy": 2}, resumed["attempts"])
        self.assertEqual(states["copy"]["receipt"], ledger.states("retained", "")["copy"]["receipt"])
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assert_no_execution(context)

    def test_unavailable_approval_database_withholds_without_revocation_or_creation(self):
        fixture = self.approved_repair_fixture()
        ledger, _, context, budget = fixture
        approval_path = Path(context["run_dir"]) / "repair-reviews.sqlite"
        temporarily_unavailable = approval_path.with_suffix(".unavailable")
        approval_path.rename(temporarily_unavailable)
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        paused = self.run_tasks(fixture, execute=forbidden_execution)
        self.assertEqual("waiting", paused["status"])
        self.assertNotIn("copy", paused["results"])
        self.assertFalse(approval_path.exists())
        self.assertEqual(states, ledger.states("retained", ""))
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        temporarily_unavailable.rename(approval_path)
        resumed = self.run_tasks(fixture, execute=forbidden_execution)
        self.assertEqual("verified", resumed["status"], resumed)
        self.assertEqual({"count": 1, "copy": 2}, resumed["attempts"])
        self.assert_no_execution(context)

    def test_actual_verifier_io_errors_are_incomplete_instead_of_proven_rejections(self):
        for name, verifier in (("source", unavailable_source_verify), ("approval", unavailable_approval_verify)):
            with self.subTest(failure=name):
                fixture = self.fixture(name) if name == "source" else self.approved_repair_fixture(name)
                ledger, _, context, budget = fixture
                if name == "source":
                    self.run_tasks(fixture)
                states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
                result = self.run_tasks(fixture, execute=forbidden_execution, verify=verifier)
                self.assertEqual("waiting", result["status"], result)
                self.assertEqual(states, ledger.states("retained", ""))
                self.assertEqual(history, self.history(ledger))
                self.assertEqual(spent, budget.snapshot())
                self.assertEqual({key: value["attempts"] for key, value in states.items()}, result["attempts"])
                self.assertEqual("verified", self.run_tasks(fixture, execute=forbidden_execution)["status"])
                self.assert_no_execution(context)

    def test_current_publication_gate_can_reject_an_arithmetically_valid_old_receipt(self):
        fixture = self.fixture()
        ledger, plan, context, _ = fixture
        from openpyxl import load_workbook
        book = load_workbook(context["template_path"])
        book["Audit"].merge_cells("B1:C1")
        book.save(context["template_path"])
        book.close()
        template = inspect_template(context["template_path"])
        task = plan["tasks"][0]
        task["target"] = "C1"
        plan["template_sha256"] = template["sha256"]
        plan["cells"] = [{"sheet": "Audit", "cell": cell, "kind": "static", "reason": "Original content"}
                         for cell in ("A1", "B1")]
        plan["cells"].append({"sheet": "Audit", "cell": "C1", "kind": "output", "task_id": "count", "reason": "Scoped count"})
        plan["requirement_manifest"] = make_manifest(template, [{"sheet": "Audit", "target": "C1", "metric": "count",
            "description": "The requested count", "refs": task["requirement_refs"]}])
        policy = Path(context["run_dir"]) / "publication-policy.json"
        policy.write_text(canonical({"plan": plan, "template": template}))
        context["publication_policy"] = {"path": str(policy), "sha256": hashlib.sha256(policy.read_bytes()).hexdigest()}
        self.initialize_without_execution(fixture)
        local = {**context, "template_sha256": plan["template_sha256"], "attempt_number": 1,
                 "upstream": {}, "available_upstream": {}, "max_tool_calls": 20, "previous_failure": None}
        result = workers.execute_task(task, local)
        verdict = workers.verify_task(task, result, local)
        self.assertTrue(verdict["passed"], verdict)
        self.assertTrue(any(issue["category"] == "output_geometry" for issue in receipt_issues(task, result, local)))
        self.store_receipt(ledger, task, result, verdict)
        history = self.history(ledger)
        resumed = self.run_tasks(fixture, execute=forbidden_execution, verify=observed_verify)
        self.assertNotIn("count", resumed["results"], resumed)
        self.assertEqual("output_geometry", resumed["issues"][0]["category"])
        self.assertEqual({"count": 1}, resumed["attempts"])
        self.assertEqual("failed", ledger.states("retained", "")["count"]["state"])
        self.assertEqual(history, self.history(ledger))
        self.assert_no_execution(context)

    def test_timed_out_verifier_withholds_without_revocation_then_retries_same_receipt(self):
        fixture = self.fixture()
        ledger, _, context, budget = fixture
        first = self.run_tasks(fixture)
        states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
        started = time.monotonic()
        paused = self.run_tasks(fixture, execute=forbidden_execution, verify=hanging_verify)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual("waiting", paused["status"])
        self.assertEqual({}, paused["results"])
        self.assertEqual(first["attempts"], paused["attempts"])
        self.assertEqual(states, ledger.states("retained", ""))
        self.assertEqual(history, self.history(ledger))
        self.assertEqual(spent, budget.snapshot())
        self.assertEqual(first, self.run_tasks(fixture, execute=forbidden_execution))
        self.assert_no_execution(context)

    def test_cancellation_and_run_deadline_never_admit_unchecked_cached_values(self):
        for mode in ("cancel", "deadline"):
            with self.subTest(mode=mode):
                fixture = self.fixture(mode)
                ledger, _, context, budget = fixture
                first = self.run_tasks(fixture)
                states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
                if mode == "deadline":
                    context["settings"]["run_timeout_seconds"] = 0.1
                    cancel = None
                else:
                    until = time.monotonic() + 30
                    def cancel():
                        self.assertLess(time.monotonic(), until, "Verifier did not start before the cancellation deadline")
                        return (Path(context["run_dir"]) / "verifier-entered").exists()
                result = self.run_tasks(fixture, execute=forbidden_execution, verify=hanging_verify, cancel=cancel)
                self.assertEqual("cancelled" if mode == "cancel" else "deadline", result["status"])
                self.assertEqual({}, result["results"])
                self.assertEqual(first["attempts"], result["attempts"])
                self.assertEqual(states, ledger.states("retained", ""))
                self.assertEqual(history, self.history(ledger))
                self.assertEqual(spent, budget.snapshot())
                self.assert_no_execution(context)

    def test_crashed_or_malformed_verifier_preserves_history_without_current_acceptance(self):
        for verifier in (crashed_verify, malformed_verify, incomplete_negative_verify):
            with self.subTest(verifier=verifier.__name__):
                fixture = self.fixture(verifier.__name__)
                ledger, _, context, budget = fixture
                first = self.run_tasks(fixture)
                states, history, spent = ledger.states("retained", ""), self.history(ledger), budget.snapshot()
                result = self.run_tasks(fixture, execute=forbidden_execution, verify=verifier)
                self.assertEqual("waiting", result["status"])
                self.assertEqual({}, result["results"])
                self.assertEqual(first["attempts"], result["attempts"])
                self.assertEqual(states, ledger.states("retained", ""))
                self.assertEqual(history, self.history(ledger))
                self.assertEqual(spent, budget.snapshot())
                self.assertEqual(first, self.run_tasks(fixture, execute=forbidden_execution))
                self.assert_no_execution(context)

    def test_application_resume_withholds_the_old_verified_scope_value(self):
        _, plan, context, _ = self.fixture(unknown=True, child=True)
        from openpyxl import load_workbook
        root = Path(context["run_dir"])
        book = load_workbook(context["template_path"])
        book["Audit"]["A3"] = "Provide a separate reconciliation from the supplemental source at B3."
        book.save(context["template_path"])
        book.close()
        template = inspect_template(context["template_path"])
        count, pending = plan["tasks"]
        pending.update(kind="unresolved", depends_on=[], operation={
            "type": "unresolved", "category": "missing", "reason": "The separate supplemental source is unavailable."},
            requirement_refs=[{"sheet": "Audit", "cell": "A3", "text": book["Audit"]["A3"].value}])
        plan["template_sha256"] = template["sha256"]
        plan["scope"]["metadata"] = {"requirement_refs": count["requirement_refs"]}
        plan["cells"] = [{"sheet": "Audit", "cell": cell, "kind": "static", "reason": "Original instruction"}
                         for cell in ("A1", "A3")]
        plan["cells"].extend([
            {"sheet": "Audit", "cell": "B1", "kind": "output", "task_id": "count", "reason": "Scoped count"},
            {"sheet": "Audit", "cell": "B3", "kind": "unresolved", "task_id": "copy", "reason": "Separate source pending"}])
        manifest = make_manifest(template, [
            {"sheet": "Audit", "target": "B1", "metric": "count", "description": "The scoped count", "refs": count["requirement_refs"]},
            {"sheet": "Audit", "target": "B3", "metric": "observation", "description": "Separate reconciliation", "refs": pending["requirement_refs"]}])
        plan_path = root / "authored-plan.json"
        plan_path.write_text(canonical(plan))
        app = Application(root / "application")
        self.addCleanup(app.shutdown)
        settings = app.store.get()
        settings.update(worker_selection="manual", max_workers=1, repair_limit=0,
                        planning_page_selection="manual", profiles=[], roles={})
        app.store.save(settings)
        with patch.object(app, "_launch"), patch.object(service, "execute_task", historical_execute), \
             patch.object(service, "verify_task", historical_verify):
            run = app.start({"template_path": context["template_path"], "source_path": str(root / "incoming"),
                             "output_dir": str(root / "reports"), "plan_path": str(plan_path)},
                            authored_requirements=manifest)["run_id"]
            app._run(run, threading.Event())
        first = app.record(run)
        self.assertEqual("partial", first["status"], first["issues"])
        old_report, = first["reports"]
        book = load_workbook(old_report, data_only=True)
        self.assertEqual(1, book["Audit"]["B1"].value)
        self.assertTrue(book["Audit"]["B1"].comment.text.startswith("VERIFIED:"))
        book.close()
        old_report_hash = hashlib.sha256(Path(old_report).read_bytes()).hexdigest()
        branch = json.dumps(["ACME", "East"])
        states, history = app.ledger.states(run, branch), self.history(app.ledger)
        directory = app._run_path(run)
        committed = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in (
            "plan.json", "source-inventory.json", "input-commitment.json", "requirement-manifest.json")}
        with patch.object(app, "_launch"):
            app.resume(run)
            app._run(run, threading.Event())
        current = app.record(run)
        # With no remaining publication attempt, the historical workbook stays
        # intact; it is no longer returned as a current accepted branch report.
        self.assertNotIn(old_report, current["reports"])
        self.assertNotEqual("verified", current["status"])
        after = app.ledger.states(run, branch)
        self.assertEqual("failed", after["count"]["state"])
        self.assertEqual(states["count"]["receipt"], after["count"]["receipt"])
        self.assertEqual({key: value["attempts"] for key, value in states.items()},
                         {key: value["attempts"] for key, value in after.items()})
        self.assertEqual(history, self.history(app.ledger))
        self.assertEqual(old_report_hash, hashlib.sha256(Path(old_report).read_bytes()).hexdigest())
        self.assertEqual(committed, {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in committed})
        self.assertFalse((directory / "model-budget.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
