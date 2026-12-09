"""Complete financial benchmarking must verify actual saved output and source population."""
import json
import tempfile
import unittest
from pathlib import Path

from getittaxed.workbooks import write_report
from scripts import benchmark_complete_audit as bench


class CompleteAuditBenchmark(unittest.TestCase):
    def test_complete_run_reconciles_every_unique_workbook_and_changed_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "case"
            result = bench.benchmark(root, 4, 3, threshold="0.05", sheet_name="Renamed current report",
                                     output_column=6, workers=2, timeout=60, reserve_bytes=0)
            self.assertTrue(result["passed"], result)
            self.assertFalse(result["live_model_evaluation"])
            self.assertEqual(result["interpretation_mode"], "independently_authored_plan")
            proof = result["verification"]
            self.assertEqual(proof["source_accounting"]["distinct_source_hashes"], 4)
            self.assertEqual(proof["source_accounting"]["raw_detail_records"], 12)
            self.assertEqual(proof["selected_records"], 7)
            self.assertEqual(proof["selected_decimal_total"], "0.63")
            self.assertEqual(proof["saved_values"], {"F2": "7", "F3": "0.63", "F4": "0.09"})
            self.assertEqual(proof["repairs"], 0)
            record = json.loads((root / "app-data" / "runs" / result["run_id"] / "run.json").read_text())
            report = Path(record["reports"][0])
            changed = report.with_suffix(".changed.xlsx")
            write_report(report, changed, [{"sheet": "Renamed current report", "cell": "F3",
                                           "kind": "value", "value": "0.62", "value_type": "decimal"}])
            changed.replace(report)
            with self.assertRaisesRegex(AssertionError, "Saved financial value"):
                bench.verify_run(root, record, 4, 3, "0.05", sheet_name="Renamed current report", output_column=6)

    def test_invalid_or_empty_workload_never_claims_an_audit_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            for threshold in ("NaN", "Infinity", "text", "0.04"):
                with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                    bench.benchmark(Path(temporary) / "case", 2, 2, threshold=threshold, reserve_bytes=0)
            self.assertEqual(list(Path(temporary).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
