"""One schema family may have several explicitly authored physical layouts."""

import copy
import unittest

from getittaxed import execution
from getittaxed.relation_schema import schema_family_id


class SourceHeaderLayouts(unittest.TestCase):
    def setUp(self):
        from engine.tests.test_source_header_decisions import SourceHeaderDecisions

        self.case = SourceHeaderDecisions()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def layout(self, values, *, mode="header", number=1, preamble=()):
        return {**self.case.row(number, values), "mode": mode, "preamble": list(preamble)}

    def test_one_family_reconciles_reordered_columns_to_the_original_total(self):
        _, _, task, context = self.case.fixture([["ID", "Value"], ["001", "100"]],
            "Sum Value across all source records. Each export starts with its column headings.",
            additional=([["Value", "ID"], ["200", "002"]],))
        task["operation"].update(aggregate="sum", field="Value")
        decision = {"layouts": [self.layout(["ID", "Value"]), self.layout(["Value", "ID"])],
                    "requirement": task["requirement_refs"][0]}
        self.case.bind(task, decision, family=schema_family_id(context["inventory"]["tables"][0]))
        result = self.case.assert_count(task, context, 300)
        inputs = result["evidence"]["inputs"]
        self.assertEqual(4, result["evidence"]["source_count"])
        self.assertEqual([1, 1], [len(item["selected_rows"]) for item in inputs])
        self.assertEqual(2, len({item["header_decisions"][0]["layout_sha256"] for item in inputs}))
        forged = copy.deepcopy(result)
        forged["evidence"]["inputs"][0]["header_decisions"][0]["layout_sha256"] = "0" * 64
        self.assertFalse(execution.verify_task(task, forged, context)["passed"])

    def test_every_bound_preamble_cell_participates_in_layout_selection(self):
        first = [["Title A"], ["ID", "Value"], ["001", "100"]]
        second = [["Title B"], ["ID", "Value"], ["002", "200"]]
        _, _, task, context = self.case.fixture(first,
            "Each export begins with its title and column headings. Sum Value from every record.", additional=(second,))
        task["operation"].update(aggregate="sum", field="Value")
        layouts = [self.layout(["ID", "Value"], number=2,
                    preamble=[{**self.case.row(1, [title]), "mode": "header"}]) for title in ("Title A", "Title B")]
        decision = {"layouts": layouts, "requirement": task["requirement_refs"][0]}
        self.case.bind(task, decision, family=schema_family_id(context["inventory"]["tables"][0]))
        result = self.case.assert_count(task, context, 300)
        self.assertEqual(6, result["evidence"]["source_count"])
        self.assertTrue(all(item["excluded_rows"]["source_header"] == [1, 2] for item in result["evidence"]["inputs"]))
        decision["layouts"][1]["preamble"][0]["cells"][0]["value"] = "A different title"
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])

    def test_duplicate_competing_incomplete_and_bad_bindings_remain_unresolved(self):
        _, _, original, context = self.case.fixture([["ID", "Value"], ["001", "100"]],
            "The source starts with ID and Value headings. Count every body record.")
        good = self.layout(["ID", "Value"])
        variants = [
            [good, copy.deepcopy(good)],
            [good, self.layout(["ID", "Value"], mode="record")],
            [self.layout(["ID"])],
            [self.layout(["Different", "Value"])],
            [self.layout(["ID", "Value"], number=2)],
            [{**good, "cells": [{"column": 1, "value": "ID"}, {"column": 1, "value": "Value"}]}],
        ]
        for layouts in variants:
            with self.subTest(layouts=layouts):
                task = copy.deepcopy(original)
                self.case.bind(task, {"layouts": copy.deepcopy(layouts), "requirement": task["requirement_refs"][0]})
                result = execution.execute_task(task, context)
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual([], result["writes"])
                self.assertFalse(execution.verify_task(task, result, context)["passed"])

    def test_layout_count_is_bounded_without_truncating_the_declaration(self):
        _, _, task, context = self.case.fixture([["ID", "Value"], ["001", "100"]],
            "The source starts with ID and Value headings. Count every body record.")
        layouts = [self.layout(["ID", "Value"])] + [self.layout([f"Other {number}", "Value"]) for number in range(64)]
        self.case.bind(task, {"layouts": layouts, "requirement": task["requirement_refs"][0]})
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])


if __name__ == "__main__":
    unittest.main()
