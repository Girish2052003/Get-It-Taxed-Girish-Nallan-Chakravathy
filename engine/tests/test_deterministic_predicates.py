"""Typed current-field comparisons retain identities and independent selection."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook

from getittaxed import execution, sources, workbooks
from getittaxed.contracts import PlanError
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.predicate_tree import entails, valid_filter_leaf
from getittaxed.requirements import checked_predicates, _matches_predicate


class DeterministicPredicateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = "Current"
        self.path = self.root / "template.xlsx"
        self.counter = 0

    def build(self, caption, rows, headings=None):
        (self.source / "anything.json").write_text(json.dumps(rows))
        self.sheet["A1"] = caption + " in B5"
        for column, heading in enumerate(headings or [], 2):
            self.sheet.cell(4, column, heading)
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        self.counter += 1
        inventory = sources.index_sources(self.source, self.root / ("cache-" + str(self.counter)))
        plan = DeterministicPlanner(self.root / ("run-" + str(self.counter))).build(template, inventory)
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path), "upstream": {},
                   "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        return plan["tasks"][0], context

    def computed(self, task, context):
        self.assertNotEqual("unresolved", task["kind"], task)
        result = execution.execute_task(task, context)
        self.assertEqual("computed", result["status"], result)
        check = execution.verify_task(task, result, context)
        self.assertTrue(check["passed"], check)
        return result

    def test_numeric_fields_compare_exact_decimals_and_preserve_legitimate_duplicates(self):
        task, context = self.build("Sum Amount where [Balance] > [Limit]", [
            {"Amount": "2.10", "Balance": "100.00000000000000001", "Limit": "100"},
            {"Amount": "2.10", "Balance": "100.00000000000000001", "Limit": "100"},
            {"Amount": "9", "Balance": "100", "Limit": "100"}])
        self.assertEqual("4.2", self.computed(task, context)["value"])
        self.assertEqual("Limit", task["operation"]["filters"][0]["value_field"])
        self.assertIn("Limit", task["operation"]["relation"]["fields"])

    def test_exact_identity_comparison_does_not_normalize_leading_zeros(self):
        task, context = self.build("Count rows where [Code] = [Partner] as exact", [
            {"Code": "001", "Partner": "1"}, {"Code": "001", "Partner": "001"}])
        self.assertEqual("1", self.computed(task, context)["value"])
        task["operation"]["filters"][0]["value_type"] = "decimal"
        result = execution.execute_task(task, context)
        self.assertEqual("ungrounded_requirement", result["category"])

    def test_date_and_numeric_field_comparisons_in_boolean_tree(self):
        task, context = self.build("List Id, Amount; where [Paid] after [Due] or [Balance] > [Limit]", [
            {"Id": "late", "Amount": "5", "Paid": "2026-03-02", "Due": "2026-03-01", "Balance": "1", "Limit": "10"},
            {"Id": "limit", "Amount": "6", "Paid": "2026-03-01", "Due": "2026-03-01", "Balance": "11", "Limit": "10"},
            {"Id": "neither", "Amount": "9", "Paid": "2026-02-28", "Due": "2026-03-01", "Balance": "10", "Limit": "10"}], ["Id", "Amount"])
        result = self.computed(task, context)
        self.assertEqual([["late", "5"], ["limit", "6"]], result["value"])
        changed = copy.deepcopy(result)
        changed["value"].append(["neither", "9"])
        self.assertFalse(execution.verify_task(task, changed, context)["passed"])

    def test_having_compares_named_group_measures_after_reduction(self):
        task, context = self.build("List Category, Sales, Credit; group by Category; Calculate Sales = SUM(Billed); "
            "Calculate Credit = SUM(Approved); having [Credit] > [Sales]", [
                {"Category": "A", "Billed": "10", "Approved": "9"},
                {"Category": "A", "Billed": "10", "Approved": "13"},
                {"Category": "B", "Billed": "10", "Approved": "10"}], ["Category", "Sales", "Credit"])
        self.assertEqual([["A", "20", "22"]], self.computed(task, context)["value"])

    def test_missing_right_operand_or_changed_relationship_withholds_all_values(self):
        task, _ = self.build("Sum Amount where [Balance] > [Limit]", [{"Amount": "2", "Balance": "3"}])
        self.assertEqual("unresolved", task["kind"])
        task, context = self.build("Sum Amount where [Balance] > [Limit]", [
            {"Amount": "2", "Balance": "3", "Limit": "2", "Other": "1"}])
        task["operation"]["filters"][0]["value_field"] = "Other"
        task["operation"]["relation"]["fields"]["Other"] = "Other"
        result = execution.execute_task(task, context)
        self.assertEqual("unresolved", result["status"])
        self.assertEqual("ungrounded_requirement", result["category"])
        self.assertEqual([], result["writes"])

    def test_field_and_literal_are_exclusive_and_or_must_entail_required_relationship(self):
        leaf = {"field": "Balance", "op": "gt", "value_field": "Limit", "value_type": "decimal"}
        refs = [{"sheet": "Current", "cell": "A1", "text": "List Id where [Balance] > [Limit]."}]
        expected, = checked_predicates([leaf], refs)
        self.assertTrue(valid_filter_leaf(leaf))
        self.assertFalse(valid_filter_leaf({**leaf, "value": "0"}))
        self.assertFalse(valid_filter_leaf({**leaf, "op": "in"}))
        self.assertFalse(_matches_predicate(leaf, {"field": "Balance", "op": "gt", "value": "0"}))
        self.assertTrue(entails({"all": [leaf]}, lambda clause: _matches_predicate(clause, expected)))
        self.assertFalse(entails({"any": [leaf, {"field": "Status", "op": "eq", "value": "allowed"}]},
                                 lambda clause: _matches_predicate(clause, expected)))
        with self.assertRaises(PlanError):
            checked_predicates([{**leaf, "value_field": "Other"}], refs)


if __name__ == "__main__":
    unittest.main()
