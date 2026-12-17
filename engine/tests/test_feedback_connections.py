"""Synthetic audit feedback batches retain no permissions or transactions."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.intelligence.integration import _feedback_batch
from getittaxed.intelligence.service import IntelligenceService
from getittaxed.intelligence.store import LearningStore


class FeedbackConnections(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = IntelligenceService(self.root)
        self.addCleanup(self.service.close)
        self.store = self.service.store

    def assert_closed(self, handle):
        with self.assertRaises(sqlite3.ProgrammingError):
            handle.execute("SELECT 1")

    @staticmethod
    def requests(count):
        return [("online_prediction", {"rows": index + 1}, index % 2,
                 {"company": "Synthetic", "branch": "North", "run_id": "sample",
                  "feedback_id": f"entry-{index}", "evidence_ids": ["run:sample"]})
                for index in range(count)]

    def test_batch_reuses_one_connection_and_keeps_each_receipt(self):
        requested = self.requests(24)
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as opening:
            results = _feedback_batch(self.service, requested, defer_training=True)
        self.assertEqual(["recorded"] * len(requested), [result["status"] for result in results])
        self.assertEqual(1, sum(Path(call.args[0]) == self.store.path for call in opening.call_args_list))
        with self.store.db() as db:
            self.assertEqual(len(requested), db.execute("SELECT COUNT(*) FROM feedback_receipts").fetchone()[0])
        repeated = _feedback_batch(self.service, requested, defer_training=True)
        self.assertTrue(all(result["status"] == "already_recorded" for result in repeated))
        self.assert_closed(db)

    def test_nested_reads_cannot_observe_or_commit_uncommitted_writes(self):
        with self.store.feedback_connections():
            with self.assertRaisesRegex(RuntimeError, "abort label"):
                with self.store.db() as outer:
                    with self.store.db() as first_read:
                        self.assertIsNot(outer, first_read)
                    outer.execute("INSERT INTO meta VALUES('pending', 'true')")
                    with self.store.db() as inner:
                        self.assertIsNot(outer, inner)
                        self.assertIsNone(inner.execute("SELECT value FROM meta WHERE key='pending'").fetchone())
                    self.assertTrue(outer.in_transaction)
                    raise RuntimeError("abort label")
            self.assert_closed(outer)
            with self.store.db() as after:
                self.assertFalse(after.in_transaction)
                self.assertIsNone(after.execute("SELECT value FROM meta WHERE key='pending'").fetchone())
                after.execute("INSERT INTO meta VALUES('committed', 'true')")
        self.assert_closed(after)
        with self.store.db() as final:
            self.assertEqual("true", final.execute("SELECT value FROM meta WHERE key='committed'").fetchone()[0])

    def test_nested_batch_failure_closes_its_handle_and_restores_outer_owner(self):
        with self.assertRaisesRegex(RuntimeError, "abort batch"):
            with self.store.feedback_connections():
                with self.store.db() as first:
                    self.assertFalse(first.in_transaction)
                with self.assertRaisesRegex(ValueError, "nested failure"):
                    with self.store.feedback_connections():
                        with self.store.db() as nested:
                            self.assertIsNot(first, nested)
                        raise ValueError("nested failure")
                self.assert_closed(nested)
                with self.store.db() as restored:
                    self.assertIs(first, restored)
                raise RuntimeError("abort batch")
        self.assert_closed(first)
        with self.store.db() as ordinary:
            ordinary.execute("SELECT 1")
        self.assert_closed(ordinary)

    def test_other_threads_and_store_instances_cannot_borrow_a_batch_handle(self):
        other = LearningStore(self.root / "other-user")
        with self.store.feedback_connections():
            with self.store.db() as first:
                first.execute("INSERT INTO meta VALUES('private', 'true')")
            with other.db() as independent:
                self.assertIsNone(independent.execute("SELECT value FROM meta WHERE key='private'").fetchone())
            self.assert_closed(independent)

            def read_in_thread():
                with self.store.feedback_connections():
                    with self.store.db() as worker:
                        self.assertIsNot(first, worker)
                        worker.execute("SELECT 1")
                self.assert_closed(worker)

            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(read_in_thread).result(timeout=10)
            with self.store.db() as restored:
                self.assertIs(first, restored)
        self.assert_closed(first)

    def test_batch_rereads_privacy_and_namespace_on_every_label(self):
        external = LearningStore(self.root)
        feedback = self.service.record_feedback
        calls = []

        def observe(*args, **kwargs):
            result = feedback(*args, **kwargs)
            calls.append(result)
            if len(calls) == 1:
                external.configure({"auto_learn": False})
            elif len(calls) == 2:
                external.configure({"auto_learn": True, "organization_id": "other", "user_id": "different"})
            return result

        with patch.object(self.service, "record_feedback", side_effect=observe):
            results = _feedback_batch(self.service, self.requests(3), defer_training=True)
        self.assertEqual(["recorded", "disabled", "recorded"], [item["status"] for item in results])
        with self.store.db() as db:
            records = [json.loads(row[0]) for row in db.execute(
                "SELECT scopes.payload FROM feedback JOIN scopes ON feedback.scope=scopes.id ORDER BY feedback.seq")]
        self.assertEqual([("local", "local", "north"), ("other", "different", "north")],
                         [(row["organization_id"], row["user_id"], row["branch"]) for row in records])


if __name__ == "__main__":
    unittest.main()
