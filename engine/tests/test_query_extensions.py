import copy
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed.calendar_math import resolve_date_bound
from getittaxed.contracts import PlanError
from getittaxed.execution import execute_task, verify_task
from getittaxed.ordering import validate_order
from getittaxed.predicate_tree import entails, filter_leaves
from getittaxed.sources import index_sources


class QueryExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        source = root / "source"
        source.mkdir()
        population = Workbook()
        population.active.append(["Id", "Qty", "Region", "Date"])
        for row in [
                ["A", "60", "North", "2026-03-01"],
                ["B", "100", "South", "2026-03-20"],
                ["C", "130", "South", "2026-03-25"],
                ["D", "100", "North", "2026-03-31"],
                ["E", "20", "South", "2026-02-01"],
            ]:
            population.active.append(row)
        population.active.add_table(Table(displayName="Population", ref="A1:D6"))
        population.save(source / "population.xlsx")
        self.inventory = index_sources(str(source), str(root / "cache"))
        self.template = root / "template.xlsx"
        self.text = "Show Qty >= 100 or Region North. Exclude Id C. Use the last 30 days. Sort Qty descending, then Id ascending."
        workbook = Workbook()
        workbook.active.title = "Review"
        workbook.active["A1"] = self.text
        workbook.save(self.template)
        self.context = {"inventory": self.inventory, "scope": {}, "template_path": str(self.template),
                        "upstream": {}, "run_dir": str(root)}

    def task(self, **updates):
        operation = {"type": "table", "table_id": self.inventory["tables"][0]["id"],
                     "columns": [{"heading": "Id", "field": "Id"},
                                 {"heading": "Qty", "field": "Qty", "value_type": "decimal"}],
                     "include_headers": False, **updates}
        return {"id": "review", "sheet": "Review", "target": "A3", "kind": operation["type"],
                "depends_on": [], "requirement_refs": [{"sheet": "Review", "cell": "A1", "text": self.text}],
                "operation": operation}

    def checked(self, task):
        result = execute_task(task, self.context)
        self.assertEqual("computed", result["status"], result)
        verified = verify_task(task, result, self.context)
        self.assertTrue(verified["passed"], verified)
        return result

    def test_nested_or_not_population_and_order_are_independently_checked(self):
        task = self.task(where={"all": [
            {"any": [{"field": "Qty", "op": "ge", "value": "100", "value_type": "decimal"},
                     {"field": "Region", "op": "eq", "value": "North"}]},
            {"not": {"field": "Id", "op": "eq", "value": "C"}}]},
            order_by=[{"field": "Qty", "direction": "desc", "value_type": "decimal"},
                      {"field": "Id", "direction": "asc", "value_type": "text"}])
        result = self.checked(task)
        self.assertEqual([["B", "100"], ["D", "100"], ["A", "60"]], result["value"])
        changed = copy.deepcopy(result)
        changed["writes"][0]["value"] = "D"
        self.assertFalse(verify_task(task, changed, self.context)["passed"])

    def test_boolean_branch_cannot_hide_ungrounded_threshold(self):
        task = self.task(where={"any": [{"field": "Qty", "op": "ge", "value": "999", "value_type": "decimal"},
                                        {"field": "Region", "op": "eq", "value": "North"}]})
        result = execute_task(task, self.context)
        self.assertEqual("unresolved", result["status"])
        self.assertEqual("ungrounded_requirement", result["category"])

    def test_or_leaf_does_not_weaken_required_threshold(self):
        required = {"field": "Qty", "op": "ge", "value": "100", "value_type": "decimal"}
        independent = {"field": "Region", "op": "eq", "value": "North"}
        self.assertFalse(entails({"any": [required, independent]}, lambda leaf: leaf == required))
        self.assertTrue(entails({"all": [required, independent]}, lambda leaf: leaf == required))

    def test_date_window_and_independent_day_arithmetic(self):
        self.context["scope"] = {"period_end": "2026-03-31"}
        task = self.task(scope_fields={"date": "Date"},
                         filters=[{"field": "Date", "op": "ge", "value_type": "date",
                                   "value": {"base": "period_end", "days": -30}}])
        self.assertEqual(["A", "B", "C", "D"], [row[0] for row in self.checked(task)["value"]])
        bound = {"base": "period_end", "days": -31}
        for independent in (False, True):
            self.assertEqual("2024-02-29", resolve_date_bound(bound, {"period_end": "2024-03-31"}, independent=independent))
        task["operation"]["filters"][0]["value"]["days"] = -31
        self.assertEqual("ungrounded_requirement", execute_task(task, self.context)["category"])

    def test_bounded_boolean_contract_and_ambiguous_sort_rejection(self):
        for tree in ({"all": []}, {"all": [], "any": []}, {"not": []},
                     {"field": "Id", "op": "python", "value": "ignored"}):
            with self.subTest(tree=tree), self.assertRaises(PlanError):
                list(filter_leaves(tree))
        deep = {"field": "Id", "op": "eq", "value": "A"}
        for _ in range(34):
            deep = {"not": deep}
        with self.assertRaises(PlanError):
            list(filter_leaves(deep))
        with self.assertRaises(PlanError):
            validate_order(self.task(order_by=[{"field": "missing"}])["operation"])
        with self.assertRaises(ValueError):
            resolve_date_bound({"base": "period_end", "days": 1, "months": 0}, {"period_end": "2026-03-31"})


if __name__ == "__main__":
    unittest.main()
