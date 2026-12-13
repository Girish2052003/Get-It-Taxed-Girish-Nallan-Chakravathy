"""Release regressions with no imports from the engine under test."""
import tempfile
import unittest
from pathlib import Path

from scripts import universal_acceptance as harness


class UniversalAcceptanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_seed_replay_preserves_exact_input_bytes(self):
        # The standalone harness samples a fresh seed after source capture.
        # This fixed seed is the minimised regression for the Calculate bug.
        first = harness.challenge(self.root / "first", 85, "base")
        second = harness.challenge(self.root / "second", 85, "base")
        self.assertEqual(harness.inputs(first), harness.inputs(second))
        self.assertEqual(first["expected"], second["expected"])
        self.assertEqual({"I36": "1097.66", "F28": "37", "N8": "2195.32"}, first["expected"])

    def test_saved_mutations_and_metamorphic_invariants(self):
        rows = harness.mutation_cases(self.root, 85)
        self.assertEqual(list(harness.MUTATIONS), [entry["variant"] for entry in rows])
        original = rows[0]
        for entry in rows[1:]:
            if entry["variant"] in {"threshold", "comparator", "date", "measure", "position"}:
                self.assertNotEqual(original["expected"], entry["expected"])
            else:
                self.assertEqual(original["expected"], entry["expected"])

    def test_mode_equivalence_disabled_ml_and_outage(self):
        rows = harness.mode_cases(self.root, 7903)
        self.assertEqual(["verified", "verified", "verified", "waiting"], [entry["status"] for entry in rows])

    def test_partial_reports_and_conflicting_scope(self):
        evidence = harness.failure_cases(self.root, 85)
        self.assertEqual(["partial", "partial", "waiting"], [entry["status"] for entry in evidence])

    def test_complete_rebates_returns_credits_and_frequency_mutation(self):
        before, after = harness.financial_cases(self.root)
        self.assertEqual((25, 50), (before["threshold"], after["threshold"]))
        self.assertEqual((4, 2), (before["row_counts"]["Frequency"], after["row_counts"]["Frequency"]))
        self.assertEqual(1004, after["row_counts"]["Rebates"])
        self.assertEqual(before["inputs"]["source"], after["inputs"]["source"])
        self.assertNotEqual(before["inputs"]["template"], after["inputs"]["template"])

    def test_profile_restore_through_sidecar_restart(self):
        self.assertEqual("verified", harness.profile_case(self.root)["status"])

    def test_template_free_sales_and_century_forecasts_through_sidecar(self):
        rows = harness.business_cases(self.root, 4920)
        self.assertEqual(list(harness.MODES), [entry["mode"] for entry in rows])


if __name__ == "__main__":
    unittest.main()
