"""Saved-run removal is local, scoped, atomic and independent of exported files."""
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from getittaxed import audit_history
from getittaxed.config import atomic_json
from getittaxed.service import Application


class SavedAuditHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)
        self.first, self.second = "a" * 32, "b" * 32
        self.originals = [self.root / name for name in ("master.xlsx", "activity.csv", "report.xlsx", "register.csv")]
        for path in self.originals:
            path.write_bytes(b"synthetic")
        for run in (self.first, self.second):
            folder = self.app._run_path(run)
            atomic_json(folder / "run.json", {
                "run_id": run, "status": "waiting", "created_at": "2026-01-02T03:04:05+00:00",
                "template_path": str(self.originals[0]), "source_path": str(self.root / "incoming"),
                "settings": {}, "reports": [str(self.originals[2])], "output_dir": str(self.root / "reports")})
            atomic_json(folder / "plan.json", {"private": True})
            atomic_json(folder / "acceptance" / ("c" * 32 + ".json"), {"comparison": "synthetic"})
            ledger = self.app.ledger
            ledger.begin(run, "branch", "fixture", {"task": "logical"})
            for _ in range(2):
                attempt = ledger.claim(run, "branch", "logical", 4)
                ledger.complete_attempt(run, "branch", "logical", attempt, category="failed", evidence={"row": 1})
            attempt = ledger.claim_publication(run, "branch")
            ledger.complete_publication(run, "branch", attempt, receipt={"fixture": True})
        self.clear = {"run_ids": [self.second, self.first], "confirmed": True}
        self.single = {"run_id": self.first, "confirmed": True}

    def restart(self):
        self.app.shutdown()
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)

    def history(self):
        return {run["run_id"] for run in self.app.dispatch("history.list", {})["runs"]}

    def assert_removed(self, run):
        self.assertNotIn(run, self.history())
        with self.assertRaises(FileNotFoundError):
            self.app.dispatch("run.details", {"run_id": run})
        with self.assertRaises(FileNotFoundError):
            self.app.dispatch("audit.resume", {"run_id": run})
        with self.app.ledger._connection() as db:
            for table in ("audit_tasks", "audit_branches", "audit_events", "audit_last_failure_evidence",
                          "audit_receipts", "audit_partial_receipts", "audit_receipt_chunks", "audit_revocation_permits",
                          "audit_publication", "audit_publication_receipts", "audit_history_removals"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table + " WHERE run=?", (run,)).fetchone()[0], 0, table)

    def test_selected_then_all_preserves_other_attempts_files_and_settings_across_restart(self):
        private = self.app._run_path(self.first)
        unrelated = private / "personal-notes.txt"
        unrelated.write_bytes(b"keep")
        memory = self.app.memory.db_path.read_bytes()
        settings = self.app.store.get()
        before = self.app.ledger.events(self.second)
        self.assertEqual(self.app.dispatch("history.delete", self.single), {"deleted": 1, "cleanup_pending": 0})
        self.restart()
        self.assertEqual(self.history(), {self.second})
        self.assert_removed(self.first)
        self.assertEqual([path.name for path in private.iterdir()], [unrelated.name])
        self.assertEqual(self.app.ledger.events(self.second), before)
        self.assertEqual(self.app.ledger.states(self.second, "branch")["task"]["attempts"], 2)
        with self.app.ledger._connection() as db:
            for table in ("audit_events", "audit_publication_receipts"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("DELETE FROM " + table + " WHERE run=?", (self.second,))
        self.assertEqual(self.app.dispatch("history.clear", {**self.clear, "run_ids": [self.second]})["deleted"], 1)
        self.restart()
        self.assert_removed(self.second)
        self.assertFalse(self.app._run_path(self.second).exists())
        self.assertEqual(self.app.store.get(), settings)
        self.assertEqual(self.app.memory.db_path.read_bytes(), memory)
        self.assertEqual(unrelated.read_bytes(), b"keep")
        for path in self.originals:
            self.assertEqual(path.read_bytes(), b"synthetic")

    def test_confirmation_identity_freshness_and_idle_guards(self):
        for params in ({"run_id": self.first}, {**self.single, "confirmed": 1}, {**self.single, "confirmed": "true"},
                       {**self.single, "run_id": "../runs"}, {**self.single, "run_id": "c" * 32},
                       {**self.single, "delete_outputs": True}):
            with self.assertRaises(ValueError):
                self.app.dispatch("history.delete", params)
        for ids in ([], self.first, [self.first], [self.first, self.first], [None, self.first], [self.first, "e" * 32]):
            with self.assertRaises(ValueError):
                self.app.dispatch("history.clear", {**self.clear, "run_ids": ids})
        for field, value in (("active", {self.second: object()}), ("workspace_cancel", object()),
                             ("intelligence_busy", True), ("reconfiguring", self.second),
                             ("supervisor_failures", {self.first: "check ownership"})):
            with patch.object(self.app, field, value), self.assertRaises(ValueError):
                self.app.dispatch("history.delete", self.single)
        self.app._update(self.second, status="running")
        with self.assertRaises(ValueError):
            self.app.dispatch("history.clear", self.clear)
        self.assertEqual(self.history(), {self.first, self.second})

    def test_batch_rollback_on_ledger_failure_and_interrupted_checkpoint_rename(self):
        with self.app.ledger._connection() as db:
            db.execute("""CREATE TRIGGER refusal BEFORE DELETE ON audit_tasks
                          BEGIN SELECT RAISE(ABORT,'synthetic failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic failure"):
            self.app.dispatch("history.clear", self.clear)
        self.assertEqual(self.history(), {self.first, self.second})
        for run in self.history():
            self.assertTrue(self.app.ledger.events(run))
            self.assertEqual(self.app.ledger.publication_state(run, "branch")["attempts"], 1)
            self.assertTrue((self.app._run_path(run) / "plan.json").is_file())
        # Simulate process death halfway through a batch, before the ledger commit.
        batch, _ = audit_history._prepare(self.app, self.history(), True)
        live, staged = audit_history._paths(self.app, self.first, batch)
        live.rename(staged)
        self.restart()
        self.assertEqual(self.history(), {self.first, self.second})
        self.assertTrue(live.exists())
        self.assertFalse(staged.exists())
        self.assertEqual(self.app.ledger.states(self.first, "branch")["task"]["attempts"], 2)

    def test_committed_cleanup_is_retried_without_reappearing_or_resetting_attempts(self):
        with patch.object(audit_history, "_tidy", side_effect=PermissionError("fixture lock")):
            result = self.app.dispatch("history.clear", self.clear)
        self.assertEqual(result, {"deleted": 2, "cleanup_pending": 2})
        self.assertEqual(self.history(), set())
        self.restart()
        for run in (self.first, self.second):
            self.assert_removed(run)
            self.assertFalse(self.app._run_path(run).exists())

    def test_checkpoint_mismatch_redirect_and_nested_output_do_not_remove_files(self):
        folder = self.app._run_path(self.first)
        self.app._update(self.first, output_dir=str(folder / "reports"))
        with self.assertRaisesRegex(ValueError, "input or output"):
            self.app.dispatch("history.delete", self.single)
        atomic_json(folder / "run.json", {**self.app.record(self.first), "run_id": self.second, "output_dir": str(self.root / "reports")})
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.app.dispatch("history.delete", self.single)
        external = self.root / "external"
        folder.rename(external)
        try:
            folder.symlink_to(external, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable on this host")
        with self.assertRaises(ValueError):
            self.app.dispatch("history.clear", self.clear)
        self.assertTrue((external / "run.json").exists())
        self.assertTrue(self.app.ledger.events(self.first))

    def test_offline_demo_removes_private_snapshots_and_preserves_every_report_byte(self):
        run = self.app.dispatch("demo.start", {})["run_id"]
        until = time.monotonic() + 120
        while run in self.app.active and time.monotonic() < until:
            time.sleep(.025)
        record = self.app.record(run)
        self.assertEqual(record["status"], "verified", record.get("issues"))
        reports = {path: path.read_bytes() for path in Path(record["output_dir"]).iterdir() if path.is_file()}
        self.assertTrue(reports)
        self.assertTrue(self.app.ledger.events(run))
        result = self.app.dispatch("history.delete", {"run_id": run, "confirmed": True})
        self.assertEqual(result, {"deleted": 1, "cleanup_pending": 0})
        self.assert_removed(run)
        self.assertFalse(self.app._run_path(run).exists())
        self.assertEqual(reports, {path: path.read_bytes() for path in reports})
        self.assertTrue(Path(record["template_path"]).is_file())
        self.assertTrue(Path(record["source_path"]).is_dir())
