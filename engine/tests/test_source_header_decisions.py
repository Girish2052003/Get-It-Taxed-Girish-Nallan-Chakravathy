"""An inferred heading is a candidate, never permission to omit a source row.

These are synthetic authored-plan tests. They exercise the ordinary Application
and independent arithmetic verifier; they do not claim live model acceptance.
"""

import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks
from getittaxed.config import atomic_json
from getittaxed.relation_schema import schema_family_id
from getittaxed.requirements import make_manifest
from getittaxed.service import Application, discover_scopes


class SourceHeaderDecisions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.serial = 0

    def fixture(self, rows, wording, *, additional=(), native=False, merges=()):
        self.serial += 1
        root = self.root / str(self.serial)
        incoming = root / "incoming"
        incoming.mkdir(parents=True)
        for number, body in enumerate([rows, *additional]):
            book = Workbook()
            book.active.title = "Entries"
            for row in body:
                book.active.append(row)
            for area in merges:
                book.active.merge_cells(area)
            if native:
                book.active.add_table(Table(displayName="DeclaredEntries", ref=f"A1:B{len(body)}"))
            book.save(incoming / f"source-{number}.xlsx")
            book.close()
        template_path = root / "master.xlsx"
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = wording
        book.active["B1"] = 777
        book.save(template_path)
        book.close()
        inventory = sources.index_sources(incoming, root / "cache")
        self.assertEqual([], inventory["errors"])
        sources.verify_inventory_integrity(inventory)
        ref = {"sheet": "Audit", "cell": "A1", "text": wording}
        task = {"id": "count", "sheet": "Audit", "target": "B1", "kind": "aggregate",
                "depends_on": [], "requirement_refs": [ref],
                "operation": {"type": "aggregate", "aggregate": "count",
                              "table_id": inventory["tables"][0]["id"]}}
        context = {"inventory": inventory, "scope": {}, "template_path": str(template_path), "upstream": {}}
        return root, incoming, task, context

    @staticmethod
    def row(number, values):
        return {"row": number, "cells": [{"column": column, "value": value}
                for column, value in enumerate(values, 1) if value not in (None, "")]}

    def decision(self, task, values, *, number=1, mode="header", preamble=()):
        return {**self.row(number, values), "mode": mode, "preamble": list(preamble),
                "requirement": copy.deepcopy(task["requirement_refs"][0])}

    def bind(self, task, decision, *, family=None, **extra):
        table_id = task["operation"].pop("table_id")
        task["operation"]["relation"] = {"type": "family" if family else "source",
            "family_id" if family else "table_id": family or table_id,
            "header": decision, **extra}

    def assert_count(self, task, context, expected):
        result = execution.execute_task(task, context)
        self.assertEqual("computed", result["status"], result)
        self.assertEqual(str(expected), result["value"])
        proof = execution.verify_task(task, result, context)
        self.assertTrue(proof["passed"], proof)
        return result

    def publish(self, root, incoming, task, context):
        template = workbooks.inspect_template(context["template_path"])
        wording = task["requirement_refs"][0]["text"]
        manifest = make_manifest(template, [{"sheet": "Audit", "target": "B1", "metric": "count",
            "description": wording, "refs": task["requirement_refs"]}])
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "tasks": [task],
                "issues": [], "requirement_manifest": manifest, "cells": [
                    {"sheet": "Audit", "cell": "A1", "kind": "static", "reason": "Current instruction"},
                    {"sheet": "Audit", "cell": "B1", "kind": "output", "task_id": "count",
                     "reason": "All current source records"}]}
        plan_path = root / "authored-plan.json"
        atomic_json(plan_path, plan)
        app = Application(root / "app")
        try:
            with patch.object(app, "_launch"):
                run_id = app.start({"template_path": context["template_path"], "source_path": str(incoming),
                    "output_dir": str(root / "reports"), "plan_path": str(plan_path)},
                    authored_requirements=manifest)["run_id"]
                app._run(run_id, threading.Event())
            record = app.record(run_id)
            self.assertEqual("verified", record["status"], record)
            self.assertEqual([], record["issues"])
            report, = record["reports"]
            book = load_workbook(report, data_only=True)
            try:
                value = book["Audit"]["B1"].value
                self.assertTrue(book["Audit"]["B1"].comment.text.startswith("VERIFIED:"))
            finally:
                book.close()
            accountability_path, = Path(record["output_dir"]).glob("*-accountability.json")
            accountability = json.loads(accountability_path.read_text(encoding="utf-8"))
            self.assertEqual({"count": 1}, accountability["tasks"]["attempts"])
            self.assertFalse((app._run_path(run_id) / "model-budget.sqlite").exists())
            return value, accountability
        finally:
            app.shutdown()

    def test_all_text_mixed_following_and_single_record_are_physically_retained(self):
        cases = ([["Alice", "East"], ["Bob", "West"]],
                 [["Alice", "East"], ["Bob", 123]], [["Alice", "East"]])
        for rows in cases:
            with self.subTest(rows=rows):
                _, _, _, context = self.fixture(rows, "Count every source record. The source has no header row.")
                table, = context["inventory"]["tables"]
                captured = list(sources.iter_records(context["inventory"], table["id"]))
                self.assertEqual(list(range(1, len(rows) + 1)), [record["row"] for record in captured])
                self.assertIsNone(table["metadata"]["header_row"])
                self.assertEqual("ambiguous_header", captured[0]["evidence"]["row_role"])

    def test_unqualified_population_cannot_verify_an_omitted_first_record(self):
        for rows in ([["Alice", "East"], ["Bob", "West"]],
                     [["Alice", "East"], ["Bob", 123]], [["Alice", "East"]]):
            with self.subTest(rows=rows):
                _, _, task, context = self.fixture(rows, "Count every source record. The source has no header row.")
                result = execution.execute_task(task, context)
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual("ambiguous", result["category"])
                self.assertEqual([], result["writes"])
                self.assertFalse(execution.verify_task(task, result, context)["passed"])

    def test_plain_no_header_instruction_publishes_all_records_with_exact_record_decision(self):
        wording = ("Count every record in current source workbook, including the first physical row, in B1. "
                   "The source has no header row.")
        for rows, expected in (([["Alice", "East"], ["Bob", "West"]], 2),
                               ([["Alice", "East"], ["Bob", 123]], 2), ([["Alice", "East"]], 1)):
            with self.subTest(rows=rows):
                root, incoming, task, context = self.fixture(rows, wording)
                self.bind(task, self.decision(task, rows[0], mode="record"))
                value, accountability = self.publish(root, incoming, task, context)
                self.assertEqual(expected, value)
                self.assertEqual(wording, task["requirement_refs"][0]["text"])
                receipt = accountability["tasks"]["results"]["count"]["evidence"]["inputs"][0]
                self.assertEqual(list(range(1, expected + 1)), receipt["selected_rows"])
                self.assertEqual("record", receipt["header_decisions"][0]["mode"])

    def test_exact_header_exclusion_publishes_only_body_records(self):
        rows = [["Reference", "Amount"], ["T1", 10], ["T2", 20]]
        root, incoming, task, context = self.fixture(rows,
            "Count the source records in B1. Row 1 contains the Reference and Amount column headings.")
        self.bind(task, self.decision(task, rows[0]))
        value, accountability = self.publish(root, incoming, task, context)
        self.assertEqual(2, value)
        receipt = accountability["tasks"]["results"]["count"]["evidence"]["inputs"][0]
        self.assertEqual([2, 3], receipt["selected_rows"])
        self.assertEqual([1], receipt["excluded_rows"]["source_header"])
        self.assertEqual(3, receipt["row_count"])

    def test_header_decision_does_not_remove_later_equal_record(self):
        rows = [["Reference", "Amount"], ["T1", "10"], ["Reference", "Amount"]]
        _, _, task, context = self.fixture(rows,
            "Row 1 contains the Reference and Amount headings. Count every later record with Reference and Amount, "
            "including records whose values repeat the headings.")
        self.bind(task, self.decision(task, rows[0]))
        unresolved = execution.execute_task(task, context)
        self.assertEqual("unresolved", unresolved["status"], unresolved)
        task["operation"]["relation"]["detail_key"] = {"fields": ["Reference", "Amount"],
            "exclude_roles": [], "include_roles": ["ambiguous_header"],
            "requirement": task["requirement_refs"][0]}
        result = self.assert_count(task, context, 2)
        self.assertEqual([2, 3], result["evidence"]["inputs"][0]["selected_rows"])

    def test_preamble_needs_its_own_complete_exact_cell_binding(self):
        rows = [["Current entries"], ["Reference", "Amount"], ["T1", 10]]
        _, _, task, context = self.fixture(rows,
            "Row 1 is the Current entries report title. Row 2 contains Reference and Amount headings. Count the body records.")
        decision = self.decision(task, rows[1], number=2)
        self.bind(task, decision)
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])
        decision["preamble"] = [{**self.row(1, rows[0]), "mode": "header"}]
        result = self.assert_count(task, context, 1)
        self.assertEqual([1, 2], result["evidence"]["inputs"][0]["excluded_rows"]["source_header"])
        decision["preamble"][0]["cells"][0]["value"] = "Different title"
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])

    def test_title_exclusion_and_headerless_first_record_have_separate_decisions(self):
        rows = [["Current entries"], ["T1", 10], ["T2", 20]]
        _, _, task, context = self.fixture(rows,
            "Row 1 is the report title. Every following row is a record; there is no header row. Count all records.")
        decision = self.decision(task, ["T1", "10"], number=2, mode="record",
                                 preamble=[{**self.row(1, rows[0]), "mode": "header"}])
        self.bind(task, decision)
        result = self.assert_count(task, context, 2)
        receipt = result["evidence"]["inputs"][0]
        self.assertEqual([2, 3], receipt["selected_rows"])
        self.assertEqual([1], receipt["excluded_rows"]["source_header"])
        self.assertEqual(["header", "record"], [row["mode"] for row in receipt["header_decisions"]])

    def test_unmapped_occupied_cells_must_still_match_the_complete_binding(self):
        _, _, task, context = self.fixture([["Reference", "Amount", "Other"], ["T1", 10, "Keep"]],
            "Row 1 contains the source column headings. Count every body record.")
        self.bind(task, self.decision(task, ["Reference", "Amount"]), fields={"Reference": "Reference"})
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])
        task["operation"]["relation"]["header"]["cells"].append({"column": 3, "value": "Other"})
        self.assert_count(task, context, 1)

    def test_unavailable_header_cell_is_not_a_literal_layout(self):
        _, _, task, context = self.fixture([["Reference", "=1/0"], ["T1", 10]],
            "Row 1 contains the source headings. Count every body record.")
        self.bind(task, self.decision(task, ["Reference"]))
        result = execution.execute_task(task, context)
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("unsupported", result["category"])

    def test_verifier_reconstructs_header_decisions_in_the_saved_receipt(self):
        _, _, task, context = self.fixture([["Alice", "East"], ["Bob", "West"]],
            "Count every source record, including the first physical row. There is no header row.")
        self.bind(task, self.decision(task, ["Alice", "East"], mode="record"))
        result = self.assert_count(task, context, 2)
        forged = copy.deepcopy(result)
        forged["evidence"]["inputs"][0]["header_decisions"][0]["cells"][0]["value"] = "Someone else"
        self.assertFalse(execution.verify_task(task, forged, context)["passed"])

    def test_explicit_header_precedes_physical_detail_keys_and_section_context(self):
        rows = [["Reference", "Amount"], ["North"], ["T1", 10]]
        _, _, task, context = self.fixture(rows,
            "Row 1 contains Reference and Amount headings. Count records with Amount. "
            "Omit section rows with a blank Amount; their column A text identifies the Branch.", merges=("A2:B2",))
        self.bind(task, self.decision(task, rows[0]),
            detail_key={"fields": ["Amount"], "exclude_roles": ["ambiguous_section"],
                        "requirement": task["requirement_refs"][0]},
            context_fields={"Branch": {"kind": "section", "column": 1}}, scope_fields={"branch": "Branch"})
        context["scope"] = {"branch": "North"}
        result = self.assert_count(task, context, 1)
        receipt = result["evidence"]["inputs"][0]
        self.assertEqual([3], receipt["selected_rows"])
        self.assertEqual([1], receipt["excluded_rows"]["source_header"])
        self.assertEqual([2], receipt["excluded_rows"]["detail_key"])
        self.assertEqual(2, receipt["context_evidence"]["sections"][0]["row"])
        self.assertEqual([], receipt["context_evidence"]["unresolved_boundaries"])

    def test_retained_v17_header_omissions_are_history_only(self):
        # A genuine authenticated old-format shard records the former reader's
        # reduced body. It is not silently rewritten into a v18 population.
        from engine.tests.test_source_header_compatibility import SourceHeaderCompatibilityTests

        legacy = SourceHeaderCompatibilityTests()
        legacy.setUp()
        self.addCleanup(legacy.doCleanups)
        path = legacy.source([["Alice", "East"], ["Bob", "West"]])
        inventory, table = legacy.legacy(path, version="v17", header_row=1,
            header_values=["Alice", "East"], records=[(2, ["Bob", "West"], {})])
        before = Path(table["data_path"]).read_bytes()
        sources.verify_inventory_integrity(inventory)
        self.assertEqual([2], [record["row"] for record in sources.iter_records(inventory, table["id"])])
        with self.assertRaises(sources.SourceCompatibilityError):
            sources.verify_inventory_integrity(inventory, require_current_reader=True)
        legacy.assert_unresolved(inventory, table, "source_population_incompatible")
        task, context = legacy.task_context(inventory, table)
        task["operation"] = {"aggregate": "count", "relation": {"type": "source", "table_id": table["id"]}}
        result = execution.execute_task(task, context)
        self.assertEqual("source_population_incompatible", result["category"])
        self.assertFalse(execution.verify_task(task, result, context)["passed"])
        self.assertEqual(before, Path(table["data_path"]).read_bytes())

    def test_old_native_and_already_retained_candidates_are_not_rejected_by_version(self):
        for native in (False, True):
            with self.subTest(native=native), patch.object(sources, "INDEX_VERSION", "v17"):
                _, _, task, context = self.fixture([["Reference", "Amount"], ["T1", 10]],
                    "Row 1 contains the Reference and Amount headings. Count every body record.", native=native)
            self.assertEqual("v17", context["inventory"]["index_version"])
            sources.verify_inventory_integrity(context["inventory"], require_current_reader=True)
            if not native:
                self.bind(task, self.decision(task, ["Reference", "Amount"]))
            self.assert_count(task, context, 1)

    def captured_legacy(self):
        from engine.tests.test_source_header_compatibility import SourceHeaderCompatibilityTests

        legacy = SourceHeaderCompatibilityTests()
        legacy.setUp()
        self.addCleanup(legacy.doCleanups)
        path = legacy.source([["Alice", "East"], ["Bob", "West"]])
        inventory, table = legacy.legacy(path, version="v17", header_row=1,
            header_values=["Alice", "East"], records=[(2, ["Bob", "West"], {})])
        task, context = legacy.task_context(inventory, table)
        return legacy, inventory, task, context

    def test_retained_header_gate_precedes_scheduler_claim_and_direct_repair(self):
        from getittaxed import workers
        from getittaxed.contracts import canonical
        from getittaxed.ledger import Ledger
        from getittaxed.scheduler import run_tasks
        from getittaxed.shared_budget import SharedBudget
        from getittaxed.source_population_compatibility import SourcePopulationIncompatible

        _, inventory, task, context = self.captured_legacy()
        ledger = Ledger(self.root / "ledger.sqlite")
        logical = canonical([task["sheet"].casefold(), task["target"]])
        ledger.begin("retained", "", "retained-state-fixture", {task["id"]: logical})
        ledger.claim("retained", "", logical, 4)
        ledger.complete_attempt("retained", "", logical, 1, result={"status": "unresolved"},
                                verification={"passed": False}, category="retained_failure")
        before_states, before_events = ledger.states("retained", ""), ledger.events("retained")
        budget = SharedBudget(self.root / "model-budget.sqlite", 20, 100000)
        budget.reserve("previously charged request", 100)
        before_budget = budget.snapshot()
        context.update(run_dir=str(self.root), settings={}, attempt_number=2)
        with patch.object(ledger, "claim", side_effect=AssertionError("No claim is permitted")), \
             patch.object(sources, "iter_records", side_effect=AssertionError("Metadata guard cannot scan rows")), \
             self.assertRaises(SourcePopulationIncompatible):
            run_tasks(ledger, "retained", {}, context,
                      execute_task=workers.execute_task, verify_task=workers.verify_task)
        with patch.object(workers, "ProviderGateway", side_effect=AssertionError("No model can reconstruct omitted source records")):
            result = workers.execute_task(task, context)
        self.assertEqual("source_population_incompatible", result["category"])
        self.assertEqual(0, result["tool_calls"])
        self.assertEqual(before_states, ledger.states("retained", ""))
        self.assertEqual(before_events, ledger.events("retained"))
        self.assertEqual(before_budget, budget.snapshot())
        self.assertEqual([2], [record["row"] for record in sources.iter_records(inventory, inventory["tables"][0]["id"])])

    def test_authenticated_application_resume_pauses_before_dispatch_and_preserves_history(self):
        import getittaxed.service as service
        from getittaxed.contracts import canonical
        from getittaxed.ledger import Ledger
        from getittaxed.shared_budget import SharedBudget
        from getittaxed.source_population_compatibility import SourcePopulationIncompatible

        legacy, inventory, task, context = self.captured_legacy()
        template = workbooks.inspect_template(context["template_path"])
        manifest = make_manifest(template, [{"sheet": "Report", "target": "B1", "metric": "count",
            "description": task["requirement_refs"][0]["text"], "refs": task["requirement_refs"]}])
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": {}, "tasks": [task],
                "issues": [], "requirement_manifest": manifest, "cells": [
                    {"sheet": "Report", "cell": "A1", "kind": "static", "reason": "Current instruction"},
                    {"sheet": "Report", "cell": "B1", "kind": "output", "task_id": "count", "reason": "Count"}]}
        plan_path = self.root / "retained-plan.json"
        atomic_json(plan_path, plan)
        app = Application(self.root / "app")
        try:
            with patch.object(app, "_launch"), patch.object(service, "index_sources", return_value=inventory), \
                 patch.object(service, "run_tasks", side_effect=AssertionError("No financial dispatch is permitted")):
                run_id = app.start({"template_path": context["template_path"], "source_path": str(legacy.incoming),
                    "output_dir": str(self.root / "reports"), "plan_path": str(plan_path)},
                    authored_requirements=manifest)["run_id"]
                directory = app._run_path(run_id)
                budget = SharedBudget(directory / "model-budget.sqlite", 20, 100000)
                budget.reserve("previously charged request", 100)
                ledger = Ledger(directory / "ledger.sqlite")
                logical = canonical([task["sheet"].casefold(), task["target"]])
                ledger.begin(run_id, "", "retained-state-fixture", {task["id"]: logical})
                ledger.claim(run_id, "", logical, 4)
                ledger.complete_attempt(run_id, "", logical, 1, result={"status": "unresolved"},
                                        verification={"passed": False}, category="retained_failure")
                before_states, before_events = ledger.states(run_id, ""), ledger.events(run_id)
                before_budget = budget.snapshot()
                app._run(run_id, threading.Event())
                self.assertEqual("waiting", app.record(run_id)["status"], app.record(run_id)["issues"])
                committed = {"source-inventory.json": (directory / "source-inventory.json").read_bytes()}
                source_capture = copy.deepcopy(app.record(run_id)["source_capture"])
                with self.assertRaises(SourcePopulationIncompatible):
                    app.resume(run_id)
                app._run(run_id, threading.Event())
                record = app.record(run_id)
            self.assertEqual("waiting", record["status"])
            self.assertTrue(any(item["category"] in {"source_contract_incompatible", "source_population_incompatible"}
                                for item in record["issues"]), record)
            self.assertEqual([], record["reports"])
            self.assertEqual(before_states, ledger.states(run_id, ""))
            self.assertEqual(before_events, ledger.events(run_id))
            self.assertEqual(before_budget, budget.snapshot())
            self.assertEqual(committed, {name: (directory / name).read_bytes() for name in committed})
            self.assertEqual(source_capture, app.record(run_id)["source_capture"])
            self.assertEqual([2], [r["row"] for r in sources.iter_records(inventory, inventory["tables"][0]["id"])])
        finally:
            app.shutdown()

    def test_family_layout_reuse_keeps_each_physical_population(self):
        rows = [["Reference", "Amount"], ["T1", 10]]
        _, _, task, context = self.fixture(rows,
            "Every source has Reference and Amount headings on row 1. Count all body records across every file.",
            additional=([rows[0], ["T2", 20], ["T3", 30]],))
        family = schema_family_id(context["inventory"]["tables"][0])
        self.bind(task, self.decision(task, rows[0]), family=family)
        result = self.assert_count(task, context, 3)
        inputs = result["evidence"]["inputs"]
        self.assertEqual(2, len(inputs))
        self.assertEqual([2, 3], sorted(item["row_count"] for item in inputs))
        self.assertEqual([1, 2], sorted(len(item["selected_rows"]) for item in inputs))
        self.assertTrue(all(item["excluded_rows"]["source_header"] == [1] for item in inputs))

    def test_wrong_rows_missing_or_changed_cells_and_unrelated_citations_reject(self):
        rows = [["Reference", "Amount"], ["T1", 10]]
        _, _, original, context = self.fixture(rows, "Row 1 contains Reference and Amount headings. Count the body records.")
        self.bind(original, self.decision(original, rows[0]))
        variants = [copy.deepcopy(original) for _ in range(5)]
        variants[0]["operation"]["relation"]["header"]["row"] = 2
        variants[1]["operation"]["relation"]["header"]["cells"].pop()
        variants[2]["operation"]["relation"]["header"]["cells"][0]["value"] = "Other"
        variants[3]["operation"]["relation"]["header"]["cells"].append({"column": 3, "value": "Extra"})
        variants[4]["operation"]["relation"]["header"]["requirement"]["text"] = "An invented header instruction"
        for task in variants:
            with self.subTest(header=task["operation"]["relation"]["header"]):
                result = execution.execute_task(task, context)
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual([], result["writes"])
                self.assertFalse(execution.verify_task(task, result, context)["passed"])

    def test_native_declared_table_does_not_require_an_inferred_header_decision(self):
        _, _, task, context = self.fixture([["Reference", "Amount"], ["T1", 10], ["T2", 20]],
                                           "Count every record in the declared source table.", native=True)
        result = self.assert_count(task, context, 2)
        self.assertEqual([2, 3], result["evidence"]["selected_rows"])

    def test_scope_discovery_uses_the_same_explicit_header_population(self):
        rows = [["Company", "Branch"], ["ACME", "East"], ["ACME", "West"]]
        _, _, task, context = self.fixture(rows,
            "Row 1 contains Company and Branch headings. Count each branch of every company.")
        self.bind(task, self.decision(task, rows[0]), scope_fields={"company": "Company", "branch": "Branch"})
        plan = {"version": 1, "template_sha256": workbooks.inspect_template(context["template_path"])["sha256"],
                "scope": {}, "tasks": [task], "cells": [], "issues": []}
        issues = []
        scopes = discover_scopes(plan, context["inventory"], issues, context=context)
        self.assertEqual([], issues)
        self.assertEqual([("ACME", "East"), ("ACME", "West")], [(s["company"], s["branch"]) for s in scopes])


if __name__ == "__main__":
    unittest.main()
