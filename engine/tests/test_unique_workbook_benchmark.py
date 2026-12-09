import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_unique_workbooks.py"
SPEC = importlib.util.spec_from_file_location("unique_workbook_benchmark", SCRIPT)
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


class UniqueWorkbookBenchmark(unittest.TestCase):
    def test_existing_repeated_content_benchmark_keeps_shard_members_separate(self):
        path = SCRIPT.with_name("benchmark_sources.py")
        spec = importlib.util.spec_from_file_location("repeated_source_benchmark", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            result = module.benchmark(Path(temporary) / "measure", 8, 4, 2)
        self.assertTrue(result["passed"])
        self.assertEqual(result["retained_distinct_content"], 4)
        self.assertEqual(result["raw_detail_records"], 16)
        self.assertEqual(result["indexed_detail_records"], 16)
        self.assertEqual(result["raw_decimal_sum"], "0.40")
        self.assertEqual(result["indexed_decimal_sum"], "0.40")

    def test_workbooks_are_valid_reproducible_and_semantically_distinct(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.xlsx"
            first = benchmark.workbook_bytes(0, 3)
            self.assertEqual(first, benchmark.workbook_bytes(0, 3))
            second = benchmark.workbook_bytes(1, 3)
            self.assertNotEqual(first, second)
            path.write_bytes(first)
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                self.assertEqual(list(workbook.active.values), [
                    ("Record ID", "Amount"), ("txn-0-0", 0.01),
                    ("txn-0-1", 0.02), ("txn-0-2", 0.03)])
            finally:
                workbook.close()
            path.write_bytes(second)
            self.assertEqual([(row, identity, str(amount)) for row, identity, amount in benchmark.raw_records(path)],
                             [(2, "txn-1-0", "0.04"), (3, "txn-1-1", "0.05"), (4, "txn-1-2", "0.06")])

    def test_real_cold_and_warm_extraction_reconcile_all_unique_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary) / "measure"
            with patch.object(benchmark, "discover_hardware", return_value={"source": "test observation"}):
                result = benchmark.benchmark(workspace, 4, 3, reserve_bytes=0, pilot_files=2)
            self.assertTrue(result["passed"])
            self.assertEqual(result["workload"]["distinct_semantic_contents"], 4)
            cold, warm = result["phases"]
            self.assertEqual((cold["phase"], warm["phase"]), ("cold", "warm"))
            self.assertEqual(cold["cache_before"]["files"], 0)
            self.assertEqual(warm["cache_before"], cold["cache_after"])
            self.assertEqual(warm["cache_after"], cold["cache_after"])
            self.assertEqual(cold["source_inventory_sha256"], warm["source_inventory_sha256"])
            for phase in (cold, warm):
                self.assertEqual(phase["distinct_source_hashes"], 4)
                self.assertEqual(phase["raw_detail_records"], 12)
                self.assertEqual(phase["indexed_detail_records"], 12)
                self.assertEqual(phase["raw_decimal_sum"], "0.78")
                self.assertEqual(phase["indexed_decimal_sum"], "0.78")
                self.assertEqual(phase["extraction_errors"], 0)
                self.assertGreaterEqual(phase["index_elapsed_nanoseconds"], 0)
                self.assertEqual(phase["index_clock"]["name"], "perf_counter_ns")

    def test_subresolution_measurement_preserves_accounting_without_inventing_a_rate(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            folder, _ = benchmark.generate_corpus(workspace, 2, 2, reserve_bytes=0)
            with patch.object(benchmark.time, "perf_counter_ns", return_value=12345):
                result = benchmark.measure_phase(folder, workspace / "cache", 2, 2, phase="cold")
        self.assertTrue(result["passed"])
        self.assertEqual(result["index_elapsed_nanoseconds"], 0)
        self.assertEqual(result["index_seconds"], 0)
        self.assertIsNone(result["index_files_per_second"])
        self.assertEqual(result["index_timing_status"], "below_clock_resolution")
        self.assertEqual(result["raw_detail_records"], 4)
        self.assertEqual(result["indexed_detail_records"], 4)
        self.assertEqual(result["raw_decimal_sum"], "0.10")
        self.assertEqual(result["indexed_decimal_sum"], "0.10")

    def test_repeated_content_benchmark_also_reports_unknown_rate_below_clock_resolution(self):
        spec = importlib.util.spec_from_file_location("repeated_source_benchmark", SCRIPT.with_name("benchmark_sources.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary, patch.object(module.time, "perf_counter_ns", return_value=12345):
            result = module.benchmark(Path(temporary) / "measure", 4, 2, 2)
        self.assertTrue(result["passed"])
        self.assertIsNone(result["index_files_per_second"])
        self.assertEqual(result["index_elapsed_nanoseconds"], 0)
        self.assertEqual(result["index_timing_status"], "below_clock_resolution")
        self.assertEqual(result["raw_detail_records"], 8)
        self.assertEqual(result["indexed_detail_records"], 8)
        self.assertEqual(result["raw_decimal_sum"], "0.12")
        self.assertEqual(result["indexed_decimal_sum"], "0.12")

    def test_cold_measurement_rejects_reused_cache_and_warm_rejects_empty_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            folder, _ = benchmark.generate_corpus(workspace, 1, 2, reserve_bytes=0)
            cache = workspace / "cache"
            with self.assertRaisesRegex(ValueError, "existing cache"):
                benchmark.measure_phase(folder, cache, 1, 2, phase="warm")
            benchmark.measure_phase(folder, cache, 1, 2, phase="cold")
            with self.assertRaisesRegex(ValueError, "empty cache"):
                benchmark.measure_phase(folder, cache, 1, 2, phase="cold")

    def test_changed_physical_population_fails_independent_oracle(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            folder, _ = benchmark.generate_corpus(workspace, 2, 2, reserve_bytes=0)
            # A different valid workbook is still indexable, but it no longer
            # contains this path's expected distinct transactions.
            benchmark._source_path(folder, 1).write_bytes(benchmark.workbook_bytes(20, 2))
            with self.assertRaisesRegex(AssertionError, "synthetic transaction population"):
                benchmark.measure_phase(folder, workspace / "cache", 2, 2, phase="cold")

    def test_preflight_executes_only_pilot_and_reports_projection_as_estimate(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = benchmark.storage_preflight(Path(temporary), 1_000_000, 2, pilot_files=2, reserve_bytes=0)
            self.assertTrue(result["pilot_passed"])
            self.assertEqual(result["pilot_files"], 2)
            self.assertEqual(result["requested_files"], 1_000_000)
            self.assertGreater(result["estimated_workload_bytes"], result["pilot_cache_footprint"]["logical_bytes"])
            self.assertIn("not a performance or memory guarantee", result["estimate_scope"])
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_storage_stop_cannot_be_reused_as_completed_corpus(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            with self.assertRaisesRegex(OSError, "free-storage reserve"):
                benchmark.generate_corpus(workspace, 3, 2, reserve_bytes=2**100)
            marker = json.loads((workspace / "unique-workbook-corpus.json").read_text())
            self.assertFalse(marker["generation_complete"])
            with self.assertRaisesRegex(ValueError, "incomplete"):
                benchmark.generate_corpus(workspace, 3, 2, reuse=True, reserve_bytes=0)

    def test_existing_unowned_workspace_and_invalid_dimensions_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            protected = workspace / "existing-user-file.txt"
            protected.write_text("Keep this file")
            with self.assertRaisesRegex(ValueError, "empty workspace"):
                benchmark.generate_corpus(workspace, 2, 2, reserve_bytes=0)
            self.assertEqual(protected.read_text(), "Keep this file")
        for value in (0, -1, True):
            with self.assertRaises(ValueError):
                benchmark.workbook_bytes(0, value)
        with self.assertRaisesRegex(ValueError, "worksheet row limit"):
            benchmark.workbook_bytes(0, 1_048_576)


if __name__ == "__main__":
    unittest.main()
