"""Synthetic characterization vectors reviewed before legacy-rule migration.

These record the reusable final-reference semantics, not old client layouts.
The private script is never imported. Its final definitions and overrides are
bound by the committed AST inventory; known unsafe defaults are deliberately
not compatibility promises. All money still uses the shared exact evaluator.
"""
import importlib.util
import json
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from getittaxed.calendar_math import add_months
from getittaxed.expressions import ExpressionError, evaluate, evaluate_independent

ROOT = Path(__file__).resolve().parents[2]

# Review anchors refer to the private AST record, not published source text.
REVIEWED_CASES = {
    "comparison_boundaries": {"reference_lines": [6686, 22334], "values": ["46", "47", "48"],
                              "strict_expected": [False, False, True], "inclusive_expected": [False, True, True]},
    "named_measure_identity": {"reference_lines": [6681, 18723],
                               "given": {"Billed quantity": "900", "Scheme difference": "46"},
                               "expected": False},
    "signed_return_ratio": {"reference_lines": [26341, 26404],
                            "given": {"Sales": "240", "Signed returns": "-72"}, "expected_fraction": "0.3"},
    "calendar_clamping": {"reference_lines": [22183, 22238], "date": "2024-01-31", "months": 1,
                          "expected": "2024-02-29"},
    "undefined_denominator": {"reference_lines": [26341, 26404], "sales": "0", "returns": "-9",
                              "expected": "unresolved"},
    "snapshot_identity": {"reference_lines": [26234, 26341],
                          "policy": "An explicitly requested closing snapshot cannot use another export date or invent zero."},
    "partial_instruction": {"reference_lines": [22489, 22738],
                            "policy": "Every material clause must compile or remain explicitly unresolved."},
}


class LegacyCharacterization(unittest.TestCase):
    def test_strict_and_inclusive_threshold_boundary(self):
        case = REVIEWED_CASES["comparison_boundaries"]
        for evaluator in (evaluate, evaluate_independent):
            self.assertEqual(case["strict_expected"], [evaluator("[Units] > 47", {"Units": n}) for n in case["values"]])
            self.assertEqual(case["inclusive_expected"], [evaluator("[Units] >= 47", {"Units": n}) for n in case["values"]])

    def test_quantity_threshold_uses_the_named_measure(self):
        case = REVIEWED_CASES["named_measure_identity"]
        for evaluator in (evaluate, evaluate_independent):
            self.assertEqual(case["expected"], evaluator("[Scheme difference] >= 47", case["given"]))

    def test_signed_returns_preserve_the_explicit_ratio(self):
        case = REVIEWED_CASES["signed_return_ratio"]
        for evaluator in (evaluate, evaluate_independent):
            self.assertEqual(Decimal(case["expected_fraction"]), evaluator("-[Signed returns] / [Sales]", case["given"]))

    def test_zero_denominator_never_becomes_zero_ratio(self):
        for evaluator in (evaluate, evaluate_independent):
            with self.assertRaises((ExpressionError, ArithmeticError, ValueError)):
                evaluator("-[Returns] / [Sales]", {"Returns": "-9", "Sales": "0"})

    def test_relative_month_preserves_calendar_boundary(self):
        case = REVIEWED_CASES["calendar_clamping"]
        self.assertEqual(case["expected"], add_months(case["date"], case["months"]))

    def test_public_inventory_is_complete_and_contains_no_private_source(self):
        record = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        self.assertEqual(718, record["counts"]["top_level_declarations"])
        self.assertEqual(673, record["counts"]["effective_top_level_symbols"])
        self.assertEqual(45, record["counts"]["top_level_overrides"])
        self.assertTrue(record["rebindings"])
        self.assertTrue(all("private_symbol" not in item and "source" not in item for item in record["declarations"]))
        effective = [item for item in record["declarations"] if item["disposition"] == "effective_top_level"]
        self.assertEqual(673, len(effective))
        self.assertEqual(len(effective), len({item["symbol_sha256"] for item in effective}))

    def test_ast_inventory_resolves_overrides_and_alias_capture_without_execution(self):
        spec = importlib.util.spec_from_file_location("legacy_inventory", ROOT / "scripts/inventory_legacy_engine.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "never_execute.py"
            path.write_text("raise RuntimeError('must never execute')\ndef rule(): return 1\nprevious = rule\ndef rule(): return 2\n")
            record = module.inventory(path)
        self.assertEqual(2, record["counts"]["top_level_declarations"])
        self.assertEqual(1, record["counts"]["effective_top_level_symbols"])
        self.assertEqual(["overridden_top_level", "effective_top_level"], [item["disposition"] for item in record["declarations"]])
        self.assertEqual("alias_capture", record["rebindings"][0]["kind"])


if __name__ == "__main__":
    unittest.main()
