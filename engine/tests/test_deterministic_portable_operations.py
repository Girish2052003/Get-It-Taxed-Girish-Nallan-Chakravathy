"""Portable operator combinations needed by reviewed legacy recipe families."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner


class PortableOperationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.title = "Changed title"
        self.path = self.root / "current.xlsx"
        self.count = 0

    def rows(self, rows):
        (self.source / "unrelated.json").write_text(json.dumps(rows))

    def tables(self, tables):
        workbook = Workbook()
        workbook.remove(workbook.active)
        for index, (name, rows) in enumerate(tables.items()):
            sheet = workbook.create_sheet(name)
            for row in rows:
                sheet.append(row)
            sheet.add_table(Table(displayName="Population" + str(index), ref=sheet.dimensions))
        workbook.save(self.source / "moved.xlsx")
        workbook.close()

    def compile(self, caption, headings=None):
        self.sheet["A1"] = caption + " starting at D7"
        for index, heading in enumerate(headings or [], 4):
            self.sheet.cell(6, index, heading)
        self.book.save(self.path)
        template = workbooks.inspect_template(self.path)
        self.count += 1
        inventory = sources.index_sources(self.source, self.root / ("cache-" + str(self.count)))
        plan = DeterministicPlanner(self.root / ("run-" + str(self.count))).build(template, inventory)
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.path), "upstream": {},
                   "cell_input_policy": execution.build_cell_input_policy(plan, template)}
        return plan, context

    def checked(self, plan, context, status="computed"):
        task = next(task for task in plan["tasks"] if task["target"] == "D7")
        self.assertNotEqual("unresolved", task["kind"], task)
        result = execution.execute_task(task, context)
        self.assertEqual(status, result["status"], result)
        verified = execution.verify_task(task, result, context)
        self.assertTrue(verified["passed"], verified)
        return result

    def test_partitioned_minimum_distinct_count_and_exact_row_ratio(self):
        self.rows([{"Item": "One", "Pack": "Box", "Rate": "80"},
                   {"Item": "One", "Pack": "Box", "Rate": "100"},
                   {"Item": "One", "Pack": "Box", "Rate": "100"},
                   {"Item": "One", "Pack": "Unit", "Rate": "60"},
                   {"Item": "Two", "Pack": "Box", "Rate": "40"}])
        caption = ("List Item, Pack, Rate, Lowest rate, Distinct rates, Variation; "
                   "Calculate Lowest rate = MIN(Rate) per Item, Pack; "
                   "Calculate Distinct rates = Count distinct(Rate) per Item, Pack; "
                   "Calculate Variation = ([Lowest rate] - [Rate]) / [Rate]; where Distinct rates > 1")
        plan, context = self.compile(caption, ["Item", "Pack", "Rate", "Lowest rate", "Distinct rates", "Variation"])
        result = self.checked(plan, context)
        self.assertEqual([["One", "Box", "80", "80", "2", "0"],
                          ["One", "Box", "100", "80", "2", "-0.2"],
                          ["One", "Box", "100", "80", "2", "-0.2"]], result["value"])
        self.assertTrue(result["evidence"]["joins"])
        changed = copy.deepcopy(result)
        changed["value"][1][-1] = "-0.25"
        self.assertFalse(execution.verify_task(plan["tasks"][0], changed, context)["passed"])

    def test_explicit_deduplication_precedes_partitioned_control_totals(self):
        self.rows([{"Item": "A", "Amount": "2", "Line": "001"},
                   {"Item": "A", "Amount": "2", "Line": "001"},
                   {"Item": "A", "Amount": "3", "Line": "002"}])
        plan, context = self.compile("List Item, Line, Total; Calculate Total = SUM(Amount) per Item; deduplicate by Item, Amount, Line",
                                     ["Item", "Line", "Total"])
        self.assertEqual([["A", "001", "5"], ["A", "002", "5"]], self.checked(plan, context)["value"])

    def test_composite_join_and_source_specific_filter_preserve_full_row_identity(self):
        self.tables({"Invoices": [["Code", "Batch", "Amount"], ["001", "A", 7], ["001", "B", 9]],
                     "Costs": [["Cost code", "Cost batch", "Cost", "Status"], ["001", "A", 3, "current"],
                               ["001", "B", 4, "current"], ["001", "A", 88, "old"]]})
        plan, context = self.compile("List Code, Batch, Margin from Invoices; "
            "inner join Costs on Code = Cost code and Batch = Cost batch as exact many to one; "
            "where for Costs: Status = 'current'; Calculate Margin = Amount - Cost", ["Code", "Batch", "Margin"])
        self.assertEqual([["001", "A", "4"], ["001", "B", "5"]], self.checked(plan, context)["value"])

    def test_multiline_any_all_compound_amount_and_static_cell_bound(self):
        self.rows([{"Code": "A", "Rate": "4", "Quantity": "3", "Status": "allowed"},
                   {"Code": "B", "Rate": "5", "Quantity": "4", "Status": "other"},
                   {"Code": "C", "Rate": "2", "Quantity": "2", "Status": "other"}])
        self.sheet["K2"] = 10
        caption = ("List Code, Rate; where all of:\n- [Quantity] * [Rate] > cell K2\n- Rate > 2; "
                   "where any of:\n- Status = 'allowed'\n- Quantity > 3")
        plan, context = self.compile(caption, ["Code", "Rate"])
        self.assertEqual([["A", "4"], ["B", "5"]], self.checked(plan, context)["value"])
        self.sheet["K2"] = 19
        plan, context = self.compile(caption, ["Code", "Rate"])
        self.assertEqual([["B", "5"]], self.checked(plan, context)["value"])
        from getittaxed.relation_schema import relation_specs
        original = plan["tasks"][0]
        forged = copy.deepcopy(original)
        calculated = next(column for node in relation_specs(forged["operation"]["relation"])
                          for column in node.get("columns", [])
                          if column.get("heading", "").startswith("selection_") and column.get("expression"))
        calculated["expression"] = calculated["expression"].replace("*", "+")
        denied = execution.execute_task(forged, context)
        self.assertEqual(("unresolved", "ungrounded_requirement", []),
                         (denied["status"], denied["category"], denied["writes"]))

    def test_declared_text_and_decimal_source_parsing_use_existing_expression_contract(self):
        self.rows([{"Code": "mixed case", "Formatted amount": "1.234,50"}])
        plan, context = self.compile('List Canonical name, Parsed amount; Calculate Canonical name as text = UPPER([Code]); '
            'Calculate Parsed amount as decimal = NUMBERVALUE([Formatted amount], ",", ".")', ["Canonical name", "Parsed amount"])
        self.assertEqual([["MIXED CASE", "1234.5"]], self.checked(plan, context)["value"])

    def test_declared_date_order_controls_both_source_scope_and_final_predicate(self):
        self.rows([{"Id": "included", "Date": "05/04/2026", "Due": "04/04/2026"},
                   {"Id": "early", "Date": "03/04/2026", "Due": "04/04/2026"}])
        self.sheet["K1"] = "Period: 2026-04-01 to 2026-04-30"
        plan, context = self.compile("List Id; date format: DD/MM/YYYY; where [Date] after [Due]", ["Id"])
        self.assertEqual([["included"]], self.checked(plan, context)["value"])

    def test_group_unavailable_quantity_preserves_other_measures_and_other_groups(self):
        self.rows([{"Item": "A", "Quantity": "3", "Rate": "2"},
                   {"Item": "A", "Quantity": None, "Rate": "4"},
                   {"Item": "B", "Quantity": "7", "Rate": "5"}])
        caption = ("List Item, Closing units, Maximum rate, Lines; group by Item; "
                   "Calculate Closing units = SUM(Quantity); Calculate Maximum rate = MAX(Rate); Calculate Lines = Count(rows)")
        headings = ["Item", "Closing units", "Maximum rate", "Lines"]
        plan, context = self.compile(caption, headings)
        result = self.checked(plan, context, "partial")
        self.assertEqual([["B", "7", "5", "1"]], [row for row in result["value"] if row[0] == "B"])
        self.assertEqual(["4", "2"], result["value"][0][2:])
        self.assertEqual(["E7"], [cell["cell"] for cell in result["unresolved_cells"]])
        changed = copy.deepcopy(result)
        changed["evidence"]["stages"][0]["unavailable_measures"][0]["Closing units"]["detail"] = "Proved zero"
        self.assertFalse(execution.verify_task(plan["tasks"][0], changed, context)["passed"])
        for extra in ("; having Closing units > 0", "; sort by Closing units ascending"):
            plan, context = self.compile(caption + extra, headings)
            failed = execution.execute_task(plan["tasks"][0], context)
            self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_normalized_single_consensus_requires_explicit_current_authority(self):
        self.rows([{"Code": "001", "Maker": "Maker One"}, {"Code": "001", "Maker": "maker   one"},
                   {"Code": "002", "Maker": "Maker Two"}, {"Code": "002", "Maker": "Other Maker"}])
        caption = ("List Code, Manufacturer; group by Code; Calculate Manufacturer as text = Single(Maker); "
                   "normalize case and whitespace for Manufacturer")
        plan, context = self.compile(caption, ["Code", "Manufacturer"])
        result = self.checked(plan, context, "partial")
        self.assertEqual(["001", "Maker One"], result["value"][0])
        self.assertEqual("contradictory", result["unresolved_cells"][0]["category"])
        plan, context = self.compile(caption.split("; normalize")[0], ["Code", "Manufacturer"])
        result = self.checked(plan, context, "partial")
        self.assertEqual({"E7", "E8"}, {cell["cell"] for cell in result["unresolved_cells"]})

    def test_unknown_group_value_cannot_feed_another_aggregate(self):
        self.rows([{"Item": "A", "Quantity": None}, {"Item": "B", "Quantity": "7"}])
        plan, context = self.compile("List Item, Closing units; group by Item; Calculate Closing units = SUM(Quantity)",
                                     ["Item", "Closing units"])
        task = plan["tasks"][0]
        task["operation"]["relation"] = {"type": "group", "input": task["operation"]["relation"],
            "group_by": ["Item"], "partial_measure_contract": 1,
            "measures": [{"heading": "Closing units", "aggregate": "sum", "field": "Closing units"}]}
        failed = execution.execute_task(task, context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_calendar_age_shifts_forward_and_records_explicit_month_end_policy(self):
        self.rows([{"Item": "last", "Held date": "2023-02-28", "Date": "2023-03-30"},
                   {"Item": "prior", "Held date": "2023-02-27", "Date": "2023-03-30"},
                   {"Item": "future", "Held date": "2023-04-01", "Date": "2023-03-30"}])
        self.sheet["K1"] = "Period: 2023-03-01 to 2023-03-30"
        caption = "List Item; date basis: snapshot end; where age of [Held date] as of period end at least one month"
        plan, context = self.compile(caption, ["Item"])
        self.assertEqual([["last"], ["prior"]], self.checked(plan, context)["value"])
        plan, context = self.compile(caption + " preserving month ends", ["Item"])
        result = self.checked(plan, context)
        self.assertEqual([["prior"]], result["value"])
        changed = copy.deepcopy(plan["tasks"][0])
        offset = next(leaf["field_offset"] for leaf in changed["operation"]["filters"] if "field_offset" in leaf)
        self.assertEqual({"months": 1, "month_end": "preserve"}, offset)
        offset["month_end"] = "clamp"
        self.assertEqual("ungrounded_requirement", execution.execute_task(changed, context)["category"])
        self.assertFalse(execution.verify_task(changed, result, context)["passed"])
        from getittaxed.requirements import checked_predicates, task_satisfies_requirement
        required = copy.deepcopy(plan["requirement_manifest"]["requirements"][0])
        required["predicates"] = checked_predicates(
            [leaf for leaf in plan["tasks"][0]["operation"]["filters"] if "field_offset" in leaf], required["refs"])
        self.assertTrue(task_satisfies_requirement(plan["tasks"][0], required))
        self.assertFalse(task_satisfies_requirement(changed, required))
        from getittaxed.requirements import check_calendar_field_predicate
        from getittaxed.contracts import PlanError
        leaf = required["predicates"][0]
        positive = "age of [Held date] as of period end at least one month preserving month ends"
        for wording in (positive + "; use clamp, not preserve", positive + "; do not preserve month ends",
                        "Do not apply " + positive + "; use clamped calendar months instead",
                        positive + "; use clamp", positive + "; using clamped calendar months"):
            with self.subTest(wording=wording), self.assertRaises(PlanError):
                check_calendar_field_predicate(leaf, [{"text": wording}])

    def test_leap_month_clamping_strict_boundary_and_word_day_duration(self):
        self.rows([{"Item": "last", "Held date": "2024-01-31", "Date": "2024-02-29"},
                   {"Item": "clamped", "Held date": "2024-01-30", "Date": "2024-02-29"},
                   {"Item": "earlier", "Held date": "2024-01-28", "Date": "2024-02-29"}])
        self.sheet["K1"] = "Period: 2024-02-01 to 2024-02-29"
        plan, context = self.compile("List Item; where age of [Held date] at least one month as of period end", ["Item"])
        self.assertEqual([["last"], ["clamped"], ["earlier"]], self.checked(plan, context)["value"])
        plan, context = self.compile("List Item; where age of [Held date] as of period end more than one month", ["Item"])
        self.assertEqual([["earlier"]], self.checked(plan, context)["value"])
        plan, context = self.compile("List Item; where age of [Held date] as of period end more than four weeks", ["Item"])
        self.assertEqual([["last"], ["clamped"], ["earlier"]], self.checked(plan, context)["value"])

    def test_number_word_conjunction_is_not_a_boolean_clause(self):
        self.rows([{"Item": "A", "Amount": "247"}, {"Item": "B", "Amount": "248"}])
        plan, context = self.compile("List Item; where Amount more than two hundred and forty seven and Amount less than two hundred and fifty", ["Item"])
        self.assertEqual([["B"]], self.checked(plan, context)["value"])

    def test_pass_through_preserves_formula_unavailability_and_cannot_turn_it_into_blank(self):
        self.tables({"Facts": [["Item", "Amount", "Missing calculation"], ["A", 2, "=UNKNOWNFUNCTION(1)"]]})
        caption = "List Item, Total, Missing calculation; Calculate Total = SUM(Amount) per Item"
        plan, context = self.compile(caption, ["Item", "Total", "Missing calculation"])
        result = self.checked(plan, context, "partial")
        self.assertEqual(["A", "2"], result["value"][0][:2])
        self.assertEqual(["F7"], [cell["cell"] for cell in result["unresolved_cells"]])
        plan, context = self.compile(caption + "; where Missing calculation is blank", ["Item", "Total", "Missing calculation"])
        failed = execution.execute_task(plan["tasks"][0], context)
        self.assertEqual(("unresolved", []), (failed["status"], failed["writes"]))

    def test_imported_normalized_consensus_cannot_reverse_a_negated_current_rule(self):
        self.rows([{"Code": "001", "Maker": "Maker One"}, {"Code": "001", "Maker": "maker   one"}])
        positive = "List Code, Manufacturer; group by Code; Calculate Manufacturer as text = Single(Maker); normalize case and whitespace for Manufacturer"
        plan, context = self.compile(positive, ["Code", "Manufacturer"])
        self.checked(plan, context)
        task = copy.deepcopy(plan["tasks"][0])
        current = "Manufacturer references must agree exactly; do not ignore case or whitespace."
        self.sheet["A1"] = current
        self.book.save(self.path)
        task["requirement_refs"] = [{"sheet": self.sheet.title, "cell": "A1", "text": current}]
        rejected = execution.execute_task(task, context)
        self.assertEqual(("unresolved", "ungrounded_requirement", []), (rejected["status"], rejected["category"], rejected["writes"]))

    def test_canonical_utc_credit_waiver_controls_keep_before_bill_time_not_just_day(self):
        self.tables({"Current bills": [["Bill", "Account", "Bill timestamp"],
            ["B1", "001", "2026-03-10T10:00:00Z"], ["B2", "002", "2026-03-10T10:00:00Z"],
            ["B3", "003", "2026-03-10T10:00:00Z"]],
            "Attested policy": [["Decision bill", "Decision account", "Policy start", "Policy end", "Waiver approved", "Waiver start", "Waiver end", "Prior balance"],
            ["B1", "001", "2026-01-01T00:00:00Z", "2026-12-31T23:59:59Z", "2026-03-10T09:00:00Z", "2026-03-10T09:00:00Z", "2026-03-10T11:00:00Z", 10],
            ["B2", "002", "2026-01-01T00:00:00Z", "2026-12-31T23:59:59Z", "2026-03-10T11:00:00Z", "2026-03-10T09:00:00Z", "2026-03-10T12:00:00Z", 20],
            ["B3", "003", "2026-01-01T00:00:00Z", "2026-12-31T23:59:59Z", "2026-03-10T10:00:00Z", "2026-03-10T10:00:00Z", "2026-03-10T10:00:00Z", 30]]})
        caption = ("List Account, Prior balance from Current bills; "
            "left join Attested policy on Bill = Decision bill and Account = Decision account as exact one to one; "
            "where [Bill timestamp] at least [Policy start] as text and [Bill timestamp] at most [Policy end] as text; "
            "where [Waiver approved] more than [Bill timestamp] as text or [Waiver start] more than [Bill timestamp] as text "
            "or [Waiver end] less than [Bill timestamp] as text")
        plan, context = self.compile(caption, ["Account", "Prior balance"])
        self.assertEqual([["002", "20"]], self.checked(plan, context)["value"])


if __name__ == "__main__":
    unittest.main()
