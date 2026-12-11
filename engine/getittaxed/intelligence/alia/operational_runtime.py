"""Execute bounded preparation using the existing source reader and AICL index.

Preparation is replaceable advice. It never writes an audit's input files,
receipts, settings, plans, model pins or financial results.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import multiprocessing as mp
from multiprocessing.connection import wait
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time

from getittaxed.audit_memory import checked_path
from getittaxed.config import atomic_json
from getittaxed.intelligence.store import canonical, digest, normalized
from getittaxed.intelligence.resources import process_rss, resources as memory_resources
from .lifecycle import private_root, read_private_json
from .optimization import resource_proposal, schedule_proposal
from .policy import PolicyStore


ACTIVE_RUNS = frozenset({"queued", "indexing", "planning", "running", "waiting", "partial"})
KINDS = frozenset({"source_prepare", "source_refresh", "compaction"})


def _read(path, limit=64 * 1024**2):
    return read_private_json(path, limit=limit)


def _sha(path):
    with checked_path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _scope_epoch(store, key):
    with store.db() as database:
        row = database.execute("SELECT epoch FROM alia_cognitive_epochs WHERE scope=?", (key,)).fetchone()
    return row[0] if row else 0


def _tree_signature(root, maximum, *, cancelled=lambda: False):
    """A bounded change hint; every admitted refresh still hashes real bytes."""
    root = checked_path(root, directory=True)
    fingerprint, population, size, reparse_points = hashlib.sha256(), 0, 0, 0
    pending = [root]
    while pending:
        if cancelled():
            raise InterruptedError("Source preparation yielded.")
        directory = pending.pop()
        with os.scandir(directory) as entries:
            ordered = []
            for entry in entries:
                if population + len(ordered) >= maximum:
                    raise ValueError("Source preparation reached its configured entry budget.")
                ordered.append(entry)
            for entry in sorted(ordered, key=lambda value: value.name):
                if cancelled():
                    raise InterruptedError("Source preparation yielded.")
                population += 1
                if population > maximum:
                    raise ValueError("Source preparation reached its configured entry budget.")
                # Windows directory enumeration can return stale NTFS metadata.
                # Read current no-follow metadata once, then use that same
                # result for both admission/type checks and the change hint.
                status = os.stat(entry.path, follow_symlinks=False)
                if stat.S_ISLNK(status.st_mode):
                    # The normal reader reports links as unsupported. Never
                    # follow one while checking the authorized folder.
                    fingerprint.update(canonical([str(Path(entry.path).relative_to(root)), "link"]).encode())
                    continue
                if getattr(status, "st_file_attributes", 0) & 0x400:
                    reparse_points += 1
                    fingerprint.update(canonical([str(Path(entry.path).relative_to(root)), "reparse"]).encode())
                    continue
                if stat.S_ISDIR(status.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(status.st_mode):
                    size += status.st_size
                fingerprint.update(canonical([str(Path(entry.path).relative_to(root)), status.st_mode,
                    status.st_size, status.st_mtime_ns, status.st_ctime_ns]).encode())
    return {"sha256": fingerprint.hexdigest(), "entries": population, "bytes": size, "reparse_points": reparse_points,
            "basis": "metadata_change_hint_audits_still_rehash_current_sources"}


def _bounded_tree_bytes(root, maximum):
    if not Path(root).exists():
        return 0
    total, seen, pending = 0, 0, [checked_path(root, directory=True)]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    seen += 1
                    if seen > maximum:
                        raise ValueError("The preparation cache reached its entry budget.")
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except FileNotFoundError:
                        pass  # The shared reader publishes/removes staging files.
        except FileNotFoundError:
            pass
    return total


class OperationalRuntime:
    def __init__(self, service, *, policy=None):
        self.service, self.store = service, service.store
        self.policy = policy or PolicyStore(self.store.data_dir)
        self.root = checked_path(private_root(self.store.data_dir) / "preparation", directory=True, must_exist=False)
        self.root.mkdir(mode=0o700, exist_ok=True)
        if os.name != "nt":
            if self.root.stat().st_uid != os.getuid():
                raise PermissionError("Source preparation belongs to another OS user.")
            self.root.chmod(0o700)
        # The cognitive service owns scope generations and the proposal APIs.
        self.cognitive = service.cognitive
        self._adaptation = {"status": "not_measured", "configuration_changed": False}
        self._cursor = 0
        with self.store.db() as database:
            database.executescript("""
                CREATE TABLE IF NOT EXISTS alia_operation_jobs(
                    id TEXT PRIMARY KEY,scope TEXT NOT NULL,kind TEXT NOT NULL,state TEXT NOT NULL,
                    passes INTEGER NOT NULL,failures INTEGER NOT NULL,created REAL NOT NULL,next_attempt REAL NOT NULL,
                    payload TEXT NOT NULL,result TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS alia_operation_ready ON alia_operation_jobs(scope,state,next_attempt);
                CREATE TABLE IF NOT EXISTS alia_operation_receipts(
                    id TEXT PRIMARY KEY,scope TEXT NOT NULL,state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS alia_source_permissions(
                    id TEXT PRIMARY KEY,scope TEXT NOT NULL,state TEXT NOT NULL,epoch INTEGER NOT NULL,
                    authorization TEXT NOT NULL,policy_epoch REAL,payload TEXT NOT NULL);
            """)

    def _context(self, params):
        return self.cognitive._context(params)

    def _run_record(self, run_id, scope):
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("Select an existing audit with captured source evidence.")
        directory = checked_path(self.store.data_dir / "runs" / run_id, directory=True)
        record = _read(directory / "run.json", limit=4 * 1024**2)
        config = record.get("intelligence_config", {})
        if (record.get("demonstration") or record.get("model_acceptance") or record.get("intelligence_contract") != 1
                or not record.get("intelligence_namespace_available", True)
                or any(normalized(config.get(key, "")) != scope[key] for key in ("organization_id", "user_id"))):
            raise ValueError("The selected run has no admitted source preparation scope.")
        with self.store.db() as database:
            pin = database.execute("SELECT 1 FROM pins WHERE scope=? AND run_id=?", (scope["key"], run_id)).fetchone()
        if not pin:
            raise ValueError("The selected run has no pinned learning evidence in this scope.")
        expected = record.get("source_capture", {}).get("inventory_file_sha256")
        commitment_path = directory / "input-commitment.json"
        if commitment_path.exists():
            commitment = _read(commitment_path)
            if commitment.get("inventory_file_sha256") != expected:
                raise ValueError("The retained source commitment changed.")
        if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
            raise ValueError("The selected run has no committed source inventory.")
        return directory, record, expected

    def register_selected_source(self, run_id, company="", branch="", expected_scope=None):
        policy = self.policy.get()
        if not policy["prepare_selected_sources"] or not policy["onboarding_completed"]:
            return {"status": "not_authorized", "source_id": None}
        scope, _, _, _ = self._context({"company": company, "branch": branch, "expected_scope": expected_scope})
        _, record, _ = self._run_record(run_id, scope)
        try:
            selected = datetime.fromisoformat(record["created_at"]).timestamp()
        except (ValueError, KeyError, TypeError):
            return {"status": "not_authorized", "reason": "selection_time_unavailable"}
        if selected < policy["source_permission_epoch"]:
            return {"status": "not_authorized", "reason": "selection_predates_permission"}
        return self._authorize(run_id, scope, explicit=False)

    def _authorize(self, run_id, scope, *, explicit):
        directory, record, expected = self._run_record(run_id, scope)
        inventory = self._inventory({"run_id": run_id, "inventory_sha256": expected}, scope, verify=False)
        root = checked_path(record.get("source_capture", {}).get("path", ""), directory=True)
        if (str(root) != inventory.get("root") or root == self.store.data_dir
                or self.store.data_dir.is_relative_to(root) or root.is_relative_to(self.store.data_dir)):
            raise ValueError("Source preparation needs the original selected folder outside private application data.")
        source_id = digest([scope["key"], str(root)])
        policy = self.policy.get()
        with self.store.db() as database:
            database.execute("BEGIN IMMEDIATE")
            previous = database.execute("SELECT * FROM alia_source_permissions WHERE id=? AND scope=?", (source_id, scope["key"])).fetchone()
            if not previous and database.execute("SELECT count(*) FROM alia_source_permissions WHERE scope=? AND state='authorized'", (scope["key"],)).fetchone()[0] >= 32:
                raise ValueError("Revoke an existing folder before exceeding the 32-folder preparation budget for this scope.")
            if previous and previous["state"] == "revoked" and not explicit:
                return {"status": "revoked", "source_id": source_id}
            if (previous and previous["state"] == "authorized" and not explicit
                    and previous["policy_epoch"] == policy["source_permission_epoch"]):
                return {"status": "authorized", "source_id": source_id, "changed": False}
            epoch = (previous["epoch"] if previous else 0) + 1
            payload = {"root": str(root), "run_id": run_id, "source_sha256": inventory["sha256"],
                       "inventory_sha256": expected, "scope_identity": scope, "consecutive_failures": 0,
                       "authorized_epoch": time.time(), "last_scan": None}
            database.execute("INSERT OR REPLACE INTO alia_source_permissions VALUES(?,?,?,?,?,?,?)",
                (source_id, scope["key"], "authorized", epoch, "explicit" if explicit else "new_selection_policy",
                 policy["source_permission_epoch"], canonical(payload)))
        return {"status": "authorized", "source_id": source_id, "changed": True}

    def _source(self, identity, scope):
        with self.store.db() as database:
            row = database.execute("SELECT * FROM alia_source_permissions WHERE id=? AND scope=?", (identity, scope)).fetchone()
        if row is None:
            raise ValueError("That source permission does not belong to this learning scope.")
        return {**dict(row), "payload": json.loads(row["payload"])}

    def _source_allowed(self, source):
        policy = self.policy.get()
        return (source["state"] == "authorized" and source["payload"].get("consecutive_failures", 0) < 4
            and (source["authorization"] == "explicit" or (policy["prepare_selected_sources"]
                 and source["policy_epoch"] == policy["source_permission_epoch"])))

    def _valid(self, job):
        config, policy = self.service.config(), self.policy.get()
        scope = job["payload"]["scope_identity"]
        if (not config["enabled"] or not config["auto_learn"] or not config["background_learning"] or not policy["proactive"]
                or not self.cognitive._current(scope, job["payload"]["epoch"])):
            return False
        if job["payload"].get("source_id"):
            try:
                source = self._source(job["payload"]["source_id"], job["scope"])
            except ValueError:
                return False
            if not self._source_allowed(source) or source["epoch"] != job["payload"]["source_epoch"]:
                return False
        elif job["kind"] == "source_prepare" and job["payload"].get("source_sha256"):
            if self.cognitive._read_context(job["scope"]).get("source_hash") != job["payload"]["source_sha256"]:
                return False
        with self.store.db() as database:
            row = database.execute("SELECT state FROM alia_operation_jobs WHERE id=?", (job["id"],)).fetchone()
        return bool(row and row[0] not in {"cancelled", "failed"})

    def _enqueue(self, scope, kind, key, payload):
        if kind not in KINDS or not isinstance(payload, dict):
            raise ValueError("Unknown operational preparation job.")
        identity = digest([scope["key"], kind, key, _scope_epoch(self.store, scope["key"])])
        value = {**payload, "scope_identity": scope, "epoch": _scope_epoch(self.store, scope["key"])}
        with self.store.db() as database:
            if database.execute("SELECT 1 FROM alia_operation_receipts WHERE id=? AND scope=?", (identity, scope["key"])).fetchone():
                return identity
            database.execute("INSERT OR IGNORE INTO alia_operation_jobs VALUES(?,?,?,'queued',0,0,?,0,?,?)",
                (identity, scope["key"], kind, time.time(), canonical(value), "{}"))
        return identity

    @staticmethod
    def _job(row):
        return {**dict(row), "payload": json.loads(row["payload"]), "result": json.loads(row["result"])}

    def recover(self):
        scopes = self.store.namespace_scopes(self.store.scope())
        changed = 0
        with self.store.db() as database:
            for scope in scopes:
                for row in database.execute("SELECT id,payload FROM alia_operation_jobs WHERE scope=? AND state='running'", (scope["key"],)).fetchall():
                    payload = json.loads(row["payload"])
                    if payload.get("source_id"):
                        try:
                            source = self._source(payload["source_id"], scope["key"])
                        except ValueError:
                            database.execute("UPDATE alia_operation_jobs SET state='cancelled' WHERE id=?", (row["id"],))
                            continue
                        source["payload"]["consecutive_failures"] = source["payload"].get("consecutive_failures", 0) + 1
                        database.execute("UPDATE alia_source_permissions SET payload=? WHERE id=? AND epoch=?",
                                         (canonical(source["payload"]), source["id"], payload["source_epoch"]))
                changed += database.execute("UPDATE alia_operation_jobs SET state=CASE WHEN failures>=3 THEN 'failed' ELSE 'queued' END,"
                    "failures=failures+1,next_attempt=0,result=? WHERE scope=? AND state='running'",
                    (canonical({"status": "interrupted", "success_assumed": False}), scope["key"])).rowcount
        return {"recovered_operations": changed}

    def schedule(self, *, maximum_scopes=8):
        policy = self.policy.get()
        if not policy["proactive"] or not self.service.config()["enabled"]:
            return {"scheduled": 0}
        count = 0
        scopes = self.store.namespace_scopes(self.store.scope())
        start = self._cursor % max(1, len(scopes))
        ordered = scopes[start:] + scopes[:start]
        self._cursor += min(maximum_scopes, len(scopes))
        for scope in ordered[:maximum_scopes]:
            context = self.cognitive._read_context(scope["key"])
            with self.store.db() as database:
                pins = [row[0] for row in database.execute("SELECT run_id FROM pins WHERE scope=? ORDER BY rowid DESC LIMIT 16", (scope["key"],))]
                sources = [self._source(row[0], scope["key"]) for row in database.execute(
                    "SELECT id FROM alia_source_permissions WHERE scope=? AND state='authorized' LIMIT 32", (scope["key"],))]
                active = [self._job(row) for row in database.execute("SELECT * FROM alia_operation_jobs WHERE scope=? AND state IN ('queued','running','deferred')",
                                                                    (scope["key"],))]
            for run_id in pins:
                try:
                    _, record, expected = self._run_record(run_id, scope)
                    if record.get("status") in ACTIVE_RUNS:
                        continue
                    source_hash = context.get("source_hash")
                    if not source_hash:
                        continue
                    # The bounded child validates the full inventory and hashes
                    # its retained handles. Never walk a large source inventory
                    # in the scheduler that must yield immediately to an audit.
                    self._enqueue(scope, "source_prepare", [expected, source_hash], {"run_id": run_id,
                        "inventory_sha256": expected, "source_sha256": source_hash})
                    count += 1
                    break
                except (OSError, ValueError, KeyError):
                    continue
            for source in sources:
                if not self._source_allowed(source):
                    continue
                interval = int(time.time() // policy["preparation_poll_seconds"])
                if not any(row["kind"] == "source_refresh" and row["payload"].get("source_id") == source["id"] for row in active):
                    self._enqueue(scope, "source_refresh", [source["id"], source["epoch"], interval],
                        {"source_id": source["id"], "source_epoch": source["epoch"]})
                if source["payload"].get("prepared_inventory"):
                    prepared = source["payload"]
                    self._enqueue(scope, "source_prepare", [source["id"], source["epoch"], prepared["prepared_sha256"]],
                        {"source_id": source["id"], "source_epoch": source["epoch"],
                         "prepared_inventory": prepared["prepared_inventory"], "inventory_sha256": prepared["prepared_sha256"]})
                count += 1
            if not any(row["kind"] == "compaction" for row in active):
                self._enqueue(scope, "compaction", int(time.time() // policy["experiment_interval_seconds"]), {})
            count += 1
        return {"scheduled": count}

    def _inventory(self, payload, scope, *, verify=True):
        if payload.get("run_id"):
            directory, _, expected = self._run_record(payload["run_id"], scope)
            path = directory / "source-inventory.json"
            if expected != payload["inventory_sha256"]:
                raise ValueError("The preparation job's retained input commitment changed.")
        else:
            path = checked_path(self.root / payload["prepared_inventory"])
            directory = self.root
            if not path.is_relative_to(directory):
                raise ValueError("Prepared source evidence escaped private application storage.")
        if _sha(path) != payload["inventory_sha256"]:
            raise ValueError("The source inventory failed its content commitment.")
        inventory = _read(path)
        for file in inventory.get("files", []):
            if file.get("snapshot_path") and not checked_path(file["snapshot_path"]).is_relative_to(directory):
                raise ValueError("Prepared evidence must remain in its authorized private snapshot.")
        for table in inventory.get("tables", []):
            if not checked_path(table["data_path"]).is_relative_to(directory):
                raise ValueError("Prepared row stores must remain in their authorized private snapshot.")
        if verify:
            budget = self.policy.get()["preparation_max_bytes"]
            handles = {row.get("snapshot_path") for row in inventory.get("files", []) if row.get("snapshot_path")}
            handles.update(row["data_path"] for row in inventory.get("tables", []))
            if sum(checked_path(path).stat().st_size for path in handles) > budget:
                raise ValueError("The retained preparation population exceeds the configured byte budget.")
            from getittaxed.sources import verify_inventory_integrity
            verify_inventory_integrity(inventory, require_current_reader=True)
        return inventory

    def _protected_ids(self, scope):
        from getittaxed.intelligence.source_index import SourceIndex
        collections, protected = set(), set()
        with self.store.db() as database:
            pins = list(database.execute("SELECT run_id,payload FROM pins WHERE scope=?", (scope["key"],)))
        for pin in pins:
            snapshot = json.loads(pin["payload"])
            protected.update(snapshot.get("source_item_ids", []))
            try:
                _, record, expected = self._run_record(pin["run_id"], scope)
                if record.get("status") in ACTIVE_RUNS:
                    inventory = self._inventory({"run_id": pin["run_id"], "inventory_sha256": expected}, scope, verify=False)
                    collections.add(SourceIndex.collection(inventory))
            except (OSError, ValueError, KeyError):
                # Missing pin evidence cannot establish permission to evict a
                # cache entry potentially used by that retained invocation.
                return None
        with self.store.db() as database:
            for collection in collections:
                protected.update(row[0] for row in database.execute("SELECT id FROM source_items WHERE scope=? AND collection=?",
                                                                    (scope["key"], collection)))
        if len(protected) > min(10000, self.service.config()["source_index_max_items"]):
            return None
        return protected

    def _prepare(self, inventory, scope, config, cancelled):
        from getittaxed.intelligence.source_index import SourceIndex
        from getittaxed.intelligence.integration import _source_row, _table_features, _document_features, _bounded_text
        index = SourceIndex(self.store)
        protected = self._protected_ids(scope)
        if protected is None:
            return {"status": "deferred", "reason": "pinned_cache_population_unavailable", "complete": False}
        value = index.sample(inventory, scope=scope["key"], maximum=config["max_items"],
            per_table=config["sample_rows_per_table"], text_limit=config["max_text_chars"], config=config,
            row_builder=lambda table, row: _source_row(table, row, config["max_text_chars"], config["max_items"], config["max_numeric_groups"]),
            table_builder=lambda table: {"id": str(table["id"]), "text": _bounded_text([table.get("sheet"), *table.get("columns", [])], config["max_text_chars"]),
                                         "evidence": {"table_id": str(table["id"])}, "features": _table_features(table)},
            file_builder=lambda file, position: {"id": "file:" + str(position), "features": _document_features(file), "text": ""},
            cancelled=cancelled, protected_ids=protected)
        sampling = value["sampling"]
        if sampling["read_errors"]:
            return {"status": "failed", "reason": "source_index_processing_failure", "errors": len(sampling["read_errors"])}
        return {"status": "completed" if sampling["complete"] else "partial", "complete": sampling["complete"],
                "source_sha256": inventory["sha256"], "rows_examined": sampling["rows_examined"],
                "indexed_items": sampling["indexed_items"], "tables_fully_scanned": sampling["tables_fully_scanned"],
                "cumulative_sequential_rows": sampling["cumulative_sequential_rows"],
                "feature_bytes": sampling["retained_feature_payload_bytes"], "financial_population_changed": False}

    def execute(self, job, config, *, cancelled=lambda: False):
        """Trusted subprocess entry; callers cannot supply an executable job."""
        scope = job["payload"]["scope_identity"]
        stopped = lambda: cancelled() or not self._valid(job)
        if stopped():
            raise InterruptedError("The preparation permission or scope changed.")
        if job["kind"] == "source_prepare":
            inventory = self._inventory(job["payload"], scope)
            if job["payload"].get("source_sha256") and inventory["sha256"] != job["payload"]["source_sha256"]:
                return {"status": "completed", "skipped": True, "reason": "retained_source_not_current",
                        "financial_population_changed": False}
            return self._prepare(inventory, scope, config, stopped)
        if job["kind"] == "source_refresh":
            source = self._source(job["payload"]["source_id"], job["scope"])
            private = checked_path(self.root / source["id"], directory=True, must_exist=False)
            private.mkdir(mode=0o700, exist_ok=True)
            signature = _tree_signature(source["payload"]["root"], config["source_index_max_items"], cancelled=stopped)
            if signature["reparse_points"]:
                return {"status": "deferred", "reason": "unsupported_reparse_entry", "financial_population_changed": False}
            budget = self.policy.get()["preparation_max_bytes"]
            if signature["bytes"] > budget:
                return {"status": "deferred", "reason": "source_byte_budget", "observed_bytes": signature["bytes"]}
            if signature["sha256"] == (source["payload"].get("last_scan") or {}).get("sha256"):
                return {"status": "completed", "changed": False, "metadata_entries": signature["entries"],
                        "financial_population_changed": False}
            from getittaxed.sources import index_sources, verify_inventory_integrity
            evidence = checked_path(private / "evidence", directory=True, must_exist=False)
            checked_path(evidence / "shards", directory=True, must_exist=False)
            checked_path(evidence / "source-index-locations.sqlite3", must_exist=False)
            inventory = index_sources(source["payload"]["root"], evidence,
                emit=lambda unused: (_ for _ in ()).throw(InterruptedError("Source preparation yielded.")) if stopped() else None)
            if stopped():
                raise InterruptedError("Source preparation yielded.")
            verify_inventory_integrity(inventory, require_current_reader=True)
            if inventory.get("root") != source["payload"]["root"]:
                raise ValueError("The selected source folder changed during preparation.")
            path = private / (inventory["sha256"] + ".json")
            atomic_json(path, inventory)
            result = self._prepare(inventory, scope, config, stopped)
            if stopped():
                raise InterruptedError("Source preparation yielded.")
            with self.store.db() as database:
                database.execute("BEGIN IMMEDIATE")
                current = database.execute("SELECT state,epoch,payload FROM alia_source_permissions WHERE id=? AND scope=?",
                                           (source["id"], scope["key"])).fetchone()
                if not current or current["state"] != "authorized" or current["epoch"] != source["epoch"] or stopped():
                    raise InterruptedError("Source permission was revoked during preparation.")
                updated = json.loads(current["payload"])
                updated.update(last_scan=signature if result["status"] != "failed" else None, source_sha256=inventory["sha256"],
                    prepared_inventory=path.relative_to(self.root).as_posix(), prepared_sha256=_sha(path))
                if result["status"] != "failed":
                    updated["consecutive_failures"] = 0
                database.execute("UPDATE alia_source_permissions SET payload=? WHERE id=? AND scope=?",
                                 (canonical(updated), source["id"], scope["key"]))
                # Only this newly committed inventory can continue coverage.
                database.execute("UPDATE alia_operation_jobs SET state='cancelled' WHERE scope=? AND kind='source_prepare' "
                    "AND state IN ('queued','deferred') AND json_extract(payload,'$.source_id')=? "
                    "AND json_extract(payload,'$.inventory_sha256')<>?", (scope["key"], source["id"], updated["prepared_sha256"]))
            template = self.cognitive._read_context(scope["key"]).get("template")
            self.cognitive.capture(company=scope["company"], branch=scope.get("branch", ""),
                inventory=inventory, template=template, expected_scope=scope["key"])
            return {"status": "failed" if result["status"] == "failed" else "completed", "changed": True, "source_sha256": inventory["sha256"],
                    "metadata_entries": signature["entries"], "source_errors": len(inventory["errors"]),
                    "source_status": "partial" if inventory["errors"] else "captured",
                    "index": result, "financial_population_changed": False, "audit_inputs_changed": False}
        if job["kind"] == "compaction":
            from getittaxed.intelligence.source_index import SourceIndex
            SourceIndex(self.store)
            protected = self._protected_ids(scope)
            if protected is None:
                return {"status": "deferred", "reason": "pinned_cache_population_unavailable"}
            plan = self.cognitive.operations.cache_plan(scope["key"], pinned_ids=protected)
            deleted = 0
            with self.store.db() as database:
                database.execute("BEGIN IMMEDIATE")
                # Recompute after acquiring the write transaction. Other
                # connections may read its snapshot but cannot change a row
                # between this proposal and its exact application.
                plan = self.cognitive.operations.cache_plan(scope["key"], pinned_ids=protected)
                for candidate in plan.get("eviction_candidates", []):
                    if stopped():
                        raise InterruptedError("Cache maintenance yielded.")
                    if candidate["id"] not in protected:
                        deleted += database.execute("DELETE FROM source_items WHERE scope=? AND id=?", (scope["key"], candidate["id"])).rowcount
                database.execute("DELETE FROM source_terms WHERE scope=? AND NOT EXISTS (SELECT 1 FROM source_items i "
                    "WHERE i.scope=source_terms.scope AND i.collection=source_terms.collection AND i.id=source_terms.id)", (scope["key"],))
                if stopped():
                    raise InterruptedError("Cache maintenance yielded.")
            compacted = self.store.compact(scope["key"])
            with self.store.db() as database:
                database.execute("DELETE FROM alia_operation_jobs WHERE scope=? AND state IN ('completed','cancelled') AND id NOT IN "
                    "(SELECT id FROM alia_operation_jobs WHERE scope=? ORDER BY created DESC LIMIT ?)",
                    (scope["key"], scope["key"], config["max_events"]))
            return {"status": "completed", "evicted_features": deleted, "protected_items": len(protected),
                    "before_bytes": compacted["before_bytes"], "after_bytes": compacted["after_bytes"],
                    "anti_replay_receipts_retained": True, "financial_evidence_deleted": False}
        raise ValueError("Unknown operational preparation job.")

    def _adapt(self, observed):
        config = self.service.config()
        telemetry = {**memory_resources(config), **observed}
        gate = self.service.background._gate(config, telemetry)
        if gate:
            self._adaptation = {"status": "deferred", "reason": gate, "configuration_changed": False,
                                "active_run_changed": False}
            return None
        proposal = resource_proposal(config, telemetry)
        if proposal["status"] != "available":
            self._adaptation = proposal
            return None
        budget = min(config["max_memory_mb"] * 1024**2,
                     max(0, telemetry["available_bytes"] - config["memory_reserve_mb"] * 1024**2))
        scale = max(.1, min(1., (config["background_max_cpu_percent"] - telemetry.get("cpu_percent", 0))
                            / config["background_max_cpu_percent"])) if config["resource_adaptation"] else 1.
        adapted = {**config, "source_scan_rows": max(16, int(config["source_scan_rows"] * scale)),
                   "max_memory_mb": max(16, int(budget // 1024**2))}
        self._adaptation = {**proposal, "applied": True, "actual_workers": 1,
            "source_scan_rows": adapted["source_scan_rows"], "worker_memory_budget_bytes": budget,
            "configuration_changed": False, "active_run_changed": False,
            "enforcement": "isolated process deadline and sampled resident-memory/disk guard"}
        return adapted

    def tick(self, *, resources, cancelled=lambda: False):
        if cancelled() or not self.policy.get()["proactive"]:
            return {"status": "deferred", "reason": "permission_or_foreground"}
        config = self._adapt(resources)
        if config is None:
            return {"status": "deferred", "reason": "resources", "resource_adaptation": self._adaptation}
        self.schedule()
        scopes = self.store.namespace_scopes(self.store.scope())
        with self.store.db() as database:
            ready = []
            for scope in scopes:
                ready.extend(self._job(row) for row in database.execute("SELECT * FROM alia_operation_jobs "
                    "WHERE scope=? AND state IN ('queued','deferred') AND next_attempt<=? AND failures<4 ORDER BY created LIMIT 32",
                    (scope["key"], time.time())))
        if not ready:
            return {"status": "idle", "resource_adaptation": self._adaptation}
        ranked = schedule_proposal([{**row, "kind": "source_refresh" if row["kind"] == "source_prepare" else row["kind"],
                                     "created_epoch": row["created"]} for row in ready[:1024]], maximum=1)
        identity = ranked["proposed_start_ids"][0]
        job = next(row for row in ready if row["id"] == identity)
        if not self._valid(job):
            with self.store.db() as database:
                database.execute("UPDATE alia_operation_jobs SET state='cancelled' WHERE id=?", (identity,))
            return {"status": "cancelled", "job_id": identity, "reason": "permission_or_scope_changed"}
        with self.store.db() as database:
            changed = database.execute("UPDATE alia_operation_jobs SET state='running',passes=passes+1 WHERE id=? AND state IN ('queued','deferred')",
                                       (identity,)).rowcount
        if not changed:
            return {"status": "deferred", "reason": "job_already_claimed"}
        result = self._isolated(job, config, cancelled=cancelled)
        result["resource_adaptation"] = dict(self._adaptation)
        state = "completed" if result.get("status") == "completed" else "deferred"
        failures = job["failures"] + int(result.get("status") == "failed")
        if failures >= 4:
            state = "failed"
        if not self._valid(job):
            state = "cancelled"
        with self.store.db() as database:
            database.execute("UPDATE alia_operation_jobs SET state=?,failures=?,next_attempt=?,result=? WHERE id=? AND state='running'",
                (state, failures, time.time() + self.policy.get()["preparation_poll_seconds"], canonical(result), identity))
            if state in {"completed", "failed", "cancelled"}:
                database.execute("INSERT OR REPLACE INTO alia_operation_receipts VALUES(?,?,?)", (identity, job["scope"], state))
            if job["payload"].get("source_id") and result.get("status") == "failed":
                row = database.execute("SELECT payload,epoch FROM alia_source_permissions WHERE id=? AND scope=?",
                                       (job["payload"]["source_id"], job["scope"])).fetchone()
                if row and row["epoch"] == job["payload"]["source_epoch"]:
                    payload = json.loads(row["payload"])
                    payload["consecutive_failures"] = payload.get("consecutive_failures", 0) + 1
                    database.execute("UPDATE alia_source_permissions SET payload=? WHERE id=? AND epoch=?",
                                     (canonical(payload), job["payload"]["source_id"], row["epoch"]))
        return {"status": state, "job_id": identity, "kind": job["kind"], "result": result,
                "resource_adaptation": self._adaptation}

    def _isolated(self, job, config, *, cancelled):
        context = mp.get_context("spawn")
        received, sent = context.Pipe(duplex=False)
        stop = context.Event()
        process = context.Process(target=_worker, args=(str(self.store.data_dir), job["id"], config, sent, stop), daemon=True,
                                  name="GetItTaxed-source-preparation")
        started, peak = time.monotonic(), 0
        exit_code = None
        resource_at = started + 1.
        result = {"status": "failed", "reason": "worker_exit"}
        deadline = started + self.policy.get()["preparation_timeout_seconds"]
        try:
            process.start()
            sent.close()
            while process.is_alive():
                if cancelled() or not self._valid(job):
                    result = {"status": "deferred", "reason": "foreground_or_permission"}
                    break
                if time.monotonic() >= deadline:
                    result = {"status": "failed", "reason": "operation_deadline"}
                    break
                if time.monotonic() >= resource_at:
                    resource_at = time.monotonic() + 1.
                    observed = self.service.background.resource_probe(self.service.config())
                    gate = self.service.background._gate(self.service.config(), observed)
                    if gate:
                        result = {"status": "deferred", "reason": gate}
                        break
                memory = process_rss(process.pid)
                peak = max(peak, memory or 0)
                if memory is not None and memory > self._adaptation["worker_memory_budget_bytes"]:
                    result = {"status": "failed", "reason": "worker_memory_budget"}
                    break
                if received.poll(.05):
                    result = json.loads(received.recv_bytes(65536))
                    break
            else:
                if received.poll(.1):
                    result = json.loads(received.recv_bytes(65536))
        except (OSError, ValueError, EOFError):
            result = {"status": "failed", "reason": "worker_channel"}
        finally:
            stop.set()
            if process.pid is not None:
                process.join(timeout=.2)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=2)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=2)
                exit_code = process.exitcode
                process.close()
            received.close()
            sent.close()
        if exit_code in {5, 6, 7} and result.get("reason") in {"worker_exit", "worker_channel"}:
            result = {"status": "failed", "reason": {5: "preparation_storage_budget", 6: "preparation_entry_budget", 7: "storage_observation_unavailable"}[exit_code]}
        return {**result, "duration_ms": (time.monotonic() - started) * 1000,
                "peak_memory_bytes": peak or None, "financial_authority": False}

    def dispatch(self, method, params):
        allowed = {"company", "branch", "expected_scope", "run_id", "source_id", "job_id", "consent"}
        if not isinstance(params, dict) or set(params) - allowed:
            raise ValueError("Unknown source preparation request.")
        scope, _, _, _ = self._context(params)
        action = method.removeprefix("intelligence.alia.")
        if action == "source.authorize":
            if params.get("consent") is not True:
                raise ValueError("Explicitly authorize background access to this selected source folder.")
            return self._authorize(params.get("run_id"), scope, explicit=True)
        if action == "source.revoke":
            source = self._source(params.get("source_id"), scope["key"])
            with self.store.db() as database:
                database.execute("UPDATE alia_source_permissions SET state='revoked',epoch=epoch+1 WHERE id=? AND scope=?", (source["id"], scope["key"]))
                database.execute("UPDATE alia_operation_jobs SET state='cancelled' WHERE scope=? AND json_extract(payload,'$.source_id')=?",
                                 (scope["key"], source["id"]))
            return {"status": "revoked", "source_id": source["id"]}
        if action == "source.status":
            with self.store.db() as database:
                sources = [self._source(row[0], scope["key"]) for row in database.execute(
                    "SELECT id FROM alia_source_permissions WHERE scope=? ORDER BY id LIMIT 256", (scope["key"],))]
            return {"scope": scope["key"], "sources": [{"id": source["id"], "state": source["state"], "authorization": source["authorization"],
                "active_permission": self._source_allowed(source), "run_id": source["payload"]["run_id"],
                "display_path": source["payload"]["root"], "source_sha256": source["payload"].get("source_sha256"),
                "consecutive_failures": source["payload"].get("consecutive_failures", 0)} for source in sources],
                "paths_for_private_ui_only": True}
        if action == "operations.cancel":
            with self.store.db() as database:
                found = database.execute("SELECT state FROM alia_operation_jobs WHERE scope=? AND id=?", (scope["key"], params.get("job_id"))).fetchone()
                if not found:
                    raise ValueError("That preparation job does not belong to this scope.")
                if found["state"] not in {"queued", "running", "deferred"}:
                    return {"status": found["state"], "job_id": params["job_id"], "changed": False}
                database.execute("UPDATE alia_operation_jobs SET state='cancelled' WHERE scope=? AND id=? AND state IN ('queued','running','deferred')",
                                 (scope["key"], params["job_id"]))
                database.execute("INSERT OR REPLACE INTO alia_operation_receipts VALUES(?,?,'cancelled')", (params["job_id"], scope["key"]))
            return {"status": "cancelled", "job_id": params["job_id"], "changed": True}
        if action == "operations.status":
            with self.store.db() as database:
                jobs = [self._job(row) for row in database.execute("SELECT * FROM alia_operation_jobs WHERE scope=? ORDER BY created DESC LIMIT 64", (scope["key"],))]
            adaptation = next((row["result"]["resource_adaptation"] for row in jobs if row["result"].get("resource_adaptation")), self._adaptation)
            return {"scope": scope["key"], "jobs": [{key: row[key] for key in ("id", "kind", "state", "passes", "failures", "result")} for row in jobs],
                    "resource_adaptation": adaptation, "financial_authority": False}
        raise ValueError("Unknown source preparation operation.")

    def forget(self, scope):
        with self.store.db() as database:
            sources = [row[0] for row in database.execute("SELECT id FROM alia_source_permissions WHERE scope=?", (scope,))]
            database.execute("DELETE FROM alia_operation_jobs WHERE scope=?", (scope,))
            database.execute("DELETE FROM alia_operation_receipts WHERE scope=?", (scope,))
            database.execute("DELETE FROM alia_source_permissions WHERE scope=?", (scope,))
        for identity in sources:
            if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
                continue
            directory = self.root / identity
            if directory.is_symlink():
                directory.unlink()
            elif directory.exists():
                shutil.rmtree(checked_path(directory, directory=True))
        return {"status": "forgotten", "source_permissions": len(sources)}


def _worker(data_dir, identity, config, connection, stop):
    parent = mp.parent_process()
    if parent is not None:
        def watch_parent():
            wait([parent.sentinel])
            os._exit(3)
        threading.Thread(target=watch_parent, daemon=True).start()
    service = None
    finished = threading.Event()
    try:
        from getittaxed.intelligence import IntelligenceService
        service = IntelligenceService(data_dir)
        runtime = OperationalRuntime(service)
        with service.store.db() as database:
            row = database.execute("SELECT * FROM alia_operation_jobs WHERE id=? AND state='running'", (identity,)).fetchone()
        if row is None:
            raise InterruptedError("The preparation job was withdrawn.")
        job = runtime._job(row)
        maximum_bytes = runtime.policy.get()["preparation_max_bytes"]
        def check_storage():
            try:
                if _bounded_tree_bytes(runtime.root, config["source_index_max_items"]) > maximum_bytes:
                    os._exit(5)
            except ValueError:
                os._exit(6)
            except OSError:
                os._exit(7)
        # Disk observations remain inside the killable worker. A large private
        # cache must never stall foreground ownership in the scheduler process.
        check_storage()
        def monitor_storage():
            while not finished.wait(.5):
                check_storage()
        threading.Thread(target=monitor_storage, daemon=True).start()
        result = runtime.execute(job, config, cancelled=stop.is_set)
    except InterruptedError:
        result = {"status": "deferred", "reason": "permission_or_cancellation"}
    except Exception as exc:
        from getittaxed.intelligence.runtime import LearningInterrupted
        result = {"status": "deferred", "reason": "pinned_cache_or_cancellation"} if isinstance(exc, LearningInterrupted) else {"status": "failed", "reason": type(exc).__name__}
    finally:
        finished.set()
        if service is not None:
            service.close()
    try:
        connection.send_bytes(canonical(result).encode("utf-8"))
    finally:
        connection.close()
