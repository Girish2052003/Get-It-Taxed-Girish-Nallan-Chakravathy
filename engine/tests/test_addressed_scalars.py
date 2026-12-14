"""Fresh inventory and independent operation checks for directed scalar captions."""
from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook

from getittaxed import execution, requirements, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner, RuleError
from getittaxed.deterministic.compiler import intent_from_requirement
from getittaxed.deterministic.template_semantics import directed_caption, discover


class AddressedScalars(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "incoming"
        self.src.mkdir()
        self.path = self.root / "review.xlsx"
        self.number = 0

    def template(self, cells, merges=()):
        book = Workbook()
        tab = book.active
        tab.title = "Local sheet"
        for span in merges:
            tab.merge_cells(span)
        for k, v in cells.items():
            tab[k] = v
        book.save(self.path)
        book.close()
        return workbooks.inspect_template(self.path)

    def plan(self, template, rows):
        self.number += 1
        (self.src / "records.json").write_text(json.dumps(rows), encoding="utf-8")
        inv = sources.index_sources(self.src, self.root / f"snapshot-{self.number}")
        planner = DeterministicPlanner(self.root / f"run-{self.number}")
        plan = planner.build(template, inv)
        return plan, {"inventory": inv, "scope": plan["scope"], "template_path": str(self.path), "upstream": {},
                      "cell_input_policy": execution.build_cell_input_policy(plan, template)}

    def compute(self, template, rows):
        plan, context = self.plan(template, rows)
        self.assertFalse(plan["requirement_manifest"]["issues"])
        values = {}
        for task in plan["tasks"]:
            self.assertEqual(task["kind"], "aggregate", task)
            result = execution.execute_task(task, context)
            self.assertEqual(result["status"], "computed", result)
            self.assertTrue(execution.verify_task(task, result, context)["passed"])
            values[task["target"]] = Decimal(result["value"])
        return values

    def test_addressed_prefix_and_imperative_across_unrelated_locations(self):
        for caption, position, dest, column, expected in (
                ("Output F31: Sum [Shipped metres]", "Q2", "F31", "Shipped metres", "8.15"),
                ("Result cell $AC$9: Minimum of [Dry weight]", "B38", "AC9", "Dry weight", "-1.08"),
                ("Enter the maximum of [Travel seconds] to cell J44.", "C24", "J44", "Travel seconds", "9.23"),
                ("Write the sum of [Net debit] to $B$55.", "T15", "B55", "Net debit", "8.15")):
            with self.subTest(caption=caption):
                template = self.template({position: caption})
                rows = [{column: "9.23"}, {column: "-1.08"}]
                self.assertEqual(self.compute(template, rows), {dest: Decimal(expected)})
                manifest = requirements.make_manifest(template, [])
                req, = manifest["requirements"]
                self.assertEqual(req["target"], dest)
                self.assertEqual(req["refs"][0]["text"], caption)
                self.assertEqual(intent_from_requirement(req, {})["field"], column)

    def test_threshold_operators_are_independently_pinned_and_survive_reordering(self):
        values = ("-0.125", "0", "0", "0.001", "0.003")
        for words, op, expected in (("greater than", "gt", 2), ("at least", "ge", 4), ("<", "lt", 1),
                                     ("less than or equal to", "le", 3)):
            with self.subTest(words=words):
                template = self.template({"H18": f"Count records where [Meter delta] is {words} 0 "
                                                "and place the answer into cell $AD$22."})
                rows = [{"Meter delta": val} for val in values]
                self.assertEqual(self.compute(template, rows), {"AD22": expected})
                plan, _ = self.plan(template, rows[::-1])
                task, = plan["tasks"]
                req, = requirements.make_manifest(template, [])["requirements"]
                self.assertEqual(req["predicates"], [{"field": "Meter delta", "op": op, "value": "0"}])
                self.assertTrue(requirements.task_satisfies_requirement(task, req))
                changed = copy.deepcopy(task)
                changed["operation"]["filters"] = []
                self.assertFalse(requirements.task_satisfies_requirement(changed, req))

    def test_address_ambiguity_and_negated_claims_do_not_produce_verified_operations(self):
        for caption in ("Result J12: Sum [Days] in H33", "Output J12: Sum [Days] and write the result to H33",
                        "Output J12: do not sum [Days]", "Output J12: Sum [Days] except cancelled records",
                        "Output F8: Result A7: Average [Days]", "Output J12: Sum [Days] or [Nights]",
                        "Output J12: not a request", "Output J12: Sum [Days] in J12"):
            with self.subTest(caption=caption):
                discovery = discover(self.template({"A2": caption}))
                self.assertTrue(discovery.issues)
                self.assertFalse(any(intent.get("kind") == "aggregate" for intent in discovery.intents.values()))
        original = "Count rows where [Arrival] is equal to J12"
        self.assertEqual(directed_caption(original), (None, original))
        with self.assertRaises(RuleError):
            directed_caption("Output cell H19: Sum [Units] in B3")

    def test_conflicting_operations_and_nonexistent_outputs_are_denied(self):
        discovery = discover(self.template({"A4": "Output XFD15: sum of [Carbon]",
                                            "D9": "Write the sum of [Time] to XFD15."}))
        self.assertEqual(discovery.intents["Local sheet", "XFD15"]["error"]["category"], "contradictory")
        for bad in ("Write the sum of [Tax] to 'Absent review'!H3.", "Output B1048577: Sum [Tax]"):
            self.assertTrue(discover(self.template({"A1": bad})).issues)

    def test_prohibition_stays_with_its_target_in_both_inventory_orders(self):
        for a, b in (("G2", "G3"), ("G3", "G2")):
            template = self.template({a: "Output S9: Sum [Board feet]", b: "Never output S9."})
            intent = discover(template).intents["Local sheet", "S9"]
            self.assertEqual(intent["error"]["category"], "contradictory")
        for caption in ("Write sum of [Time] to X5 in B6", "Count rows in A1 at E12"):
            self.assertRaises(RuleError, directed_caption, caption)

    def test_merged_report_purpose_retained_as_context_only_with_a_filtered_count(self):
        cells = {"D5": "Service metrics", "D7": "Planning team · Review capacity for our new vehicle fleet",
                 "F25": "Count rows where [Miles] is above 24 and display the result at L8."}
        merges = ("D5:R6", "D7:R7")
        template = self.template(cells, merges)
        self.assertEqual(self.compute(template, [{"Miles": n} for n in (24, 25, 30)]), {"L8": 2})
        context, = discover(template).scope["metadata"]["report_context"]
        self.assertEqual(context["subtitle"]["text"], cells["D7"])
        self.assertEqual(context["supported_by"][0]["text"], cells["F25"])
        for ranges in ((), ("D5:Q6", "D7:R7"), ("D7:R7",)):
            self.assertTrue(discover(self.template(cells, ranges)).issues)
        for extra in (" where Miles > 25", " only", " excluding overnight trips", " and verify refunds"):
            modified = {**cells, "D7": cells["D7"] + extra}
            self.assertTrue(discover(self.template(modified, merges)).issues)
        for operation in ("Count rows in L8", "Sum [Miles] in L8", None):
            self.assertTrue(discover(self.template({**cells, "F25": operation}, merges)).issues)

    def test_signed_context_requires_corresponding_sums_and_currency_labels(self):
        cells = {"C15": "Instruments returns", "C16": "Cash office • payments include signed credits • currency in GBP",
                 "E23": "Result Z18: sum [SettledGBP]"}
        spans = ("C15:AA15", "C16:AA16")
        template = self.template(cells, spans)
        self.assertEqual(self.compute(template, [{"SettledGBP": "41"}, {"SettledGBP": "-8.51"}]), {"Z18": Decimal("32.49")})
        context, = discover(template).scope["metadata"]["report_context"]
        self.assertEqual(context["currency_label"], "GBP")
        for edit in ({"C16": cells["C16"].replace("GBP", "USD")},
                     {"C16": cells["C16"].replace("include", "do not include")},
                     {"C16": cells["C16"] + " • Ignore receipts below 10"},
                     {"E23": "Sum [SettledGBP] where [SettledGBP] > 4 in Z18"},
                     {"E23": "Report the sum of [Issued] in Z18"}):
            self.assertTrue(discover(self.template({**cells, **edit}, spans)).issues)


if __name__ == "__main__":
    unittest.main()
