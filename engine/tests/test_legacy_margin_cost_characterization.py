"""Pinned original-body margin/cost evidence, separate from current recipes."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

from getittaxed.updates import sha256_file

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "docs/specs/legacy-margin-cost-characterization-v1.json"


class OriginalMarginCostCharacterization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt = json.loads(RECEIPT.read_text())
        cls.observed = cls.receipt["observations"]

    def test_receipt_pins_effective_source_probe_and_actual_entries(self):
        receipt = copy.deepcopy(self.receipt)
        claimed = receipt.pop("sha256")
        self.assertEqual(claimed, hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
        inventory = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        self.assertEqual(inventory["source_sha256"], receipt["source_sha256"])
        self.assertEqual(inventory["inventory_sha256"], receipt["inventory_sha256"])
        self.assertEqual(sha256_file(ROOT / "scripts/characterize_legacy_margin_cost.py"), receipt["probe_sha256"])
        effective = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
        for anchor in receipt["anchors"]:
            self.assertEqual((anchor["line"], anchor["ast_sha256"]),
                             (effective[anchor["symbol_sha256"]]["line"], effective[anchor["symbol_sha256"]]["ast_sha256"]))
        self.assertEqual((49, 21, 20), (len(receipt["observations"]), len(receipt["anchors"]), len(receipt["executed_declarations"])))
        self.assertTrue(set(receipt["executed_declarations"]) <= {anchor["symbol_sha256"] for anchor in receipt["anchors"]})

    def test_weighted_paid_free_cost_and_margin_control_boundaries(self):
        observed = self.observed
        expected = {"code": "001", "item": "Item A", "pack": "10 tab", "gross_unit_revenue": "10",
                    "unit_cost": "6", "gross_margin": "0.4", "net_sales": "90"}
        for case in ("invoice_weighted", "identical_bill_repeat", "explicit_batch_basis", "inclusive_threshold"):
            self.assertEqual([expected], observed["margin_" + case]["rows"])
        for case in ("summary_requires_duplicate_restore", "separate_paid_free_mismatch", "summary_cost_without_bill",
                     "missing_bill_cost", "ambiguous_bill_population", "shared_bill_owner", "missing_revenue",
                     "zero_units", "zero_revenue", "strict_threshold"):
            with self.subTest(case=case):
                self.assertEqual([], observed["margin_" + case]["rows"])
        missing = observed["margin_missing_returns"]["rows"][0]
        self.assertEqual(("10", "6", "0.4", None), tuple(missing[key] for key in ("gross_unit_revenue", "unit_cost", "gross_margin", "net_sales")))
        for case, net in (("net_zero", "0"), ("net_negative", "-20")):
            row = observed["margin_" + case]["rows"][0]
            self.assertEqual(("0.4", net), (row["gross_margin"], row["net_sales"]))
        self.assertEqual(("-1", "1.1"), tuple(observed["margin_negative_unit_cost"]["rows"][0][key] for key in ("unit_cost", "gross_margin")))
        self.assertEqual("80", observed["margin_blank_free_quantity"]["rows"][0]["net_sales"])

    def test_return_source_convention_preserves_reversals_and_invalid_revenue_flag(self):
        observed = self.observed
        positive = observed["summary_positive_return_convention"]["groups"]
        self.assertEqual(positive, observed["summary_negative_return_convention"]["groups"])
        self.assertEqual(["-100", "10"], [row["amount"] for row in positive])
        repeated = observed["summary_identical_summary_repeat"]["groups"][0]
        self.assertEqual(("8", "2", "100"), tuple(repeated[key] for key in ("paid", "free", "amount")))
        self.assertFalse(repeated["sales_batch_cost_basis"])
        missing = observed["summary_missing_revenue"]["groups"][0]
        # The old accumulator is zero but explicitly invalid; it never becomes a
        # proved zero amount or a margin result (checked in the preceding case).
        self.assertFalse(missing["amount_valid"])
        self.assertEqual(1, observed["summary_missing_revenue"]["issue_notes"])
        self.assertEqual(1, observed["summary_bad_footer"]["issue_notes"])

    def test_printed_pack_compatibility_is_characterized_without_unit_conversion(self):
        for case in ("numeric_only", "unit_alias", "legacy_generic_unit", "literal_equal"):
            self.assertTrue(self.observed["pack_" + case]["matches"])
        for case in ("different_count", "different_unit", "no_mass_conversion", "empty_is_unknown"):
            self.assertFalse(self.observed["pack_" + case]["matches"])

    def test_explicit_code_bridge_requires_current_scoped_transaction_and_bidirectional_uniqueness(self):
        observed = self.observed
        for case in ("complete", "identical_claim_repeat", "accepted_cost_tolerance"):
            result = observed["bridge_" + case]
            self.assertEqual(1, result["admitted_transaction_records"])
            self.assertEqual(["001"], result["linked_summary_codes"])
            self.assertEqual(("001", "6", "0.4", "100"), tuple(result["rows"][0][key] for key in ("code", "unit_cost", "gross_margin", "net_sales")))
        for case in ("conflicting_claim_code", "leading_zero_code_mismatch", "wrong_invoice", "wrong_customer", "wrong_batch",
                     "wrong_date", "wrong_paid_free", "wrong_pack", "wrong_unit_cost", "bad_cost_amount", "wrong_company",
                     "wrong_branch", "outside_export_period", "nonunique_reverse_bridge"):
            with self.subTest(case=case):
                self.assertEqual([], observed["bridge_" + case]["rows"])
        self.assertEqual(["1"], observed["bridge_leading_zero_code_mismatch"]["linked_summary_codes"])
        self.assertEqual(["001", "002"], observed["bridge_conflicting_claim_code"]["linked_summary_codes"])
        self.assertEqual(2, observed["bridge_nonunique_reverse_bridge"]["cost_populations"])
        for case in ("bad_cost_amount", "wrong_company", "wrong_branch", "outside_export_period"):
            self.assertEqual(0, observed["bridge_" + case]["admitted_transaction_records"])

    @unittest.skipUnless(os.environ.get("GETITTAXED_REVIEWED_LEGACY_SOURCE"), "Authorized private source was not configured")
    def test_original_probe_reproduces_without_importing_private_application(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            spec = importlib.util.spec_from_file_location("reviewed_margin_probe", ROOT / "scripts/characterize_legacy_margin_cost.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertEqual(self.receipt, module.characterize(os.environ["GETITTAXED_REVIEWED_LEGACY_SOURCE"]))
        finally:
            sys.path.pop(0)


if __name__ == "__main__":
    unittest.main()
