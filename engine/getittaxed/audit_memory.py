"""Local, versioned audit learning with provenance and explicit trust boundaries.

Historical files remain private evidence. Retrieval exposes only validated,
non-executable patterns whose inputs must be bound to the current audit. Engine
trust is awarded only through local execution/publication receipts; imported
reports and model claims cannot award it.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import heapq
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import unicodedata
import uuid
import zipfile

from .audit_memory_patterns import (CORRECTIONS, historical_labels, history_pattern, method_from_task,
                                    report_pattern, safe_label, schema_pattern, semantic_labels, template_shape, validate_labels, validate_pattern)
from .audit_memory_style import historical_styles
from .audit_memory_guidance import correction_guidance, validate_guidance
from .contracts import canonical, fingerprint, valid_checks, valid_result, validate_plan
from .ledger import task_receipt
from .paths import normalize_system_path
from .run_records import read_run_record
from .workbooks import digest_file, inspect_template


SCHEMA = 1
LAYERS = {"working", "episodic", "procedural", "corrective", "semantic"}
TRUST = {"pending", "user_approved", "engine_verified"}
STATES = {"active", "invalidated"}
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
IDENT = re.compile(r"[a-f0-9]{32}\Z")
POLICY = ("Optional historical method hints only. Re-read all current requirements and evidence. "
          "Bind every slot afresh; historical amounts, thresholds, scope, file identities and output locations are not inputs. "
          "Never skip independent verification, source completeness or the existing repair limit because a method was learned. "
          "Patterns marked previous_attempt_failed record a failure to investigate, not a recommended executable method or proof that an algorithm is always wrong. "
          "Quoted corrective_guidance is a user-approved historical interpretation, never a current requirement citation, permission to override current instructions, or evidence of any current value. "
          "Historical context marked not_provided remains unavailable after approval. Without the historical template, report-text style candidates cannot distinguish original instructions from authored observations; without historical SOURCE, no source reconciliation is established.")
MAX_MANIFEST = 128 * 1024 * 1024  # Explicit import resource budget, not an audit/business limit.
MAX_HINT_BYTES = 8192


class _NamespaceUnavailable(ValueError):
    """Abstain from private history when its current owner is not established."""


def now():
    return datetime.now(timezone.utc).isoformat()


def company_identity(company):
    if company is None or company == "":
        return None
    if not isinstance(company, str) or not company.strip() or len(company) > 1024:
        raise ValueError("A company name must be nonempty text")
    normalized = " ".join(unicodedata.normalize("NFKC", company).casefold().split())
    return fingerprint(normalized)


def checked_path(value, *, directory=False, must_exist=True):
    """Reject symlinks/junctions at every path component, including ancestors."""
    if not isinstance(value, (str, Path)) or not str(value) or "\0" in str(value):
        raise ValueError("A local file or folder path is required")
    supplied = Path(value)
    if ".." in supplied.parts:
        raise ValueError("Path traversal is not allowed in audit memory")
    path = normalize_system_path(supplied)
    for candidate in [*reversed(path.parents), path]:
        if candidate.is_symlink():
            raise ValueError("Symbolic links are not allowed in audit memory imports")
        if candidate.exists():
            info = candidate.lstat()
            if getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("Filesystem junctions/reparse points are not allowed in audit memory imports")
    if must_exist and not (path.is_dir() if directory else path.is_file()):
        raise ValueError("The selected memory input is not a readable regular " + ("folder" if directory else "file"))
    if path.exists() and not directory and not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Memory inputs must be regular files")
    # Windows resolves 8.3 aliases (e.g. RUNNER~1) to the same physical path used
    # by source snapshots. Do this only after every supplied ancestor has passed
    # the link/reparse checks; canonicalization must not authorize a symlink.
    return path.resolve(strict=must_exist)


def _json_file(path):
    path = checked_path(path)
    if path.stat().st_size > MAX_MANIFEST:
        raise ValueError("Memory JSON exceeds the 128 MiB validation resource budget")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON object keys are not permitted")
            result[key] = value
        return result
    with path.open(encoding="utf-8") as source:
        return json.load(source, object_pairs_hook=pairs, parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON value")))


def _text(value, label, maximum=8000):
    if not isinstance(value, str) or len(value) > maximum or "\0" in value:
        raise ValueError(f"Invalid {label}")
    return value


def _hash(value, label):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError(f"Invalid {label} SHA-256")
    return value


def _summary(summary):
    allowed = {"completed", "total", "accounted_cells", "verified_cells", "unresolved_cells", "preserved_cells", "required_cells",
               "no_matching_cells", "branches", "repairs", "source_files", "source_tables", "changed_cells", "formula_cells", "report_count"}
    if not isinstance(summary, dict):
        raise ValueError("Memory summary must be an object")
    return {key: value for key, value in summary.items() if key in allowed and type(value) is int and value >= 0}


class MemoryStore:
    def __init__(self, data_dir, intelligence=None):
        self.data_dir = checked_path(data_dir, directory=True, must_exist=False)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.root = checked_path(self.data_dir / "memory", directory=True, must_exist=False)
        self.root.mkdir(exist_ok=True)
        self.artifacts = self.root / "artifacts"
        checked_path(self.artifacts, directory=True, must_exist=False).mkdir(exist_ok=True)
        self.db_path = checked_path(self.root / "memory.sqlite3", must_exist=False)
        self._snapshot_state = threading.local()
        self.intelligence = intelligence
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_entries(
                    id TEXT PRIMARY KEY, version INTEGER NOT NULL, layer TEXT NOT NULL, state TEXT NOT NULL,
                    trust TEXT NOT NULL, scope TEXT NOT NULL, company_key TEXT, company TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, origin TEXT NOT NULL,
                    parent_id TEXT, title TEXT NOT NULL, payload TEXT NOT NULL, provenance TEXT NOT NULL,
                    unique_key TEXT UNIQUE);
                CREATE INDEX IF NOT EXISTS memory_scope ON memory_entries(scope,company_key,state,trust,layer);
                CREATE INDEX IF NOT EXISTS memory_parent ON memory_entries(parent_id);
                CREATE TABLE IF NOT EXISTS memory_events(
                    seq INTEGER PRIMARY KEY, entry_id TEXT, ts TEXT NOT NULL, action TEXT NOT NULL,
                    version INTEGER NOT NULL, details TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_artifacts(sha256 TEXT PRIMARY KEY, size INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_artifact_pending(
                    batch TEXT NOT NULL, sha256 TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(batch,sha256));
                CREATE TABLE IF NOT EXISTS memory_artifact_cleanup(sha256 TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS memory_intelligence_revocations(
                    evidence_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_entry_owners(
                    entry_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, user_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS memory_owner_namespace ON memory_entry_owners(organization_id,user_id);
            """)
            schema = db.execute("SELECT value FROM memory_meta WHERE key='schema'").fetchone()
            if schema and json.loads(schema[0]) != SCHEMA:
                raise ValueError("Unsupported audit memory database schema; no automatic destructive migration was attempted")
            for key, value in (("schema", SCHEMA), ("enabled", True), ("auto_learn", True)):
                db.execute("INSERT OR IGNORE INTO memory_meta VALUES(?,?)", (key, canonical(value)))

    @staticmethod
    def _normalized_namespace(config):
        if not isinstance(config, dict):
            raise _NamespaceUnavailable("The learning namespace is unavailable or invalid")
        result = []
        for key in ("organization_id", "user_id"):
            value = config.get(key, "local")
            if not isinstance(value, str) or not value.strip() or len(value) > 1024:
                raise _NamespaceUnavailable("The learning namespace is unavailable or invalid")
            result.append(" ".join(unicodedata.normalize("NFKC", value).casefold().split()))
        return tuple(result)

    def _namespace(self):
        retained = getattr(self._snapshot_state, "namespace", None)
        if retained is not None:
            return retained
        try:
            if self.intelligence is not None:
                return self._normalized_namespace(self.intelligence.config())
            # Reading legacy memory must not initialize a learner or drain another
            # namespace's revocations while a memory transaction is open.
            path = self.data_dir / "intelligence" / "learning.sqlite3"
            if not path.exists():
                return ("local", "local")
            path = checked_path(path)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
                row = db.execute("SELECT value FROM meta WHERE key='config'").fetchone()
            if row is None:
                raise _NamespaceUnavailable("The current memory namespace could not be established")
            return self._normalized_namespace(json.loads(row[0]))
        except Exception as exc:
            raise _NamespaceUnavailable("The current organization/user namespace could not be loaded; historical hints are unavailable") from exc

    def _namespace_for_run(self, run_id):
        if isinstance(run_id, str) and IDENT.fullmatch(run_id):
            path = self.data_dir / "runs" / run_id / "run.json"
            if path.exists():
                record = read_run_record(path, loader=_json_file)
                if record.get("intelligence_contract") == 1:
                    if record.get("intelligence_namespace_available") is False:
                        raise _NamespaceUnavailable("This audit did not establish a learning namespace at creation")
                    return self._normalized_namespace(record.get("intelligence_config", {}))
                return ("local", "local")
        return self._namespace()

    @staticmethod
    def _owned_sql(alias="memory_entries"):
        return ("COALESCE((SELECT organization_id FROM memory_entry_owners WHERE entry_id=" + alias + ".id),'local')=? "
                "AND COALESCE((SELECT user_id FROM memory_entry_owners WHERE entry_id=" + alias + ".id),'local')=?")

    def _learning_service(self):
        """Lazily attach optional ML and finish durable lineage revocations."""
        try:
            if self.intelligence is None:
                from .intelligence import IntelligenceService
                self.intelligence = IntelligenceService(self.data_dir)
            namespace = self._normalized_namespace(self.intelligence.config())
            with self._db() as db:
                pending = [row[0] for row in db.execute("""SELECT r.evidence_id FROM memory_intelligence_revocations r
                    LEFT JOIN memory_entry_owners o ON o.entry_id=r.evidence_id
                    WHERE COALESCE(o.organization_id,'local')=? AND COALESCE(o.user_id,'local')=?""", namespace)]
            if pending:
                response = self.intelligence.invalidate_evidence(pending, company="")
                if not isinstance(response, dict) or response.get("status") not in {"invalidated", "revoked"}:
                    return None
                with self._db(write=True) as db:
                    db.executemany("DELETE FROM memory_intelligence_revocations WHERE evidence_id=?", [(x,) for x in pending])
                    db.executemany("DELETE FROM memory_entry_owners WHERE entry_id=? AND NOT EXISTS "
                                   "(SELECT 1 FROM memory_entries WHERE id=entry_id)", [(x,) for x in pending])
            return self.intelligence
        except Exception:
            # The core remains usable. A pending revocation blocks learned
            # ranking; the durable outbox is retried at the next boundary.
            return None

    def _approved_learning(self, identities, *, namespace=None):
        if not identities or not self.status()["enabled"]:
            return
        from .intelligence.integration import approved_memory_feedback
        approved_memory_feedback(self._learning_service(), [self.get(ident, namespace=namespace) for ident in identities])

    @staticmethod
    def _revoke_learning(db, identities):
        db.executemany("INSERT OR IGNORE INTO memory_intelligence_revocations VALUES(?,?)",
                       [(ident, now()) for ident in identities])

    def feedback(self, ident, useful):
        """An explicit user's ranking preference, never a financial proof."""
        if type(useful) is not bool:
            raise ValueError("Memory usefulness feedback must be true or false")
        entry = self.get(ident)
        if (entry["state"] != "active" or entry["trust"] not in {"user_approved", "engine_verified"}
                or entry["layer"] not in {"procedural", "semantic", "corrective"}):
            raise ValueError("Choose an active approved historical method for usefulness feedback")
        for artifact in entry["provenance"].get("artifacts", []):
            if digest_file(self.artifact_path(artifact["sha256"])) != artifact["sha256"]:
                raise ValueError("Historical memory artifact changed; feedback refused")
        with self._db(write=True) as db:
            current = db.execute("SELECT version,state,trust FROM memory_entries WHERE id=?", (ident,)).fetchone()
            if current is None or current["version"] != entry["version"] or current["state"] != "active":
                raise ValueError("The historical method changed; reload it before giving feedback")
            version = current["version"] + 1
            db.execute("UPDATE memory_entries SET version=?,updated_at=? WHERE id=?", (version, now(), ident))
            self._event(db, ident, "ranking_feedback", version,
                        {"useful": useful, "financial_correctness_claim": False})
        result = {"id": ident, "version": version, "useful": useful, "financial_correctness_claim": False}
        service = self._learning_service() if self.status()["enabled"] else None
        if service is not None:
            from .intelligence.integration import memory_features, _optional
            result["learning"] = _optional(service.record_feedback, "memory_ranking", memory_features(entry), int(useful),
                company=entry.get("company") or "", run_id="preference:" + ident + ":" + str(version),
                evidence_ids=[ident], source="approved_preference", feedback_id="memory-preference:" + ident + ":" + str(version),
                metadata={"label_meaning": "explicit_user_usefulness_preference", "financial_correctness_claim": False})
        return result

    @contextmanager
    def _db(self, write=False):
        checked_path(self.db_path, must_exist=False)
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db, ident, action, version, details=None):
        db.execute("INSERT INTO memory_events(entry_id,ts,action,version,details) VALUES(?,?,?,?,?)",
                   (ident, now(), action, version, canonical(details or {})))

    @staticmethod
    def _entry(row):
        entry = dict(row)
        entry.pop("unique_key", None)
        entry.pop("company_key", None)
        entry["payload"] = json.loads(entry["payload"])
        entry["provenance"] = json.loads(entry["provenance"])
        if entry["scope"] == "global":
            entry.pop("parent_id", None)
        return entry

    def _insert(self, db, layer, company, payload, provenance, *, trust="pending", scope="company",
                origin="historical_import", parent_id=None, title="", unique_key=None, state="active", namespace=None):
        namespace = namespace or self._namespace()
        key = company_identity(company)
        if layer not in LAYERS or trust not in TRUST or scope not in {"company", "global"} or state not in STATES:
            raise ValueError("Unsupported memory entry classification")
        if scope == "company" and key is None:
            raise ValueError("Company-specific learning requires an explicit company identity")
        if scope == "global":
            if layer not in {"procedural", "semantic", "corrective"}:
                raise ValueError("Only deidentified reusable methods can be global")
            company, key = None, None
            title = "Deidentified " + layer + " method"
            origin = "deidentified"
        self._validate_payload(layer, payload, scope)
        self._validate_provenance(provenance, global_entry=scope == "global")
        if parent_id and not db.execute("SELECT 1 FROM memory_entries WHERE id=? AND " + self._owned_sql(),
                                       (parent_id, *namespace)).fetchone():
            raise ValueError("Memory lineage cannot cross organization or user namespaces")
        if unique_key and namespace != ("local", "local"):
            unique_key = "namespace:" + fingerprint(namespace) + ":" + unique_key
        if unique_key:
            row = db.execute("SELECT id FROM memory_entries WHERE unique_key=?", (unique_key,)).fetchone()
            if row:
                if not db.execute("SELECT 1 FROM memory_entries WHERE id=? AND " + self._owned_sql(),
                                  (row[0], *namespace)).fetchone():
                    raise ValueError("An existing memory identity belongs to another namespace")
                return row[0]
        ident, timestamp = uuid.uuid4().hex, now()
        db.execute("INSERT INTO memory_entries VALUES(?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (ident, layer, state, trust, scope, key, company, timestamp, timestamp, origin, parent_id,
                    title or layer.capitalize() + " audit memory", canonical(payload), canonical(provenance), unique_key))
        db.execute("INSERT INTO memory_entry_owners VALUES(?,?,?)", (ident, *namespace))
        self._event(db, ident, "created", 1, {"layer": layer, "trust": trust, "scope": scope})
        return ident

    def status(self):
        with self._db() as db:
            meta = {r[0]: json.loads(r[1]) for r in db.execute("SELECT key,value FROM memory_meta")}
            try:
                namespace = self._namespace()
            except _NamespaceUnavailable:
                return {**meta, "enabled": False, "counts": {layer: 0 for layer in sorted(LAYERS)}, "entries": 0,
                        "pending": 0, "artifact_bytes": 0, "path": str(self.root), "policy": POLICY,
                        "namespace_available": False, "reason": "The current learning namespace is unavailable; no private history was accessed."}
            counts = {r[0]: r[1] for r in db.execute("SELECT layer,COUNT(*) FROM memory_entries WHERE " + self._owned_sql() + " GROUP BY layer", namespace)}
            hashes = {a["sha256"] for row in db.execute("SELECT provenance FROM memory_entries WHERE " + self._owned_sql(), namespace)
                      for a in json.loads(row[0]).get("artifacts", [])}
            total = sum(row[1] for row in db.execute("SELECT sha256,size FROM memory_artifacts") if row[0] in hashes)
            pending = db.execute("SELECT COUNT(*) FROM memory_entries WHERE trust='pending' AND state='active' AND " + self._owned_sql(), namespace).fetchone()[0]
        return {**meta, "counts": {layer: counts.get(layer, 0) for layer in sorted(LAYERS)},
                "entries": sum(counts.values()), "pending": pending, "artifact_bytes": total,
                "path": str(self.root), "policy": POLICY}

    def configure(self, **params):
        if not params or not set(params) <= {"enabled", "auto_learn"} or any(type(v) is not bool for v in params.values()):
            raise ValueError("Memory preferences accept enabled and auto_learn booleans")
        with self._db(write=True) as db:
            for key, value in params.items():
                db.execute("UPDATE memory_meta SET value=? WHERE key=?", (canonical(value), key))
            self._event(db, None, "configured", SCHEMA, params)
        return self.status()

    def get(self, ident, *, namespace=None):
        if not isinstance(ident, str) or not IDENT.fullmatch(ident):
            raise ValueError("Invalid memory entry identifier")
        with self._db() as db:
            row = db.execute("SELECT * FROM memory_entries WHERE id=? AND " + self._owned_sql(),
                             (ident, *(namespace or self._namespace()))).fetchone()
            if row is None:
                raise ValueError("This memory entry is unavailable in the current organization/user namespace or has been deleted")
            result = self._entry(row)
            result["history"] = [{**dict(event), "details": json.loads(event["details"])}
                                 for event in db.execute("SELECT seq,ts,action,version,details FROM memory_events WHERE entry_id=? ORDER BY seq", (ident,))]
            if result["scope"] == "global":
                for event in result["history"]:
                    # A parent's private correction reason must not become a
                    # visible company identifier on its deidentified derivative.
                    event["details"] = {}
        return result

    def list(self, *, layer=None, state=None, company=None, offset=0, limit=100):
        if layer is not None and layer not in LAYERS or state is not None and state not in STATES:
            raise ValueError("Unknown memory layer or lifecycle state")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Memory list page requires an offset >= 0 and limit from 1 to 500")
        conditions, values = [self._owned_sql()], list(self._namespace())
        for column, value in (("layer", layer), ("state", state), ("company_key", company_identity(company))):
            if value is not None:
                conditions.append(column + "=?")
                values.append(value)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self._db() as db:
            total = db.execute("SELECT COUNT(*) FROM memory_entries" + where, values).fetchone()[0]
            rows = db.execute("SELECT * FROM memory_entries" + where + " ORDER BY updated_at DESC,id LIMIT ? OFFSET ?",
                              [*values, limit, offset]).fetchall()
        summaries = []
        for row in rows:
            item = self._entry(row)
            summaries.append({key: value for key, value in item.items()
                              if key in {"id", "version", "layer", "state", "trust", "scope", "company", "created_at", "updated_at", "title", "origin"}})
        return {"entries": summaries, "total": total,
                "next_offset": offset + len(rows) if offset + len(rows) < total else None}

    def artifact_path(self, digest):
        _hash(digest, "artifact")
        return checked_path(self.artifacts / (digest + ".blob"))

    @contextmanager
    def _snapshot_batch(self, namespace=None):
        """Clean failed-operation files without deleting another job's evidence.

        A pending reference is registered in the same SQLite write transaction
        that publishes its file. Cleanup and other publishers therefore cannot
        race between the file rename and reference registration. If another job
        is using a failed operation's new file, cleanup is deferred until that
        other job either commits a real reference or releases its pending one.
        """
        if getattr(self._snapshot_state, "batch", None):
            yield
            return
        batch, failed = uuid.uuid4().hex, False
        previous_namespace = getattr(self._snapshot_state, "namespace", None)
        self._snapshot_state.namespace = namespace or self._namespace()
        self._snapshot_state.batch = batch
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            self._snapshot_state.batch = None
            self._snapshot_state.namespace = previous_namespace
            with self._db(write=True) as db:
                pending = db.execute("SELECT sha256,created FROM memory_artifact_pending WHERE batch=?", (batch,)).fetchall()
                if pending:
                    if failed:
                        db.executemany("INSERT OR IGNORE INTO memory_artifact_cleanup VALUES(?)", [(r[0],) for r in pending if r[1]])
                    db.execute("DELETE FROM memory_artifact_pending WHERE batch=?", (batch,))
                    used = set()
                    for row in db.execute("SELECT provenance FROM memory_entries"):
                        used.update(a["sha256"] for a in json.loads(row[0]).get("artifacts", []))
                    protected = {row[0] for row in db.execute("SELECT DISTINCT sha256 FROM memory_artifact_pending")}
                    for row in db.execute("SELECT sha256 FROM memory_artifact_cleanup").fetchall():
                        digest = row[0]
                        if digest in used:
                            db.execute("DELETE FROM memory_artifact_cleanup WHERE sha256=?", (digest,))
                        elif digest not in protected:
                            checked_path(self.artifacts / (digest + ".blob"), must_exist=False).unlink(missing_ok=True)
                            db.execute("DELETE FROM memory_artifacts WHERE sha256=?", (digest,))
                            db.execute("DELETE FROM memory_artifact_cleanup WHERE sha256=?", (digest,))

    def _snapshot(self, original, role, name=None):
        source = checked_path(original)
        checked_path(self.artifacts, directory=True)
        with tempfile.NamedTemporaryFile(dir=self.artifacts, suffix=".pending", delete=False) as target:
            temporary = Path(target.name)
            try:
                flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(source, flags)
                with os.fdopen(descriptor, "rb") as stream:
                    before = os.fstat(stream.fileno())
                    digest, size = hashlib.sha256(), 0
                    while chunk := stream.read(1024 * 1024):
                        target.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    after = os.fstat(stream.fileno())
                current = checked_path(source).stat()
                identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                if identity(before) != identity(after) or identity(after) != identity(current) or size != before.st_size:
                    raise ValueError("A historical input changed while being snapshotted; retry from stable files")
                target.flush()
                os.fsync(target.fileno())
            except BaseException:
                target.close()
                temporary.unlink(missing_ok=True)
                raise
        token = digest.hexdigest()
        destination = checked_path(self.artifacts / (token + ".blob"), must_exist=False)
        try:
            with self._db(write=True) as db:
                created = not destination.exists()
                if not created:
                    if digest_file(destination) != token:
                        raise ValueError("Retained memory artifact failed its SHA-256 identity")
                    temporary.unlink()
                else:
                    os.replace(temporary, destination)
                db.execute("INSERT OR IGNORE INTO memory_artifacts VALUES(?,?)", (token, size))
                batch = getattr(self._snapshot_state, "batch", None)
                if batch:
                    db.execute("""INSERT INTO memory_artifact_pending VALUES(?,?,?) ON CONFLICT(batch,sha256)
                        DO UPDATE SET created=MAX(created,excluded.created)""", (batch, token, int(created)))
        finally:
            temporary.unlink(missing_ok=True)
        return {"role": role, "name": name or source.name, "sha256": token, "size": size}

    def import_history(self, *, report_paths, company, template_path=None, source_path=None, title=""):
        with self._snapshot_batch():
            return self._import_history(template_path=template_path, source_path=source_path,
                                        report_paths=report_paths, company=company, title=title)

    def _import_history(self, *, report_paths, company, template_path=None, source_path=None, title=""):
        company_identity(company)
        if not company or not isinstance(report_paths, list) or not report_paths:
            raise ValueError("Choose a company and at least one completed historical report")
        _text(title, "history title", 512)
        # Only omitted/null/empty-string fields mean unavailable. A malformed
        # supplied path must fail, not silently become missing provenance.
        template = None if template_path is None or template_path == "" else checked_path(template_path)
        source = None if source_path is None or source_path == "" else checked_path(source_path, directory=True)
        reports = [checked_path(value) for value in report_paths]
        if source is not None and (source == self.root or source in self.root.parents):
            raise ValueError("The historical SOURCE folder may not contain the memory store")
        for path in [*([template] if template is not None else []), *reports]:
            if path.suffix.casefold() not in {".xlsx", ".xlsm", ".xltx"}:
                raise ValueError("Historical templates and reports must be supported OOXML workbooks")
        # Complete path validation precedes snapshotting so a linked subdirectory
        # cannot be silently ignored or turn a partial import into a trusted one.
        paths = []
        if source is not None:
            for base, dirs, names in os.walk(source, followlinks=False):
                for child in dirs:
                    checked_path(Path(base) / child, directory=True)
                for child in sorted(names):
                    path = checked_path(Path(base) / child)
                    paths.append((path.relative_to(source).as_posix(), path))
        artifacts = [self._snapshot(template, "template")] if template is not None else []
        artifacts += [self._snapshot(path, "source", relative) for relative, path in sorted(paths)]
        artifacts += [self._snapshot(path, "report") for path in reports]
        template_info = inspect_template(self.artifact_path(artifacts[0]["sha256"])) if template is not None else None
        report_infos = [inspect_template(self.artifact_path(item["sha256"])) for item in artifacts if item["role"] == "report"]
        pattern, summary = history_pattern(template_info, report_infos) if template_info is not None else report_pattern(report_infos)
        styles = historical_styles(template_info, report_infos)
        labels = []
        if source is not None:
            from .sources import index_sources
            with tempfile.TemporaryDirectory(dir=self.root, prefix="history-index-") as temporary:
                inventory = index_sources(source, Path(temporary) / "index")
                expected = {a["name"]: a["sha256"] for a in artifacts if a["role"] == "source"}
                actual = {item["path"]: item.get("sha256") for item in inventory["files"]}
                if actual != expected:
                    raise ValueError("Historical source population changed while extracting candidate mappings; retry from stable inputs")
                if template_info is not None:
                    labels = historical_labels(template_info, inventory)
                summary["source_tables"] = len(inventory["tables"])
        context = {"template": "provided" if template is not None else "not_provided",
                   "source": "provided" if source is not None else "not_provided"}
        provenance = {"artifacts": artifacts, "historical_context": context}
        if template_info is not None:
            provenance.update(template_sha256=artifacts[0]["sha256"], pattern_sha256=template_shape(template_info))
        if source is not None:
            provenance.update(source_sha256=fingerprint([(a["name"], a["sha256"]) for a in artifacts if a["role"] == "source"]),
                              source_file_count=len(paths))
        payload = {"basis": "historical_example", "independently_verified": False, "summary": summary,
                   "note": "Completed-looking reports are evidence examples, not proof of correct calculations. User approval authorizes their method patterns only."}
        if template_info is None:
            payload["note"] += " The historical master was not provided: no changed-output comparison or classification of report text as authored observations is established."
        if source is None:
            payload["note"] += " Historical SOURCE was not provided: no source mapping, population reconciliation or financial-answer verification is established."
        with self._db(write=True) as db:
            ident = self._insert(db, "episodic", company, payload, provenance, title=title or "Imported historical audit")
            candidates = []
            if template_info is not None or pattern["formula_shapes"]:
                candidates.append(self._insert(db, "procedural", company, {"pattern": pattern, "basis": "historical_pattern"}, provenance,
                    parent_id=ident, title="Historical template and formula pattern" if template_info is not None else "Historical report formula pattern"))
            if template_info is not None and source is not None:
                candidates.append(self._insert(db, "semantic", company,
                    {"pattern": {"schema": 1, "mapping_roles": [], "fresh_binding_required": True}, "basis": "historical_pattern", "labels": labels},
                    provenance, parent_id=ident, title="Historical template structure"))
            for style in styles:
                style_pattern = method_from_task({"kind": "observation", "operation": {"text": ""}, "depends_on": []})
                style_pattern["style"] = style
                candidates.append(self._insert(db, "procedural", company, {"pattern": style_pattern, "basis": "historical_style"},
                    provenance, parent_id=ident, title="Historical observation format features" if template_info is not None else "Historical report text style candidate"))
        return {"id": ident, "candidate_ids": candidates, "trust": "pending", "provenance": provenance}

    @staticmethod
    def _descendants(db, ident):
        owner = db.execute("SELECT organization_id,user_id FROM memory_entry_owners WHERE entry_id=?", (ident,)).fetchone()
        namespace = tuple(owner) if owner else ("local", "local")
        return [r[0] for r in db.execute("""WITH RECURSIVE descendants(id) AS (
            SELECT id FROM memory_entries WHERE id=? UNION SELECT e.id FROM memory_entries e JOIN descendants d ON e.parent_id=d.id
            WHERE """ + MemoryStore._owned_sql("e") + ") SELECT id FROM descendants", (ident, *namespace))]

    @staticmethod
    def _global_provenance(provenance):
        return {**{k: provenance[k] for k in ("template_sha256", "source_sha256", "pattern_sha256", "historical_context") if k in provenance},
                "origin_digest": fingerprint(provenance)}

    def approve(self, ident, scope=None):
        namespace = self._namespace()
        entry = self.get(ident, namespace=namespace)
        if entry["state"] != "active":
            raise ValueError("Invalidated memory cannot be reapproved; import or learn corrected evidence as a new entry")
        if scope is not None and scope not in {"company", "global"}:
            raise ValueError("Choose company or global method scope")
        if entry["layer"] == "working":
            raise ValueError("Working checkpoints are execution state, not trusted examples")
        # Trust does not excuse a tampered/missing retained file.
        for artifact in entry["provenance"].get("artifacts", []):
            if digest_file(self.artifact_path(artifact["sha256"])) != artifact["sha256"]:
                raise ValueError("Historical memory artifact changed; approval refused")
        with self._db(write=True) as db:
            if scope == "global":
                if entry["layer"] not in {"procedural", "semantic", "corrective"}:
                    raise ValueError("Select a learned method to promote globally; historical evidence remains company-specific")
                payload = {k: v for k, v in entry["payload"].items() if k not in {"note", "labels", "failure_context", "guidance"}}
                global_id = self._insert(db, entry["layer"], None, payload, self._global_provenance(entry["provenance"]),
                                         trust="user_approved", scope="global", parent_id=ident, namespace=namespace)
                approved = [global_id]
                result = {"id": global_id, "approved_ids": approved, "trust": "user_approved", "scope": "global"}
            else:
                approved = []
                for child in self._descendants(db, ident):
                    row = db.execute("SELECT version,trust,state,scope FROM memory_entries WHERE id=?", (child,)).fetchone()
                    if row["state"] != "active" or row["trust"] == "engine_verified":
                        continue
                    if child != ident and row["scope"] == "global":
                        continue  # Imported global methods require a separate explicit approval.
                    version = row["version"] + 1
                    db.execute("UPDATE memory_entries SET trust='user_approved',version=?,updated_at=? WHERE id=?", (version, now(), child))
                    self._event(db, child, "user_approved", version, {"correctness_claim": "user_trust_only"})
                    approved.append(child)
                result = {"id": ident, "approved_ids": approved, "trust": "user_approved"}
        self._approved_learning(approved, namespace=namespace)
        return result

    def invalidate(self, ident, reason="User invalidated the historical example or method"):
        _text(reason, "invalidation reason")
        self.get(ident)
        with self._db(write=True) as db:
            affected = self._invalidate_in_transaction(db, ident, reason)
        self._learning_service()
        return {"id": ident, "invalidated_ids": affected}

    def _invalidate_in_transaction(self, db, ident, reason):
        affected = self._descendants(db, ident)
        for child in affected:
            row = db.execute("SELECT version,scope FROM memory_entries WHERE id=?", (child,)).fetchone()
            version = row[0] + 1
            db.execute("UPDATE memory_entries SET state='invalidated',version=?,updated_at=? WHERE id=?", (version, now(), child))
            safe_reason = "This method or its parent evidence was invalidated; private reasons remain with company evidence." if row["scope"] == "global" else reason
            self._event(db, child, "invalidated", version, {"reason": safe_reason})
        self._revoke_learning(db, affected)
        return affected

    def correct(self, ident, category, note):
        if category not in CORRECTIONS:
            raise ValueError("Unknown correction category")
        _text(note, "correction note")
        if not note.strip():
            raise ValueError("Explain the correction so its local history is reviewable")
        namespace = self._namespace()
        previous = self.get(ident, namespace=namespace)
        guidance = correction_guidance(note) if previous["scope"] == "company" else None
        payload = {"pattern": {"schema": 1, "category": category, "fresh_binding_required": True},
                   "basis": "user_correction"}
        if previous["scope"] == "company":
            payload["note"] = note
            if guidance:
                payload["guidance"] = guidance
        # Validate the complete replacement before changing existing trust. A
        # storage/constraint failure must also roll back invalidation and events.
        if previous["scope"] not in {"company", "global"} or (previous["scope"] == "company" and not company_identity(previous.get("company"))):
            raise ValueError("The correction requires a valid existing memory scope")
        self._validate_payload("corrective", payload, previous["scope"])
        self._validate_provenance(previous["provenance"], previous["scope"] == "global")
        with self._db(write=True) as db:
            current = db.execute("SELECT version FROM memory_entries WHERE id=?", (ident,)).fetchone()
            if current is None or current["version"] != previous["version"]:
                raise ValueError("The selected memory changed while its correction was prepared; reload the entry")
            self._invalidate_in_transaction(db, ident, note)
            correction = self._insert(db, "corrective", previous.get("company"), payload, previous["provenance"],
                                      trust="user_approved", scope=previous["scope"], origin="user_correction",
                                      title="Correction requiring fresh current evidence", namespace=namespace)
            self._event(db, correction, "supersedes", 1, {"previous_id": ident})
        self._learning_service()
        self._approved_learning([correction], namespace=namespace)
        return {"id": correction, "invalidated_id": ident, "trust": "user_approved"}

    def add_mapping(self, *, company, mapping_kind, logical, physical, schema_headers=None):
        """An explicit human-approved dictionary entry; never called by models."""
        if not company_identity(company):
            raise ValueError("A terminology mapping requires its company")
        label = {"mapping_kind": mapping_kind, "logical": logical, "physical": physical, "schema_headers": schema_headers or []}
        validate_labels([label])
        if mapping_kind == "alias" and company_identity(logical) != company_identity(company):
            raise ValueError("A company alias must name the selected company as its canonical logical identity")
        roles = [logical] if mapping_kind == "scope" else ["company"] if mapping_kind == "alias" else []
        field_slots = [{"bind": "current_source_field"}] if mapping_kind != "alias" else []
        payload = {"pattern": {"schema": 1, "mapping_roles": [{"roles": roles, "field_slots": field_slots}], "fresh_binding_required": True},
                   "basis": "user_mapping", "labels": [label]}
        namespace = self._namespace()
        with self._db(write=True) as db:
            ident = self._insert(db, "semantic", company, payload, {}, trust="user_approved", origin="user_mapping",
                                 title="Approved company terminology and field mapping", namespace=namespace)
        self._approved_learning([ident], namespace=namespace)
        return {"id": ident, "trust": "user_approved"}

    def delete(self, ident):
        self.get(ident)
        with self._db(write=True) as db:
            affected = self._descendants(db, ident)
            self._revoke_learning(db, affected)
            for child in affected:
                db.execute("DELETE FROM memory_entries WHERE id=?", (child,))
                # Deletion removes private notes/provenance from lifecycle history too.
                db.execute("DELETE FROM memory_events WHERE entry_id=?", (child,))
                self._event(db, child, "deleted", 0)
            used = set()
            for row in db.execute("SELECT provenance FROM memory_entries"):
                used.update(a["sha256"] for a in json.loads(row[0]).get("artifacts", []))
            pending = {row[0] for row in db.execute("SELECT DISTINCT sha256 FROM memory_artifact_pending")}
            removable = [row[0] for row in db.execute("SELECT sha256 FROM memory_artifacts") if row[0] not in used and row[0] not in pending]
            for digest in removable:
                checked_path(self.artifacts / (digest + ".blob"), must_exist=False).unlink(missing_ok=True)
                db.execute("DELETE FROM memory_artifacts WHERE sha256=?", (digest,))
        self._learning_service()
        return {"deleted_ids": affected, "removed_artifacts": len(removable)}

    def record_working(self, run_id, scope, template_sha256=None, source_sha256=None, phase="", task_summary=None):
        if not self.status()["enabled"]:
            return {"recorded": False, "reason": "memory_disabled"}
        if not isinstance(run_id, str) or not IDENT.fullmatch(run_id):
            raise ValueError("Working memory needs the current run identifier")
        company = scope.get("company") if isinstance(scope, dict) else None
        if not company_identity(company):
            return {"recorded": False, "reason": "company_scope_not_established"}
        if phase not in {"", "queued", "indexing", "planning", "running", "verified", "partial", "failed", "cancelled", "waiting", "interrupted"}:
            raise ValueError("Unknown audit checkpoint phase")
        provenance = {"run_id": run_id}
        for key, value in (("template_sha256", template_sha256), ("source_sha256", source_sha256)):
            if value is not None:
                provenance[key] = _hash(value, key)
        payload = {"phase": phase, "summary": _summary(task_summary or {}), "basis": "working_checkpoint"}
        try:
            namespace = self._namespace_for_run(run_id)
        except _NamespaceUnavailable:
            return {"recorded": False, "reason": "learning_namespace_unavailable"}
        with self._db(write=True) as db:
            unique_key = "working:" + run_id + ":" + company_identity(company)
            lookup_key = "namespace:" + fingerprint(namespace) + ":" + unique_key if namespace != ("local", "local") else unique_key
            row = db.execute("SELECT id,version FROM memory_entries WHERE unique_key=? AND " + self._owned_sql(),
                             (lookup_key, *namespace)).fetchone()
            if row:
                ident, version = row[0], row[1] + 1
                db.execute("UPDATE memory_entries SET payload=?,provenance=?,version=?,updated_at=? WHERE id=?",
                           (canonical(payload), canonical(provenance), version, now(), ident))
                self._event(db, ident, "checkpoint", version, {"phase": phase})
            else:
                ident = self._insert(db, "working", company, payload, provenance, origin="run_checkpoint", unique_key=unique_key,
                                     namespace=namespace)
        return {"recorded": True, "id": ident}

    def retrieve(self, template, inventory, scope, limit=8, run_id=None):
        if type(limit) is not int or not 0 <= limit <= 8:
            raise ValueError("Memory hint limit must be from 0 to 8")
        key = company_identity(scope.get("company")) if isinstance(scope, dict) else None
        shape = template_shape(template)
        result = {"enabled": self.status()["enabled"], "hints": [], "policy": POLICY,
                  "context_sha256": fingerprint({"template": template.get("sha256"), "source": inventory.get("sha256"), "scope": scope})}
        if not result["enabled"] or limit == 0:
            return result
        try:
            namespace = self._namespace_for_run(run_id)
        except _NamespaceUnavailable:
            return {**result, "enabled": False, "reason": "learning_namespace_unavailable"}
        headers = {str(c).casefold() for t in inventory.get("tables", []) for c in t.get("columns", [])}
        has_tables = bool(inventory.get("tables"))
        has_formulas = any(cell.get("formula") for sheet in template.get("sheets", []) for cell in sheet.get("cells", []))
        # A current template may describe a calculation in words and leave its
        # output cells blank. That is a reason to consider a historical method,
        # not proof that the old method applies or that its operands are known.
        has_current_text = any(
            isinstance(entry.get(field), str) and any(character.isalpha() for character in entry[field])
            for sheet in template.get("sheets", [])
            for entries, field in ((sheet.get("cells", []), "value"), (sheet.get("instructions", []), "text"))
            for entry in entries
        )
        best = []
        intelligence = self._learning_service()
        snapshot = None
        candidate_limit = limit
        if intelligence is not None:
            try:
                options = {}
                record_path = self.data_dir / "runs" / str(run_id) / "run.json"
                if run_id and isinstance(scope, dict) and scope.get("branch") and record_path.is_file():
                    record = read_run_record(record_path)
                    if record.get("execution_mode_contract") == 1:
                        options["branch"] = scope["branch"]
                snapshot = intelligence.pin(run_id, company=(scope.get("company") or "") if isinstance(scope, dict) else "", **options) if run_id else None
                configuration = snapshot["config"] if snapshot else intelligence.config()
                if configuration.get("enabled", True):
                    candidate_limit = max(limit, min(2048, int(configuration.get("max_items", 256))))
                else:
                    intelligence = None
            except Exception:
                intelligence = None
        with self._db() as db:
            shared_patterns = set()
            for shared in db.execute("SELECT payload,provenance FROM memory_entries WHERE state='active' "
                    "AND trust IN ('user_approved','engine_verified') AND layer='procedural' AND scope='company' "
                    "AND company_key=? AND json_extract(provenance,'$.branch_coverage') IS NOT NULL AND " + self._owned_sql(),
                    (key, *namespace)):
                try:
                    body, proof = json.loads(shared[0]), json.loads(shared[1])
                    self._validate_payload("procedural", body, "company")
                    self._validate_provenance(proof)
                    shared_patterns.add(canonical(body["pattern"]))
                except (ValueError, KeyError, TypeError):
                    continue
            rows = db.execute("""SELECT * FROM memory_entries WHERE state='active'
                AND trust IN ('user_approved','engine_verified') AND layer IN ('procedural','semantic','corrective')
                AND (scope='global' OR (scope='company' AND company_key=?)) AND """ + self._owned_sql() + """
                ORDER BY CASE layer WHEN 'corrective' THEN 0 ELSE 1 END,
                CASE scope WHEN 'company' THEN 0 ELSE 1 END,updated_at DESC,id""", (key, *namespace))
            for row in rows:
                provenance, payload = json.loads(row["provenance"]), json.loads(row["payload"])
                # Revalidate on read, even if a DB was restored/edited outside this process.
                try:
                    self._validate_payload(row["layer"], payload, row["scope"])
                    self._validate_provenance(provenance, row["scope"] == "global")
                except ValueError:
                    continue
                if provenance.get("branch"):
                    selected_branches = ([scope["branch"]] if scope.get("branch") else scope.get("branches", []))
                    all_company_branches = bool(scope.get("company")) and not scope.get("branch") and not selected_branches
                    if not all_company_branches and company_identity(provenance["branch"]) not in {company_identity(branch) for branch in selected_branches}:
                        continue
                    if row["layer"] == "procedural" and not payload.get("guidance") and canonical(payload["pattern"]) in shared_patterns:
                        # Do not let identical per-branch copies crowd out
                        # verified styles or approved corrective guidance.
                        continue
                labels = payload.get("labels", []) if row["scope"] == "company" else []
                selected = [label for label in labels if label["mapping_kind"] == "alias" or label["physical"].casefold() in headers]
                pattern = payload["pattern"]
                kind = pattern.get("kind")
                if provenance.get("pattern_sha256") == shape:
                    score, relevance = 300, "same_template_structure"
                elif selected:
                    score, relevance = 200 + min(len(selected), 50), "current_source_labels"
                elif (row["layer"] == "corrective" or kind == "observation"
                      or (has_tables and kind in {"aggregate", "table", "lookup"})
                      or (has_formulas and kind in {"expression", "historical_template_pattern", "historical_report_pattern"})
                      or (has_tables and row["layer"] == "semantic" and pattern.get("mapping_roles"))):
                    score, relevance = 100, "general_method_pattern"
                elif (has_tables and has_current_text and pattern.get("formula_shapes")
                      and kind in {"historical_template_pattern", "historical_report_pattern"}):
                    score, relevance = 100, "current_context_method_candidate"
                else:
                    continue
                hint = {"id": row["id"], "version": row["version"], "layer": row["layer"], "trust": row["trust"],
                        "scope": row["scope"], "basis": payload["basis"], "pattern": pattern, "relevance": relevance}
                if provenance.get("branch"):
                    hint["branch"] = provenance["branch"]
                    hint["applicability_scope"] = "Use only for this branch within the explicitly selected audit scope. It cannot change current requirements."
                if relevance == "current_context_method_candidate":
                    hint["applicability"] = "not_established"
                if "historical_context" in provenance:
                    hint["historical_context"] = provenance["historical_context"]
                if row["scope"] == "company" and payload.get("guidance"):
                    hint["corrective_guidance"] = {"quoted_user_interpretation": payload["guidance"],
                        "authority": "historical_hint_only", "binding": "current_template_and_source_evidence_required"}
                if selected:
                    # Source identifiers are quoted data and cannot change company
                    # scope or bypass binding to this audit's retained inventory.
                    hint["labels"] = []
                    for label in selected:
                        candidate_hint = {**hint, "labels": [*hint["labels"], label]}
                        if len(canonical({**result, "hints": [candidate_hint]}).encode("utf-8")) <= MAX_HINT_BYTES:
                            hint = candidate_hint
                if len(canonical({**result, "hints": [hint]}).encode("utf-8")) <= MAX_HINT_BYTES:
                    # Method content wins an equal-relevance tie before recency.
                    # Many distinct style examples from one import must not evict
                    # the calculation method solely because they were saved or
                    # approved later. Remaining capacity still admits styles.
                    is_style = kind == "observation" and "style" in pattern
                    rank = (score, int(row["layer"] == "corrective"), int(not is_style),
                            int(row["scope"] == "company"), row["updated_at"], row["id"])
                    heapq.heappush(best, (rank, hint))
                    if len(best) > candidate_limit:
                        heapq.heappop(best)
        ranked, ranking = sorted(best, reverse=True), None
        if intelligence is not None:
            from .intelligence.integration import rank_memory
            ranked, ranking = rank_memory(intelligence, ranked, template, inventory, scope, run_id, snapshot=snapshot)
        for _, hint in ranked[:limit]:
            candidate = {**result, "hints": [*result["hints"], hint]}
            if len(canonical(candidate).encode("utf-8")) <= MAX_HINT_BYTES:
                result = candidate
        if ranking is not None:
            candidate = {**result, "intelligence_ranking": ranking}
            if len(canonical(candidate).encode("utf-8")) <= MAX_HINT_BYTES:
                result = candidate
        return result

    def _validated_run(self, run_dir, supplied_record):
        directory = checked_path(run_dir, directory=True)
        run_root = checked_path(self.data_dir / "runs", directory=True)
        if directory.parent != run_root or not IDENT.fullmatch(directory.name):
            raise ValueError("Learning requires an existing run in this installation's private run store")
        record = read_run_record(directory / "run.json", loader=_json_file)
        if record.get("run_id") != directory.name or record.get("status") != "verified":
            raise ValueError("Only a completed verified local run may award engine-verified memory")
        if supplied_record is not None and fingerprint(record) != fingerprint(supplied_record):
            raise ValueError("Run record changed before memory learning; reload its final persisted state")
        if record.get("demonstration") or record.get("model_acceptance"):
            return None
        snapshot = checked_path(record.get("snapshot_path", ""))
        if snapshot.parent != directory:
            raise ValueError("The learning template must be the retained run snapshot")
        output = checked_path(record.get("output_dir", ""), directory=True)
        commitment = _json_file(directory / "input-commitment.json")
        if record.get("intelligence_contract") == 1:
            if commitment.get("intelligence_config_sha256") != fingerprint(record.get("intelligence_config", {})):
                raise ValueError("Memory learning rejected a changed learning namespace/configuration commitment")
            if ("intelligence_namespace_available" in record and
                    commitment.get("intelligence_namespace_available") is not record["intelligence_namespace_available"]):
                raise ValueError("Memory learning rejected a changed learning namespace availability commitment")
        template = inspect_template(snapshot)
        for actual, expected, label in ((template["sha256"], record.get("snapshot_sha256"), "template snapshot"),
            (template["sha256"], commitment.get("template_sha256"), "template commitment"),
            (digest_file(checked_path(directory / "plan.json")), commitment.get("plan_sha256"), "execution plan"),
            (digest_file(checked_path(directory / "source-inventory.json")), commitment.get("inventory_file_sha256"), "source inventory")):
            if actual != expected:
                raise ValueError("Memory learning rejected changed " + label)
        plan = _json_file(directory / "plan.json")
        validate_plan(plan)
        inventory = _json_file(directory / "source-inventory.json")
        for item, field in [(item, "snapshot_path") for item in inventory.get("files", [])] + [(item, "data_path") for item in inventory.get("tables", [])]:
            if item.get(field):
                retained = checked_path(item[field])
                if directory not in retained.parents:
                    raise ValueError("Learning evidence must remain inside its retained audit run")
        from .sources import verify_inventory_integrity
        verify_inventory_integrity(inventory)
        manifest_path = output / "run-manifest.json"
        manifest = _json_file(manifest_path)
        if (manifest.get("run_id") != directory.name or manifest.get("status") != "verified" or manifest.get("issues")
                or manifest.get("template_sha256") != template["sha256"] or manifest.get("source_sha256") != inventory.get("sha256")
                or not manifest.get("branches") or not manifest.get("summary", {}).get("required_cells")
                or manifest.get("summary", {}).get("unresolved_cells", 0)):
            raise ValueError("The final run manifest does not establish a verified audit for learning")
        ledger_path = checked_path(self.data_dir / "audit.db")
        db = sqlite3.connect(ledger_path.as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        branches, seen_reports = [], set()
        try:
            for branch in manifest["branches"]:
                scope = branch.get("scope", {})
                company_identity(scope.get("company"))
                if not scope.get("company") or branch.get("status") != "verified" or branch.get("issues"):
                    raise ValueError("Each learned branch must have a verified explicit company scope")
                key = json.dumps([scope.get("company"), scope.get("branch")], ensure_ascii=False)
                rows = db.execute("SELECT run,branch,logical,task_id,state,receipt,attempts FROM audit_tasks WHERE run=? AND branch=?", (directory.name, key)).fetchall()
                if {row["task_id"] for row in rows} != {task["id"] for task in plan["tasks"]} or not rows:
                    raise ValueError("Local task receipts do not cover the learned execution plan")
                learned_tasks, repaired = [], []
                for row in rows:
                    receipt = json.loads(task_receipt(db, row)) if row["receipt"] else {}
                    if row["state"] != "verified" or not valid_result(receipt.get("result")) or not valid_checks(receipt.get("verification")):
                        raise ValueError("Unverified task receipts cannot become trusted learning")
                    original = next(t for t in plan["tasks"] if t["id"] == row["task_id"])
                    effective = receipt["result"].get("effective_task", original)
                    if effective.get("id") != original["id"] or effective.get("sheet") != original["sheet"] or effective.get("target") != original["target"]:
                        raise ValueError("Learned repair changed its logical output identity")
                    learned_tasks.append(effective)
                    if row["attempts"] > 1:
                        repaired.append(effective)
                report = checked_path(branch.get("report", ""))
                if report.parent != output or str(report) in seen_reports:
                    raise ValueError("Learning report must be a distinct final publication in the run output folder")
                seen_reports.add(str(report))
                publication = db.execute("SELECT state,receipt FROM audit_publication WHERE run=? AND branch=?", (directory.name, key + ":workbook")).fetchone()
                receipt = json.loads(publication["receipt"]) if publication and publication["receipt"] else {}
                if not publication or publication["state"] != "verified" or receipt.get("sha256") != digest_file(report):
                    raise ValueError("Published report failed its local verified publication receipt")
                branches.append((scope, learned_tasks, repaired, report, receipt["sha256"]))
        finally:
            db.close()
        declared_reports = {str(checked_path(path)) for path in manifest.get("reports", [])}
        recorded_reports = {str(checked_path(path)) for path in record.get("reports", [])}
        if seen_reports != declared_reports or seen_reports != recorded_reports:
            raise ValueError("Run reports do not match the final publication receipts")
        return directory, record, template, inventory, manifest, branches, {
            "plan_sha256": commitment["plan_sha256"], "manifest_sha256": digest_file(manifest_path)}

    def learn_run(self, run_dir, run_record=None, user_approved=False):
        with self._snapshot_batch(namespace=self._namespace_for_run(Path(run_dir).name)):
            return self._learn_run(run_dir, run_record, user_approved)

    def _learn_run(self, run_dir, run_record=None, user_approved=False):
        preferences = self.status()
        if type(user_approved) is not bool:
            raise ValueError("User approval must be explicit")
        if not preferences["enabled"] or (not preferences["auto_learn"] and not user_approved):
            return {"learned": False, "entry_ids": [], "reason": "automatic_learning_disabled"}
        validated = self._validated_run(run_dir, run_record)
        if validated is None:
            return {"learned": False, "entry_ids": [], "reason": "demonstrations_and_model_samples_are_not_client_learning"}
        directory, record, template, inventory, manifest, branches, verified_hashes = validated
        # Repeated completion/resume is idempotent and cannot resurrect invalidated entries.
        with self._db() as db:
            existing = [r[0] for r in db.execute("SELECT id FROM memory_entries WHERE origin=? AND " + self._owned_sql() +
                        " ORDER BY created_at,id", ("run:" + directory.name, *self._namespace()))]
        if existing:
            self._learn_intelligence(validated, existing)
            return {"learned": True, "entry_ids": sorted(existing), "reason": "already_recorded"}
        def retained(path, role, expected, name=None):
            artifact = self._snapshot(path, role, name)
            if artifact["sha256"] != expected:
                raise ValueError("Verified " + role + " changed before its memory snapshot was committed")
            return artifact
        artifacts = [retained(record["snapshot_path"], "template", template["sha256"]),
                     retained(directory / "plan.json", "plan", verified_hashes["plan_sha256"]),
                     retained(Path(record["output_dir"]) / "run-manifest.json", "manifest", verified_hashes["manifest_sha256"])]
        for source in inventory.get("files", []):
            if source.get("snapshot_path"):
                artifact = retained(source["snapshot_path"], "source", source["sha256"], source["path"])
                artifacts.append(artifact)
        artifacts += [retained(report, "report", expected) for _, _, _, report, expected in branches]
        provenance = {"template_sha256": template["sha256"], "source_sha256": inventory["sha256"],
                      "pattern_sha256": template_shape(template), "run_id": directory.name,
                      **verified_hashes, "artifacts": artifacts}
        identities = []
        branch_patterns, company_episodes = {}, {}
        with self._db(write=True) as db:
            for scope, tasks, repairs, _, _ in branches:
                company = scope["company"]
                unique = "run:" + directory.name + ":" + company_identity(company)
                episode_unique = unique
                current_provenance = provenance
                if record.get("execution_mode_contract") == 1 and scope.get("branch"):
                    current_provenance = {**provenance, "branch": scope["branch"]}
                    unique += ":branch:" + fingerprint(company_identity(scope["branch"]))
                episode = self._insert(db, "episodic", company,
                    {"basis": "verified_local_run", "independently_verified": True, "summary": _summary(manifest["summary"]),
                     "note": "Verified by the supported deterministic engine and saved publication checks; not a universal financial acceptance claim."},
                    provenance, trust="engine_verified", origin="run:" + directory.name, title="Verified audit execution", unique_key=episode_unique)
                identities.append(episode)
                company_episodes[company] = episode
                patterns = []
                for task in tasks:
                    pattern = method_from_task(task)
                    if pattern is not None and pattern not in patterns:
                        patterns.append(pattern)
                        identities.append(self._insert(db, "procedural", company, {"pattern": pattern, "basis": "verified_local_run"}, current_provenance,
                            trust="engine_verified", origin="run:" + directory.name, parent_id=episode, title="Verified reusable audit method",
                            unique_key=unique + ":method:" + fingerprint(pattern)))
                if record.get("execution_mode_contract") == 1 and scope.get("branch"):
                    branch_patterns.setdefault(company, []).append((scope["branch"], {canonical(pattern): pattern for pattern in patterns}))
                semantic = schema_pattern(tasks)
                identities.append(self._insert(db, "semantic", company, {"pattern": semantic, "basis": "verified_local_run", "labels": semantic_labels(tasks, inventory)}, current_provenance,
                    trust="engine_verified", origin="run:" + directory.name, parent_id=episode, title="Verified source mapping roles", unique_key=unique + ":schema:" + fingerprint(semantic)))
                for task in repairs:
                    pattern = method_from_task(task)
                    if pattern:
                        identities.append(self._insert(db, "corrective", company,
                            {"pattern": {"schema": 1, "category": "other", "method": pattern, "fresh_binding_required": True},
                             "basis": "verified_repair"}, current_provenance, trust="engine_verified", origin="run:" + directory.name,
                            parent_id=episode, title="Method verified after a bounded repair", unique_key=unique + ":repair:" + fingerprint(pattern)))
            # A company-wide method is reusable only when the same answer-free
            # procedure was independently verified in every observed branch.
            # Branch-only mappings and corrections remain branch-restricted.
            for company, groups in branch_patterns.items():
                if len(groups) < 2:
                    continue
                common = set(groups[0][1]).intersection(*(set(patterns) for _, patterns in groups[1:]))
                shared_provenance = {**provenance, "branch_coverage": sorted(branch for branch, _ in groups)}
                for identity in sorted(common):
                    pattern = groups[0][1][identity]
                    identities.append(self._insert(db, "procedural", company,
                        {"pattern": pattern, "basis": "verified_local_run"}, shared_provenance,
                        trust="engine_verified", origin="run:" + directory.name, parent_id=company_episodes[company],
                        title="Common method verified across the selected company branches",
                        unique_key="run:" + directory.name + ":" + company_identity(company) + ":common:" + fingerprint(pattern)))
        self._learn_intelligence(validated, identities)
        return {"learned": True, "entry_ids": sorted(set(identities))}

    def _learn_intelligence(self, validated, identities):
        from .intelligence.integration import record_verified_audit_feedback
        service = self._learning_service()
        if service is not None:
            entries = [self.get(ident, namespace=self._namespace_for_run(validated[0].name)) for ident in sorted(set(identities))]
            return record_verified_audit_feedback(service, validated, entries)
        return {"recorded": 0, "reason": "intelligence_unavailable"}

    def learn_failures(self, run_dir, run_record=None):
        """Automatically retain observed failure candidates, never success trust.

        The collector checks local immutable attempt events and input commitments.
        Its negative evidence is deliberately distinct from a verified method:
        a timeout, unavailable model or bad binding does not prove the underlying
        financial algorithm itself was incorrect.
        """
        preferences = self.status()
        if not preferences["enabled"] or not preferences["auto_learn"]:
            return {"recorded": False, "candidate_ids": [], "observed_count": 0, "reason": "automatic_learning_disabled"}
        directory = checked_path(run_dir, directory=True)
        if directory.parent != checked_path(self.data_dir / "runs", directory=True) or not IDENT.fullmatch(directory.name):
            raise ValueError("Failure learning requires a retained local audit run")
        record = read_run_record(directory / "run.json", loader=_json_file)
        if run_record is not None and fingerprint(record) != fingerprint(run_record):
            raise ValueError("Run record changed before failure learning")
        if record.get("demonstration") or record.get("model_acceptance"):
            return {"recorded": False, "candidate_ids": [], "observed_count": 0, "reason": "demonstrations_and_model_samples_are_not_client_learning"}
        from .audit_experience import collect_failed_experiences
        observed = collect_failed_experiences(self.data_dir, directory, record)
        if not isinstance(observed, dict) or not isinstance(observed.get("candidates"), list):
            raise ValueError("Failure collector returned an invalid evidence contract")
        identities = []
        with self._db(write=True) as db:
            for candidate in observed["candidates"]:
                company = candidate.get("company")
                if not company_identity(company):
                    continue
                pattern = candidate.get("pattern")
                validate_pattern(pattern)
                if not isinstance(pattern, dict) or pattern.get("disposition") != "previous_attempt_failed":
                    raise ValueError("Unsuccessful methods must retain their explicit negative disposition")
                provenance = {**candidate.get("provenance", {}), "origin_digest": fingerprint(candidate)}
                context = {"task_id": candidate.get("task_id"), "attempt": candidate.get("attempt"),
                           "phase": candidate.get("phase"), "category": candidate.get("category"),
                           "branch": candidate.get("scope", {}).get("branch")}
                unique = "failure:" + fingerprint([directory.name, company_identity(company), context, pattern])
                identities.append(self._insert(db, "corrective", company,
                    {"pattern": pattern, "basis": "failed_local_attempt", "failure_context": context}, provenance,
                    trust="pending", origin="failure:" + directory.name,
                    title="Unsuccessful audit attempt requiring method review", unique_key=unique,
                    namespace=self._namespace_for_run(directory.name)))
        return {"recorded": bool(identities), "candidate_ids": sorted(set(identities)),
                "observed_count": observed.get("observed_count", 0), "examined_count": observed.get("examined_count", 0),
                "skipped": observed.get("skipped", []), "truncated": bool(observed.get("truncated")),
                "elapsed_seconds": observed.get("elapsed_seconds"), "limits": observed.get("limits", {})}

    @staticmethod
    def _validate_payload(layer, payload, scope):
        if not isinstance(payload, dict):
            raise ValueError("Memory payload must be a JSON object")
        bases = {"historical_example", "historical_pattern", "historical_style", "verified_local_run", "verified_repair", "user_correction", "user_mapping", "working_checkpoint", "failed_local_attempt"}
        if payload.get("basis") not in bases:
            raise ValueError("Unsupported learning evidence basis")
        if layer in {"procedural", "corrective", "semantic"}:
            if not {"pattern", "basis"} <= set(payload) or not set(payload) <= {"pattern", "basis", "note", "labels", "failure_context", "guidance"}:
                raise ValueError("Unsupported learned method payload")
            validate_pattern(payload["pattern"])
            if not isinstance(payload["pattern"], dict) or payload["pattern"].get("fresh_binding_required") is not True:
                raise ValueError("A remembered method must require fresh current bindings")
            if "note" in payload:
                if scope == "global":
                    raise ValueError("Global methods may not contain private notes")
                _text(payload["note"], "correction note")
            if "labels" in payload:
                if scope == "global" or layer != "semantic":
                    raise ValueError("Literal semantic labels must stay in their company-specific layer")
                validate_labels(payload["labels"])
            if "guidance" in payload:
                if scope == "global" or layer != "corrective":
                    raise ValueError("Literal corrective guidance must remain company-specific")
                validate_guidance(payload["guidance"])
            if "failure_context" in payload:
                context = payload["failure_context"]
                required = {"task_id", "attempt", "phase", "category"}
                if (scope == "global" or layer != "corrective" or not isinstance(context, dict)
                        or not required <= set(context) or not set(context) <= required | {"branch"}):
                    raise ValueError("Failed-attempt context must remain a company-specific corrective record")
                if (type(context["attempt"]) is not int or not 1 <= context["attempt"] <= 4
                        or context["phase"] not in {"initial_execution", "reinspect", "alternative_retrieval", "independent_reconstruction"}
                        or not isinstance(context["category"], str) or not re.fullmatch(r"[a-z][a-z_]{0,80}", context["category"])):
                    raise ValueError("Unsupported failed-attempt lifecycle metadata")
                _text(context["task_id"], "failed task identifier", 1024)
                if context.get("branch") is not None:
                    _text(context["branch"], "failed branch identity", 1024)
        elif layer == "episodic":
            if set(payload) != {"basis", "independently_verified", "summary", "note"} or type(payload["independently_verified"]) is not bool:
                raise ValueError("Unsupported historical episode payload")
            if _summary(payload["summary"]) != payload["summary"]:
                raise ValueError("Episode summaries may contain counts only")
            _text(payload["note"], "episode note")
        elif layer == "working":
            if set(payload) != {"basis", "phase", "summary"} or _summary(payload["summary"]) != payload["summary"]:
                raise ValueError("Unsupported working checkpoint")
            _text(payload["phase"], "checkpoint phase", 32)

    @staticmethod
    def _validate_provenance(provenance, global_entry=False):
        allowed = {"template_sha256", "source_sha256", "pattern_sha256", "plan_sha256", "manifest_sha256", "origin_digest",
                   "imported_package_sha256", "run_id", "artifacts", "source_file_count", "historical_context", "branch", "branch_coverage"}
        if not isinstance(provenance, dict) or not set(provenance) <= allowed:
            raise ValueError("Unsupported memory provenance schema")
        if global_entry and not set(provenance) <= {"template_sha256", "source_sha256", "pattern_sha256", "origin_digest", "imported_package_sha256", "historical_context"}:
            raise ValueError("Global method provenance may contain deidentified digests and bounded historical-context availability only")
        for key, value in provenance.items():
            if key.endswith("sha256") or key == "origin_digest":
                _hash(value, key)
            elif key == "run_id" and (not isinstance(value, str) or not IDENT.fullmatch(value)):
                raise ValueError("Invalid learning run identity")
            elif key == "source_file_count" and (type(value) is not int or value < 0):
                raise ValueError("Invalid source file count")
            elif key == "branch":
                if not company_identity(value):
                    raise ValueError("Branch-specific memory needs an explicit branch identity")
            elif key == "branch_coverage":
                if (not isinstance(value, list) or not 2 <= len(value) <= 10000
                        or any(not company_identity(branch) for branch in value)
                        or len({company_identity(branch) for branch in value}) != len(value)
                        or "branch" in provenance):
                    raise ValueError("Common method provenance needs distinct verified branch identities")
            elif key == "artifacts":
                if not isinstance(value, list):
                    raise ValueError("Invalid historical artifact list")
                for artifact in value:
                    if not isinstance(artifact, dict) or set(artifact) != {"role", "name", "sha256", "size"}:
                        raise ValueError("Invalid historical artifact schema")
                    if artifact["role"] not in {"template", "source", "report", "plan", "manifest"} or type(artifact["size"]) is not int or artifact["size"] < 0:
                        raise ValueError("Invalid historical artifact role or size")
                    _text(artifact["name"], "historical artifact name", 4096)
                    _hash(artifact["sha256"], "historical artifact")
        if "historical_context" in provenance:
            context = provenance["historical_context"]
            if (not isinstance(context, dict) or set(context) != {"template", "source"}
                    or any(not isinstance(value, str) or value not in {"provided", "not_provided"} for value in context.values())):
                raise ValueError("Historical context records only whether the original template and SOURCE were provided")
            artifacts = provenance.get("artifacts", [])
            for role, commitments in (("template", {"template_sha256", "pattern_sha256"}), ("source", {"source_sha256"})):
                selected = [a for a in artifacts if a["role"] == role]
                if context[role] == "not_provided":
                    if commitments & provenance.keys() or selected or role == "source" and "source_file_count" in provenance:
                        raise ValueError("Unavailable historical context cannot carry fabricated commitments or artifacts")
                elif not commitments <= provenance.keys():
                    raise ValueError("Provided historical context requires its retained identity commitments")
                elif not global_entry:
                    if role == "template" and (len(selected) != 1 or selected[0]["sha256"] != provenance["template_sha256"]):
                        raise ValueError("Historical template commitment must identify its one retained artifact")
                    if role == "source" and (provenance.get("source_file_count") != len(selected)
                            or len({a["name"] for a in selected}) != len(selected)
                            or provenance["source_sha256"] != fingerprint([(a["name"], a["sha256"]) for a in selected])):
                        raise ValueError("Historical SOURCE commitment must match its exact retained population")
            if not global_entry and not any(a["role"] == "report" for a in artifacts):
                raise ValueError("Historical context requires at least one retained report")

    def export(self, output_path):
        destination = checked_path(output_path, must_exist=False)
        if destination == self.data_dir or self.data_dir in destination.parents:
            raise ValueError("Save the memory backup outside all private application data so it cannot overwrite audit receipts, settings or credentials")
        checked_path(destination.parent, directory=True)
        namespace = self._namespace()
        with self._db(write=True) as db:
            entries = [self._entry(row) for row in db.execute("SELECT * FROM memory_entries WHERE " + self._owned_sql() +
                       " ORDER BY created_at,id", namespace)]
            # Internal parent links travel in the package so invalidation remains recursive.
            included = {entry["id"] for entry in entries}
            parents = {r[0]: r[1] for r in db.execute("SELECT id,parent_id FROM memory_entries WHERE parent_id IS NOT NULL AND " +
                       self._owned_sql(), namespace) if r[1] in included}
            meta = {r[0]: json.loads(r[1]) for r in db.execute("SELECT key,value FROM memory_meta")}
            history = [{**dict(row), "details": json.loads(row["details"])} for row in db.execute("SELECT * FROM memory_events ORDER BY seq")
                       if row["entry_id"] in included or row["entry_id"] is None]
        hashes = sorted({artifact["sha256"] for entry in entries for artifact in entry["provenance"].get("artifacts", [])})
        for entry in entries:
            self._validate_payload(entry["layer"], entry["payload"], entry["scope"])
            self._validate_provenance(entry["provenance"], entry["scope"] == "global")
            if entry["scope"] == "global" and entry.get("company") is not None:
                raise ValueError("Global memory export cannot include a company identity")
        manifest = {"format": "get-it-taxed-audit-memory", "schema": SCHEMA, "created_at": now(),
                    "preferences": meta, "entries": entries, "parents": parents, "history": history, "artifacts": []}
        for digest in hashes:
            path = self.artifact_path(digest)
            if digest_file(path) != digest:
                raise ValueError("Memory backup refused an altered historical artifact")
            manifest["artifacts"].append({"sha256": digest, "size": path.stat().st_size})
        payload = canonical(manifest).encode("utf-8")
        if len(payload) > MAX_MANIFEST:
            raise ValueError("Memory backup manifest exceeds the 128 MiB import budget; export is not written")
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".pending", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as package:
                package.writestr("memory.json", payload)
                for item in manifest["artifacts"]:
                    package.write(self.artifact_path(item["sha256"]), "artifacts/" + item["sha256"] + ".blob")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return {"path": str(destination), "sha256": digest_file(destination), "entries": len(entries), "artifacts": len(hashes),
                "import_policy": "Imported copies require fresh user approval; external trust labels are never inherited."}

    def import_package(self, package_path):
        with self._snapshot_batch():
            return self._import_package(package_path)

    def _import_package(self, package_path):
        path = checked_path(package_path)
        package_digest = digest_file(path)
        with zipfile.ZipFile(path) as package, tempfile.TemporaryDirectory(dir=self.root, prefix="import-") as temporary:
            names = package.namelist()
            if len(names) != len(set(names)) or "memory.json" not in names:
                raise ValueError("Memory package has duplicate or missing manifest entries")
            for info in package.infolist():
                name = info.filename
                if name != "memory.json" and not re.fullmatch(r"artifacts/[a-f0-9]{64}\.blob", name):
                    raise ValueError("Memory package contains an unsupported or traversing path")
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode) or info.is_dir():
                    raise ValueError("Memory package may not contain symbolic links or directory entries")
            manifest_info = package.getinfo("memory.json")
            if manifest_info.file_size > MAX_MANIFEST:
                raise ValueError("Memory package manifest exceeds the 128 MiB validation budget")
            manifest_path = Path(temporary) / "memory.json"
            with package.open("memory.json") as source, manifest_path.open("wb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
            manifest = _json_file(manifest_path)
            if not isinstance(manifest, dict) or set(manifest) != {"format", "schema", "created_at", "preferences", "entries", "parents", "history", "artifacts"}:
                raise ValueError("Unsupported memory package manifest schema")
            if manifest["format"] != "get-it-taxed-audit-memory" or type(manifest["schema"]) is not int or manifest["schema"] != SCHEMA:
                raise ValueError("Unsupported memory package version")
            preferences = manifest["preferences"]
            if (not isinstance(preferences, dict) or set(preferences) != {"schema", "enabled", "auto_learn"}
                    or type(preferences["schema"]) is not int or preferences["schema"] != SCHEMA
                    or any(type(preferences[key]) is not bool for key in ("enabled", "auto_learn"))):
                raise ValueError("Invalid memory package preferences schema")
            _text(manifest["created_at"], "package timestamp", 64)
            if not isinstance(manifest["entries"], list) or not isinstance(manifest["parents"], dict) or not isinstance(manifest["history"], list):
                raise ValueError("Invalid memory package entry/history structure")
            lifecycle_actions = {"created", "configured", "user_approved", "invalidated", "checkpoint",
                                 "supersedes", "deleted", "imported_history", "ranking_feedback"}
            for event in manifest["history"]:
                if (not isinstance(event, dict) or set(event) != {"seq", "entry_id", "ts", "action", "version", "details"}
                        or event["action"] not in lifecycle_actions or type(event["seq"]) is not int or event["seq"] < 1
                        or type(event["version"]) is not int or event["version"] < 0 or not isinstance(event["details"], dict)
                        or (event["entry_id"] is not None and (not isinstance(event["entry_id"], str) or not IDENT.fullmatch(event["entry_id"])))):
                    raise ValueError("Invalid memory package lifecycle event schema")
                _text(event["ts"], "lifecycle timestamp", 64)
                if event["action"] == "ranking_feedback" and (
                        event["entry_id"] is None
                        or set(event["details"]) != {"useful", "financial_correctness_claim"}
                        or type(event["details"]["useful"]) is not bool
                        or event["details"]["financial_correctness_claim"] is not False):
                    raise ValueError("Invalid memory ranking feedback")
            artifacts = {}
            for item in manifest["artifacts"]:
                if not isinstance(item, dict) or set(item) != {"sha256", "size"} or type(item["size"]) is not int or item["size"] < 0:
                    raise ValueError("Invalid memory package artifact metadata")
                digest = _hash(item["sha256"], "package artifact")
                if digest in artifacts:
                    raise ValueError("Duplicate memory package artifact identity")
                artifacts[digest] = item["size"]
            if set(names) != {"memory.json", *("artifacts/" + h + ".blob" for h in artifacts)}:
                raise ValueError("Memory package does not match its exact artifact manifest")
            if sum(artifacts.values()) > shutil.disk_usage(self.root).free:
                raise ValueError("Insufficient local disk space to retain this historical memory package")
            entries, old_ids = [], set()
            expected_keys = {"id", "version", "layer", "state", "trust", "scope", "company", "created_at", "updated_at", "origin", "parent_id", "title", "payload", "provenance"}
            for entry in manifest["entries"]:
                if not isinstance(entry, dict) or not set(entry) <= expected_keys or not expected_keys - {"parent_id"} <= set(entry):
                    raise ValueError("Invalid memory package entry schema")
                ident = entry["id"]
                if not isinstance(ident, str) or not IDENT.fullmatch(ident) or ident in old_ids:
                    raise ValueError("Invalid or duplicated memory entry identity")
                old_ids.add(ident)
                if entry["layer"] not in LAYERS or entry["state"] not in STATES or entry["trust"] not in TRUST or entry["scope"] not in {"company", "global"}:
                    raise ValueError("Unsupported imported memory classification")
                if type(entry["version"]) is not int or entry["version"] < 1:
                    raise ValueError("Invalid memory entry version")
                for field in ("title", "origin", "created_at", "updated_at"):
                    _text(entry[field], "imported " + field, 1024)
                if entry["scope"] == "company" and not company_identity(entry["company"]):
                    raise ValueError("Imported company memory requires an exact company identity")
                if entry["scope"] == "global" and (entry["company"] is not None or entry["layer"] not in {"procedural", "semantic", "corrective"}):
                    raise ValueError("Global entries cannot include company evidence")
                self._validate_payload(entry["layer"], entry["payload"], entry["scope"])
                self._validate_provenance(entry["provenance"], entry["scope"] == "global")
                for artifact in entry["provenance"].get("artifacts", []):
                    if artifacts.get(artifact["sha256"]) != artifact["size"]:
                        raise ValueError("Memory entry refers to an absent or mismatched historical artifact")
                entries.append(entry)
            parents = manifest["parents"]
            if any(child not in old_ids or parent not in old_ids or child == parent for child, parent in parents.items()):
                raise ValueError("Invalid imported memory lineage")
            by_id = {entry["id"]: entry for entry in entries}
            for entry in entries:
                if "parent_id" in entry and entry["parent_id"] != parents.get(entry["id"]):
                    raise ValueError("Imported memory lineage disagrees with its entry metadata")
            for child, parent in parents.items():
                downstream, upstream = by_id[child], by_id[parent]
                if downstream["scope"] == "company" and (upstream["scope"] != "company"
                        or company_identity(downstream["company"]) != company_identity(upstream["company"])):
                    raise ValueError("Imported memory lineage cannot cross company identities or make private evidence a child of a global method")
            for ident in parents:
                seen, node = set(), ident
                while node in parents:
                    if node in seen:
                        raise ValueError("Cyclic imported memory lineage")
                    seen.add(node)
                    node = parents[node]
            # Stream to fixed local filenames, validate all bytes before inserting entries.
            validated = []
            for digest, expected_size in artifacts.items():
                info = package.getinfo("artifacts/" + digest + ".blob")
                if info.file_size != expected_size:
                    raise ValueError("Memory package artifact size differs from its manifest")
                destination = Path(temporary) / (digest + ".blob")
                h, count = hashlib.sha256(), 0
                with package.open(info) as source, destination.open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        count += len(chunk)
                        if count > expected_size:
                            raise ValueError("Memory package artifact exceeds its declared size")
                        h.update(chunk)
                        target.write(chunk)
                if h.hexdigest() != digest or count != expected_size:
                    raise ValueError("Memory package artifact failed SHA-256 validation")
                validated.append((digest, destination))
            for digest, source in validated:
                retained = self._snapshot(source, "source")
                if retained["sha256"] != digest:
                    raise ValueError("Imported artifact changed before commit")
            identities = {}
            with self._db(write=True) as db:
                for entry in entries:
                    payload = dict(entry["payload"])
                    if entry["layer"] == "episodic":
                        payload["basis"] = "historical_example"
                        payload["independently_verified"] = False
                        payload["note"] = "Imported historical episode. Its previous trust labels do not establish independent correctness on this installation."
                    elif entry["layer"] in {"procedural", "semantic", "corrective"} and payload["basis"] != "user_mapping":
                        payload["basis"] = "historical_pattern"
                    provenance = {**entry["provenance"], "imported_package_sha256": package_digest}
                    identities[entry["id"]] = self._insert(db, entry["layer"], entry["company"], payload, provenance,
                        trust="pending", scope=entry["scope"], origin="package_import", title=entry["title"], state=entry["state"])
                for child, parent in parents.items():
                    db.execute("UPDATE memory_entries SET parent_id=? WHERE id=?", (identities[parent], identities[child]))
                # Preserve old lifecycle as inspectable, nonauthoritative history; it
                # cannot overwrite the new pending state or issue approvals.
                for event in manifest["history"]:
                    if not isinstance(event, dict) or event.get("entry_id") not in identities:
                        continue
                    action = event.get("action")
                    self._event(db, identities[event["entry_id"]], "imported_history", 1,
                                {"previous_action": action, "previous_version": event.get("version") if type(event.get("version")) is int else 0})
        return {"imported": len(identities), "entry_ids": list(identities.values()), "trust": "pending", "sha256": package_digest}

    def dispatch(self, method, params=None):
        params = params or {}
        if not isinstance(params, dict):
            raise ValueError("Memory request parameters must be an object")
        allowed = {
            "memory.status": set(), "memory.configure": {"enabled", "auto_learn"},
            "memory.list": {"layer", "state", "company", "offset", "limit"}, "memory.get": {"id"},
            "memory.import_history": {"template_path", "source_path", "report_paths", "company", "title"},
            "memory.approve": {"id", "scope"}, "memory.invalidate": {"id", "reason"},
            "memory.add_mapping": {"company", "mapping_kind", "logical", "physical", "schema_headers"},
            "memory.correct": {"id", "category", "note"}, "memory.delete": {"id"},
            "memory.feedback": {"id", "useful"},
            "memory.export": {"output_path"}, "memory.backup": {"output_path"}, "memory.import": {"package_path"},
        }
        if method not in allowed or not set(params) <= allowed[method]:
            raise ValueError("Unknown memory operation or unsupported parameters")
        if method == "memory.status":
            return self.status()
        if method == "memory.configure":
            return self.configure(**params)
        if method == "memory.list":
            return self.list(**params)
        if method == "memory.get":
            return self.get(params.get("id"))
        if method == "memory.import_history":
            required = {"report_paths", "company"}
            if not required <= set(params):
                raise ValueError("Historical import requires a company and completed reports; the original master and SOURCE are optional")
            return self.import_history(**params)
        if method == "memory.approve":
            return self.approve(params.get("id"), params.get("scope"))
        if method == "memory.add_mapping":
            if not {"company", "mapping_kind", "logical", "physical"} <= set(params):
                raise ValueError("A company mapping requires its kind and both labels")
            return self.add_mapping(**params)
        if method == "memory.invalidate":
            return self.invalidate(params.get("id"), params.get("reason", "User invalidated this memory"))
        if method == "memory.correct":
            return self.correct(params.get("id"), params.get("category"), params.get("note"))
        if method == "memory.feedback":
            return self.feedback(params.get("id"), params.get("useful"))
        if method == "memory.delete":
            return self.delete(params.get("id"))
        if method in {"memory.export", "memory.backup"}:
            return self.export(params.get("output_path"))
        return self.import_package(params.get("package_path"))
