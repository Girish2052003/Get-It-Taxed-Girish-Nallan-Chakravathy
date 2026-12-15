"""Transactional attempt accounting and immutable verified receipts."""
import hashlib
import io
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .contracts import canonical, valid_checks, valid_result, valid_partial_result, valid_partial_checks


class LedgerError(RuntimeError):
    pass


def _store_task_receipt(db, run, branch, logical, attempt, wire):
    """Keep the original JSON inline unless it could exhaust SQLite's row budget."""
    # SQLite limits both each field and the whole record, including metadata.
    # A Unicode character may occupy four UTF-8 bytes. Reserve half the limit
    # for the other columns and keep individual chunk bindings small.
    chars = max(1, db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) // 8)
    if len(wire) <= chars:
        return wire
    stride = min(chars, 1024 * 1024)
    digest = hashlib.sha256()
    count = 0
    for offset in range(0, len(wire), stride):
        content = wire[offset:offset + stride]
        digest.update(content.encode("utf-8"))
        db.execute("INSERT INTO audit_receipt_chunks VALUES(?,?,?,?,?,?)",
                   (run, branch, logical, attempt, count, content))
        count += 1
    return canonical({"chunked_receipt_v1": {"attempt": attempt, "count": count, "sha256": digest.hexdigest()}})


def task_receipt(db, row):
    """Resolve and verify a task's original canonical JSON, including retained attempts."""
    wire = row["receipt"]
    if not wire or not wire.startswith('{"chunked_receipt_v1":'):
        return wire
    manifest = json.loads(wire)["chunked_receipt_v1"]
    attempt = manifest["attempt"]
    if (type(attempt) is not int or not 1 <= attempt <= row["attempts"]
            or (row["state"] in {"verified", "partial"} and attempt != row["attempts"])):
        raise LedgerError("Task receipt belongs to a different attempt")
    digest = hashlib.sha256()
    result = io.StringIO()
    count = 0
    for ordinal, content in db.execute("""SELECT ordinal,content FROM audit_receipt_chunks
            WHERE run=? AND branch=? AND logical=? AND attempt=? ORDER BY ordinal""",
            (row["run"], row["branch"], row["logical"], attempt)):
        if ordinal != count or not isinstance(content, str) or not content:
            raise LedgerError("Task receipt chunks are incomplete")
        digest.update(content.encode("utf-8"))
        result.write(content)
        count += 1
    if not count or count != manifest["count"] or digest.hexdigest() != manifest["sha256"]:
        raise LedgerError("Task receipt chunks failed integrity checks")
    return result.getvalue()


class Ledger:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS audit_history_removals(
                    run TEXT PRIMARY KEY, batch TEXT NOT NULL, sha256 TEXT NOT NULL,
                    committed INTEGER NOT NULL DEFAULT 0 CHECK(committed IN (0,1)));
                CREATE TABLE IF NOT EXISTS audit_branches(
                    run TEXT, branch TEXT, fingerprint TEXT NOT NULL, status TEXT NOT NULL,
                    PRIMARY KEY(run, branch));
                CREATE TABLE IF NOT EXISTS audit_tasks(
                    run TEXT, branch TEXT, logical TEXT, task_id TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 4),
                    state TEXT NOT NULL DEFAULT 'pending', category TEXT, reason TEXT,
                    receipt TEXT, PRIMARY KEY(run, branch, logical));
                CREATE TABLE IF NOT EXISTS audit_last_failure_evidence(
                    run TEXT, branch TEXT, logical TEXT, attempt INTEGER NOT NULL,
                    evidence TEXT NOT NULL, PRIMARY KEY(run, branch, logical));
                CREATE TABLE IF NOT EXISTS audit_events(
                    seq INTEGER PRIMARY KEY, ts REAL NOT NULL, run TEXT NOT NULL,
                    branch TEXT NOT NULL, task_id TEXT, kind TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS audit_events_run ON audit_events(run,branch,seq);
                CREATE TRIGGER IF NOT EXISTS immutable_audit_event
                    BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT,'audit event history is immutable'); END;
                DROP TRIGGER IF EXISTS permanent_audit_event;
                CREATE TRIGGER permanent_audit_event
                    BEFORE DELETE ON audit_events WHEN NOT EXISTS (
                        SELECT 1 FROM audit_history_removals WHERE run=OLD.run AND committed=1)
                    BEGIN SELECT RAISE(ABORT,'audit event history is immutable'); END;
                CREATE TABLE IF NOT EXISTS audit_receipts(
                    run TEXT, branch TEXT, logical TEXT, attempt INTEGER,
                    receipt TEXT NOT NULL, PRIMARY KEY(run,branch,logical,attempt));
                CREATE TABLE IF NOT EXISTS audit_partial_receipts(
                    run TEXT, branch TEXT, logical TEXT, attempt INTEGER,
                    receipt TEXT NOT NULL, PRIMARY KEY(run,branch,logical,attempt));
                CREATE TABLE IF NOT EXISTS audit_receipt_chunks(
                    run TEXT NOT NULL, branch TEXT NOT NULL, logical TEXT NOT NULL,
                    attempt INTEGER NOT NULL, ordinal INTEGER NOT NULL, content TEXT NOT NULL,
                    PRIMARY KEY(run,branch,logical,attempt,ordinal));
                CREATE TRIGGER IF NOT EXISTS append_running_receipt_chunk
                    BEFORE INSERT ON audit_receipt_chunks WHEN NOT EXISTS (
                       SELECT 1 FROM audit_tasks WHERE run=NEW.run AND branch=NEW.branch
                       AND logical=NEW.logical AND attempts=NEW.attempt AND state='running')
                    BEGIN SELECT RAISE(ABORT,'receipt attempt is not running'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_receipt_chunk
                    BEFORE UPDATE ON audit_receipt_chunks BEGIN SELECT RAISE(ABORT,'receipt chunk is immutable'); END;
                DROP TRIGGER IF EXISTS permanent_receipt_chunk;
                CREATE TRIGGER permanent_receipt_chunk
                    BEFORE DELETE ON audit_receipt_chunks WHEN NOT EXISTS (
                        SELECT 1 FROM audit_history_removals WHERE run=OLD.run AND committed=1)
                    BEGIN SELECT RAISE(ABORT,'receipt chunk is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_partial_receipt_history
                    BEFORE UPDATE ON audit_partial_receipts BEGIN SELECT RAISE(ABORT,'partial receipt history is immutable'); END;
                DROP TRIGGER IF EXISTS permanent_partial_receipt_history;
                CREATE TRIGGER permanent_partial_receipt_history
                    BEFORE DELETE ON audit_partial_receipts WHEN NOT EXISTS (
                        SELECT 1 FROM audit_history_removals WHERE run=OLD.run AND committed=1)
                    BEGIN SELECT RAISE(ABORT,'partial receipt history is immutable'); END;
                CREATE TABLE IF NOT EXISTS audit_revocation_permits(
                    run TEXT, branch TEXT, logical TEXT, attempt INTEGER,
                    PRIMARY KEY(run,branch,logical,attempt));
                CREATE TABLE IF NOT EXISTS audit_publication(
                    run TEXT, branch TEXT, attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 4),
                    state TEXT NOT NULL, reason TEXT, receipt TEXT, PRIMARY KEY(run,branch));
                CREATE TABLE IF NOT EXISTS audit_publication_receipts(
                    run TEXT, branch TEXT, attempt INTEGER, receipt TEXT NOT NULL, PRIMARY KEY(run,branch,attempt));
                CREATE TRIGGER IF NOT EXISTS immutable_publication_history
                    BEFORE UPDATE ON audit_publication_receipts BEGIN SELECT RAISE(ABORT,'publication history is immutable'); END;
                DROP TRIGGER IF EXISTS permanent_publication_history;
                CREATE TRIGGER permanent_publication_history
                    BEFORE DELETE ON audit_publication_receipts WHEN NOT EXISTS (
                        SELECT 1 FROM audit_history_removals WHERE run=OLD.run AND committed=1)
                    BEGIN SELECT RAISE(ABORT,'publication history is immutable'); END;
                INSERT OR IGNORE INTO audit_receipts
                    SELECT run,branch,logical,attempts,receipt FROM audit_tasks WHERE state='verified';
                DROP TRIGGER IF EXISTS immutable_verified_receipt;
                CREATE TRIGGER immutable_verified_receipt
                    BEFORE UPDATE ON audit_tasks WHEN OLD.state IN ('verified','partial') AND NOT (
                        NEW.state = 'failed' AND NEW.receipt = OLD.receipt AND NEW.attempts = OLD.attempts
                        AND EXISTS(SELECT 1 FROM audit_revocation_permits p WHERE p.run=OLD.run
                            AND p.branch=OLD.branch AND p.logical=OLD.logical AND p.attempt=OLD.attempts))
                    BEGIN SELECT RAISE(ABORT,'verified receipt is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_receipt_history
                    BEFORE UPDATE ON audit_receipts BEGIN SELECT RAISE(ABORT,'receipt history is immutable'); END;
                DROP TRIGGER IF EXISTS permanent_receipt_history;
                CREATE TRIGGER permanent_receipt_history
                    BEFORE DELETE ON audit_receipts WHEN NOT EXISTS (
                        SELECT 1 FROM audit_history_removals WHERE run=OLD.run AND committed=1)
                    BEGIN SELECT RAISE(ABORT,'receipt history is immutable'); END;
                COMMIT;
            """)

    def commit_history_removal(self, batch):
        """One irreversible boundary for a batch of already staged checkpoints.

        No writer can see a delete permit for a retained audit. Existing databases
        acquire the same run-scoped guards in the atomic schema upgrade above.
        """
        with self._transaction() as db:
            if not db.execute("UPDATE audit_history_removals SET committed=1 WHERE batch=? AND committed=0",
                              (batch,)).rowcount:
                raise LedgerError("This audit history removal was not prepared.")
            for table in ("audit_receipt_chunks", "audit_receipts", "audit_partial_receipts",
                          "audit_publication_receipts", "audit_publication", "audit_last_failure_evidence",
                          "audit_revocation_permits", "audit_tasks", "audit_events", "audit_branches"):
                db.execute("DELETE FROM " + table +
                           " WHERE run IN (SELECT run FROM audit_history_removals WHERE batch=? AND committed=1)",
                           (batch,))

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _transaction(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    @contextmanager
    def owner(self, run, branch):
        """An OS lock released even on parent death. Never unlink the lock inode."""
        token = hashlib.sha256(canonical([run, branch]).encode()).hexdigest()
        directory = self.path.parent / (self.path.name + ".locks")
        directory.mkdir(exist_ok=True)
        with (directory / token).open("a+b") as lock:
            if os.name == "nt":
                import msvcrt
                lock.seek(0, 2)
                if lock.tell() == 0:
                    lock.write(b"0")
                    lock.flush()
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise LedgerError("This audit branch already has a scheduler") from exc
            else:
                import fcntl
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise LedgerError("This audit branch already has a scheduler") from exc
            yield

    @staticmethod
    def _event(db, run, branch, task_id, kind, data):
        db.execute("INSERT INTO audit_events(ts,run,branch,task_id,kind,data) VALUES(?,?,?,?,?,?)",
                   (time.time(), run, branch, task_id, kind, canonical(data)))

    def begin(self, run, branch, signature, tasks):
        with self._transaction() as db:
            existing = db.execute("SELECT fingerprint FROM audit_branches WHERE run=? AND branch=?", (run, branch)).fetchone()
            if existing and existing["fingerprint"] != signature:
                raise LedgerError("Audit inputs changed. A new run ID is required.")
            if not existing:
                db.execute("INSERT INTO audit_branches VALUES(?,?,?,'running')", (run, branch, signature))
                db.executemany("INSERT INTO audit_tasks(run,branch,logical,task_id) VALUES(?,?,?,?)",
                               [(run, branch, logical, task_id) for task_id, logical in tasks.items()])
            else:
                db.execute("UPDATE audit_branches SET status='running' WHERE run=? AND branch=?", (run, branch))
                abandoned = db.execute("SELECT task_id,attempts FROM audit_tasks WHERE run=? AND branch=? AND state='running'",
                                       (run, branch)).fetchall()
                for row in abandoned:
                    self._event(db, run, branch, row["task_id"], "attempt.interrupted", {"attempt": row["attempts"]})
                db.execute("""UPDATE audit_tasks SET state='failed',category='interrupted',reason='Previous scheduler stopped during attempt'
                              WHERE run=? AND branch=? AND state='running'""", (run, branch))
            self._event(db, run, branch, None, "run.resumed" if existing else "run.started", {"fingerprint": signature})

    def states(self, run, branch):
        with self._connection() as db:
            rows = db.execute("""SELECT t.*, f.attempt AS evidence_attempt, f.evidence AS failure_evidence
                                 FROM audit_tasks t LEFT JOIN audit_last_failure_evidence f USING(run,branch,logical)
                                 WHERE t.run=? AND t.branch=?""", (run, branch))
            return {r["task_id"]: {**dict(r), "receipt": task_receipt(db, r)} for r in rows}

    def claim(self, run, branch, logical, limit):
        with self._transaction() as db:
            resumed = db.execute("""UPDATE audit_tasks SET state='running'
                                    WHERE run=? AND branch=? AND logical=? AND state='waiting'
                                    AND attempts BETWEEN 1 AND ? RETURNING task_id,attempts""",
                                 (run, branch, logical, min(limit, 4))).fetchone()
            if resumed is not None:
                self._event(db, run, branch, resumed["task_id"], "attempt.resumed", {"attempt": resumed["attempts"]})
                return resumed["attempts"]
            row = db.execute("""UPDATE audit_tasks SET state='running',attempts=attempts+1
                                WHERE run=? AND branch=? AND logical=? AND attempts<? AND state IN ('pending','failed')
                                RETURNING task_id,attempts""", (run, branch, logical, min(limit, 4))).fetchone()
            if row is None:
                raise LedgerError("Attempt cannot be claimed")
            self._event(db, run, branch, row["task_id"], "attempt.started", {"attempt": row["attempts"]})
            return row["attempts"]

    def pause_attempt(self, run, branch, logical, attempt, *, category, reason):
        """Retain an incomplete attempt and its previous semantic failure.

        This does not refund any attempt or model reservation. The same attempt
        number can resume after the run can reserve and complete its request.
        """
        if category not in {"model_budget_exhausted", "model_output_capacity", "model_response_incomplete"}:
            raise LedgerError("Only an explicit model budget, capacity, or incomplete-response condition can pause an attempt")
        with self._transaction() as db:
            row = db.execute("""UPDATE audit_tasks SET state='waiting'
                                WHERE run=? AND branch=? AND logical=? AND attempts=? AND state='running'
                                RETURNING task_id""", (run, branch, logical, attempt)).fetchone()
            if row is None:
                raise LedgerError("Attempt is not active")
            self._event(db, run, branch, row["task_id"], "attempt.waiting",
                        {"attempt": attempt, "category": category, "reason": reason})

    def complete_attempt(self, run, branch, logical, attempt, *, result=None, verification=None, category="", reason="", evidence=None):
        passed = isinstance(verification, dict) and verification.get("passed") is True
        partial = passed and valid_partial_result(result)
        if passed and (not valid_checks(verification) or (not valid_result(result) and not partial)
                       or (partial and not valid_partial_checks(verification))):
            raise LedgerError("Invalid verification receipt")
        if partial:
            category, reason = "partial_output", result["reason"]
        receipt = canonical({"result": result, "verification": verification}) if passed else None
        with self._transaction() as db:
            if passed:
                receipt = _store_task_receipt(db, run, branch, logical, attempt, receipt)
            row = db.execute("""UPDATE audit_tasks SET state=?,category=?,reason=?,receipt=?
                    WHERE run=? AND branch=? AND logical=? AND attempts=? AND state='running' RETURNING task_id""",
                    ("partial" if partial else "verified" if passed else "failed", category, reason, receipt, run, branch, logical, attempt)).fetchone()
            if row is None:
                raise LedgerError("Attempt is not active")
            data = {"attempt": attempt, "category": category, "reason": reason}
            if not passed and isinstance(evidence, dict) and evidence:
                db.execute("""INSERT INTO audit_last_failure_evidence VALUES(?,?,?,?,?)
                              ON CONFLICT(run,branch,logical) DO UPDATE SET
                              attempt=excluded.attempt,evidence=excluded.evidence""",
                           (run, branch, logical, attempt, canonical(evidence)))
                data["evidence"] = evidence
            self._event(db, run, branch, row[0], "attempt.partial" if partial else "attempt.verified" if passed else "attempt.failed", data)
            if passed:
                table = "audit_partial_receipts" if partial else "audit_receipts"
                db.execute("INSERT INTO " + table + " VALUES(?,?,?,?,?)", (run, branch, logical, attempt, receipt))
                self._event(db, run, branch, row[0], "evidence.partial" if partial else "evidence.verified",
                            {"attempt": attempt, "evidence_sha256": hashlib.sha256(canonical(result["evidence"]).encode()).hexdigest(),
                             "checks": verification["checks"]})

    def reject_publication(self, run, branch, failures):
        """Revoke acceptance, never rewrite evidence or reset a logical budget.

        The final gate supplies task-specific failures, including descendants.
        Old signed-off receipts remain in immutable history for investigation.
        """
        changed = []
        with self._transaction() as db:
            for failure in failures:
                row = db.execute("SELECT * FROM audit_tasks WHERE run=? AND branch=? AND task_id=? AND state IN ('verified','partial')",
                                 (run, branch, failure["task_id"])).fetchone()
                if row is None:
                    continue
                key = (run, branch, row["logical"], row["attempts"])
                db.execute("INSERT INTO audit_revocation_permits VALUES(?,?,?,?)", key)
                db.execute("UPDATE audit_tasks SET state='failed',category=?,reason=? WHERE run=? AND branch=? AND logical=?",
                           (failure["category"], failure["reason"], run, branch, row["logical"]))
                db.execute("DELETE FROM audit_revocation_permits WHERE run=? AND branch=? AND logical=? AND attempt=?", key)
                self._event(db, run, branch, row["task_id"], "acceptance.revoked", {**failure, "attempt": row["attempts"]})
                changed.append(row["task_id"])
        return changed

    def publication_state(self, run, branch):
        with self._connection() as db:
            row = db.execute("SELECT * FROM audit_publication WHERE run=? AND branch=?", (run, branch)).fetchone()
            return dict(row) if row else {"attempts": 0, "state": "pending"}

    def claim_publication(self, run, branch, limit=4):
        with self._transaction() as db:
            db.execute("INSERT OR IGNORE INTO audit_publication(run,branch,state) VALUES(?,?,'pending')", (run,branch))
            row = db.execute("UPDATE audit_publication SET attempts=attempts+1,state='running' WHERE run=? AND branch=? AND attempts<? AND state!='verified' RETURNING attempts",
                             (run, branch, min(4,limit))).fetchone()
            if row is None:
                raise LedgerError("Publication attempt budget is exhausted or already verified.")
            self._event(db,run,branch,None,"publication.started",{"attempt":row[0]})
            return row[0]

    def reopen_publication(self, run, branch, content_sha256):
        """New verified output content may be published, without resetting budget."""
        with self._transaction() as db:
            db.execute("UPDATE audit_publication SET state='pending' WHERE run=? AND branch=? AND state='verified'", (run,branch))
            self._event(db,run,branch,None,"publication.revised",{"content_sha256":content_sha256})

    def complete_publication(self, run, branch, attempt, *, receipt=None, reason=None):
        with self._transaction() as db:
            row = db.execute("UPDATE audit_publication SET state=?,reason=?,receipt=? WHERE run=? AND branch=? AND attempts=? AND state='running' RETURNING attempts",
                             ("verified" if receipt else "failed", reason, canonical(receipt) if receipt else None,run,branch,attempt)).fetchone()
            if row is None:
                raise LedgerError("Publication attempt is not active.")
            if receipt:
                db.execute("INSERT INTO audit_publication_receipts VALUES(?,?,?,?)",(run,branch,attempt,canonical(receipt)))
            self._event(db,run,branch,None,"publication.verified" if receipt else "publication.failed",{"attempt":attempt,"reason":reason})

    def finish(self, run, branch, status, issues):
        with self._transaction() as db:
            for issue in issues:
                self._event(db, run, branch, issue["task_id"], "task.unresolved", issue)
            db.execute("UPDATE audit_branches SET status=? WHERE run=? AND branch=?", (status, run, branch))
            self._event(db, run, branch, None, "run.finished", {"status": status, "unresolved": len(issues)})

    def events(self, run_id, branch_key=None):
        sql = "SELECT * FROM audit_events WHERE run=?"
        args = [run_id]
        if branch_key is not None:
            sql += " AND branch=?"
            args.append(branch_key)
        with self._connection() as db:
            return [{**dict(row), "data": json.loads(row["data"])} for row in db.execute(sql + " ORDER BY seq", args)]
