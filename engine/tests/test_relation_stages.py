"""Synthetic financial populations at different granularities, never client fixtures."""

import copy
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import contracts, execution, sources
from getittaxed.relation_schema import compile_query
from engine.tests.source_layout_fixture import source_header


class RelationStageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "source"
        self.data.mkdir()
        self.template = self.root / "template.xlsx"
        self.layouts = {}
        self.requirement(
            "Group each population by Item and sum its amounts before joining. "
            "Calculate ABS(Returns) / Sales * 100, include ratios greater than 25. "
            "Stock must have one consistent value per Item. Round to 2 decimal places."
        )

    def requirement(self, statement):
        book = Workbook()
        book.active.title = "Review"
        book.active["A1"] = statement
        layout = "Every source export starts with its column heading row; exclude that explicitly bound structural row."
        book.active["A2"] = layout
        book.save(self.template)
        self.header_ref = {"sheet": "Review", "cell": "A2", "text": layout}
        self.refs = [{"sheet": "Review", "cell": "A1", "text": statement}, self.header_ref]

    def source(self, name, columns, *rows):
        self.layouts[name] = list(columns)
        with (self.data / name).open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows([columns, *rows])

    def index(self):
        inventory = sources.index_sources(self.data, self.root / "index")
        self.tables = {t["path"]: t for t in inventory["tables"]}
        self.context = {"inventory": inventory, "scope": {}, "template_path": str(self.template)}

    def leaf(self, filename, **fields):
        return {"type": "source", "table_id": self.tables[filename]["id"],
                "header": source_header(self.layouts[filename], self.header_ref),
                **({"fields": fields} if fields else {})}

    def run_query(self, relation, *, filters=None, columns=None, success=True):
        if columns is None:
            columns = [{"heading": field, "field": field}
                       for field in compile_query({"relation": relation}, self.context["inventory"]).columns]
        operation = {"relation": relation, "columns": columns, "include_headers": False,
                     "filters": filters or []}
        task = {"id": "Review!B3", "sheet": "Review", "target": "B3", "kind": "table",
                "depends_on": [], "requirement_refs": self.refs, "operation": operation}
        result = execution.execute_task(task, self.context)
        if success:
            self.assertEqual("computed", result["status"], result)
            self.assertTrue(contracts.valid_result(result), result)
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        else:
            self.assertEqual("unresolved", result["status"], result)
        return task, result

    def financial_relation(self):
        sales = {"type": "group", "input": self.leaf("sales.csv"), "group_by": ["Item"],
                 "measures": [{"heading": "Sales", "aggregate": "sum", "field": "Amount"}]}
        returns = {"type": "group", "input": self.leaf("returns.csv"), "group_by": ["ReturnItem"],
                   "measures": [{"heading": "Returns", "aggregate": "sum", "field": "Credit"},
                                {"heading": "Stock", "aggregate": "single", "field": "Closing",
                                 "value_type": "decimal"}]}
        joined = {"type": "join", "left": sales, "right": returns, "how": "inner",
                  "on": [{"left": "Item", "right": "ReturnItem", "type": "exact"}],
                  "cardinality": "one_to_one"}
        return {"type": "project", "input": joined,
                "rounding": {"places": 2, "mode": "half_up"},
                "columns": [{"heading": "Item", "field": "Item"},
                            {"heading": "Sales", "field": "Sales", "value_type": "decimal"},
                            {"heading": "Returns", "field": "Returns", "value_type": "decimal"},
                            {"heading": "Percent", "expression": "ABS([Returns]) / [Sales] * 100"},
                            {"heading": "Stock", "field": "Stock", "value_type": "decimal"}]}

    def prepare_financial(self):
        self.source("sales.csv", ["Item", "Amount"], ["A", "100"], ["B", "80"])
        self.source("returns.csv", ["ReturnItem", "Batch", "Credit", "Closing"],
                    ["A", "batch-1", "-20", "13"], ["A", "batch-2", "-10", "13.0"],
                    ["B", "batch-3", "-10", "7"])
        self.index()

    def test_group_before_join_preserves_amounts_and_filters_computed_ratio(self):
        self.prepare_financial()
        relation = self.financial_relation()
        columns = [{"heading": "Item", "field": "Item"},
                   *({"heading": name, "field": name, "value_type": "decimal"}
                     for name in ("Sales", "Returns", "Percent", "Stock"))]
        task, result = self.run_query(relation, filters=[{"field": "Percent", "op": "gt", "value": "25"}],
                                      columns=columns)
        self.assertEqual([["A", "100", "-30", "30.00", "13"]], result["value"])
        receipt = result["evidence"]
        self.assertEqual(7, receipt["source_count"])
        self.assertEqual([[1], [1]], [item["excluded_rows"]["source_header"] for item in receipt["inputs"]])
        self.assertEqual(2, receipt["relation_count"])
        self.assertEqual(1, receipt["selected_count"])
        self.assertTrue(all(w.get("value_type") == "decimal" for w in result["writes"][1:]))
        self.assertEqual(3, len(receipt["selected_rows"][0]))
        self.assertEqual(2, len(receipt["joins"][0]["pairs"]))
        self.assertEqual(["group", "group", "project"], [s["type"] for s in receipt["stages"]])
        self.assertEqual([2, 3], [s["input_count"] for s in receipt["stages"][:2]])
        # Neither the production partitioner, reducer nor expression evaluator can
        # supply the independent checker's results.
        with (patch("getittaxed.relation_stages.group_rows", side_effect=AssertionError),
              patch("getittaxed.relation_stages.project_rows", side_effect=AssertionError),
              patch.object(execution, "aggregate", side_effect=AssertionError),
              patch.object(execution, "choose", side_effect=AssertionError),
              patch("getittaxed.expressions.evaluate", side_effect=AssertionError)):
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        for field in ("groups", "input_rows", "output_rows"):
            forged = copy.deepcopy(result)
            forged["evidence"]["stages"][0][field] = []
            self.assertFalse(execution.verify_task(task, forged, self.context)["passed"], field)
        forged = copy.deepcopy(result)
        forged["evidence"]["selected_rows"][0].pop()
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_checked_single_value_rejects_conflicting_snapshots(self):
        self.prepare_financial()
        self.source("returns.csv", ["ReturnItem", "Batch", "Credit", "Closing"],
                    ["A", "batch-1", "-20", "13"], ["A", "batch-2", "-10", "14"])
        self.index()
        _, result = self.run_query(self.financial_relation(), success=False)
        self.assertEqual("contradictory", result["category"])

    def test_duplicates_remain_until_an_explicit_pre_group_rule(self):
        self.requirement("Sum Amount per Item. Remove exact repeat records when explicitly selected.")
        self.source("entries.csv", ["Item", "Amount"], ["A", "20"], ["A", "20"])
        self.index()
        relation = {"type": "group", "input": self.leaf("entries.csv"), "group_by": ["Item"],
                    "measures": [{"heading": "Total", "aggregate": "sum", "field": "Amount"},
                                 {"heading": "Count", "aggregate": "count"}]}
        self.assertEqual([["A", "40", "2"]], self.run_query(relation)[1]["value"])
        relation["deduplicate"] = True
        _, result = self.run_query(relation)
        self.assertEqual([["A", "20", "1"]], result["value"])
        self.assertEqual(1, len(result["evidence"]["stages"][0]["excluded_rows"]["duplicate"]))

    def test_exact_duplicates_require_available_values_in_all_compared_fields(self):
        self.requirement("Sum Amount per Item. Remove exact repeat records only when established.")
        book = Workbook()
        book.active.append(["Item", "Amount", "Unknown"])
        book.active.append(["A", 10, "=1+1"])
        book.active.append(["A", 10, "=3+3"])
        book.save(self.data / "entries.xlsx")
        self.layouts["entries.xlsx"] = ["Item", "Amount", "Unknown"]
        self.index()
        relation = {"type": "group", "input": self.leaf("entries.xlsx"), "group_by": ["Item"],
                    "deduplicate": True,
                    "measures": [{"heading": "Total", "aggregate": "sum", "field": "Amount"}]}
        _, unresolved = self.run_query(relation, success=False)
        self.assertEqual("unsupported", unresolved["category"])
        # A rule explicitly limited to observed keys does not pretend the unknown
        # formula values are equal. A prior projection likewise declares its scope.
        del relation["deduplicate"]
        relation["deduplicate_by"] = ["Item", "Amount"]
        self.assertEqual([["A", "10"]], self.run_query(relation)[1]["value"])
        relation["deduplicate_by"] = ["Unknown"]
        self.assertEqual("unsupported", self.run_query(relation, success=False)[1]["category"])
        del relation["deduplicate_by"]
        relation["deduplicate"] = True
        relation["input"] = {"type": "project", "input": self.leaf("entries.xlsx"),
                             "columns": [{"heading": "Item", "field": "Item"},
                                         {"heading": "Amount", "field": "Amount"}]}
        self.assertEqual([["A", "10"]], self.run_query(relation)[1]["value"])
        book.active["C2"] = None
        book.active["C3"] = None
        book.save(self.data / "entries.xlsx")
        self.index()
        relation["input"] = self.leaf("entries.xlsx")
        self.assertEqual([["A", "10"]], self.run_query(relation)[1]["value"])

    def test_group_filters_and_nested_literals_remain_template_grounded(self):
        self.requirement("Sum Amount per Item for Amount above 5. Show Total multiplied by 2.")
        self.source("entries.csv", ["Item", "Amount"], ["A", "4"], ["A", "6"])
        self.index()
        grouped = {"type": "group", "input": self.leaf("entries.csv"), "group_by": ["Item"],
                   "filters": [{"field": "Amount", "op": "gt", "value": "5"}],
                   "measures": [{"heading": "Total", "aggregate": "sum", "field": "Amount"}]}
        relation = {"type": "project", "input": grouped,
                    "columns": [{"heading": "Item", "field": "Item"},
                                {"heading": "Double", "expression": "[Total] * 2"}]}
        self.assertEqual([["A", "12"]], self.run_query(relation)[1]["value"])
        for holder, field, invalid in ((grouped["filters"][0], "value", "12345"),
                                       (relation["columns"][1], "expression", "[Total] * 12345")):
            previous = holder[field]
            holder[field] = invalid
            _, result = self.run_query(relation, success=False)
            self.assertEqual("ungrounded_requirement", result["category"])
            holder[field] = previous

    def test_missing_and_zero_denominator_do_not_become_zero(self):
        for amount in ("", "0"):
            with self.subTest(amount=amount):
                self.prepare_financial()
                self.source("sales.csv", ["Item", "Amount"], ["A", amount])
                self.index()
                _, result = self.run_query(self.financial_relation(), success=False)
                self.assertIn(result["category"], ("missing", "unsupported", "ambiguous"))
                self.assertEqual([], result.get("writes", []))

    def test_unmatched_population_is_not_silently_zero_in_full_join(self):
        self.prepare_financial()
        self.source("returns.csv", ["ReturnItem", "Batch", "Credit", "Closing"],
                    ["A", "batch-1", "-20", "13"], ["unmatched", "batch-2", "-10", "14"])
        self.index()
        relation = self.financial_relation()
        relation["input"]["how"] = "full"
        _, result = self.run_query(relation, success=False)
        self.assertEqual("missing", result["category"])

    def test_projection_cannot_override_a_source_field_with_a_constant(self):
        self.requirement("Amount multiplied by 2.")
        self.source("entries.csv", ["Item", "Amount"], ["A", "6"])
        self.index()
        relation = {"type": "project", "input": self.leaf("entries.csv"),
                    "columns": [{"heading": "Double", "expression": "[Amount] * 2"}]}
        operation = {"relation": relation, "columns": [{"heading": "Double", "field": "Double"}],
                     "constants": {"Amount": "2"}}
        with self.assertRaises(ValueError):
            compile_query(operation, self.context["inventory"])

    def test_grouping_does_not_hide_omitted_compatible_source_partitions(self):
        self.source("entries.csv", ["Item", "Amount"], ["A", "100"])
        self.source("other.csv", ["Item", "Amount"], ["A", "200"])
        self.index()
        relation = {"type": "group", "input": self.leaf("entries.csv"), "group_by": ["Item"],
                    "measures": [{"heading": "Renamed", "aggregate": "sum", "field": "Amount"}]}
        with self.assertRaisesRegex(ValueError, "Unaccounted compatible source partitions"):
            compile_query({"relation": relation, "field": "Renamed", "aggregate": "sum"}, self.context["inventory"])

    def test_exact_reductions_and_repeating_averages_require_explicit_rounding(self):
        self.requirement("Group all Amounts by Item. Show sum, count, minimum, maximum and average to 2 decimals.")
        self.source("entries.csv", ["Item", "Amount"], ["A", "0.1"], ["A", "0.2"], ["A", "0.2"])
        self.index()
        relation = {"type": "group", "input": self.leaf("entries.csv"), "group_by": ["Item"],
                    "measures": [{"heading": "Sum", "aggregate": "sum", "field": "Amount"},
                                 {"heading": "Count", "aggregate": "count"},
                                 {"heading": "Minimum", "aggregate": "min", "field": "Amount"},
                                 {"heading": "Maximum", "aggregate": "max", "field": "Amount"},
                                 {"heading": "Average", "aggregate": "average", "field": "Amount"}]}
        _, unresolved = self.run_query(relation, success=False)
        self.assertEqual("ambiguous", unresolved["category"])
        relation["rounding"] = {"places": 2, "mode": "half_up"}
        self.assertEqual([["A", "0.50", "3", "0.10", "0.20", "0.17"]], self.run_query(relation)[1]["value"])

    def test_group_output_budget_and_join_cardinality_remain_enforced(self):
        self.prepare_financial()
        relation = self.financial_relation()
        self.context["settings"] = {"relation_max_rows": 1}
        _, result = self.run_query(relation, success=False)
        self.assertEqual("resource_limit", result["category"])
        self.context.pop("settings")
        relation["input"]["right"]["group_by"].append("Batch")
        _, result = self.run_query(relation, success=False)
        self.assertEqual("contradictory", result["category"])

    def test_empty_group_preserves_observed_scope_and_does_not_invent_zero(self):
        self.requirement("Sum Amount per Item for Amount above 5.")
        self.source("entries.csv", ["Item", "Amount"], ["A", "4"])
        self.index()
        relation = {"type": "group", "input": self.leaf("entries.csv"), "group_by": ["Item"],
                    "filters": [{"field": "Amount", "op": "gt", "value": "5"}],
                    "measures": [{"heading": "Total", "aggregate": "sum", "field": "Amount"}]}
        _, result = self.run_query(relation)
        self.assertEqual([], result["writes"])
        self.assertEqual("no_matching_records", result["outcome"])
        stage = result["evidence"]["stages"][0]
        self.assertEqual((1, 0, 0), (stage["input_count"], stage["selected_count"], stage["output_count"]))
        self.assertEqual(1, len(stage["excluded_rows"]["filter_0"]))

    def test_nullable_projection_accepts_only_a_proven_outer_join_absence(self):
        self.prepare_financial()
        relation = self.financial_relation()
        relation["input"]["how"] = "full"
        self.source("sales.csv", ["Item", "Amount"], ["A", "100"], ["no-return", "70"])
        self.index()
        relation = self.financial_relation()
        relation["input"]["how"] = "left"
        relation["columns"] = [{"heading": "Item", "field": "Item"},
                               {"heading": "Credit", "field": "Returns", "nullable": True}]
        _, result = self.run_query(relation, columns=[{"heading": "Item", "field": "Item"},
                                                      {"heading": "Credit", "field": "Credit", "nullable": True}])
        self.assertEqual([["A", "-30"], ["no-return", None]], result["value"])
        self.source("returns.csv", ["ReturnItem", "Batch", "Credit", "Closing"], ["A", "batch-1", "", "13"])
        self.index()
        relation = {"type": "project", "input": self.leaf("returns.csv"),
                    "columns": [{"heading": "Credit", "field": "Credit", "nullable": True}]}
        _, result = self.run_query(relation, success=False)
        self.assertEqual("missing", result["category"])

    def test_learned_stage_method_preserves_topology_without_past_answers(self):
        from getittaxed.audit_memory_patterns import method_from_task, schema_pattern, semantic_labels, validate_pattern

        self.prepare_financial()
        relation = self.financial_relation()
        relation["input"]["left"]["input"]["fields"] = {"Item": "Item", "Amount": "Amount"}
        task, _ = self.run_query(relation, filters=[{"field": "Percent", "op": "gt", "value": "25"}])
        learned = method_from_task(task)
        validate_pattern(learned)
        self.assertEqual("project", learned["source"]["relation"])
        self.assertEqual("join", learned["source"]["input"]["relation"])
        self.assertEqual("group", learned["source"]["input"]["left"]["relation"])
        self.assertEqual("single", learned["source"]["input"]["right"]["measures"][1]["aggregate"])
        encoded = json.dumps(learned)
        for forbidden in ("100", "25", "Sales", "Returns", "Percent", "Item", "Closing",
                          self.tables["sales.csv"]["id"], self.tables["returns.csv"]["id"]):
            self.assertNotIn(forbidden, encoded)
        self.assertEqual(2, len(schema_pattern([task])["mapping_roles"][0]["field_slots"]))
        labels = semantic_labels([task], self.context["inventory"])
        self.assertTrue(any(label["logical"] == "Amount" and label["physical"] == "Amount" for label in labels))

    def test_percentage_threshold_is_grounded_as_percentage_and_compares_both_units(self):
        self.requirement("List items whose return percentage is more than 25% of sales.")
        self.prepare_financial()
        relation = self.financial_relation()
        percent = relation["columns"][3]
        percent.update(expression="ABS([Returns]) / [Sales]", unit="fraction")
        predicate = {"field": "Percent", "op": "gt", "value": "25%", "value_type": "percentage"}
        task, fraction = self.run_query(relation, filters=[predicate])
        self.assertEqual("0.30", fraction["value"][0][3])
        self.assertEqual("fraction", fraction["evidence"]["stages"][-1]["units"][0]["Percent"])
        percent.update(expression="PERCENT_POINTS(ABS([Returns]),[Sales])", unit="percent_points")
        task, points = self.run_query(relation, filters=[predicate])
        self.assertEqual("30.00", points["value"][0][3])
        self.assertEqual(fraction["evidence"]["selected_rows"], points["evidence"]["selected_rows"])
        self.assertTrue(execution.verify_task(task, points, self.context)["passed"])
        percent["unit"] = "fraction"
        self.assertEqual("ambiguous", self.run_query(relation, filters=[predicate], success=False)[1]["category"])
        percent["unit"] = "percent_points"
        predicate["value"] = "30%"
        self.assertEqual("ungrounded_requirement", self.run_query(relation, filters=[predicate], success=False)[1]["category"])
        predicate["value"] = "25%"
        percent["expression"] = "ABS([Returns]) / [Sales] * 100"
        self.assertEqual("ungrounded_requirement", self.run_query(relation, filters=[predicate], success=False)[1]["category"])
        percent["expression"] = "PERCENT_POINTS(ABS([Returns]),[Sales])"
        self.requirement("List items above count 25; do not infer a rate.")
        self.assertEqual("ungrounded_requirement", self.run_query(relation, success=False)[1]["category"])

    def test_exact_boolean_rate_comparison_precedes_display_rounding(self):
        self.requirement("List items whose return percentage is greater than 25% of sales.")
        self.source("rows.csv", ["Item", "Sales", "Returns"], ["just-above", "100", "25.001"],
                    ["exact", "100", "25"], ["just-below", "100", "24.999"])
        self.index()
        relation = {"type": "project", "input": self.leaf("rows.csv"),
                    "columns": [{"heading": "Item", "field": "Item"},
                                {"heading": "Qualifies", "expression": "=[Returns] / [Sales] >25%"}]}
        _, result = self.run_query(relation, filters=[{"field": "Qualifies", "op": "eq", "value": True}],
                                  columns=[{"heading": "Item", "field": "Item"}])
        self.assertEqual([["just-above"]], result["value"])

    def test_mixed_percentage_representations_cannot_merge_as_equal_records(self):
        self.requirement("Count observed values per Item, preserving distinct unit representations.")
        self.source("one.csv", ["Item", "Value"], ["A", "0.3"])
        self.source("two.csv", ["Item", "Value"], ["A", "0.3"])
        self.index()
        projections = [{"type": "project", "input": self.leaf(name),
                        "columns": [{"heading": "Item", "field": "Item"},
                                    {"heading": "Value", "field": "Value", "unit": unit}]}
                       for name, unit in (("one.csv", "fraction"), ("two.csv", "percent_points"))]
        relation = {"type": "group", "input": {"type": "union", "inputs": projections},
                    "group_by": ["Item"], "deduplicate": True,
                    "measures": [{"heading": "Count", "aggregate": "count"}]}
        self.assertEqual([["A", "2"]], self.run_query(relation)[1]["value"])
        relation["measures"] = [{"heading": "Total", "aggregate": "sum", "field": "Value"}]
        self.assertEqual("contradictory", self.run_query(relation, success=False)[1]["category"])


if __name__ == "__main__":
    unittest.main()
