"""Exercise the native upgrade gate's real memory operations with generated data.

These are fixture/readability tests. Actual old/new private runtimes and signed
activation are exercised separately in the published-upgrade workflow.
"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook

from getittaxed import sources
from getittaxed.audit_memory import MemoryStore

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import upgrade_memory_fixture as fixture


class UpgradeMemoryFixtureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "state"
        self.run = self.data / "runs" / "synthetic-history-fixture"
        self.run.mkdir(parents=True)
        source = self.root / "SOURCE"
        source.mkdir()
        (source / "records.csv").write_text("Company,Amount\nSynthetic Linden Trading,31.21\n", encoding="utf-8")
        template, report = self.root / "master.xlsx", self.root / "report.xlsx"
        book = Workbook()
        book.active.title = "Prior review"
        book.active["A1"] = "Use current Amount records and the current requirement"
        book.active["B2"] = 0
        book.active["C2"] = "=B2*11"
        book.save(template)
        book.active["B2"] = 31.21
        book.save(report)
        book.close()
        self.record = {"status": "verified", "run_id": self.run.name,
                       "template_path": str(template), "snapshot_path": str(template),
                       "source_path": str(source), "reports": [str(report)]}
        (self.run / "plan.json").write_text(json.dumps({"scope": {"company": "Synthetic Linden Trading"}}), encoding="utf-8")
        inventory = sources.index_sources(source, self.run / "evidence")
        (self.run / "source-inventory.json").write_text(json.dumps(inventory), encoding="utf-8")

    def memory_files(self):
        return {p.relative_to(self.data / "memory").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.data / "memory").rglob("*") if p.is_file()}

    def test_existing_history_is_retrieved_without_mutating_approved_examples_or_artifacts(self):
        history = fixture.seed_history(self.data, self.record)
        before = self.memory_files()
        observed = fixture.observe_history(self.data, history)
        self.assertEqual(self.memory_files(), before)
        self.assertGreaterEqual(len(observed["entries"]), 3)
        self.assertEqual(len(observed["artifacts"]), 3)
        self.assertTrue(observed["company_isolation"])
        self.assertFalse(observed["financial_acceptance_claimed"])
        self.assertTrue(any(h["pattern"].get("kind") == "historical_template_pattern" for h in observed["hints"]))

    def test_new_report_only_learning_preserves_old_method_and_reopens_without_inventing_context(self):
        history = fixture.seed_history(self.data, self.record)
        old = fixture.observe_history(self.data, history)
        report_only = fixture.seed_report_only(self.data, history)
        new = fixture.observe_report_only(self.data, report_only)
        before = self.memory_files()
        MemoryStore(self.data)
        self.assertEqual(fixture.observe_history(self.data, history), old)
        self.assertEqual(fixture.observe_report_only(self.data, report_only), new)
        self.assertEqual(self.memory_files(), before)
        self.assertTrue(new["hints"])
        self.assertTrue(all(h["historical_context"] == {"template": "not_provided", "source": "not_provided"}
                            for h in new["hints"]))

    def test_memory_receipt_rejects_changed_artifacts_and_lost_approved_methods(self):
        history = fixture.seed_history(self.data, self.record)
        memory = MemoryStore(self.data)
        artifact = memory.get(history["id"])["provenance"]["artifacts"][0]
        path = memory.artifact_path(artifact["sha256"])
        original = path.read_bytes()
        path.write_bytes(b"altered retained workbook")
        with self.assertRaisesRegex(AssertionError, "artifact differs"):
            fixture.observe_history(self.data, history)
        path.write_bytes(original)
        memory.invalidate(history["id"])
        with self.assertRaisesRegex(AssertionError, "trust or lifecycle"):
            fixture.observe_history(self.data, history)


if __name__ == "__main__":
    unittest.main()
