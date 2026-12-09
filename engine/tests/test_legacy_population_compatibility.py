"""Old inferred row omissions remain historical evidence, never new financial proof."""

import copy
from collections import Counter
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, relations, source_grid, sources, workers
import getittaxed.service as service
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.contracts import PlanError, canonical, fingerprint
from getittaxed.ledger import Ledger
from getittaxed.runtime_configuration import execution_settings
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget
from getittaxed.source_population_compatibility import SourcePopulationIncompatible, require_compatible_source_population
from getittaxed.workbooks import inspect_template
from engine.tests.source_layout_fixture import source_header


class LegacyPopulationCompatibility(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Handwritten published paths use the canonical directory that the
        # supervised application captures, including on Windows short paths.
        self.root = Path(temporary.name).resolve()
        self.number = 0
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = "Count every customer record in the current SOURCE population."
        self.template_path = self.root / "master.xlsx"
        book.save(self.template_path)
        self.template = inspect_template(self.template_path)

    def corpus(self, version="v13", role="summary", *, safe=None):
        self.number += 1
        directory = self.root / str(self.number)
        incoming = directory / "SOURCE"
        incoming.mkdir(parents=True)
        if safe == "json":
            (incoming / "records.json").write_text(json.dumps([
                {"Customer": "Alice", "Amount": "10"}, {"Customer": "Bob", "Amount": "20"}]))
        elif safe == "csv":
            (incoming / "records.csv").write_text("Customer,Amount\nAlice,10\nBob,20\n")
        else:
            book = Workbook()
            page = book.active
            if safe == "native":
                for values in (["Customer", "Amount"], ["Alice", 10], ["Bob", 20], ["Total", 30]):
                    page.append(values)
                page.add_table(Table(displayName="DeclaredRows", ref="A1:B4", totalsRowCount=1))
            else:
                page.append(["Customer transactions"])
                page.merge_cells("A1:B1")
                page.append(["Customer", "Amount"])
                page.append(["Alice", 10])
                candidate = {"summary": ["Total", 10], "section": ["North customers"],
                             "repeated_header": ["Customer", "Amount"],
                             "repeated_preamble": ["Customer transactions"]}[role]
                page.append(candidate)
                if role in {"section", "repeated_preamble"}:
                    page.merge_cells("A4:B4")
            book.save(incoming / "records.xlsx")
        current_role = source_grid._row_role

        def historical_role(*args):
            inferred, reason = current_role(*args)
            # Reproduce the old *storage* contract with original physical rows:
            # the non-ambiguous inferred role went to structural, not records.
            return (role, reason) if not safe and inferred.startswith("ambiguous_") else (inferred, reason)

        current_tables = sources._tables

        def historical_tables(path, fmt):
            # Reproduce the complete former storage contract, including its
            # omitted first header/preamble. Merely changing today's version
            # label would incorrectly retain those rows in this old receipt.
            for sheet, columns, metadata, rows in current_tables(path, fmt):
                if safe in {"native", "json"}:
                    yield sheet, columns, metadata, rows
                    continue
                header_row = 1 if safe == "csv" else 2
                historical = copy.deepcopy(metadata)
                historical.pop("header_candidate", None)
                historical.update(header_row=header_row, header_values=["Customer", "Amount"],
                                  header_inference="Historical fixture: inferred heading and preamble excluded",
                                  structural_counts={}, ambiguous_structure_count=0)

                def body():
                    counts = Counter()
                    for number, values, evidence in rows:
                        if number <= header_row:
                            continue
                        if evidence.get("row_role"):
                            counts[evidence["row_role"]] += 1
                        yield number, values, evidence
                    historical["structural_counts"] = dict(counts)
                    historical["ambiguous_structure_count"] = sum(
                        count for name, count in counts.items() if name.startswith("ambiguous_"))

                yield sheet, columns, historical, body()

        with patch.object(sources, "INDEX_VERSION", version), \
             patch.object(source_grid, "_row_role", historical_role), \
             patch.object(sources, "_tables", historical_tables):
            inventory = sources.index_sources(incoming, directory / "cache")
        relations.verify_catalog(inventory)
        return inventory

    def task_context(self, inventory, *, relation=False):
        table = inventory["tables"][0]
        operation = {"type": "aggregate", "aggregate": "count"}
        operation.update({"relation": {"type": "source", "table_id": table["id"]}}
                         if relation else {"table_id": table["id"]})
        task = {"id": "Audit!B2", "sheet": "Audit", "target": "B2", "kind": "aggregate",
                "depends_on": [], "operation": operation,
                "requirement_refs": [{"sheet": "Audit", "cell": "A1",
                                       "text": self.template["sheets"][0]["cells"][0]["value"]}]}
        context = {"inventory": inventory, "scope": {}, "template_path": str(self.template_path),
                   "template_sha256": self.template["sha256"], "upstream": {},
                   "settings": {"max_workers": 1, "max_tool_calls": 20, "max_tokens_per_run": 1000000},
                   "run_dir": str(self.root), "data_dir": str(self.root)}
        return task, context

    def historical_result(self, task, context):
        """Reconstruct the old reduced-body receipt, without accepting it anew."""
        table = context["inventory"]["tables"][0]
        operation = task["operation"]
        if "relation" in operation:
            archived_integrity = sources.verify_inventory_integrity

            def historical_reader(inventory, **_kwargs):
                # Only this old-receipt constructor uses the archival contract.
                # Current execution and verifier calls below keep every current
                # compatibility check; they must reject this retained result.
                return archived_integrity(inventory)

            with patch.object(sources, "verify_inventory_integrity", historical_reader):
                rows, evidence = relations.select_relation(operation, context, requirement_refs=task["requirement_refs"])
        else:
            rows = list(sources.iter_records(context["inventory"], table["id"]))
            evidence = execution.lineage(table, rows, {}, operation, {})
        value = str(len(rows))
        return {"status": "computed", "value": value,
                "writes": [{"sheet": "Audit", "cell": "B2", "kind": "value", "value": value,
                            "value_type": "decimal"}], "evidence": evidence}

    def plan(self, task):
        return {"version": 1, "template_sha256": self.template["sha256"], "scope": {},
                "tasks": [task], "cells": [], "issues": []}

    def seed_receipt(self, ledger, run, task, context):
        plan = self.plan(task)
        signature = fingerprint({"version": 1, "plan": plan, "scope": context["scope"],
                                 "source": context["inventory"]["sha256"],
                                 "settings": execution_settings(context["settings"])})
        logical = canonical([task["sheet"].casefold(), task["target"]])
        ledger.begin(run, "", signature, {task["id"]: logical})
        ledger.claim(run, "", logical, 4)
        result = self.historical_result(task, context)
        ledger.complete_attempt(run, "", logical, 1, result=result,
                                verification={"passed": True, "checks": [{"name": "retained_old_engine_check", "passed": True}]})
        ledger.finish(run, "", "verified", [])
        return result

    def test_old_direct_and_relational_populations_refuse_execution_without_reading_rows(self):
        for version in ("v12", "v13", "v16"):
            inventory = self.corpus(version)
            self.assertEqual(inventory["tables"][0]["metadata"]["structural_counts"], {"summary": 1})
            self.assertEqual(inventory["tables"][0]["row_count"], 1)
            for relation in (False, True):
                with self.subTest(version=version, relation=relation):
                    task, context = self.task_context(inventory, relation=relation)
                    with patch.object(execution, "iter_records", side_effect=AssertionError("Compatibility rejection must not scan rows")), \
                         patch.object(relations, "iter_records", side_effect=AssertionError("Compatibility rejection must not scan rows")):
                        result = execution.execute_task(task, context)
                    self.assertEqual(result["status"], "unresolved")
                    self.assertEqual(result["category"], "source_population_incompatible", result)
                    self.assertEqual(result["writes"], [])
                    self.assertIn("new audit", result["reason"].lower())
                    self.assertNotIn("records.xlsx", result["reason"])
                    self.assertEqual(result["evidence"]["population_compatibility"]["affected_table_count"], 1)

    def test_current_independent_checker_cannot_recertify_an_old_numerical_receipt(self):
        for version in ("v12", "v13", "v16"):
            inventory = self.corpus(version)
            for relation in (False, True):
                with self.subTest(version=version, relation=relation):
                    task, context = self.task_context(inventory, relation=relation)
                    historical = self.historical_result(task, context)
                    self.assertEqual(historical["value"], "1")  # The physical candidate body has TWO records.
                    check = execution.verify_task(task, historical, context)
                    self.assertFalse(check["passed"], check)
                    self.assertEqual(check["category"], "source_population_incompatible")

    def test_every_previously_removed_inferred_role_is_blocked_but_historical_rows_stay_readable(self):
        for role in ("summary", "section", "repeated_header", "repeated_preamble"):
            with self.subTest(role=role):
                inventory = self.corpus(role=role)
                table = inventory["tables"][0]
                self.assertEqual(table["metadata"]["structural_counts"], {role: 1})
                self.assertEqual(len(list(sources.iter_records(inventory, table["id"]))), 1)
                structural = list(sources.iter_structural_records(inventory, table["id"]))
                self.assertEqual(structural[0]["evidence"]["row_role"], role)
                task, context = self.task_context(inventory)
                result = execution.execute_task(task, context)
                self.assertEqual(result.get("category"), "source_population_incompatible")

    def test_legacy_named_records_and_native_declared_totals_remain_executable_and_verifiable(self):
        for version in ("v12", "v13", "v16"):
            for kind in ("json", "native"):
                inventory = self.corpus(version, safe=kind)
                for relation in (False, True):
                    with self.subTest(version=version, kind=kind, relation=relation):
                        task, context = self.task_context(inventory, relation=relation)
                        result = execution.execute_task(task, context)
                        self.assertEqual(result["value"], "2", result)
                        self.assertTrue(execution.verify_task(task, result, context)["passed"])
                if kind == "native":
                    table = inventory["tables"][0]
                    self.assertEqual(table["metadata"]["structural_counts"], {"declared_total": 1})

    def test_legacy_plain_csv_with_an_inferred_header_requires_a_fresh_population(self):
        for version in ("v12", "v13", "v16"):
            inventory = self.corpus(version, safe="csv")
            table = inventory["tables"][0]
            original = sources.encoded(inventory)
            self.assertEqual([2, 3], [r["row"] for r in sources.iter_records(inventory, table["id"])])
            for relation in (False, True):
                with self.subTest(version=version, relation=relation):
                    task, context = self.task_context(inventory, relation=relation)
                    result = execution.execute_task(task, context)
                    self.assertEqual("source_population_incompatible", result["category"], result)
                    self.assertEqual([], result["writes"])
                    self.assertFalse(execution.verify_task(task, self.historical_result(task, context), context)["passed"])
            self.assertEqual(original, sources.encoded(inventory))

    def test_new_audit_bypasses_omitted_v16_population_in_the_same_cache(self):
        old = self.corpus("v16")
        original = sources.encoded(old)
        old_table = old["tables"][0]
        old_shard = Path(old_table["data_path"]).read_bytes()
        current = sources.index_sources(old["root"], Path(old["root"]).parent / "cache")
        table = current["tables"][0]
        self.assertEqual([1, 2, 3, 4], [record["row"] for record in sources.iter_records(current, table["id"])])
        self.assertEqual("v18", current["index_version"])
        self.assertNotEqual(old_table["data_path"], table["data_path"])
        require_compatible_source_population(current)
        task, context = self.task_context(current, relation=True)
        task["operation"]["relation"]["header"] = source_header(
            ["Customer", "Amount"], task["requirement_refs"][0], row=2,
            preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Customer transactions"}]}])
        task["operation"]["relation"]["detail_key"] = {
            "fields": ["Customer"], "exclude_roles": [], "include_roles": ["ambiguous_summary"],
            "requirement": task["requirement_refs"][0]}
        result = execution.execute_task(task, context)
        self.assertEqual("2", result["value"], result)
        self.assertTrue(execution.verify_task(task, result, context)["passed"])
        relations.verify_catalog(old)
        self.assertEqual(original, sources.encoded(old))
        self.assertEqual(old_shard, Path(old_table["data_path"]).read_bytes())
        again = sources.index_sources(old["root"], Path(old["root"]).parent / "cache")
        self.assertEqual(current["sha256"], again["sha256"])

    def test_scheduler_rejects_before_reusing_or_mutating_retained_verified_receipts(self):
        inventory = self.corpus()
        task, context = self.task_context(inventory)
        ledger = Ledger(self.root / "audit.sqlite")
        self.seed_receipt(ledger, "retained", task, context)
        before_states, before_events = ledger.states("retained", ""), ledger.events("retained")
        budget = SharedBudget(self.root / "model-budget.sqlite", 20, 1000000)
        budget.reserve("a previously charged request", 200)
        spent = budget.snapshot()
        with self.assertRaises(PlanError) as caught:
            run_tasks(ledger, "retained", self.plan(task), context,
                      execute_task=workers.execute_task, verify_task=workers.verify_task)
        self.assertEqual(getattr(caught.exception, "category", None), "source_population_incompatible")
        self.assertEqual(ledger.states("retained", ""), before_states)
        self.assertEqual(ledger.events("retained"), before_events)
        self.assertEqual(budget.snapshot(), spent)

    def test_direct_repair_refuses_before_constructing_a_provider_or_spending_budget(self):
        inventory = self.corpus()
        task, context = self.task_context(inventory)
        context.update(attempt_number=2, max_tool_calls=20)
        context["settings"]["roles"] = {"repair": "selected", "verifier": "selected"}
        budget = SharedBudget(self.root / "model-budget.sqlite", 20, 1000000)
        budget.reserve("retained earlier request", 200)
        spent = budget.snapshot()
        with patch.object(workers, "ProviderGateway", side_effect=AssertionError("No model repair can restore the old population")):
            result = workers.execute_task(task, context)
        self.assertEqual(result["category"], "source_population_incompatible")
        self.assertEqual(result["tool_calls"], 0)
        self.assertEqual(budget.snapshot(), spent)

    def test_gate_checks_the_whole_catalog_with_bounded_private_details_and_no_version_shortcut(self):
        tables = [{"id": f"{i:064x}", "path": f"private-{i}.xlsx", "sheet": "Private name",
                   "metadata": {"structural_counts": {"section": 2}}} for i in range(100)]
        inventory = {"index_version": "v14", "tables": tables}
        original = copy.deepcopy(inventory)
        with patch.object(sources, "iter_records", side_effect=AssertionError("Metadata gate cannot read row bodies")), \
             patch.object(sources, "iter_structural_records", side_effect=AssertionError("Metadata gate cannot read structural rows")):
            with self.assertRaises(SourcePopulationIncompatible) as caught:
                require_compatible_source_population(inventory)
        self.assertEqual(caught.exception.details["affected_table_count"], 100)
        self.assertEqual(len(caught.exception.details["affected_tables"]), 16)
        self.assertTrue(caught.exception.details["affected_tables_truncated"])
        self.assertNotIn("private", json.dumps(caught.exception.details).lower())
        self.assertNotIn("Private", str(caught.exception))
        self.assertEqual(inventory, original)
        # A current index label cannot authorize old removed-role metadata;
        # conversely an old label with no automatic removals remains admitted.
        require_compatible_source_population({"index_version": "v12", "tables": [
            {"metadata": {"structural_counts": {"declared_total": 1, "ambiguous_summary": 2}}}]})

    def application_record(self, inventory):
        task, context = self.task_context(inventory)
        plan_path = self.root / "authored-plan.json"
        atomic_json(plan_path, self.plan(task))
        app = Application(self.root / f"application-{self.number}")
        self.addCleanup(app.shutdown)
        profile = {"id": "local", "protocol": "openai_chat", "model": "user-model",
                   "base_url": "http://127.0.0.1:12345/v1", "max_output_tokens": 200}
        app.store.save({**copy.deepcopy(DEFAULTS), "profiles": [profile],
                        "roles": {role: "local" for role in ("planner", "verifier", "repair")}})
        with patch.object(app, "_launch"):
            run = app.start({"template_path": str(self.template_path), "source_path": inventory["root"],
                             "output_dir": str(self.root / "reports"), "plan_path": str(plan_path)})["run_id"]
        directory = app._run_path(run)
        atomic_json(directory / "source-inventory.json", inventory)
        record = app.record(run)
        Path(record["snapshot_path"]).write_bytes(self.template_path.read_bytes())
        output = Path(record["output_dir"])
        output.mkdir(parents=True)
        report = output / "historical-report.xlsx"
        report.write_bytes(self.template_path.read_bytes())
        app._update(run, status="verified", reports=[str(report)], snapshot_sha256=self.template["sha256"],
                    source_capture={"path": inventory["root"], "inventory_file_sha256":
                                    hashlib.sha256((directory / "source-inventory.json").read_bytes()).hexdigest()})
        context["settings"] = app.record(run)["settings"]
        self.seed_receipt(app.ledger, run, task, context)
        budget = SharedBudget(directory / "model-budget.sqlite", context["settings"]["max_tool_calls"],
                              context["settings"]["max_tokens_per_run"])
        budget.reserve("already spent", 200)
        return app, run, report, budget

    def test_application_resume_and_model_switch_preserve_historical_artifacts_and_counters(self):
        inventory = self.corpus()
        app, run, report, budget = self.application_record(inventory)
        directory = app._run_path(run)
        for action in ("resume", "reconfigure"):
            with self.subTest(action=action):
                before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in directory.iterdir() if path.is_file() and path.name != "run.json"}
                events, states, spent = app.ledger.events(run), app.ledger.states(run, ""), budget.snapshot()
                with patch.object(app, "_launch") as launch, self.assertRaises(PlanError) as caught:
                    if action == "resume":
                        app.resume(run)
                    else:
                        app._update(run, status="partial")
                        app.reconfigure(run, app.store.get())
                self.assertEqual(getattr(caught.exception, "category", None), "source_population_incompatible")
                launch.assert_not_called()
                self.assertEqual({path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                  for path in directory.iterdir() if path.is_file() and path.name != "run.json"}, before)
                self.assertEqual(app.ledger.events(run), events)
                self.assertEqual(app.ledger.states(run, ""), states)
                self.assertEqual(budget.snapshot(), spent)
                self.assertTrue(report.is_file())
                self.assertEqual(app.record(run)["reports"], [])
                self.assertEqual([str(report)], [item["path"] for item in app.record(run)["historical_reports"]])
                self.assertEqual(self.template_path.read_bytes(), report.read_bytes())

    def test_internal_application_invocation_stops_after_catalog_proof_before_planning_or_reuse(self):
        # A current version label cannot bless positive historical omission
        # metadata. This specifically reaches the independent population gate
        # after catalog proof, rather than the older-reader preflight guard.
        inventory = self.corpus(sources.INDEX_VERSION)
        app, run, report, budget = self.application_record(inventory)
        directory = app._run_path(run)
        plan_bytes = Path(app.record(run)["imported_plan_path"]).read_bytes()
        (directory / "imported-plan.json").write_bytes(plan_bytes)
        app._update(run, imported_plan_sha256=hashlib.sha256(plan_bytes).hexdigest())
        before_source = (directory / "source-inventory.json").read_bytes()
        before_report = report.read_bytes()
        events, states, spent = app.ledger.events(run), app.ledger.states(run, ""), budget.snapshot()
        with patch.object(relations, "verify_catalog", wraps=relations.verify_catalog) as proof, \
             patch.object(service, "index_sources", side_effect=AssertionError("Old runs must not silently reindex")), \
             patch.object(service.TemplatePlanner, "build", side_effect=AssertionError("Cannot plan against omitted rows")), \
             patch.object(service, "run_tasks", side_effect=AssertionError("Cannot reuse old financial receipts")):
            app._run(run, threading.Event())
        record = app.record(run)
        self.assertEqual(proof.call_count, 1)
        self.assertEqual(record["status"], "waiting", record["issues"])
        self.assertEqual(record["issues"][-1]["category"], "source_population_incompatible")
        self.assertEqual(record["issues"][-1]["affected_table_count"], 1)
        self.assertEqual((directory / "source-inventory.json").read_bytes(), before_source)
        self.assertEqual(report.read_bytes(), before_report)
        self.assertEqual(record["reports"], [])
        self.assertEqual([str(report)], [item["path"] for item in record["historical_reports"]])
        self.assertEqual(app.ledger.events(run), events)
        self.assertEqual(app.ledger.states(run, ""), states)
        self.assertEqual(budget.snapshot(), spent)
        self.assertFalse((directory / "failure.txt").exists())


if __name__ == "__main__":
    unittest.main()
