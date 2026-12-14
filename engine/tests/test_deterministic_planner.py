"""Synthetic template -> deterministic plan -> independent evidence verification."""
import copy
import hashlib
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.worksheet.table import Table

from getittaxed import execution, publication, sources, workbooks, workers
from getittaxed.contracts import PlanError, fingerprint, graph_issues
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.language import RuleError, number_literal, parse_instruction
from getittaxed.deterministic.recovery import recover_operation
from getittaxed.requirements import make_manifest
from getittaxed.config import atomic_json


class DeterministicPlannerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "nested-input"
        self.source.mkdir()
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = "Arbitrary current title"
        self.path = self.root / "template.xlsx"
        self.counter = 0

    def source_rows(self, rows, filename="unrelated.json"):
        path = self.source / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows))

    def compile(self, *, memory=None, settings=None):
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        self.counter += 1
        inventory = sources.index_sources(self.source, self.root / ("cache-" + str(self.counter)))
        planner = DeterministicPlanner(self.root / ("run-" + str(self.counter)), memory_store=memory, settings=settings)
        return planner.build(template, inventory), template, inventory, planner

    def verify(self, plan, template, inventory, *, scope=None):
        context = {"inventory": inventory, "scope": scope if scope is not None else plan["scope"],
                   "template_path": str(self.path), "upstream": {},
                   "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        results, pending = {}, list(plan["tasks"])
        self.assertFalse(graph_issues(pending))
        while pending:
            ready = [task for task in pending if set(task["depends_on"]) <= set(results)]
            self.assertTrue(ready)
            for task in ready:
                self.assertNotEqual("unresolved", task["kind"], task)
                result = execution.execute_task(task, context)
                self.assertEqual("computed", result["status"], result)
                checked = execution.verify_task(task, result, context)
                self.assertTrue(checked["passed"], checked)
                results[task["id"]] = result
                context["upstream"][task["id"]] = result
                pending.remove(task)
        return results

    def test_dynamic_threshold_and_named_measure_with_scoped_duplicate_rows(self):
        self.source_rows([
            {"Company": "Cedar", "Branch": "North", "Date": "2026-03-05", "Difference units": "47", "Billed quantity": "900", "Value": "11.30"},
            {"Company": "Cedar", "Branch": "North", "Date": "2026-03-05", "Difference units": "47", "Billed quantity": "900", "Value": "11.30"},
            {"Company": "Cedar", "Branch": "North", "Date": "2026-03-05", "Difference units": "48", "Billed quantity": "1", "Value": "2.10"},
            {"Company": "Other", "Branch": "North", "Date": "2026-03-05", "Difference units": "99", "Billed quantity": "1", "Value": "999"},
        ], "renamed/subfolder/anything.json")
        self.sheet["F2"] = "Company: Cedar"
        self.sheet["A8"] = "Branch: North"
        self.sheet["B3"] = "Period: 2026-03-01 to 2026-03-31"
        self.sheet["E5"] = "Write sum of Value where Difference units at least 47 in H7"
        for wording, expected in (("at least 47", "24.70"), ("more than 47", "2.10"), ("48 units or more", "2.10")):
            self.sheet["E5"] = "Write sum of Value where Difference units " + wording + " in H7"
            plan, template, inv, _ = self.compile()
            self.assertFalse(plan["issues"])
            result = self.verify(plan, template, inv, scope={**plan["scope"], "branch": "North"})
            self.assertEqual(Decimal(expected), Decimal(result[self.sheet.title + "!H7"]["value"]))

    def test_adjacent_metric_does_not_require_explicit_destination_syntax(self):
        self.source_rows([{"Cost": "4.50"}, {"Cost": "1.25"}])
        self.sheet["D9"] = "Total Cost"
        self.sheet["E9"].fill = PatternFill("solid", fgColor="EEEEEE")
        plan, template, inv, _ = self.compile()
        self.assertEqual("E9", plan["tasks"][0]["target"])
        self.assertEqual("5.75", self.verify(plan, template, inv)[self.sheet.title + "!E9"]["value"])

    def test_unparsed_caption_is_not_a_license_to_write_in_a_styled_spacer(self):
        self.source_rows([{"Value": "7"}])
        notes = ("Enter a relative path under Attachments.",
                 "Put alternative display names under Nicknames.",
                 "Leave on review unless the operator confirms the treatment.",
                 "Review list of equipment where the local standard applies.",
                 "Internal Audit Report  2026-04-01 to 2026-09-30")
        for index, note in enumerate(notes):
            row = 10 + index * 3
            self.sheet[f"G{row}"] = note
            candidate = f"H{row}" if index % 2 else f"G{row + 1}"
            self.sheet[candidate].fill = PatternFill("solid", fgColor="EEEEEE")
        self.sheet["J8"] = "Sum of Value in K8"
        plan, template, inventory, _ = self.compile()
        self.assertEqual(["K8"], [t["target"] for t in plan["tasks"]])
        self.assertEqual("7", self.verify(plan, template, inventory)[self.sheet.title+"!K8"]["value"])
        unknown = {c["cell"] for c in plan["cells"] if c["kind"] == "unresolved"}
        policy = execution.build_cell_input_policy(plan, template)
        for index in range(len(notes)):
            row = 10 + index * 3
            candidate = f"H{row}" if index % 2 else f"G{row + 1}"
            self.assertTrue({f"G{row}", candidate} <= unknown)
            self.assertIn(candidate, {issue["cell"] for issue in plan["requirement_manifest"]["issues"]})
            self.assertNotIn(self.sheet.title.casefold() + "!" + candidate, policy["verified_blank_cells"])
        self.assertFalse(any(c.get("task_id") for c in plan["cells"] if c["cell"] in unknown))

    def test_adjacent_unknown_cannot_feed_formula_or_silence_a_conflicting_instruction(self):
        self.source_rows([{"Value": "7"}])
        self.sheet["B3"] = "Review the early estimates under the new rule"
        self.sheet["C3"].fill = PatternFill("solid", fgColor="EEEEEE")
        self.sheet["D3"] = "=C3+1"
        plan, template, inventory, _ = self.compile()
        self.assertEqual(["D3"], [task["target"] for task in plan["tasks"]])
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path),
                   "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        formula, = plan["tasks"]
        if formula["kind"] != "unresolved":
            result = execution.execute_task(formula, context)
            self.assertEqual("unresolved", result["status"])
            self.assertFalse(result["writes"])
        for location in ("A1", "E6"):
            self.sheet[location] = "Sum of Value in C3"
            plan, _, _, _ = self.compile()
            candidate, = [task for task in plan["tasks"] if task["target"] == "C3"]
            self.assertEqual("unresolved", candidate["kind"])
            del self.sheet[location]

    def test_unparsed_captions_keep_marked_and_explicit_targets_accountable(self):
        self.source_rows([{"Value": "7"}])
        self.sheet["B3"] = "Review the early estimates under the new rule"
        self.sheet["C3"] = "[output]"
        self.sheet["E10"] = "Investigate the new tax treatment in F10"
        plan, _, _, _ = self.compile()
        self.assertEqual({"C3", "F10"}, {task["target"] for task in plan["tasks"]})
        self.assertTrue(all(task["kind"] == "unresolved" for task in plan["tasks"]))

    def test_row_count_without_scope_still_binds_original_physical_population(self):
        self.source_rows([{"Amount": "2"}, {"Amount": "2"}, {"Amount": "3"}])
        self.sheet["A1"] = "Count of rows in C5"
        plan, template, inv, _ = self.compile()
        self.assertEqual("3", self.verify(plan, template, inv)[self.sheet.title + "!C5"]["value"])
        self.assertEqual({"Amount": "Amount"}, plan["tasks"][0]["operation"]["relation"]["fields"])

    def test_scalar_field_counts_preserve_blanks_duplicates_and_text_identity(self):
        self.source_rows([{"Code": "001"}, {"Code": "001"}, {"Code": "1"},
                          {"Code": ""}, {"Code": None}])
        for wording, metric, expected in (
                ("Count Code", "count_nonblank", "3"),
                ("Write count of Code", "count_nonblank", "3"),
                ("Distinct count Code", "count_distinct", "2"),
                ("Write count of distinct Code", "count_distinct", "2"),
                ("Write count of rows", "count", "5")):
            with self.subTest(wording=wording):
                self.sheet["A1"] = wording + " in C5"
                plan, template, inv, _ = self.compile()
                self.assertEqual({metric}, {item["metric"] for item in plan["requirement_manifest"]["requirements"]})
                self.assertEqual(expected, self.verify(plan, template, inv)[self.sheet.title + "!C5"]["value"])
                wrong = copy.deepcopy(plan["tasks"][0])
                wrong["operation"]["aggregate"] = "count" if metric != "count" else "count_nonblank"
                from getittaxed.requirements import task_satisfies_requirement
                self.assertFalse(task_satisfies_requirement(wrong, plan["requirement_manifest"]["requirements"][0]))

    def test_current_formula_dependencies_and_static_constants(self):
        self.source_rows([{"Amount": "7"}, {"Amount": "3"}])
        self.sheet["A1"] = "Write sum of Amount in C4"
        other = self.book.create_sheet("Renamed summary")
        other["B2"] = "='Arbitrary current title'!C4*2"
        plan, template, inv, _ = self.compile()
        self.assertEqual([self.sheet.title + "!C4"], next(task for task in plan["tasks"] if task["sheet"] == other.title)["depends_on"])
        results = self.verify(plan, template, inv)
        self.assertEqual("20", results[other.title + "!B2"]["value"])
        writes = [write for result in results.values() for write in result["writes"]]
        output = self.root / "report.xlsx"
        workbooks.write_report(self.path, output, writes)
        publication.verify_saved_report(self.path, output, writes, [])
        saved = load_workbook(output, data_only=False)
        self.addCleanup(saved.close)
        self.assertEqual(other["B2"].value, saved[other.title]["B2"].value)

    def test_explicit_expression_resolves_quoted_sheet_constant_and_output_dependency(self):
        self.source_rows([{"Amount": "7"}, {"Amount": "3"}])
        self.sheet["A1"] = "Write sum of Amount in C4"
        other = self.book.create_sheet("Renamed summary")
        other["B2"] = 7
        self.sheet["A2"] = "Value: 'Renamed summary'!$B$2 + C4 in D5"
        plan, template, inv, _ = self.compile()
        calculated = next(task for task in plan["tasks"] if task["target"] == "D5")
        self.assertEqual([self.sheet.title + "!C4"], calculated["depends_on"])
        self.assertEqual("17", self.verify(plan, template, inv)[self.sheet.title + "!D5"]["value"])

    def test_table_projection_supports_separate_caption_cells_and_physical_gaps(self):
        self.source_rows([{"Code": "001", "Revenue": "8.25", "Cost": "2.10"}, {"Code": "002", "Revenue": "4", "Cost": "1"}])
        self.sheet["B1"] = "List Code, Net"
        self.sheet["B2"] = "Calculate Net = Revenue - Cost"
        self.sheet["B5"] = "Code"
        self.sheet["D5"] = "Net"
        self.sheet["C6"] = "Preserve spacer"
        plan, template, inv, _ = self.compile()
        self.assertFalse(plan["issues"], plan["issues"])
        result = self.verify(plan, template, inv)[self.sheet.title + "!B6"]
        self.assertEqual(["B6", "D6", "B7", "D7"], [write["cell"] for write in result["writes"]])
        self.assertEqual([["001", "6.15"], ["002", "3"]], result["value"])

    def test_inline_heading_assignments_preserve_original_labels_and_grouping(self):
        self.source_rows([{"Category": "A", "Sales": "100", "Returns": "-10"},
                          {"Category": "A", "Sales": "300", "Returns": "-110"}])
        self.sheet["A1"] = "List Category, Gross, Returned, Return percentage; group by Category; having Return percentage > 25% starting at B5"
        headings = ("Category", "Gross = SUM(Sales)", "Returned = SUM(Returns)", "Return percentage = -[Returned] / [Gross]")
        for column, heading in zip(("B", "C", "D", "E"), headings):
            self.sheet[column + "4"] = heading
        self.sheet["E5"].number_format = "0.00%"
        plan, template, inv, _ = self.compile()
        self.assertEqual(list(headings), [column["heading"] for column in plan["tasks"][0]["operation"]["columns"]])
        self.assertEqual([["A", "400", "-120", "0.3"]], self.verify(plan, template, inv)[self.sheet.title + "!B5"]["value"])

    def test_grouped_multiple_measures_and_having(self):
        self.source_rows([{"Category": "A", "Amount": "4"}, {"Category": "A", "Amount": "7"}, {"Category": "B", "Amount": "3"}])
        self.sheet["A1"] = "Sum of Amount; group by Category; having Total Amount > 5 starting at B5"
        self.sheet["B4"] = "Category"
        self.sheet["C4"] = "Total Amount"
        self.sheet["D4"] = "Count of records"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["A", "11", "2"]], result["value"])

    def test_derived_percentage_comparison_uses_current_threshold_and_exact_ratio(self):
        self.source_rows([{"Code": "edge", "Sales": "100", "Signed returns": "-25"},
                          {"Code": "above", "Sales": "300", "Signed returns": "-75.003"}])
        self.sheet["B1"] = "List Code, Return percentage; Calculate Return percentage = -[Signed returns] / [Sales]; where Return percentage > 25% starting at B5"
        self.sheet["B4"] = "Code"
        self.sheet["C4"] = "Return percentage"
        self.sheet["C5"].number_format = "0.00%"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["above", "0.25001"]], result["value"])
        self.assertEqual("fraction", result["writes"][1]["unit"])
        self.assertFalse(workbooks.number_format_issues(template, result["writes"]))

    def test_percentage_scale_unknown_remains_materially_unresolved(self):
        self.source_rows([{"Code": "x", "Rate": "25"}])
        self.sheet["A1"] = "List Code, Rate where Rate > 20% starting at B5"
        self.sheet["B4"] = "Code"
        self.sheet["C4"] = "Rate"
        plan, _, _, _ = self.compile()
        self.assertEqual("unresolved", plan["tasks"][0]["kind"])
        self.assertIn("percentage", plan["tasks"][0]["operation"]["reason"].lower())

    def test_grouped_derived_calculation_selects_ratio_after_reduction(self):
        self.source_rows([{"Category": "A", "Sales": "100", "Returns": "-10"},
                          {"Category": "A", "Sales": "300", "Returns": "-110"},
                          {"Category": "B", "Sales": "200", "Returns": "-50"},
                          {"Category": "Excluded", "Sales": "9999", "Returns": "-9999"}])
        self.sheet["A1"] = ("List Category, Gross, Returned, Return percentage; group by Category; "
                            "Calculate Gross = SUM(Sales); Calculate Returned = SUM(Returns); "
                            "Calculate Return percentage = -[Returned] / [Gross]; "
                            "where Category = 'A' or Category = 'B'; "
                            "having Return percentage > 25% starting at B5")
        for column, heading in zip(("B", "C", "D", "E"), ("Category", "Gross", "Returned", "Return percentage")):
            self.sheet[column + "4"] = heading
        self.sheet["E5"].number_format = "0.00%"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["A", "400", "-120", "0.3"]], result["value"])
        self.assertEqual("fraction", result["writes"][-1]["unit"])

    def test_grouped_nullable_and_distinct_counts_use_observed_source_blanks(self):
        self.source_rows([{"Category": "A", "Code": "001", "Amount": "4"},
                          {"Category": "A", "Code": "001", "Amount": "5"},
                          {"Category": "A", "Code": None, "Amount": "7"},
                          {"Category": "B", "Code": "2", "Amount": "3"}])
        self.sheet["A1"] = ("List Category, Total Amount, Populated identifiers, Unique identifiers; group by Category; "
                            "Calculate Populated identifiers = Count(Code); Calculate Unique identifiers = Count distinct(Code); "
                            "having Unique identifiers > 1 or Total Amount > 10 starting at B5")
        for column, heading in zip(("B", "C", "D", "E"), ("Category", "Total Amount", "Populated identifiers", "Unique identifiers")):
            self.sheet[column + "4"] = heading
        plan, template, inv, _ = self.compile()
        self.assertEqual([["A", "16", "2", "1"]], self.verify(plan, template, inv)[self.sheet.title + "!B5"]["value"])
        self.sheet["A1"] = "Count of rows where Code is blank in G7"
        for column in ("B", "C", "D", "E"):
            self.sheet[column + "4"] = None
        plan, template, inv, _ = self.compile()
        self.assertEqual("1", self.verify(plan, template, inv)[self.sheet.title + "!G7"]["value"])

    def test_ungrouped_having_is_explicitly_unresolved(self):
        self.source_rows([{"Code": "001", "Amount": "4"}])
        self.sheet["A1"] = "List Code, Amount; having Amount > 5 starting at B5"
        self.sheet["B4"] = "Code"; self.sheet["C4"] = "Amount"
        plan, _, _, _ = self.compile()
        self.assertEqual("unresolved", plan["tasks"][0]["kind"])
        self.assertIn("HAVING", plan["tasks"][0]["operation"]["reason"])

    def test_boolean_percentage_branches_need_current_unit_evidence(self):
        self.source_rows([{"Code": "x", "Rate": "25", "Units": "1"}])
        self.sheet["A1"] = "List Code, Rate; where Rate > 20% or Units > 5 starting at B5"
        self.sheet["B4"] = "Code"
        self.sheet["C4"] = "Rate"
        plan, _, _, _ = self.compile()
        self.assertEqual("ambiguous", plan["tasks"][0]["operation"]["category"])
        self.sheet["A1"] = "List Code, Rate; Rate is percentage points; where Rate > 20% or Units > 5 starting at B5"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["x", "25"]], result["value"])
        self.assertEqual("percent_points", result["writes"][-1]["unit"])

    def test_partition_discovery_is_independent_of_filename_and_column_order(self):
        self.source_rows([{"Amount": "1", "Category": "A"}], "old-name.json")
        self.source_rows([{"Category": "A", "Amount": "2"}], "many/other-name.json")
        self.sheet["A1"] = "Sum of Amount in B5"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual("3", result["value"])
        self.assertEqual(2, len(result["evidence"]["inputs"]))

    def test_repeated_export_is_not_automatically_deduplicated(self):
        rows = [{"Amount": "4"}]
        self.source_rows(rows, "one.json")
        self.source_rows(rows, "two.json")
        self.sheet["A1"] = "Sum of Amount in B5"
        plan, _, _, _ = self.compile()
        self.assertEqual("ambiguous", plan["tasks"][0]["operation"]["category"])

    def test_unknown_material_clause_cannot_disappear(self):
        self.source_rows([{"Amount": "7"}])
        self.sheet["A1"] = "Sum of Amount; exclude suspicious adjustments in B5"
        plan, _, _, _ = self.compile()
        self.assertEqual("unresolved", plan["tasks"][0]["kind"])
        self.sheet["A1"] = "Reassess all doubtful amounts using the directors' undocumented preference."
        plan, _, _, _ = self.compile()
        # Unfamiliar imperative text is accounted for, never certified as an output.
        self.assertFalse(plan["tasks"])
        self.assertTrue(plan["issues"])

    def test_unlocated_material_instruction_is_an_inventory_issue(self):
        self.source_rows([{"Amount": "7"}])
        self.sheet["A1"] = "Calculate the unexplained adjustments using external correspondence"
        plan, _, _, _ = self.compile()
        self.assertTrue(plan["requirement_manifest"]["issues"])
        self.assertEqual("unresolved", plan["cells"][0]["kind"])

    def test_pending_memory_cannot_authorize_field_substitution(self):
        self.source_rows([{"Company": "Cedar", "Bill value": "12.30"}])
        self.sheet["A1"] = "Company: Cedar"
        self.sheet["A2"] = "Sum of Invoice amount in B5"
        class Memory:
            trust = "pending"
            def _learning_service(self): return None
            def retrieve(self, *args, **kwargs):
                return {"enabled": True, "hints": [{"id": "m1", "version": 2, "trust": self.trust, "layer": "procedural", "labels": [
                    {"mapping_kind": "field", "logical": "Invoice amount", "physical": "Bill value", "schema_headers": ["Company", "Bill value"]}]}]}
        memory = Memory()
        plan, _, _, _ = self.compile(memory=memory)
        self.assertEqual("unresolved", plan["tasks"][0]["kind"])
        memory.trust = "user_approved"
        plan, template, inv, _ = self.compile(memory=memory)
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual(Decimal("12.30"), Decimal(result["value"]))
        self.assertTrue(any(binding.get("memory_id") == "m1" for binding in plan["tasks"][0]["deterministic"]["bindings"]))

    def test_approved_procedural_method_requires_fresh_current_operands(self):
        self.source_rows([{"Amount": "9"}, {"Amount": "2"}])
        self.sheet["A1"] = "Apply approved method method-7 to Amount in B5"
        class Memory:
            def _learning_service(self): return None
            def retrieve(self, *args, **kwargs):
                return {"enabled": True, "hints": [{"id": "method-7", "version": 1, "trust": "engine_verified", "layer": "procedural",
                    "pattern": {"kind": "aggregate", "aggregate": "sum", "filters": [], "grouping": [], "dependency_slots": []}}]}
        plan, template, inv, _ = self.compile(memory=Memory())
        self.assertEqual("11", self.verify(plan, template, inv)[self.sheet.title + "!B5"]["value"])
        self.assertEqual("method-7", plan["tasks"][0]["deterministic"]["reused_method"]["id"])

    def test_no_provider_or_agent_can_be_created_during_deterministic_compilation(self):
        self.source_rows([{"Amount": "2"}])
        self.sheet["A1"] = "Sum of Amount in B5"
        with patch("getittaxed.providers.ProviderGateway.__init__", side_effect=AssertionError("provider created")), \
             patch("getittaxed.providers.ProviderGateway.request_json", side_effect=AssertionError("provider called")), \
             patch("getittaxed.planning.TemplatePlanner.__init__", side_effect=AssertionError("agent planner created")):
            plan, template, inv, _ = self.compile()
            self.assertEqual("2", self.verify(plan, template, inv)[self.sheet.title + "!B5"]["value"])
        self.assertEqual(0, plan["deterministic"]["agent_invocations"])

    def test_replay_is_pinned_and_tampered_checkpoint_is_rejected(self):
        self.source_rows([{"Amount": "2"}])
        self.sheet["A1"] = "Sum of Amount in B5"
        plan, template, inv, planner = self.compile()
        replay = DeterministicPlanner(planner.run_dir).build(template, inv)
        self.assertEqual(plan, replay)
        path = next((planner.run_dir / "deterministic-planning").glob("*.json"))
        data = json.loads(path.read_text()); data["task"]["operation"]["aggregate"] = "max"; path.write_text(json.dumps(data))
        with self.assertRaisesRegex(PlanError, "retained deterministic"):
            DeterministicPlanner(planner.run_dir).build(template, inv)

    def test_non_agentic_recovery_rebinds_originals_within_existing_attempt(self):
        self.source_rows([{"Amount": "2", "Other value": "900"}])
        self.sheet["A1"] = "Sum of Amount in B5"
        plan, template, inv, planner = self.compile()
        original = plan["tasks"][0]
        damaged = copy.deepcopy(original)
        damaged["operation"]["relation"]["fields"]["Amount"] = "Other value"
        def capture(task):
            atomic_json(planner.run_dir / "plan.json", {**plan, "tasks": [task]})
            atomic_json(planner.run_dir / "input-commitment.json", {"plan_sha256": hashlib.sha256((planner.run_dir / "plan.json").read_bytes()).hexdigest()})
        capture(damaged)
        context = {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path),
                   "run_dir": str(planner.run_dir), "attempt_number": 2}
        with patch("getittaxed.providers.ProviderGateway.__init__", side_effect=AssertionError("provider created")):
            recovered = recover_operation(damaged, context, template)
        self.assertEqual(original["operation"], recovered)
        repaired = {**damaged, "operation": recovered}
        self.assertEqual("2", self.verify({**plan, "tasks": [repaired]}, template, inv)[original["id"]]["value"])
        worker_context = {**context, "settings": {"execution_mode": "deterministic", "execution_mode_contract": 1}, "upstream": {},
                          "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        with patch("getittaxed.providers.ProviderGateway.__init__", side_effect=AssertionError("provider created")):
            worker_result = workers.execute_task(damaged, worker_context)
            worker_check = workers.verify_task(damaged, worker_result, worker_context)
        self.assertEqual("computed", worker_result["status"], worker_result)
        self.assertTrue(worker_check["passed"], worker_check)
        self.assertEqual("deterministic_recompiled", worker_result["repair_receipt"]["mode"])
        forged = copy.deepcopy(worker_result)
        forged["effective_task"]["operation"]["aggregate"] = "max"
        self.assertFalse(workers.verify_task(damaged, forged, worker_context)["passed"])
        capture(original)
        self.assertIsNone(recover_operation(original, context, template))
        damaged["depends_on"] = [self.sheet.title + "!C5"]
        capture(damaged)
        self.assertIsNone(recover_operation(damaged, context, template))
        for attempt in (0, 1, 5):
            with self.assertRaises(PlanError):
                recover_operation(original, {**context, "attempt_number": attempt}, template)
        changed_manifest = copy.deepcopy(plan["requirement_manifest"])
        changed_manifest["issues"].append({"category": "changed", "reason": "Changed after commitment."})
        atomic_json(planner.run_dir / "requirement-manifest.json", changed_manifest)
        with self.assertRaisesRegex(PlanError, "captured plan manifest"):
            recover_operation(damaged, context, template)

    def test_reviewed_inventory_recompiles_original_refs_without_rediscovery(self):
        self.source_rows([{"Amount": "2"}])
        self.sheet["A1"] = "Sum of Amount in B5"
        plan, template, inv, planner = self.compile()
        reviewed = make_manifest(template, [{"sheet": self.sheet.title, "target": "B5", "metric": "sum",
            "description": "Independent reviewer description is not executable authority.", "refs": [{"sheet": self.sheet.title, "cell": "A1", "text": self.sheet["A1"].value}]}])
        with patch("getittaxed.deterministic.planner.discover", side_effect=AssertionError("rediscovered")):
            rebuilt = planner.build_from_inventory(template, inv, reviewed, plan["scope"], reviewed["issues"])
        self.assertEqual(reviewed, rebuilt["requirement_manifest"])
        self.assertEqual("2", self.verify(rebuilt, template, inv)[self.sheet.title + "!B5"]["value"])

    def test_boolean_selection_and_stable_explicit_sort(self):
        self.source_rows([{"Code": "b", "Units": "2", "Amount": "7"},
                          {"Code": "c", "Units": "9", "Amount": "1"},
                          {"Code": "a", "Units": "2", "Amount": "6"},
                          {"Code": "d", "Units": "1", "Amount": "1"}])
        self.sheet["A1"] = "List Code, Amount; where Units > 5 or Amount > 5; sort by Code ascending starting at B5"
        self.sheet["B4"] = "Code"
        self.sheet["C4"] = "Amount"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["a", "6"], ["b", "7"], ["c", "1"]], result["value"])
        changed = copy.deepcopy(result)
        changed["value"][0], changed["value"][1] = changed["value"][1], changed["value"][0]
        context = {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path)}
        self.assertFalse(execution.verify_task(plan["tasks"][0], changed, context)["passed"])

    def test_day_offset_and_scope_dates_use_current_period(self):
        self.source_rows([{"Date": "2026-04-15", "Amount": "2"}, {"Date": "2026-04-16", "Amount": "3"},
                          {"Date": "2026-04-30", "Amount": "5"}, {"Date": "2026-05-01", "Amount": "999"}])
        self.sheet["D2"] = "Period: 2026-04-01 to 2026-04-30"
        self.sheet["A1"] = "Sum of Amount where Date after 15 days before period end in C5"
        plan, template, inv, _ = self.compile()
        self.assertEqual("8", self.verify(plan, template, inv)[self.sheet.title + "!C5"]["value"])

    def test_typed_join_uses_exact_current_dataset_keys(self):
        source = Workbook()
        left = source.active; left.title = "Sales facts"
        left.append(["Invoice", "Amount"]); left.append(["001", 12]); left.append(["002", 9])
        left.add_table(Table(displayName="LeftData", ref="A1:B3"))
        right = source.create_sheet("Received payments")
        right.append(["Paid invoice", "Paid amount"]); right.append(["001", 8]); right.append(["002", 9])
        right.add_table(Table(displayName="RightData", ref="A1:B3"))
        source.save(self.source / "unrelated-source.xlsx"); source.close()
        self.sheet["A1"] = "List Invoice, Paid amount from Sales facts; inner join Received payments on Invoice = Paid invoice as text many to one starting at B5"
        self.sheet["B4"] = "Invoice"
        self.sheet["C4"] = "Paid amount"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["001", "8"], ["002", "9"]], result["value"])
        self.assertEqual(1, len(result["evidence"]["joins"]))

    def test_explicit_header_declaration_preserves_physical_population(self):
        (self.source / "arbitrary.csv").write_text("Code,Amount\nx,4\ny,6\n")
        self.sheet["A1"] = "Sum of Amount; source header row is 1 in C5"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!C5"]
        self.assertEqual("10", result["value"])
        self.assertTrue(result["evidence"]["inputs"][0]["header_decisions"])

    def test_chained_joins_bind_each_population_and_scope_date_separately(self):
        source = Workbook()
        sales = source.active; sales.title = "Sales facts"
        sales.append(["Company", "Sale date", "Invoice", "Item", "Amount"])
        sales.append(["Cedar", "2026-04-04", "001", "P", 12])
        sales.append(["Cedar", "2026-04-05", "002", "Q", 9])
        sales.add_table(Table(displayName="SalesRows", ref="A1:E3"))
        payments = source.create_sheet("Payment facts")
        payments.append(["Company", "Paid date", "Paid invoice", "Paid amount"])
        payments.append(["Cedar", "2026-04-20", "001", 8])
        payments.append(["Cedar", "2026-04-20", "002", 9])
        payments.add_table(Table(displayName="PaidRows", ref="A1:D3"))
        stock = source.create_sheet("Stock facts")
        stock.append(["Company", "Snapshot date", "Stock item", "Stock quantity"])
        stock.append(["Cedar", "2026-04-30", "P", 3])
        stock.append(["Cedar", "2026-04-30", "Q", 4])
        stock.add_table(Table(displayName="StockRows", ref="A1:D3"))
        source.save(self.source / "renamed.xlsx"); source.close()
        self.sheet["F1"] = "Company: Cedar"
        self.sheet["F2"] = "Period: 2026-04-01 to 2026-04-30"
        self.sheet["A1"] = ("List Invoice, Outstanding, Stock quantity from Sales facts; "
                            "inner join Payment facts on Invoice = Paid invoice as text many to one; "
                            "left join Stock facts on Item = Stock item as text many to one; "
                            "date field for Sales facts: Sale date; date field for Payment facts: Paid date; "
                            "date field for Stock facts: Snapshot date; date basis for Stock facts: snapshot end; "
                            "Calculate Outstanding = Amount - [Paid amount] starting at B5")
        for column, heading in zip(("B", "C", "D"), ("Invoice", "Outstanding", "Stock quantity")):
            self.sheet[column + "4"] = heading
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!B5"]
        self.assertEqual([["001", "4", "3"], ["002", "0", "4"]], result["value"])
        self.assertEqual(2, len(result["evidence"]["joins"]))
        changed = load_workbook(self.source / "renamed.xlsx")
        changed["Stock facts"]["B2"] = changed["Stock facts"]["B3"] = "2026-04-29"
        changed.save(self.source / "renamed.xlsx"); changed.close()
        plan, template, inv, _ = self.compile()
        missing = execution.execute_task(plan["tasks"][0], {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path)})
        self.assertEqual(("unresolved", "missing"), (missing["status"], missing["category"]))

    def test_exact_snapshot_scope_cannot_reduce_missing_closing_data_to_zero(self):
        self.source_rows([{"Snapshot date": "2026-04-29", "Stock quantity": "900"},
                          {"Snapshot date": "2026-04-30", "Stock quantity": "2"}])
        self.sheet["F1"] = "Period: 2026-04-01 to 2026-04-30"
        self.sheet["A1"] = "Sum of Stock quantity; date basis: snapshot end in C5"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv)[self.sheet.title + "!C5"]
        self.assertEqual("2", result["value"])
        self.assertEqual("2026-04-30", result["evidence"]["inputs"][0]["snapshot_basis"]["boundary"])
        tampered = copy.deepcopy(result)
        tampered["evidence"]["inputs"][0]["snapshot_basis"]["boundary"] = "2026-04-29"
        self.assertFalse(execution.verify_task(plan["tasks"][0], tampered, {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path)})["passed"])
        self.source_rows([{"Snapshot date": "2026-04-29", "Stock quantity": "900"}])
        plan, template, inv, _ = self.compile()
        missing = execution.execute_task(plan["tasks"][0], {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path)})
        self.assertEqual(("unresolved", "missing", None), (missing["status"], missing["category"], missing["value"]))

    def test_snapshot_metadata_is_bound_to_exact_sample_end(self):
        source = Workbook()
        tab = source.active; tab.title = "Inventory"
        tab["A1"] = "Snapshot date: 2026-04-30"
        tab["A3"] = "Stock quantity"; tab["A4"] = 8; tab["A5"] = 3
        tab.add_table(Table(displayName="SnapshotRows", ref="A3:A5"))
        source.save(self.source / "snapshot.xlsx"); source.close()
        self.sheet["F1"] = "Period: 2026-04-01 to 2026-04-30"
        self.sheet["A1"] = "Sum of Stock quantity; as of sample end in C5"
        plan, template, inv, _ = self.compile()
        self.assertEqual("11", self.verify(plan, template, inv)[self.sheet.title + "!C5"]["value"])
        altered = copy.deepcopy(plan["tasks"][0])
        altered["operation"]["relation"]["date_basis"]["mode"] = "snapshot_start"
        outcome = execution.execute_task(altered, {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path)})
        self.assertEqual("ungrounded_requirement", outcome["category"])

    def test_source_preamble_scope_is_bound_to_retained_original_cells(self):
        source = Workbook()
        tab = source.active; tab.title = "Current dataset"
        tab["A1"] = "Company: Cedar"
        tab["A2"] = "Branch: North"
        tab["A4"] = "Amount"; tab["A5"] = 8; tab["A6"] = 3
        tab.add_table(Table(displayName="Facts", ref="A4:A6"))
        source.save(self.source / "metadata.xlsx"); source.close()
        self.sheet["F1"] = "Company: Cedar"
        self.sheet["F2"] = "Branch: North"
        self.sheet["A1"] = "Sum of Amount in C5"
        plan, template, inv, _ = self.compile()
        result = self.verify(plan, template, inv, scope={**plan["scope"], "branch": "North"})[self.sheet.title + "!C5"]
        self.assertEqual("11", result["value"])
        relation = plan["tasks"][0]["operation"]["relation"]
        self.assertEqual({"company", "branch"}, set(relation["scope_evidence"]))

    def test_formula_cycle_and_missing_upstream_remain_explicit(self):
        self.source_rows([{"Amount": "1"}])
        self.sheet["A1"] = "=B1"
        self.sheet["B1"] = "=A1"
        plan, _, _, _ = self.compile()
        self.assertEqual(2, len(plan["tasks"]))
        self.assertTrue(all(task["kind"] == "unresolved" for task in plan["tasks"]))
        self.assertTrue(all(task["operation"]["category"] == "dependency_cycle" for task in plan["tasks"]))

    def test_ml_ranks_inspection_and_records_actual_decision_without_omitting_tables(self):
        self.source_rows([{"Amount": "1"}], "a.json")
        self.source_rows([{"Amount": "2"}], "b.json")
        self.sheet["A1"] = "Sum of Amount in C5"
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        inv = sources.index_sources(self.source, self.root / "ml-cache")
        identifiers = [table["id"] for table in inv["tables"]]
        advice = {"enabled": True, "actions": [{"capability": "retrieval_ranking", "status": "executed", "decision_id": "bounded-decision",
                   "algorithms": ["test-ranker"], "model_versions": {"test-ranker": "pinned-2"}, "ranked_candidates": list(reversed(identifiers))}]}
        with patch("getittaxed.intelligence.integration.retained_audit_intelligence", return_value=advice) as ml:
            plan = DeterministicPlanner(self.root / "ml-run").build(template, inv)
        ml.assert_called_once()
        self.assertEqual("3", self.verify(plan, template, inv)[self.sheet.title + "!C5"]["value"])
        receipts = plan["tasks"][0]["deterministic"]["bindings"]
        self.assertEqual(set(identifiers), {item["table_id"] for item in receipts})
        self.assertTrue(all(item["intelligence_decisions"][0]["decision_id"] == "bounded-decision" for item in receipts))

    def test_cancelled_inventory_does_not_claim_completion(self):
        event = threading.Event(); event.set()
        with self.assertRaises(InterruptedError):
            DeterministicPlanner(self.root / "cancel", cancel=event).inventory_requirements({"sheets": []})

    def test_numeric_phrase_grammar_does_not_accept_partial_text(self):
        self.assertEqual("247", number_literal("two hundred and forty seven"))
        self.assertIsNone(number_literal("twenty thirteen"))
        with self.assertRaises(RuleError):
            parse_instruction("Sum of Amount where Units > 5 except anything inconvenient")


if __name__ == "__main__":
    unittest.main()
