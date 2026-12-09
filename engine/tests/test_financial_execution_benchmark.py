"""The synthetic benchmark must traverse saved financial execution, not just index."""

import copy
import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_financial_execution.py"
SPEC = importlib.util.spec_from_file_location("financial_execution_benchmark", SCRIPT)
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


class FinancialExecutionBenchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.result = benchmark.execute_case(cls.root / "executed", 3, 3, reserve_bytes=0,
                                            timeout_seconds=30, task_timeout_seconds=15)
        cls.run_id = Path(cls.result["raw_run_record"]).parent.name

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_real_application_publishes_all_aggregates_and_the_verified_dependency(self):
        result = self.result
        self.assertTrue(result["passed"])
        self.assertIn("imported independently authored plan", result["measurement"])
        self.assertEqual(result["model_requests"], 0)
        self.assertEqual(result["verified_tasks"], 3)
        self.assertEqual(result["dependent_formula_tasks"], 1)
        self.assertEqual(result["published_reports"], 1)
        self.assertEqual(result["workload"]["distinct_semantic_contents"], 3)
        self.assertEqual(result["independent_source_accounting"]["raw_detail_records"], 9)
        self.assertEqual(result["independent_source_accounting"]["distinct_source_hashes"], 3)
        self.assertEqual(result["financial_values"], {
            "B2": {"expected": "9", "saved": "9"},
            "B3": {"expected": "0.45", "saved": "0.45"},
            "B4": {"expected": "0.05", "saved": "0.05"},
        })
        for population in result["populations"].values():
                self.assertEqual(population, {"source_workbooks": 3, "selected_records": 9,
                    "every_physical_detail_row_selected_once": True, "excluded_records": 0,
                    "explicitly_excluded_heading_rows": 3})
        self.assertGreater(result["application_seconds"], 0)
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_complete_row_identity_oracle_rejects_a_duplicate_even_when_totals_are_unchanged(self):
        workspace = self.root / "executed"
        directory = workspace / "application" / "runs" / self.run_id
        record = json.loads((directory / "run.json").read_text())
        inventory = json.loads((directory / "source-inventory.json").read_text())
        path = next(Path(record["output_dir"]).glob("*-accountability.json"))
        result = json.loads(path.read_text())["tasks"]["results"][f"{benchmark.SHEET}!B2"]
        forged = copy.deepcopy(result["evidence"])
        forged["selected_rows"][-1] = forged["selected_rows"][0]
        tables = {table["id"]: table for table in inventory["tables"]}
        with self.assertRaisesRegex(AssertionError, "duplicates a source record"):
            benchmark._check_population(forged, tables, 3, 3)

    def test_saved_numeric_tampering_is_rejected_despite_verified_application_status(self):
        workspace = self.root / "executed"
        directory = workspace / "application" / "runs" / self.run_id
        record = json.loads((directory / "run.json").read_text())
        report = Path(record["reports"][0])
        original = report.read_bytes()
        try:
            with zipfile.ZipFile(report) as package:
                parts = [(item, package.read(item.filename)) for item in package.infolist()]
            with zipfile.ZipFile(report, "w") as package:
                for item, payload in parts:
                    if item.filename == "xl/worksheets/sheet1.xml":
                        root = ET.fromstring(payload)
                        for cell in root.iter(f"{{{benchmark.corpus.NS}}}c"):
                            if cell.get("r") == "B3":
                                cell.find(f"{{{benchmark.corpus.NS}}}v").text = "123456"
                        payload = ET.tostring(root)
                    package.writestr(item, payload)
            with self.assertRaisesRegex(AssertionError, "Saved financial report values differ"):
                benchmark.verify_execution(workspace, 3, 3, self.run_id)
        finally:
            report.write_bytes(original)

    def test_full_execution_preflight_is_explicitly_a_pilot_and_leaves_no_large_corpus(self):
        with tempfile.TemporaryDirectory() as directory:
            result = benchmark.storage_preflight(Path(directory), 10000, 2, pilot_files=2,
                                                  reserve_bytes=0, timeout_seconds=30, task_timeout_seconds=15)
            self.assertTrue(result["pilot_passed"])
            self.assertEqual(result["pilot_files"], 2)
            self.assertEqual(result["requested_files"], 10000)
            self.assertGreater(result["estimated_full_workload_bytes"], result["pilot_workspace_footprint"]["logical_bytes"])
            self.assertIn("not a memory/performance guarantee", result["estimate_scope"])
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_existing_unowned_workspace_is_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            protected = Path(directory) / "user-file.txt"
            protected.write_text("Preserve this content")
            with self.assertRaisesRegex(ValueError, "new empty workspace"):
                benchmark.execute_case(Path(directory), 3, reserve_bytes=0)
            self.assertEqual(protected.read_text(), "Preserve this content")


if __name__ == "__main__":
    unittest.main()
