"""Reviewed synthetic vectors and separately pinned pure legacy observations.

These record the reusable final-reference semantics, not old client layouts.
The private module is never imported. Nine pure declarations plus the final
return-ratio body and notes adapter were executed separately as pinned AST
slices. The financial body uses explicit synthetic dependency adapters. Shared
evaluator vectors remain separately identified and do not claim full legacy
source discovery or end-to-end domain workflow execution.
"""
import importlib.util
import json
import os
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from getittaxed.calendar_math import add_months
from getittaxed.expressions import ExpressionError, evaluate, evaluate_independent
from getittaxed.contracts import fingerprint
from getittaxed.numeric_literals import parse_number_literal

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
        migration = json.loads((ROOT / "docs/specs/legacy-engine-inventory-migration-v1.json").read_text())
        self.assertEqual(record["inventory_sha256"], migration["inventory_sha256"])
        self.assertEqual(fingerprint({k: v for k, v in migration.items() if k != "sha256"}), migration["sha256"])
        retained = [item for item in record["declarations"] if item["disposition"] == "overridden_top_level" and item.get("retained_by_alias")]
        self.assertEqual({(item["symbol_sha256"], item["line"]) for item in [*effective, *retained]},
                         {(item["symbol_sha256"], item["line"]) for item in migration["declarations"]})
        self.assertFalse(migration["complete_legacy_behavioral_parity"])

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
        self.assertEqual(record["declarations"][0]["ast_sha256"], record["rebindings"][0]["captured_ast_sha256"])
        self.assertEqual(1, record["counts"]["overridden_declarations_retained_by_alias"])

    def test_finite_family_disposition_binds_original_receipts_and_real_current_tests(self):
        migration = json.loads((ROOT / "docs/specs/legacy-engine-inventory-migration-v1.json").read_text())
        self.assertEqual(fingerprint({k: v for k, v in migration.items() if k != "sha256"}), migration["sha256"])
        self.assertFalse(migration["complete_legacy_behavioral_parity"])
        self.assertEqual("implemented_and_verified", migration["finite_portable_capability_contract"]["status"])
        self.assertEqual([], migration["remaining_portable_gaps"])
        self.assertEqual([], migration["finite_portable_capability_contract"]["remaining_required_capabilities"])
        anchored, entered, receipt_ids = set(), set(), set()
        for entry in migration["characterization_receipts"]:
            receipt = json.loads((ROOT / entry["path"]).read_text())
            self.assertEqual(entry["sha256"], fingerprint({k: v for k, v in receipt.items() if k != "sha256"}))
            self.assertEqual(migration["source_sha256"], receipt["source_sha256"])
            self.assertEqual(migration["inventory_sha256"], receipt["inventory_sha256"])
            self.assertEqual(entry["anchored_declarations"], len(receipt["anchors"]))
            anchored.update((item["symbol_sha256"], item["line"], item["ast_sha256"]) for item in receipt["anchors"])
            entered.update(receipt.get("executed_declarations", []))
            receipt_ids.add(entry["id"])
        self.assertEqual((115, 99), (len(anchored), len(entered)))
        self.assertEqual(len(anchored), migration["counts"]["original_ast_selected_unique_declarations"])
        self.assertEqual(len(entered), migration["counts"]["original_named_function_entries_traced"])
        recorded = {(item["symbol_sha256"], item["line"], item["ast_sha256"])
                    for item in migration["declarations"] if item.get("characterization_receipts")}
        self.assertEqual(anchored, recorded)
        self.assertEqual(7, len(migration["portable_families"]))
        self.assertEqual(7, len({family["id"] for family in migration["portable_families"]}))
        for family in migration["portable_families"]:
            self.assertEqual("implemented_and_verified", family["status"])
            self.assertEqual([], family["remaining_required_capabilities"])
            self.assertTrue(set(family["original_receipts"]) <= receipt_ids)
            self.assertTrue(family["shared_primitives"] and family["external_evidence_prerequisites"])
            for name in family["acceptance_tests"]:
                module, owner, method = name.rsplit(".", 2)
                self.assertTrue(callable(getattr(getattr(__import__(module, fromlist=[owner]), owner), method)), name)

    def test_pure_legacy_receipt_has_current_reviewed_ast_anchors_and_observations(self):
        receipt = json.loads((ROOT / "docs/specs/legacy-engine-inventory-characterization-v1.json").read_text())
        inventory = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        self.assertEqual(fingerprint({k: v for k, v in receipt.items() if k != "sha256"}), receipt["sha256"])
        self.assertEqual(inventory["inventory_sha256"], receipt["inventory_sha256"])
        self.assertEqual(inventory["source_sha256"], receipt["source_sha256"])
        effective = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
        self.assertEqual(11, len(receipt["anchors"]))
        for anchor in receipt["anchors"]:
            self.assertEqual(effective[anchor["symbol_sha256"]]["ast_sha256"], anchor["ast_sha256"])
        observed = receipt["observations"]
        self.assertEqual(REVIEWED_CASES["comparison_boundaries"]["strict_expected"], observed["strict_threshold"])
        self.assertEqual(REVIEWED_CASES["comparison_boundaries"]["inclusive_expected"], observed["inclusive_threshold"])
        for phrase, legacy_value in observed["numeric_words"].items():
            actual = parse_number_literal(phrase)
            self.assertEqual(None if legacy_value is None else Decimal(legacy_value), None if actual is None else Decimal(actual))
        self.assertEqual("2024-02-29", observed["calendar_clamp"])
        self.assertEqual([False, False, True], observed["duration_day_boundary"])
        self.assertEqual("ambiguous_date", observed["ambiguous_date"])
        financial = observed["original_financial_body"]
        self.assertEqual({"code": "001", "sales": "240", "returns": "72", "ratio": "0.3", "stock": "8"}, financial["signed_ratio"]["rows"][0])
        self.assertFalse(financial["strict_boundary"]["rows"])
        self.assertEqual("0.25", financial["inclusive_boundary"]["rows"][0]["ratio"])
        self.assertIsNone(financial["missing_stock_preserves_known_columns"]["rows"][0]["stock"])
        self.assertTrue(financial["missing_stock_preserves_known_columns"]["issue_count"])
        self.assertFalse(financial["zero_sales_withholds_undefined_ratio"]["rows"])
        self.assertTrue(financial["zero_sales_withholds_undefined_ratio"]["issue_count"])

    @unittest.skipUnless(os.environ.get("GETITTAXED_REVIEWED_LEGACY_SOURCE"), "Authorized private reference is supplied only for release characterization")
    def test_optional_private_characterization_reproduces_recorded_observations(self):
        spec = importlib.util.spec_from_file_location("legacy_inventory", ROOT / "scripts/inventory_legacy_engine.py")
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        inventory = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        receipt = json.loads((ROOT / "docs/specs/legacy-engine-inventory-characterization-v1.json").read_text())
        self.assertEqual(receipt, module.characterize_private_reference(os.environ["GETITTAXED_REVIEWED_LEGACY_SOURCE"], inventory))


if __name__ == "__main__":
    unittest.main()
