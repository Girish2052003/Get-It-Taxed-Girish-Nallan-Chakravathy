"""Independent table inventories may cite different evidence for the same layout."""

import copy
import tempfile
import unittest

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import TemplatePlanner
from getittaxed.requirements import make_manifest, validate_requirement_manifest


class InventoryLayoutMerge(unittest.TestCase):
    def setUp(self):
        self.sheet = "Changed summary"
        cells = [
            {"address": "B1", "value": "For each Customer report the Total amount."},
            {"address": "B3", "value": "Customer"},
            {"address": "D3", "value": "Total amount"},
            {"address": "F1", "value": "Group by Customer and sum Total amount."},
        ]
        self.template = {"sha256": fingerprint(cells), "sheets": [{"name": self.sheet, "cells": cells}]}
        self.primary = {
            "sheet": self.sheet, "target": "B4", "metric": "table",
            "description": "The current grouped customer totals.",
            "refs": [{"sheet": self.sheet, "cell": "B1"}],
            "output_columns": [
                {"heading": "Customer", "role": "group", "refs": [{"sheet": self.sheet, "cell": "B3"}]},
                {"heading": "Total amount", "role": "sum", "refs": [{"sheet": self.sheet, "cell": "D3"}]},
            ],
        }

    def test_primary_and_blind_pass_retain_different_valid_citations_for_identical_columns(self):
        blind = copy.deepcopy(self.primary)
        blind["refs"] = [{"sheet": self.sheet, "cell": "F1"}]
        for column in blind["output_columns"]:
            column["refs"].insert(0, {"sheet": self.sheet, "cell": "F1"})

        class InventoryGateway:
            settings = {}

            def request_json(inner, role, system, data, schema):
                if "proposal" in data:
                    return {"accepted": True, "issues": []}
                independent = data["input"].get("inventory_origin") == "blind_verifier"
                return {"requirements": [copy.deepcopy(blind if independent else self.primary)],
                        "scope": {}, "issues": []}

        with tempfile.TemporaryDirectory() as directory:
            manifest, scope, issues = TemplatePlanner(InventoryGateway(), directory).inventory_requirements(self.template)
        self.assertIsNone(scope.get("company"))
        self.assertEqual(scope.get("branches", []), [])
        self.assertEqual(issues, [])
        self.assertEqual(len(manifest["requirements"]), 1)
        result = manifest["requirements"][0]
        self.assertEqual([("Customer", "group", 0), ("Total amount", "sum", 2)],
                         [(c["heading"], c["role"], c["column_offset"]) for c in result["output_columns"]])
        self.assertEqual({"B1", "B3", "D3", "F1"}, {r["cell"] for r in result["refs"]})
        self.assertEqual({"B3", "F1"}, {r["cell"] for r in result["output_columns"][0]["refs"]})
        self.assertEqual({"D3", "F1"}, {r["cell"] for r in result["output_columns"][1]["refs"]})
        validate_requirement_manifest(manifest, self.template)

    def test_explicit_and_implicit_contiguous_positions_are_the_same_layout(self):
        template = copy.deepcopy(self.template)
        template["sheets"][0]["cells"][2]["address"] = "C3"
        template["sha256"] = fingerprint(template["sheets"])
        primary = copy.deepcopy(self.primary)
        primary["output_columns"][1]["refs"][0]["cell"] = "C3"
        blind = copy.deepcopy(primary)
        for offset, column in enumerate(blind["output_columns"]):
            column["column_offset"] = offset
        manifest = make_manifest(template, [primary, blind])
        self.assertEqual(len(manifest["requirements"]), 1)
        self.assertEqual([0, 1], [c.get("column_offset", i) for i, c in enumerate(
            manifest["requirements"][0]["output_columns"])])
        validate_requirement_manifest(manifest, template)

    def test_changed_measure_role_remains_a_conflict(self):
        changed = copy.deepcopy(self.primary)
        changed["output_columns"][1]["role"] = "count"
        with self.assertRaisesRegex(PlanError, "Conflicting output column"):
            make_manifest(self.template, [self.primary, changed])

    def test_a_missing_output_column_remains_a_conflict(self):
        primary = copy.deepcopy(self.primary)
        for column in primary["output_columns"]:
            column["role"] = "value"
        changed = copy.deepcopy(primary)
        changed["output_columns"].pop()
        with self.assertRaisesRegex(PlanError, "Conflicting output column"):
            make_manifest(self.template, [primary, changed])

    def test_unrelated_or_invented_citations_are_not_admitted_by_the_merge(self):
        changed = copy.deepcopy(self.primary)
        changed["output_columns"][1]["refs"].append(
            {"sheet": self.sheet, "cell": "F1", "text": "A fabricated instruction"})
        with self.assertRaisesRegex(PlanError, "differs from the actual template"):
            make_manifest(self.template, [self.primary, changed])

    def test_a_new_heading_position_cannot_be_hidden_by_equal_column_names(self):
        template = copy.deepcopy(self.template)
        template["sheets"][0]["cells"].append({"address": "E3", "value": "Total amount"})
        template["sha256"] = fingerprint(template["sheets"])
        changed = copy.deepcopy(self.primary)
        changed["output_columns"][1]["refs"] = [{"sheet": self.sheet, "cell": "E3"}]
        with self.assertRaisesRegex(PlanError, "Conflicting output column"):
            make_manifest(template, [self.primary, changed])


if __name__ == "__main__":
    unittest.main()
