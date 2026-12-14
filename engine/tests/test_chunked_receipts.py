"""Large task receipts remain complete even under a small SQLite row limit."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from getittaxed.contracts import canonical
from getittaxed.ledger import Ledger, LedgerError


class LimitedLedger(Ledger):
    @contextmanager
    def _connection(self):
        with super()._connection() as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 16384)
            yield db


class ChunkedReceipts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "audit.db"
        self.ledger = LimitedLedger(self.path)
        self.ledger.begin("run", "branch", "signature", {"count": "logical"})
        self.result = {"status": "computed", "value": "2",
                       "writes": [{"sheet": "Summary", "cell": "A1", "kind": "value", "value": "2"}],
                       "evidence": {"rows": [[i, "சான்று📘"] for i in range(1000)]}}
        self.checks = {"passed": True, "checks": [{"name": "source", "passed": True}]}

    def store(self):
        attempt = self.ledger.claim("run", "branch", "logical", 4)
        self.ledger.complete_attempt("run", "branch", "logical", attempt,
                                     result=self.result, verification=self.checks)
        return canonical({"result": self.result, "verification": self.checks})

    def test_round_trip_historical_and_repaired_receipts_are_distinct_and_immutable(self):
        wire = self.store()
        self.assertGreater(len(wire.encode()), 16384)
        state = Ledger(self.path).states("run", "branch")["count"]
        self.assertEqual((state["attempts"], state["state"], state["receipt"]), (1, "verified", wire))
        event = next(e for e in self.ledger.events("run") if e["kind"] == "evidence.verified")
        self.assertEqual(event["data"]["evidence_sha256"],
                         hashlib.sha256(canonical(self.result["evidence"]).encode()).hexdigest())
        with self.ledger._connection() as db:
            self.assertGreater(db.execute("SELECT COUNT(*) FROM audit_receipt_chunks").fetchone()[0], 1)
            for sql in ("UPDATE audit_receipt_chunks SET content='{}'",
                        "DELETE FROM audit_receipt_chunks",
                        "INSERT OR REPLACE INTO audit_receipt_chunks SELECT * FROM audit_receipt_chunks",
                        "INSERT INTO audit_receipt_chunks VALUES('run','branch','logical',1,999,'oops')"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
        self.ledger.reject_publication("run", "branch", [
            {"task_id": "count", "category": "contradictory", "reason": "Recheck"}])
        self.result["evidence"]["rows"].reverse()
        revised = self.store()
        self.assertNotEqual(wire, revised)
        self.assertEqual(revised, self.ledger.states("run", "branch")["count"]["receipt"])
        with self.ledger._connection() as db:
            for attempt, expected in enumerate((wire, revised), start=1):
                chunks = db.execute("SELECT content FROM audit_receipt_chunks WHERE attempt=? ORDER BY ordinal", (attempt,))
                self.assertEqual("".join(chunk[0] for chunk in chunks), expected)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit_receipts").fetchone()[0], 2)

    def test_corrupted_chunk_is_rejected_before_receipt_reuse(self):
        self.store()
        with self.ledger._connection() as db:
            db.execute("DROP TRIGGER immutable_receipt_chunk")
            db.execute("UPDATE audit_receipt_chunks SET content='{}' WHERE ordinal=0")
        with self.assertRaises(LedgerError):
            Ledger(self.path).states("run", "branch")

    def test_mid_write_failure_rolls_back_chunks_state_and_verification(self):
        self.ledger.claim("run", "branch", "logical", 4)
        with self.ledger._connection() as db:
            db.execute("""CREATE TRIGGER test_interrupt BEFORE INSERT ON audit_receipt_chunks
                          WHEN NEW.ordinal=1 BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "interrupted"):
            self.ledger.complete_attempt("run", "branch", "logical", 1, result=self.result, verification=self.checks)
        state = self.ledger.states("run", "branch")["count"]
        self.assertEqual((state["attempts"], state["state"], state["receipt"]), (1, "running", None))
        with self.ledger._connection() as db:
            for table in ("audit_receipt_chunks", "audit_receipts"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)
        self.assertFalse(any(e["kind"] == "attempt.verified" for e in self.ledger.events("run")))

    def test_small_receipts_retain_the_original_inline_wire(self):
        self.result["evidence"]["rows"] = [[1], [2]]
        expected = self.store()
        with self.ledger._connection() as db:
            self.assertEqual(db.execute("SELECT receipt FROM audit_receipts").fetchone()[0], expected)
        self.assertEqual(json.loads(Ledger(self.path).states("run", "branch")["count"]["receipt"])["result"], self.result)
