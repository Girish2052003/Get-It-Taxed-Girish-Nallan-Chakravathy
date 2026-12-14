"""Public synthetic receipt, privacy and opt-in contracts for GIT-472 and GIT-520."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from getittaxed import __version__
from getittaxed.service import Application


class DiagnosticBundleTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)
        self.run = "d" * 32
        self.private = "Synthetic-Private-Do-Not-Export"
        self.path = self.root / "runs" / self.run / "run.json"
        self.path.parent.mkdir(parents=True)
        self.record = dict(run_id=self.run, engine_version=__version__, status="partial",
                           created_at="2026-03-01T12:00:00+00:00", template_path=str(self.path),
                           settings={"api_key": self.private}, progress={"message": self.private},
                           issues=[{"category": "missing", "reason": self.private},
                                   {"category": "missing", "evidence": {"record": self.private}},
                                   {"category": self.private}])
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        (self.path.parent / "failure.txt").write_text(self.private, encoding="utf-8")

    def export(self, filename="support.zip"):
        dest = self.root / filename
        result = self.app.dispatch("diagnostics.export", {"output_path": str(dest)})
        self.assertEqual(result, {"output_path": str(dest.resolve())})
        with zipfile.ZipFile(dest) as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertEqual(bundle.namelist(), ["diagnostics.json"])
            body = bundle.read("diagnostics.json").decode()
            self.assertNotIn(self.private, body)
            self.assertNotIn(self.root.name, body)
            return json.loads(body)

    def seed_ledger(self):
        with self.app.ledger._transaction() as db:
            for i, kind in enumerate(("run.started", self.private, "attempt.failed")):
                self.app.ledger._event(db, self.run, self.private, self.private, kind, {"reason": self.private})
                key = (self.run, self.private, self.private, i + 1, self.private)
                db.execute("INSERT INTO audit_receipts VALUES(?,?,?,?,?)", key)
            db.execute("INSERT INTO audit_partial_receipts VALUES(?,?,?,?,?)", key)
            db.execute("INSERT INTO audit_publication_receipts VALUES(?,?,?,?)", (self.run, self.private, 1, self.private))

    def test_explicit_export_projects_safe_logs_categories_components_and_receipt_ids(self):
        self.seed_ledger()
        self.app.dispatch("history.list", {})
        self.assertFalse(list(self.root.rglob("*.zip")))
        before = self.app.ledger.path.read_bytes()
        doc = self.export()
        self.assertEqual(before, self.app.ledger.path.read_bytes())
        self.assertEqual(doc["runs"], [{k: self.record[k] for k in ("run_id", "engine_version", "status", "created_at")}])
        self.assertEqual(doc["components"]["engine"], __version__)
        self.assertEqual(doc["components"]["protocol"], 1)
        for key in ("sqlite", "python", "openpyxl"):
            self.assertRegex(doc["components"][key], r"^[0-9]+\.[0-9]+")
        self.assertEqual([(i["category"], i["count"]) for i in doc["error_categories"]], [("missing", 2), ("other", 1)])
        self.assertTrue(all(i["next_step"] for i in doc["error_categories"]))
        self.assertTrue(doc["ledger"]["available"])
        events = doc["ledger"]["events"]
        self.assertEqual([e["kind"] for e in events], ["run.started", "other", "attempt.failed"])
        self.assertTrue(all(set(e) == {"sequence", "kind", "created_at", "run_id"} for e in events))
        receipts = doc["ledger"]["receipts"]
        self.assertEqual({r["kind"] for r in receipts}, {"task", "partial", "publication"})
        self.assertEqual(len({r["id"] for r in receipts}), 5)
        for receipt in receipts:
            self.assertRegex(receipt["id"], r"^[0-9a-f]{64}$")
        primary_key = ["getittaxed.support.receipt.v1", "task", self.run, self.private, self.private, 3]
        digest = hashlib.sha256(json.dumps(primary_key, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(receipts[0]["id"], digest)

    def test_reproducible_snapshot_changes_with_ledger_and_reports_truncation(self):
        self.seed_ledger()
        with patch("getittaxed.diagnostics.LIMIT", 2):
            first = self.export()
            second = self.export("again.zip")
            with self.app.ledger._transaction() as db:
                self.app.ledger._event(db, self.run, self.private, self.private, "run.finished", {})
            changed = self.export("changed.zip")
        self.assertEqual(first["ledger"]["truncated"], ["events", "task"])
        self.assertEqual([event["sequence"] for event in first["ledger"]["events"]], [2, 3])
        self.assertEqual(first["snapshot_sha256"], second["snapshot_sha256"])
        self.assertNotEqual(first["snapshot_sha256"], changed["snapshot_sha256"])
        digest = first.pop("snapshot_sha256")
        del first["created_at"]
        self.assertEqual(digest, hashlib.sha256(json.dumps(first, sort_keys=True, separators=(",", ":")).encode()).hexdigest())

    def test_malformed_metadata_and_damaged_checkpoint_do_not_disclose_messages(self):
        self.record.update(engine_version=self.private, status=[self.private], created_at=self.private)
        self.record["issues"].append({"category": [self.private]})
        self.path.write_text(json.dumps(self.record), encoding="utf-8")
        other = self.path.parent.parent / ("e" * 32) / "run.json"
        other.parent.mkdir()
        other.write_text(self.private, encoding="utf-8")
        with patch("getittaxed.diagnostics.metadata.version", return_value=self.private), \
                patch("getittaxed.diagnostics._read_ledger", side_effect=OSError(self.private)):
            doc = self.export()
        self.assertFalse(doc["ledger"]["available"])
        self.assertEqual(doc["runs"][0]["status"], "unknown")
        self.assertIsNone(doc["runs"][0]["created_at"])
        self.assertIsNone(doc["runs"][0]["engine_version"])
        self.assertTrue({"checkpoint_unreadable", "ledger_unavailable"} <= {r["category"] for r in doc["error_categories"]})
        self.assertEqual(other.read_text(encoding="utf-8"), self.private)

    def test_explicit_export_cannot_replace_an_existing_file(self):
        self.export("out/bundle.zip")
        original = (self.root / "out" / "bundle.zip").read_bytes()
        with self.assertRaisesRegex(ValueError, "new diagnostic filename"):
            self.export("out/bundle.zip")
        self.assertEqual(original, (self.root / "out" / "bundle.zip").read_bytes())
