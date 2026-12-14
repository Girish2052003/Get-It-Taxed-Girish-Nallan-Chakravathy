"""Both timing phases must independently reach publication and saved-cell verification."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import benchmark_financial_execution as benchmark


class RepeatedFinancialExecution(unittest.TestCase):
    def measure(self, count=3):
        with tempfile.TemporaryDirectory() as root:
            return benchmark.execute_case(Path(root), count, 2, reserve_bytes=0, repeat=True,
                                          timeout_seconds=45, task_timeout_seconds=30)

    def test_separate_run_and_row_reconciliation_on_the_same_population(self):
        cold = self.measure()
        warm = cold["warm_run"]
        self.assertNotEqual(cold["raw_run_record"], warm["raw_run_record"])
        self.assertEqual(cold["physical_corpus_sha256"], warm["physical_corpus_sha256"])
        for phase, result in (("cold", cold), ("warm", warm)):
            self.assertEqual(result["phase"], phase)
            self.assertEqual(result["verified_tasks"], 3)
            self.assertEqual(result["published_reports"], 1)
            self.assertGreater(result["application_seconds"], 0)
            self.assertGreater(result["independent_verification_seconds"], 0)
            self.assertEqual(result["independent_source_accounting"]["distinct_source_hashes"], 3)
            self.assertEqual(result["financial_values"]["B4"]["saved"], "0.035")

    def test_reject_changed_warm_corpus_even_with_identical_totals(self):
        actual = benchmark.verify_execution
        receipts = []
        def substitute(*args):
            result = actual(*args)
            receipts.append(result)
            if len(receipts) == 2:
                result["physical_corpus_sha256"] = "0" * 64
            return result
        with patch.object(benchmark, "verify_execution", substitute):
            with self.assertRaisesRegex(AssertionError, "Repeat changed physical_corpus_sha256"):
                self.measure()
        self.assertEqual(len(receipts), 2)
