"""Current captions compile into independently checked, visibly partial tables.

Expected financial values are authored from these synthetic source rows. The
signed-return/missing-stock/zero-denominator boundaries also occur in the
separate original-AST characterization receipt; these are compiler tests, not
execution of the original source discovery or business-specific program.
"""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import execution, sources, workbooks
from getittaxed.contracts import valid_partial_result, valid_result
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.modes.hybrid import HybridPlanner


class DeterministicPartialProjectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = "Current review"
        self.path = self.root / "current.xlsx"
        self.counter = 0

    def fixture(self, rows, *, grouped=False, where="", extra=""):
        (self.source / "renamed-input.json").write_text(json.dumps(rows))
        captions = ["List Item, Sales, Returns, Return percentage, Stock"]
        if grouped:
            captions.extend(("group by Item", "Calculate Sales = SUM(Gross)", "Calculate Returns = SUM(Signed returns)",
                             "Calculate Stock = SUM(Closing units)"))
        captions.append("Calculate Return percentage = -[Returns] / [Sales]")
        if where:
            captions.append(where)
        if extra:
            captions.append(extra)
        self.sheet["A1"] = "; ".join(captions) + " starting at B4"
        for column, heading in (("B", "Item"), ("C", "Sales"), ("E", "Returns"), ("F", "Return percentage"), ("H", "Stock")):
            self.sheet[column + "3"] = heading
        self.sheet["D4"] = "Preserve the spacer"
        self.sheet["F4"].number_format = "0.00%"

    def compile(self, planner_class=DeterministicPlanner, **kwargs):
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        self.counter += 1
        inventory = sources.index_sources(self.source, self.root / ("sources-" + str(self.counter)))
        planner = planner_class(self.root / ("run-" + str(self.counter)), **kwargs)
        plan = planner.build(template, inventory)
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path), "upstream": {},
                   "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        return plan, context, planner

    def partial(self, plan, context):
        self.assertFalse(plan["issues"], plan["issues"])
        self.assertEqual(1, len(plan["tasks"]), plan)
        task = plan["tasks"][0]
        self.assertEqual("table", task["kind"], task)
        result = execution.execute_task(task, context)
        self.assertEqual("partial", result["status"], result)
        self.assertTrue(valid_partial_result(result))
        self.assertFalse(valid_result(result))
        verified = execution.verify_task(task, result, context)
        self.assertTrue(verified["passed"], verified)
        return result

    def test_signed_returns_threshold_retains_known_columns_and_actual_positions(self):
        self.fixture([{"Item": "Edge", "Sales": "100", "Returns": "-25"},
                      {"Item": "Over", "Sales": "200", "Returns": "-60"}],
                     where="where Return percentage >= 25%")
        plan, context, _ = self.compile()
        result = self.partial(plan, context)
        self.assertEqual({"H4", "H5"}, {cell["cell"] for cell in result["unresolved_cells"]})
        self.assertEqual(["Stock"], result["unresolved_cells"][0]["required_fields"])
        values = {write["cell"]: write["value"] for write in result["writes"]}
        self.assertEqual({"B4": "Edge", "C4": "100", "E4": "-25", "F4": "0.25",
                          "B5": "Over", "C5": "200", "E5": "-60", "F5": "0.3"}, values)
        self.sheet["A1"] = self.sheet["A1"].value.replace(">= 25%", "> 25%")
        plan, context, _ = self.compile()
        result = self.partial(plan, context)
        self.assertEqual(["Over"], [row[0] for row in result["value"]])

    def test_grouped_measures_and_derived_ratio_preserve_missing_aggregate_intent(self):
        self.fixture([{"Item": "One", "Gross": "100", "Signed returns": "-10"},
                      {"Item": "One", "Gross": "300", "Signed returns": "-110"},
                      {"Item": "Two", "Gross": "100", "Signed returns": "-25"}],
                     grouped=True, where="having Return percentage > 25%")
        plan, context, _ = self.compile()
        result = self.partial(plan, context)
        self.assertEqual(["One", "400", "-120", "0.3"], result["value"][0][:4])
        self.assertEqual(["Closing units"], result["unresolved_cells"][0]["required_fields"])
        self.assertEqual(1, len(result["value"]))

    def test_final_zero_denominator_is_explicit_unknown_without_losing_known_sales(self):
        self.fixture([{"Item": "Zero", "Sales": "0", "Returns": "-30"},
                      {"Item": "Known", "Sales": "200", "Returns": "-20"}])
        plan, context, _ = self.compile()
        result = self.partial(plan, context)
        values = {write["cell"]: write["value"] for write in result["writes"]}
        self.assertEqual("0", values["C4"])
        self.assertEqual("0.1", values["F5"])
        unknown = {cell["cell"]: cell for cell in result["unresolved_cells"]}
        self.assertEqual({"F4", "H4", "H5"}, set(unknown))
        self.assertEqual("contradictory", unknown["F4"]["category"])
        changed = copy.deepcopy(result)
        changed["writes"].append({"sheet": "Current review", "cell": "F4", "kind": "value", "value": "0", "value_type": "decimal"})
        self.assertFalse(execution.verify_task(plan["tasks"][0], changed, context)["passed"])

    def test_missing_selection_group_or_order_cannot_use_partial_final_projection(self):
        for clause in ("where Stock > 1", "sort by Stock ascending", "group by Stock"):
            with self.subTest(clause=clause):
                self.fixture([{"Item": "A", "Sales": "100", "Returns": "-30"}], extra=clause)
                plan, _, _ = self.compile()
                self.assertEqual("unresolved", plan["tasks"][0]["kind"], plan)

    def test_hybrid_without_provider_retains_partial_candidate_and_records_escalation(self):
        self.fixture([{"Item": "A", "Sales": "100", "Returns": "-30"}])
        with patch("getittaxed.planning.TemplatePlanner.__init__", side_effect=AssertionError("No provider was configured")):
            plan, context, planner = self.compile(HybridPlanner, settings={"execution_mode": "hybrid"})
        self.partial(plan, context)
        self.assertEqual("hybrid", plan["execution_mode"])
        self.assertEqual(["deferred"], [decision["status"] for decision in planner.decisions if decision["phase"] == "requirement"])
        self.assertFalse(any(decision["status"] == "deterministic" for decision in planner.decisions))

    def test_hybrid_requests_only_incomplete_table_and_protects_known_column_contracts(self):
        self.fixture([{"Item": "A", "Sales": "100", "Returns": "-30", "Current stock": "7"}])
        settings = {"execution_mode": "hybrid", "execution_mode_contract": 1,
                    "profiles": [{"id": "fixture"}], "roles": {"planner": "fixture", "verifier": "fixture"}}
        requests = []
        alter_known = False
        def reviewed_request(agent, identity, language, data, schema, checked):
            requests.append(copy.deepcopy(data))
            task = copy.deepcopy(data["deterministic_candidates"][0])
            task["operation"]["columns"][-1] = {"heading": "Stock", "field": "Current stock"}
            task["operation"]["relation"]["fields"]["Current stock"] = "Current stock"
            if alter_known:
                task["operation"]["columns"][1] = {"heading": "Sales", "field": "Current stock"}
            proposal = {"tasks": [task], "issues": [], "cells": [
                {"sheet": "Current review", "cell": cell, "kind": "output", "task_id": task["id"],
                 "reason": "Current assigned output"} for cell in ("B4", "C4", "E4", "F4", "H4")]}
            checked(proposal)
            return proposal
        with patch("getittaxed.planning.TemplatePlanner._checked_request", reviewed_request):
            plan, context, planner = self.compile(HybridPlanner, gateway=SimpleNamespace(settings=settings), settings=settings)
            self.assertEqual(1, len(requests))
            self.assertEqual(["reviewed"], [item["status"] for item in planner.decisions if item["phase"] == "requirement"])
            result = execution.execute_task(plan["tasks"][0], context)
            self.assertEqual("computed", result["status"], result)
            self.assertTrue(execution.verify_task(plan["tasks"][0], result, context)["passed"])
            self.assertEqual("7", result["value"][0][-1])
            alter_known = True
            plan, context, planner = self.compile(HybridPlanner, gateway=SimpleNamespace(settings=settings), settings=settings)
        self.partial(plan, context)
        self.assertEqual(["deferred"], [item["status"] for item in planner.decisions if item["phase"] == "requirement"])


if __name__ == "__main__":
    unittest.main()
