"""Full authored audit measurement must prove publication and population coverage."""

import copy
import importlib.util
import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark_audit_scale.py"
SPEC = importlib.util.spec_from_file_location("audit_scale_benchmark", SCRIPT)
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)
from benchmark_unique_workbooks import generate_corpus, workbook_bytes


@contextmanager
def observed_connections():
    connections = []

    def connect(*args, **kwargs):
        connection = sqlite3.connect(*args, **kwargs)
        connections.append(connection)
        return connection

    module = SimpleNamespace(connect=connect, Row=sqlite3.Row, IntegrityError=sqlite3.IntegrityError)
    try:
        with patch.object(benchmark, "sqlite3", module):
            yield connections
    finally:
        for connection in connections:
            connection.close()


class AuditScaleBenchmark(unittest.TestCase):
    def assert_connections_closed(self, connections):
        self.assertTrue(connections)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    def test_application_publishes_all_exact_outputs_and_receipts_reject_omitted_population(self):
        with tempfile.TemporaryDirectory() as temporary, observed_connections() as connections:
            root = Path(temporary)
            corpus = root / "corpus"
            generate_corpus(corpus, 4, 3, reserve_bytes=0)
            result = benchmark.benchmark(corpus, root / "audit", task_timeout=60, run_timeout=120)
            self.assert_connections_closed(connections)
            self.assertTrue(result["passed"])
            self.assertFalse(result["workload"]["model_planning"])
            self.assertEqual(result["workload"]["physical_unique_xlsx_files"], 4)
            self.assertEqual(result["workload"]["detail_records"], 12)
            checked = result["pipeline_verification"]
            self.assertEqual(checked["verified_tasks"], 3)
            self.assertEqual(checked["complete_population_receipts"], 2)
            self.assertEqual(checked["verified_publications"], 1)
            self.assertEqual(checked["saved_workbook"], {
                "count": "12", "sum": "0.78", "mean": "0.065", "preserved_formula": "B3/B2", "passed": True})
            self.assertTrue(all(attempt == 1 for attempt in checked["persisted_attempts"].values()))
            with closing(sqlite3.connect(root / "audit" / "application-data" / "audit.db")) as db:
                receipt = json.loads(db.execute("SELECT receipt FROM audit_tasks WHERE task_id=?",
                                                (benchmark.SUM_TASK,)).fetchone()[0])
            evidence = copy.deepcopy(receipt["result"]["evidence"])
            # Keep the published total and every count untouched: a repeated
            # selected row concealing an omitted row must still fail the oracle.
            evidence["selected_rows"][1] = evidence["selected_rows"][0]
            with self.assertRaisesRegex(AssertionError, "repeats an original selected record"):
                benchmark.verify_population_evidence(evidence, result["independent_source_oracle"]["manifest"], 4, 3)
            self.assert_connections_closed(connections)
            forged = root / "altered.xlsx"
            with zipfile.ZipFile(result["reports"][0]) as original, zipfile.ZipFile(forged, "w") as destination:
                for entry in original.infolist():
                    payload = original.read(entry.filename)
                    if entry.filename == "xl/worksheets/sheet1.xml":
                        document = ET.fromstring(payload)
                        cell = next(cell for cell in document.iter(f"{{{benchmark.NS}}}c") if cell.get("r") == "B3")
                        cell.find(f"{{{benchmark.NS}}}v").text = "0.79"
                        payload = ET.tostring(document)
                    destination.writestr(entry, payload)
            with self.assertRaisesRegex(AssertionError, "Published B3 differs"):
                benchmark.verify_saved_report(forged, result["independent_source_oracle"])

    def test_independent_source_oracle_rejects_changed_unique_workbook(self):
        with tempfile.TemporaryDirectory() as temporary, observed_connections() as connections:
            root = Path(temporary)
            source, _ = generate_corpus(root / "corpus", 2, 2, reserve_bytes=0)
            benchmark._source_path(source, 1).write_bytes(workbook_bytes(100, 2))
            with self.assertRaisesRegex(AssertionError, "synthetic transaction population"):
                benchmark.source_oracle(source, 2, 2, root / "oracle.sqlite")
            self.assert_connections_closed(connections)

    def test_independent_source_oracle_rejects_missing_and_unrequested_physical_files(self):
        for defect in ("missing", "extra"):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temporary, \
                    observed_connections() as connections:
                root = Path(temporary)
                source, _ = generate_corpus(root / "corpus", 2, 2, reserve_bytes=0)
                if defect == "missing":
                    benchmark._source_path(source, 1).unlink()
                else:
                    (source / "unrequested.xlsx").write_bytes(workbook_bytes(100, 2))
                with self.assertRaises(AssertionError):
                    benchmark.source_oracle(source, 2, 2, root / "oracle.sqlite")
                self.assert_connections_closed(connections)

    def test_application_and_event_stream_are_closed_when_setup_or_start_fails(self):
        for phase in ("construct", "configure", "start"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                corpus = root / "corpus"
                generate_corpus(corpus, 1, 1, reserve_bytes=0)
                application = Mock()
                application.store.get.return_value = {}
                constructor = Mock(return_value=application)
                failure = RuntimeError("Intentional application failure")
                if phase == "construct":
                    constructor.side_effect = failure
                elif phase == "configure":
                    application.store.save.side_effect = failure
                else:
                    application.start.side_effect = failure
                streams = []
                original_open = Path.open

                def observe_open(path, *args, **kwargs):
                    stream = original_open(path, *args, **kwargs)
                    if path.name == "application-events.jsonl":
                        streams.append(stream)
                    return stream

                try:
                    with patch.object(benchmark, "Application", constructor), \
                            patch.object(Path, "open", observe_open), \
                            self.assertRaisesRegex(RuntimeError, "Intentional application failure"):
                        benchmark.benchmark(corpus, root / "audit")
                    self.assertEqual(len(streams), 1)
                    self.assertTrue(streams[0].closed)
                    if phase == "construct":
                        application.shutdown.assert_not_called()
                    else:
                        application.shutdown.assert_called_once_with()
                finally:
                    for stream in streams:
                        stream.close()

    def test_existing_evidence_and_unfinished_corpus_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            corpus = root / "corpus"
            generate_corpus(corpus, 2, 2, reserve_bytes=0)
            audit = root / "audit"
            audit.mkdir()
            evidence = audit / "previous-receipt.json"
            evidence.write_text("Keep prior receipt")
            with self.assertRaisesRegex(ValueError, "empty audit workspace"):
                benchmark.benchmark(corpus, audit)
            self.assertEqual(evidence.read_text(), "Keep prior receipt")
            marker = corpus / "unique-workbook-corpus.json"
            value = json.loads(marker.read_text())
            value["generation_complete"] = False
            marker.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "completed"):
                benchmark.benchmark(corpus, root / "new-audit")
            self.assertFalse((root / "new-audit").exists())


if __name__ == "__main__":
    unittest.main()
