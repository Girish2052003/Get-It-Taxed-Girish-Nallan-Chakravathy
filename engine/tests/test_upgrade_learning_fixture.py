"""Real local learning and exact schema checks; signed binary transitions run in CI."""
from contextlib import closing
import copy
import importlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.audit_memory import MemoryStore

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
fixture = importlib.import_module("upgrade_learning_fixture")


class UpgradeLearningFixtureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def legacy_memory(self):
        memory = MemoryStore(self.root)
        memory.dispatch("memory.add_mapping", {"company": "Synthetic Upgrade Company", "mapping_kind": "field",
                                              "logical": "Quantity", "physical": "Units"})
        path = self.root / "memory/memory.sqlite3"
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("DROP TABLE memory_entry_owners")
            database.execute("DROP TABLE memory_intelligence_revocations")
            # An unknown old record shape and binary value must be retained,
            # even though the current application never interprets this table.
            database.execute('CREATE TABLE "legacy extension"(id INTEGER, payload BLOB, quantity REAL, unknown TEXT)')
            database.executemany('INSERT INTO "legacy extension" VALUES(?,?,?,?)',
                                 [(1, b"\x00\xff", 1.25, None), (1, b"\x00\xff", 1.25, None)])
        (self.root / "memory/retained-artifact.bin").write_bytes(b"synthetic historical artifact")
        return fixture.memory_snapshot(self.root), fixture.file_fingerprints(self.root / "memory")

    def test_actual_empty_additive_schema_preserves_every_legacy_column_row_and_artifact(self):
        before, files = self.legacy_memory()
        MemoryStore(self.root)
        result = fixture.verify_memory_transition(before, fixture.memory_snapshot(self.root), files,
                                                   fixture.file_fingerprints(self.root / "memory"))
        self.assertTrue(result["legacy_rows_and_schema_unchanged"])
        self.assertTrue(result["retained_artifact_bytes_unchanged"])
        self.assertEqual(len(result["added_schema_objects"]), 5)
        self.assertEqual(before["tables"]["legacy extension"]["rows"], 2)

    def test_additive_migration_cannot_rewrite_unknown_old_payloads_or_columns(self):
        before, files = self.legacy_memory()
        MemoryStore(self.root)
        with closing(sqlite3.connect(self.root / "memory/memory.sqlite3")) as database, database:
            database.execute('UPDATE "legacy extension" SET payload=? WHERE rowid=1', (b"changed",))
        with self.assertRaisesRegex(AssertionError, "columns or rows"):
            fixture.verify_memory_transition(before, fixture.memory_snapshot(self.root), files,
                                               fixture.file_fingerprints(self.root / "memory"))

    def test_migration_rejects_undocumented_objects_or_seeded_owner_rows(self):
        before, files = self.legacy_memory()
        MemoryStore(self.root)
        after = fixture.memory_snapshot(self.root)
        altered = copy.deepcopy(after)
        altered["objects"]["unexpected"] = {"type": "table", "table": "unexpected", "sql": "CREATE TABLE unexpected(id)"}
        with self.assertRaisesRegex(AssertionError, "undocumented"):
            fixture.verify_memory_transition(before, altered, files, fixture.file_fingerprints(self.root / "memory"))
        with closing(sqlite3.connect(self.root / "memory/memory.sqlite3")) as database, database:
            database.execute("INSERT INTO memory_entry_owners VALUES('synthetic','foreign','foreign')")
        with self.assertRaisesRegex(AssertionError, "inserted an owner"):
            fixture.verify_memory_transition(before, fixture.memory_snapshot(self.root), files,
                                               fixture.file_fingerprints(self.root / "memory"))

    def test_migration_cannot_hide_an_artifact_change(self):
        before, files = self.legacy_memory()
        MemoryStore(self.root)
        (self.root / "memory/retained-artifact.bin").write_bytes(b"changed")
        with self.assertRaisesRegex(AssertionError, "retained artifacts"):
            fixture.verify_memory_transition(before, fixture.memory_snapshot(self.root), files,
                                               fixture.file_fingerprints(self.root / "memory"))

    def test_memory_snapshot_closes_read_connection_after_success_or_corrupt_database(self):
        MemoryStore(self.root)
        connect = sqlite3.connect
        connections = []
        def retained_connection(*args, **kwargs):
            connection = connect(*args, **kwargs)
            # Keep a reference so garbage collection cannot hide a leaked
            # handle on platforms that permit deleting an open database.
            connections.append(connection)
            return connection
        try:
            with patch.object(fixture.sqlite3, "connect", side_effect=retained_connection):
                self.assertIn("memory_entries", fixture.memory_snapshot(self.root)["tables"])
                (self.root / "memory/memory.sqlite3").write_bytes(b"not a SQLite database")
                with self.assertRaises(sqlite3.DatabaseError):
                    fixture.memory_snapshot(self.root)
            self.assertEqual(len(connections), 2)
            for connection in connections:
                with self.assertRaises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")
        finally:
            for connection in connections:
                connection.close()

    def test_real_evaluated_model_and_preferences_are_reusable_after_service_restart(self):
        before = fixture.seed_learning(self.root)
        retained_files = fixture.file_fingerprints(self.root / "intelligence")
        self.assertIn("learning.sqlite3", retained_files)
        self.assertEqual(before["feedback"], 64)
        self.assertEqual(before["models"], 1)
        self.assertTrue(before["actual_model_prediction"])
        self.assertFalse(before["financial_acceptance_claimed"])
        self.assertEqual(before["ranking"], ["helpful", "unhelpful"])
        self.assertEqual(fixture.observe_learning(self.root), before)
        # The persisted model is JSON with recorded evaluation and disjoint
        # training/holdout feedback. A receipt cannot substitute for fitting.
        with closing(sqlite3.connect(self.root / "intelligence/learning.sqlite3")) as database, database:
            payload = json.loads(database.execute("SELECT payload FROM models").fetchone()[0])
        self.assertIsInstance(payload["state"], dict)
        self.assertEqual(payload["metrics"]["evaluation"]["version"], 2)
        self.assertFalse(set(payload["training_ids"]) & set(payload["holdout_ids"]))
        self.assertGreater(payload["training_count"], 0)
        self.assertGreater(payload["holdout_count"], 0)

    def test_post_upgrade_cohort_creates_new_learning_without_changing_retained_model(self):
        prior = fixture.seed_learning(self.root)
        database_path = self.root / "intelligence/learning.sqlite3"
        with closing(sqlite3.connect(database_path)) as database, database:
            prior_feedback = database.execute("SELECT * FROM feedback WHERE scope=? ORDER BY id",
                                              (prior["scope"]["key"],)).fetchall()

        company = fixture.LEARNING_COMPANY + " After Upgrade"
        added = fixture.seed_learning(self.root, company=company)
        self.assertNotEqual(prior["scope"]["key"], added["scope"]["key"])
        for observation in (prior, added):
            self.assertEqual(observation["feedback"], 64)
            self.assertEqual(observation["models"], 1)
            self.assertTrue(observation["actual_model_prediction"])
            self.assertFalse(observation["financial_acceptance_claimed"])
            self.assertEqual(observation["ranking"], ["helpful", "unhelpful"])
        self.assertEqual(fixture.observe_learning(self.root), prior)
        self.assertEqual(fixture.observe_learning(self.root, company=company), added)

        with closing(sqlite3.connect(database_path)) as database, database:
            self.assertEqual(database.execute("SELECT * FROM feedback WHERE scope=? ORDER BY id",
                                              (prior["scope"]["key"],)).fetchall(), prior_feedback)
            cohorts = [set(row[0] for row in database.execute("SELECT id FROM feedback WHERE scope=?", (scope,)))
                       for scope in (prior["scope"]["key"], added["scope"]["key"])]
            self.assertEqual([len(rows) for rows in cohorts], [64, 64])
            self.assertFalse(cohorts[0] & cohorts[1])
            self.assertEqual(database.execute("SELECT COUNT(*) FROM feedback").fetchone()[0], 128)
            self.assertEqual(database.execute("SELECT COUNT(*) FROM models").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
