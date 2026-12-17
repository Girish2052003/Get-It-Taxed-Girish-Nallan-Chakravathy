"""Private, scoped and transactional learning data. No executable model files."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

FEATURE_VERSION = 1
DEFAULTS = {
    "version": 1, "enabled": True, "auto_learn": True, "auto_promote": True,
    "organization_id": "local", "user_id": "local", "selection_mode": "adaptive",
    "max_runtime_ms": 1200, "training_timeout_ms": 5000, "worker_startup_timeout_ms": 15000,
    "max_items": 128, "max_training_samples": 512, "min_training_samples": 12,
    "replay_groups": 16,
    "holdout_fraction": .25, "min_improvement": .005, "max_models": 12,
    "max_events": 2000, "max_state_bytes": 8 * 1024 * 1024,
    "max_algorithms": 3, "exploration": .35, "latency_weight": .05,
    "drift_window": 20, "drift_tolerance": .15,
    "resource_adaptation": True, "max_memory_mb": 1024, "memory_reserve_mb": 256,
    "neural_acceleration": True, "max_vram_mb": 1024, "vram_reserve_mb": 256,
    "gpu_min_batch_items": 4,
    "algorithm_parameters": {}, "disabled_algorithms": [], "local_assets": {},
    "behavior_enabled": False, "behavior_personalization": True,
    "background_learning": True, "background_idle_seconds": 30,
    "background_poll_seconds": 5, "background_max_cpu_percent": 85,
    "background_min_battery_percent": 20, "background_min_memory_mb": 128,
    "background_retry_seconds": 60, "background_max_attempts": 3,
    "sample_rows_per_table": 32, "max_text_chars": 2048,
    "max_numeric_groups": 8, "source_scan_rows": 4096,
    "source_index_max_items": 100000, "source_index_timeout_ms": 1000,
    "strategy_learning": True, "strategy_max_candidates": 24,
}


# One authoritative schema for validation and the shared settings editor.
INTEGER_TUNING_LIMITS = {"max_runtime_ms": (20, 60000), "training_timeout_ms": (100, 300000), "worker_startup_timeout_ms": (100, 60000),
          "max_items": (2, 4096), "max_training_samples": (8, 100000),
          "min_training_samples": (4, 100000), "max_models": (2, 1000),
          "replay_groups": (3, 1000),
          "max_events": (100, 1000000), "max_state_bytes": (65536, 128 * 1024 * 1024),
          "max_algorithms": (1, 16), "drift_window": (4, 10000)}
INTEGER_TUNING_LIMITS.update({"max_memory_mb": (16, 65536), "memory_reserve_mb": (0, 65536)})
INTEGER_TUNING_LIMITS.update({"max_vram_mb": (64, 65536), "vram_reserve_mb": (0, 65536), "gpu_min_batch_items": (1, 4096)})
INTEGER_TUNING_LIMITS.update({"background_idle_seconds": (1, 86400), "background_poll_seconds": (1, 60),
               "background_max_cpu_percent": (1, 100), "background_min_battery_percent": (0, 100),
               "background_min_memory_mb": (16, 65536), "background_retry_seconds": (1, 86400),
               "background_max_attempts": (1, 100), "sample_rows_per_table": (1, 4096),
               "max_text_chars": (64, 8192), "max_numeric_groups": (1, 128),
               "source_scan_rows": (16, 1000000), "source_index_max_items": (128, 1000000),
               "source_index_timeout_ms": (20, 60000), "strategy_max_candidates": (1, 128)})

REAL_TUNING_LIMITS = {"holdout_fraction": (.1, .5), "min_improvement": (0., 1.),
                      "exploration": (0., 10.), "latency_weight": (0., 10.),
                      "drift_tolerance": (0., 1.)}
SELECTION_MODES = ("adaptive", "single", "ensemble", "sequence")
TUNING_CHOICES = frozenset(INTEGER_TUNING_LIMITS) | frozenset(REAL_TUNING_LIMITS) | {
    "selection_mode", "resource_adaptation", "neural_acceleration", "disabled_algorithms"}
# Identity, permissions, assets and model-specific parameters are deliberately
# excluded from this transaction. They remain in their specialized editors.


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def clean(value, *, limit=8 * 1024 * 1024):
    encoded = canonical(value)
    if len(encoded.encode("utf-8")) > limit:
        raise ValueError("Learning data exceeds its explicit local resource limit.")
    return json.loads(encoded)


def normalized(value):
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError("Learning scope must be a short text identifier.")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def validate_config(updates, current=None):
    if not isinstance(updates, dict) or set(updates) - set(DEFAULTS):
        raise ValueError("Unknown learning setting. Load the current settings before editing.")
    # New optional settings have safe defaults in retained installations too.
    result = copy.deepcopy(DEFAULTS)
    result.update(copy.deepcopy(current or {}))
    result.update(clean(updates, limit=1024 * 1024))
    if result["version"] != 1:
        raise ValueError("Unsupported learning settings version.")
    for key in ("enabled", "auto_learn", "auto_promote", "resource_adaptation",
                "behavior_enabled", "behavior_personalization", "background_learning", "strategy_learning", "neural_acceleration"):
        if type(result[key]) is not bool:
            raise ValueError(key + " must be true or false.")
    for key in ("organization_id", "user_id"):
        if not normalized(result[key]):
            raise ValueError(key + " must not be empty.")
    if result["selection_mode"] not in SELECTION_MODES:
        raise ValueError("Choose adaptive, single, ensemble or sequence selection.")
    for key, (low, high) in INTEGER_TUNING_LIMITS.items():
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError(f"{key} must be a whole number between {low} and {high}.")
    if result["min_training_samples"] > result["max_training_samples"]:
        raise ValueError("The minimum training population exceeds its storage budget.")
    if result["max_events"] < 2 * result["drift_window"]:
        raise ValueError("The event budget must retain at least two drift windows; interleaved models and decisions can require more history.")
    for key, (low, high) in REAL_TUNING_LIMITS.items():
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
    if not isinstance(result["disabled_algorithms"], list) or not all(isinstance(v, str) and len(v) <= 128 for v in result["disabled_algorithms"]):
        raise ValueError("Disabled algorithms must be a list of registry identifiers.")
    for key in ("algorithm_parameters", "local_assets"):
        if not isinstance(result[key], dict) or not all(isinstance(k, str) and isinstance(v, dict) for k, v in result[key].items()):
            raise ValueError(key + " must map algorithm identifiers to setting objects.")
    for parameters in result["algorithm_parameters"].values():
        if any(key.startswith("_") or key in {"local_asset", "local_assets", "algorithm_parameters",
                   "neural_acceleration", "max_vram_mb", "vram_reserve_mb", "gpu_min_batch_items"}
               for key in parameters):
            raise ValueError("Algorithm parameters cannot replace admitted libraries or local model assets.")
        def check_private_keys(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key.casefold().replace("-", "_") in {"api_key", "apikey", "access_token", "password", "secret", "authorization"}:
                        raise ValueError("Keep provider credentials in secure provider settings, not learning parameters.")
                    check_private_keys(child)
            elif isinstance(value, list):
                for child in value:
                    check_private_keys(child)
        check_private_keys(parameters)
    for asset in result["local_assets"].values():
        path = asset.get("path")
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError("A local model asset needs an absolute local path.")
        if "sha256" in asset and not re.fullmatch(r"[a-fA-F0-9]{64}", str(asset["sha256"])):
            raise ValueError("A local asset fingerprint must be SHA-256.")
    return result


class LearningStore:
    def __init__(self, data_dir):
        # Resource cleanup must not reopen the database after its directory has
        # been removed or made unavailable. This is only a handle inventory;
        # live configuration and privacy decisions still read the database.
        self._observed_asset_paths = set()
        self._asset_paths_lock = threading.Lock()
        self._feedback = threading.local()
        self.data_dir = Path(data_dir).resolve()
        self.root = self.data_dir / "intelligence"
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise ValueError("The private learning folder must not be a symbolic link.")
        self.path = self.root / "learning.sqlite3"
        if self.path.is_symlink():
            raise ValueError("The learning database must not be a symbolic link.")
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scopes(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL, scope TEXT NOT NULL, kind TEXT NOT NULL,
                    capability TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_scope ON events(scope, seq);
                CREATE TABLE IF NOT EXISTS feedback(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL, scope TEXT NOT NULL, capability TEXT NOT NULL,
                    group_id TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL,
                    payload TEXT NOT NULL, valid INTEGER NOT NULL DEFAULT 1);
                CREATE INDEX IF NOT EXISTS feedback_scope ON feedback(scope, capability, seq);
                CREATE INDEX IF NOT EXISTS feedback_group ON feedback(scope, capability, group_id, seq);
                CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, scope TEXT NOT NULL,
                    capability TEXT NOT NULL, algorithm_id TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS models_scope ON models(scope, capability, created_at);
                CREATE TABLE IF NOT EXISTS champions(scope TEXT NOT NULL, capability TEXT NOT NULL,
                    algorithm_id TEXT NOT NULL, model_id TEXT NOT NULL,
                    PRIMARY KEY(scope, capability, algorithm_id));
                CREATE TABLE IF NOT EXISTS promotions(seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL, capability TEXT NOT NULL, algorithm_id TEXT NOT NULL,
                    model_id TEXT NOT NULL, previous_id TEXT, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS performance(scope TEXT NOT NULL, capability TEXT NOT NULL,
                    algorithm_id TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(scope, capability, algorithm_id));
                CREATE TABLE IF NOT EXISTS pins(scope TEXT NOT NULL, run_id TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(scope, run_id));
                CREATE TABLE IF NOT EXISTS training_progress(scope TEXT NOT NULL, capability TEXT NOT NULL,
                    last_seq INTEGER NOT NULL, PRIMARY KEY(scope, capability));
                CREATE TABLE IF NOT EXISTS feedback_receipts(id TEXT PRIMARY KEY, scope TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL, source TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS learning_jobs(id TEXT PRIMARY KEY, scope TEXT NOT NULL,
                    capability TEXT NOT NULL, state TEXT NOT NULL, target_seq INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
                    next_attempt REAL NOT NULL DEFAULT 0, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS learning_jobs_ready ON learning_jobs(state,next_attempt);
                CREATE UNIQUE INDEX IF NOT EXISTS learning_jobs_active ON learning_jobs(scope,capability)
                    WHERE state IN ('queued','running','deferred');
                CREATE TABLE IF NOT EXISTS behavior_receipts(id TEXT PRIMARY KEY, scope TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL, created_at TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO meta VALUES('installation',?)", (uuid.uuid4().hex,))
            db.execute("INSERT OR IGNORE INTO meta VALUES('config',?)", (canonical(DEFAULTS),))
            db.execute("INSERT OR IGNORE INTO meta VALUES('schema','1')")
            if db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0] != "1":
                raise ValueError("Unsupported learning database version.")
        self.quarantine_incompatible_models()
        try:
            self.root.chmod(0o700)
            self.path.chmod(0o600)
        except OSError:
            pass

    @contextmanager
    def feedback_connections(self):
        """Retain at most one idle handle for this thread, store and batch."""
        previous = getattr(self._feedback, "idle", None)
        self._feedback.idle = idle = []
        try:
            yield
        finally:
            self._feedback.idle = previous
            if idle:
                idle.pop().close()

    @contextmanager
    def db(self):
        # A checked-out connection is never eligible for a nested call, even
        # before its first write. Each operation still commits or rolls back
        # independently. No privacy, evidence or namespace decision is cached.
        idle = getattr(self._feedback, "idle", None)
        connection = idle.pop() if idle else None
        try:
            if connection is None:
                connection = sqlite3.connect(self.path, timeout=5)
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA busy_timeout=5000")
                connection.execute("PRAGMA journal_mode=WAL")
            with connection:
                yield connection
            if idle is not None and not idle and not connection.in_transaction:
                idle.append(connection)
                connection = None
        finally:
            if connection is not None:
                connection.close()

    def config(self):
        with self.db() as db:
            raw = json.loads(db.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0])
        configured = validate_config(raw)
        self._remember_asset_paths(configured)
        return configured

    def configure(self, updates, *, expected=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = json.loads(db.execute("SELECT value FROM meta WHERE key='config'").fetchone()[0])
            if expected is not None and validate_config(current) != expected:
                raise ValueError("Shared learning settings changed. Review the current values again.")
            configured = validate_config(updates, current)
            db.execute("UPDATE meta SET value=? WHERE key='config'", (canonical(configured),))
        self._remember_asset_paths(configured)
        return configured

    def _remember_asset_paths(self, config):
        with self._asset_paths_lock:
            self._observed_asset_paths.update(asset["path"] for asset in config["local_assets"].values())

    def observed_asset_paths(self):
        """Return cleanup identities, never a cached authorization/config value."""
        with self._asset_paths_lock:
            return tuple(self._observed_asset_paths)

    def scope(self, company="", config=None, *, branch=""):
        config = config or self.config()
        with self.db() as db:
            installation = db.execute("SELECT value FROM meta WHERE key='installation'").fetchone()[0]
        identity = {"installation": installation, "organization_id": normalized(config["organization_id"]),
                    "user_id": normalized(config["user_id"]), "company": normalized(company)}
        # Empty branches preserve every retained v0.5.0 scope identity. A run
        # may carry a transient branch in its pinned config; it is never a saved
        # global preference and cannot merge branch-specific learned evidence.
        branch = normalized(branch or config.get("_scope_branch", ""))
        if branch:
            identity["branch"] = branch
        value = {**identity, "key": digest(identity)}
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO scopes VALUES(?,?)", (value["key"], canonical(value)))
        return value

    def namespace_scopes(self, current):
        with self.db() as db:
            values = [json.loads(row[0]) for row in db.execute("SELECT payload FROM scopes")]
        return [v for v in values if all(v[k] == current[k] for k in ("installation", "organization_id", "user_id"))]

    def add_event(self, scope, kind, capability, payload, *, identity=None):
        identity = identity or uuid.uuid4().hex
        value = clean(payload, limit=512 * 1024)
        count = self.config()["max_events"]
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO events(id,scope,kind,capability,created_at,payload) VALUES(?,?,?,?,?,?)",
                       (identity, scope, kind, capability, now(), canonical(value)))
            db.execute("DELETE FROM events WHERE scope=? AND seq NOT IN (SELECT seq FROM events WHERE scope=? ORDER BY seq DESC LIMIT ?)",
                       (scope, scope, count))
        return identity

    def events(self, scope, limit=50, kind=None):
        limit = max(1, min(1000, int(limit)))
        query = "SELECT * FROM events WHERE scope=?"
        args = [scope]
        if kind:
            query += " AND kind=?"
            args.append(kind)
        with self.db() as db:
            rows = db.execute(query + " ORDER BY seq DESC LIMIT ?", (*args, limit)).fetchall()
        return [{"id": row["id"], "kind": row["kind"], "capability": row["capability"],
                 "created_at": row["created_at"], **json.loads(row["payload"])} for row in rows]

    def monitor_history(self, scope, model_id, evaluation_contract, limit):
        """Internal model-specific monitoring read; the public UI cap is unchanged.

        This is a bounded-log view, not a promise that interleaved activity has
        retained enough observations. The caller reports an incomplete window.
        """
        if type(limit) is not int or not 1 <= limit <= 20000:
            raise ValueError("Monitoring history must fit two supported drift windows.")
        with self.db() as db:
            rows = db.execute("""SELECT payload FROM events WHERE scope=? AND kind='prequential'
                AND json_extract(payload,'$.model_id')=? AND json_extract(payload,'$.evaluation_contract')=?
                ORDER BY seq DESC LIMIT ?""", (scope, model_id, evaluation_contract, limit)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def event(self, scope, identity):
        with self.db() as db:
            row = db.execute("SELECT * FROM events WHERE scope=? AND id=?", (scope, identity)).fetchone()
        if not row:
            raise ValueError("That learning decision does not belong to the selected scope.")
        return {"id": row["id"], "kind": row["kind"], "capability": row["capability"],
                "created_at": row["created_at"], **json.loads(row["payload"])}

    def add_feedback(self, scope, capability, features, label, *, group, source, evidence_ids,
                     identity=None, metadata=None, valid=True, _db=None):
        if source not in {"verified_outcome", "approved_preference", "implicit_preference", "observed_operation", "imported_pending"}:
            raise ValueError("Unsupported learning feedback authority.")
        if source == "implicit_preference" and capability not in {"personalization", "workflow_prediction"}:
            raise ValueError("Ordinary app behavior can teach preferences only, never financial correctness.")
        if not group or not isinstance(group, str):
            raise ValueError("Training feedback needs its original audit or feedback group.")
        if not isinstance(features, dict) or not features:
            raise ValueError("Training feedback needs named features.")
        if metadata and metadata.get("feature_version", FEATURE_VERSION) != FEATURE_VERSION:
            raise ValueError("Feedback must use the current feature contract.")
        feature_metadata = dict(metadata or {})
        if FEATURE_VERSION != 1 or "feature_version" in feature_metadata:
            feature_metadata["feature_version"] = FEATURE_VERSION
        value = clean({"x": features, "y": label, "group": group,
                       "evidence_ids": sorted(set(map(str, evidence_ids))),
                       "metadata": feature_metadata}, limit=128 * 1024)
        if source in {"verified_outcome", "approved_preference"} and not value["evidence_ids"]:
            raise ValueError("Learning labels need traceable verified or approved evidence.")
        identity = identity or digest([scope, capability, source, value])
        with (nullcontext(_db) if _db is not None else self.db()) as db:
            old = db.execute("SELECT scope,capability,payload,source,valid FROM feedback WHERE id=?", (identity,)).fetchone()
            if old:
                if (old["scope"], old["capability"], old["payload"], old["source"]) != (scope, capability, canonical(value), source):
                    raise ValueError("An existing learning receipt cannot change its evidence or label.")
                return {"id": identity, "inserted": False, "valid": bool(old["valid"])}
            receipt = db.execute("SELECT scope,payload_sha256,source FROM feedback_receipts WHERE id=?", (identity,)).fetchone()
            receipt_hash = digest([capability, value])
            if receipt:
                if (receipt["scope"], receipt["payload_sha256"], receipt["source"]) != (scope, receipt_hash, source):
                    raise ValueError("An earlier learning receipt cannot change its source or label.")
                return {"id": identity, "inserted": False, "valid": False}
            db.execute("INSERT INTO feedback(id,scope,capability,group_id,source,created_at,payload,valid) VALUES(?,?,?,?,?,?,?,?)",
                       (identity, scope, capability, group, source, now(), canonical(value), int(valid and source != "imported_pending")))
            db.execute("INSERT INTO feedback_receipts VALUES(?,?,?,?)", (identity, scope, receipt_hash, source))
        return {"id": identity, "inserted": True, "valid": bool(valid and source != "imported_pending")}

    def add_feedback_batch(self, entries):
        """Either admit every validated import row or leave the store unchanged."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return [self.add_feedback(**entry, _db=db) for entry in entries]

    def samples(self, scope, capability, limit=None):
        config = self.config()
        limit = limit or config["max_training_samples"]
        with self.db() as db:
            rows = self._sample_rows(db, scope, capability, limit, config["replay_groups"])
        return [{"id": row["id"], "created_at": row["created_at"], "source": row["source"],
                 **json.loads(row["payload"])} for row in rows]

    def samples_by_ids(self, scope, identities):
        # Retained model lineage is independent of the moving replay window.
        # An older champion must still reproduce its original evaluation.
        with self.db() as db:
            rows = [db.execute("SELECT * FROM feedback WHERE scope=? AND id=? AND valid=1", (scope, identity)).fetchone()
                    for identity in identities]
        if any(row is None for row in rows):
            raise ValueError("The retained model's training or evaluation examples were withdrawn.")
        return [{"id": row["id"], "created_at": row["created_at"], "source": row["source"],
                 **json.loads(row["payload"])} for row in rows]

    @staticmethod
    def _sample_rows(db, scope, capability, limit, replay_groups):
        # Preserve recent independent audit groups. A large latest workbook
        # must not push every earlier audit out of the evaluation population.
        groups = [row[0] for row in db.execute(
            "SELECT group_id FROM feedback WHERE scope=? AND capability=? AND valid=1 "
            "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)=? GROUP BY group_id ORDER BY max(seq) DESC LIMIT ?",
            (scope, capability, FEATURE_VERSION, min(replay_groups, max(3, limit // 2))))]
        if not groups:
            return []
        quota, remainder = divmod(limit, len(groups))
        rows = []
        for index, group in enumerate(groups):
            rows.extend(db.execute("SELECT * FROM feedback WHERE scope=? AND capability=? AND group_id=? AND valid=1 "
                                   "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)=? ORDER BY seq DESC LIMIT ?",
                                   (scope, capability, group, FEATURE_VERSION, quota + int(index < remainder))).fetchall())
        return sorted(rows, key=lambda row: row["seq"])

    def capabilities_with_feedback(self, scope):
        with self.db() as db:
            return [r[0] for r in db.execute("SELECT DISTINCT capability FROM feedback WHERE scope=? AND valid=1 "
                    "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)=?", (scope, FEATURE_VERSION))]

    def claim_training(self, scope, capability, *, minimum, step):
        """Check eligibility without claiming that the training already completed."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            count, latest = db.execute("SELECT count(*),coalesce(max(seq),0) FROM feedback WHERE scope=? AND capability=? AND valid=1 "
                                      "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)=?",
                                       (scope, capability, FEATURE_VERSION)).fetchone()
            row = db.execute("SELECT last_seq FROM training_progress WHERE scope=? AND capability=?", (scope, capability)).fetchone()
            previous = row[0] if row else 0
            inserted = db.execute("SELECT count(*) FROM feedback WHERE scope=? AND capability=? AND valid=1 AND seq>? "
                                 "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)=?",
                                 (scope, capability, previous, FEATURE_VERSION)).fetchone()[0]
            if count < minimum or inserted < step:
                return False
        return latest

    def acknowledge_training(self, scope, capability, latest):
        with self.db() as db:
            db.execute("INSERT INTO training_progress VALUES(?,?,?) ON CONFLICT(scope,capability) "
                       "DO UPDATE SET last_seq=max(last_seq,excluded.last_seq)", (scope, capability, latest))

    def enqueue_training(self, company, capability, *, config=None):
        pending = dict(config or self.config())
        branch = pending.pop("_scope_branch", "")
        config = validate_config(pending)
        if branch:
            config["_scope_branch"] = branch
        scope_value = self.scope(company, config)
        scope = scope_value["key"]
        latest = self.claim_training(scope, capability, minimum=config["min_training_samples"],
                                     step=max(4, config["min_training_samples"] // 2))
        if not latest:
            return {"status": "waiting_for_examples", "queued": False}
        payload = {"company": company, "scope_identity": scope_value, "config": config,
                   "feature_version": FEATURE_VERSION, "reason": "new_reliable_feedback"}
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT id,state,target_seq FROM learning_jobs WHERE scope=? AND capability=? "
                                 "AND state IN ('queued','running','deferred')", (scope, capability)).fetchone()
            if current:
                db.execute("UPDATE learning_jobs SET target_seq=max(target_seq,?),updated_at=?, "
                           "next_attempt=CASE WHEN target_seq<? AND state='deferred' THEN 0 ELSE next_attempt END WHERE id=?",
                           (latest, now(), latest, current["id"]))
                return {"status": current["state"], "job_id": current["id"], "queued": True}
            old = db.execute("SELECT id,state,target_seq FROM learning_jobs WHERE scope=? AND capability=? "
                             "AND state IN ('failed','cancelled') ORDER BY updated_at DESC LIMIT 1",
                             (scope, capability)).fetchone()
            if old and old["target_seq"] >= latest:
                return {"status": old["state"], "job_id": old["id"], "queued": False}
            identity = digest([scope, capability, latest, uuid.uuid4().hex])
            db.execute("INSERT INTO learning_jobs VALUES(?,?,?,?,?,0,?,0,?)",
                       (identity, scope, capability, "queued", latest, now(), canonical(payload)))
        return {"status": "queued", "job_id": identity, "queued": True}

    def training_jobs(self, scope, limit=30):
        with self.db() as db:
            rows = db.execute("SELECT * FROM learning_jobs WHERE scope=? ORDER BY updated_at DESC LIMIT ?",
                              (scope, max(1, min(1000, int(limit))))).fetchall()
        return [self._job(row) for row in rows]

    @staticmethod
    def _job(row):
        return {"id": row["id"], "scope": row["scope"], "capability": row["capability"],
                "state": row["state"], "target_seq": row["target_seq"], "attempts": row["attempts"],
                "updated_at": row["updated_at"], "next_attempt": row["next_attempt"], **json.loads(row["payload"])}

    def recover_training_jobs(self):
        """A dead host cannot leave a durable job falsely marked as completed."""
        maximum = self.config()["background_max_attempts"]
        with self.db() as db:
            cursor = db.execute("UPDATE learning_jobs SET state=CASE WHEN attempts>=? THEN 'failed' ELSE 'queued' END,updated_at=?,next_attempt=0 "
                                "WHERE state='running'", (maximum, now()))
        return cursor.rowcount

    def claim_training_job(self, scopes):
        if not scopes:
            return None
        placeholders = ",".join("?" for _ in scopes)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM learning_jobs WHERE scope IN (" + placeholders + ") "
                             "AND state IN ('queued','deferred') AND next_attempt<=? ORDER BY updated_at LIMIT 1",
                             (*scopes, time.time())).fetchone()
            if row is None:
                return None
            payload = json.loads(row["payload"])
            payload["claimed_seq"] = row["target_seq"]
            db.execute("UPDATE learning_jobs SET state='running',attempts=attempts+1,updated_at=?,payload=? WHERE id=?",
                       (now(), canonical(payload), row["id"]))
            return self._job(db.execute("SELECT * FROM learning_jobs WHERE id=?", (row["id"],)).fetchone())

    def finish_training_job(self, job, state, result, *, retry_after=0):
        if state not in {"completed", "deferred", "cancelled", "failed"}:
            raise ValueError("Unsupported background training outcome.")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM learning_jobs WHERE id=? AND scope=?", (job["id"], job["scope"])).fetchone()
            if not row:
                return {"state": "forgotten"}
            if row["state"] != "running":
                return {"state": row["state"]}
            payload = json.loads(row["payload"])
            payload["result"] = clean(result, limit=512 * 1024)
            target = int(job.get("claimed_seq", job["target_seq"]))
            if state == "completed":
                db.execute("INSERT INTO training_progress VALUES(?,?,?) ON CONFLICT(scope,capability) "
                           "DO UPDATE SET last_seq=max(last_seq,excluded.last_seq)",
                           (job["scope"], job["capability"], target))
                if row["target_seq"] > target:
                    state, retry_after = "queued", 0
            db.execute("UPDATE learning_jobs SET state=?,updated_at=?,next_attempt=?,payload=? WHERE id=?",
                       (state, now(), time.time() + retry_after, canonical(payload), job["id"]))
            # Keep durable pending work and a bounded recent job history.
            db.execute("DELETE FROM learning_jobs WHERE scope=? AND state IN ('completed','cancelled','failed') "
                       "AND id NOT IN (SELECT id FROM learning_jobs WHERE scope=? ORDER BY updated_at DESC LIMIT ?)",
                       (job["scope"], job["scope"], self.config()["max_events"]))
        return {"state": state, "job_id": job["id"]}

    def cancel_training_job(self, scope, identity):
        with self.db() as db:
            row = db.execute("SELECT state FROM learning_jobs WHERE scope=? AND id=?", (scope, identity)).fetchone()
            if not row:
                raise ValueError("That background job does not belong to this workspace.")
            if row[0] in {"queued", "running", "deferred"}:
                db.execute("UPDATE learning_jobs SET state='cancelled',updated_at=? WHERE scope=? AND id=?",
                           (now(), scope, identity))
        return {"state": "cancelled" if row[0] in {"queued", "running", "deferred"} else row[0], "job_id": identity}

    def training_job_running(self, identity):
        with self.db() as db:
            row = db.execute("SELECT state FROM learning_jobs WHERE id=?", (identity,)).fetchone()
        return bool(row and row[0] == "running")

    def _model_from_row(self, row, *, include_state=True):
        model = {"id": row["id"], "scope": row["scope"], "capability": row["capability"],
                 "algorithm_id": row["algorithm_id"], "status": row["status"],
                 "created_at": row["created_at"], **json.loads(row["payload"])}
        if digest(model.get("state")) != model.get("state_sha256"):
            raise ValueError("A retained learning model failed its content fingerprint.")
        if digest([model["scope"], model["capability"], model["algorithm_id"], json.loads(row["payload"])]) != model["id"]:
            raise ValueError("A retained model's parameters or evaluation receipt changed.")
        if model.get("feature_version") != FEATURE_VERSION:
            model["status"] = "incompatible"
            model["compatibility"] = {"status": "incompatible_feature_contract", "current": FEATURE_VERSION,
                                      "retained": model.get("feature_version"), "retraining_required": True}
        if not include_state:
            model.pop("state", None)
        return model

    def model(self, scope, identity, *, include_state=True):
        with self.db() as db:
            row = db.execute("SELECT * FROM models WHERE scope=? AND id=?", (scope, identity)).fetchone()
        if not row:
            raise ValueError("That model does not belong to the selected learning scope.")
        return self._model_from_row(row, include_state=include_state)

    def quarantine_incompatible_models(self):
        """Preserve old receipts as history; never reinterpret an old feature model."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE models SET status='incompatible' "
                                 "WHERE coalesce(json_extract(payload,'$.feature_version'),0)!=? AND status!='incompatible'",
                                 (FEATURE_VERSION,)).rowcount
            db.execute("DELETE FROM champions WHERE model_id IN (SELECT id FROM models WHERE status='incompatible')")
        return {"quarantined_models": changed, "feature_version": FEATURE_VERSION}

    def compatibility(self, scope):
        with self.db() as db:
            feedback = db.execute("SELECT count(*) FROM feedback WHERE scope=? AND valid=1 "
                                  "AND coalesce(json_extract(payload,'$.metadata.feature_version'),1)!=?",
                                  (scope, FEATURE_VERSION)).fetchone()[0]
            models = db.execute("SELECT count(*) FROM models WHERE scope=? AND status='incompatible'", (scope,)).fetchone()[0]
        return {"feature_version": FEATURE_VERSION, "incompatible_feedback": feedback, "incompatible_models": models,
                "policy": "Compatible feedback is retained; incompatible model history is quarantined and requires fresh compatible examples."}

    def models(self, scope, capability=None, *, include_state=False):
        args = [scope]
        query = "SELECT * FROM models WHERE scope=?"
        if capability:
            query += " AND capability=?"
            args.append(capability)
        with self.db() as db:
            rows = db.execute(query + " ORDER BY created_at DESC", args).fetchall()
        return [self._model_from_row(row, include_state=include_state) for row in rows]

    def add_model(self, scope, capability, algorithm_id, state, *, training, holdout, metrics,
                  status="evaluated", imported=False, parameters=None, implementation_version=1):
        if status not in {"evaluated", "rejected", "imported"}:
            raise ValueError("A new model must be evaluated or marked imported.")
        config = self.config()
        state = clean(state, limit=config["max_state_bytes"])
        training_ids, holdout_ids = [s["id"] for s in training], [s["id"] for s in holdout]
        if set(training_ids) & set(holdout_ids):
            raise ValueError("Training and holdout feedback must be separate.")
        if {s["group"] for s in training} & {s["group"] for s in holdout}:
            raise ValueError("Training and holdout must use separate audit groups.")
        evidence = sorted({e for s in [*training, *holdout] for e in s.get("evidence_ids", [])})
        value = {"state": state, "state_sha256": digest(state), "feature_version": FEATURE_VERSION,
                 "implementation_version": implementation_version,
                 "training_ids": training_ids, "holdout_ids": holdout_ids,
                 "training_count": len(training), "holdout_count": len(holdout),
                 "data_digest": digest([training, holdout]), "metrics": clean(metrics),
                 "evidence_ids": evidence, "imported": bool(imported), "parameters": clean(parameters or {})}
        identity = digest([scope, capability, algorithm_id, value])
        with self.db() as db:
            for item in [*training, *holdout]:
                row = db.execute("SELECT payload,valid FROM feedback WHERE scope=? AND capability=? AND id=?",
                                 (scope, capability, item["id"])).fetchone()
                if not row or not row["valid"] or json.loads(row["payload"])["x"] != item["x"] or json.loads(row["payload"])["y"] != item["y"]:
                    raise ValueError("Training evidence changed or was withdrawn during evaluation.")
            db.execute("INSERT OR IGNORE INTO models VALUES(?,?,?,?,?,?,?)",
                       (identity, scope, capability, algorithm_id, status, now(), canonical(value)))
        return self.model(scope, identity)

    def champions(self, scope, capability=None):
        query, args = "SELECT model_id FROM champions WHERE scope=?", [scope]
        if capability:
            query += " AND capability=?"
            args.append(capability)
        with self.db() as db:
            ids = [row[0] for row in db.execute(query, args)]
        result = []
        for identity in ids:
            model = self.model(scope, identity)
            if model["status"] == "active" and self.lineage_valid(scope, model):
                result.append(model)
        return result

    def lineage_valid(self, scope, model):
        ids = model.get("training_ids", []) + model.get("holdout_ids", [])
        if not ids or model.get("imported"):
            return False
        with self.db() as db:
            return all(db.execute("SELECT 1 FROM feedback WHERE scope=? AND id=? AND valid=1", (scope, identity)).fetchone()
                       for identity in ids)

    def activate(self, scope, identity, *, rollback=False):
        model = self.model(scope, identity)
        if model["status"] not in {"evaluated", "active", "retired"} or model.get("imported") or not self.lineage_valid(scope, model):
            raise ValueError("Only locally evaluated models with current evidence can be activated.")
        if not model["metrics"].get("accepted"):
            raise ValueError("This model did not pass its held-out improvement check.")
        key = (scope, model["capability"], model["algorithm_id"])
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Recheck under the same write transaction as promotion.
            for feedback_id in model["training_ids"] + model["holdout_ids"]:
                if not db.execute("SELECT 1 FROM feedback WHERE scope=? AND id=? AND valid=1", (scope, feedback_id)).fetchone():
                    raise ValueError("A model's source feedback was withdrawn.")
            previous = db.execute("SELECT model_id FROM champions WHERE scope=? AND capability=? AND algorithm_id=?", key).fetchone()
            previous_id = previous[0] if previous else None
            if previous_id == identity:
                return {"status": "active", "model_id": identity, "changed": False}
            if previous_id:
                db.execute("UPDATE models SET status='retired' WHERE scope=? AND id=?", (scope, previous_id))
            db.execute("UPDATE models SET status='active' WHERE scope=? AND id=?", (scope, identity))
            db.execute("INSERT OR REPLACE INTO champions VALUES(?,?,?,?)", (*key, identity))
            db.execute("INSERT INTO promotions(scope,capability,algorithm_id,model_id,previous_id,created_at) VALUES(?,?,?,?,?,?)",
                       (*key, identity, previous_id, now()))
        return {"status": "active", "model_id": identity, "previous_model_id": previous_id,
                "changed": True, "rollback": bool(rollback)}

    def previous_model(self, scope, capability, algorithm_id=None):
        with self.db() as db:
            rows = db.execute("SELECT previous_id,algorithm_id FROM promotions WHERE scope=? AND capability=? ORDER BY seq DESC",
                              (scope, capability)).fetchall()
        active = {m["id"] for m in self.champions(scope, capability)}
        for row in rows:
            if row["previous_id"] and row["previous_id"] not in active and (algorithm_id is None or row["algorithm_id"] == algorithm_id):
                try:
                    model = self.model(scope, row["previous_id"])
                except ValueError:
                    continue
                if model["status"] in {"retired", "evaluated"} and self.lineage_valid(scope, model):
                    return model
        raise ValueError("There is no earlier evaluated model to restore in this scope.")

    def invalidate(self, scope, evidence_ids):
        evidence_ids = set(map(str, evidence_ids))
        invalidated_feedback, invalidated_models = [], []
        invalidated_strategies, affected_performance = set(), set()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,payload FROM feedback WHERE scope=? AND valid=1", (scope,)).fetchall():
                if evidence_ids.intersection(json.loads(row["payload"]).get("evidence_ids", [])):
                    db.execute("UPDATE feedback SET valid=0 WHERE id=? AND scope=?", (row["id"], scope))
                    invalidated_feedback.append(row["id"])
            for row in db.execute("SELECT id,payload FROM models WHERE scope=?", (scope,)).fetchall():
                if evidence_ids.intersection(json.loads(row["payload"]).get("evidence_ids", [])):
                    db.execute("UPDATE models SET status='invalidated' WHERE id=? AND scope=?", (row["id"], scope))
                    db.execute("DELETE FROM champions WHERE scope=? AND model_id=?", (scope, row["id"]))
                    invalidated_models.append(row["id"])
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "strategy_evidence" in tables:
                # This compact lineage survives the bounded observation log.
                # Adapter reward windows can still contain an older receipt.
                for evidence_id in evidence_ids:
                    for row in db.execute("SELECT receipt_id,capability,algorithm_id FROM strategy_evidence "
                                          "WHERE scope=? AND evidence_id=?", (scope, evidence_id)):
                        invalidated_strategies.add(row["receipt_id"])
                        affected_performance.add((row["capability"], row["algorithm_id"]))
            if "strategy_observations" in tables:
                # Also cover retained pre-lineage observations during migration.
                for row in db.execute("SELECT id,capability,payload FROM strategy_observations WHERE scope=?", (scope,)).fetchall():
                    observation = json.loads(row["payload"])
                    if not evidence_ids.intersection(observation.get("evidence_ids", [])):
                        continue
                    invalidated_strategies.add(row["id"])
                    adapters = set(observation.get("algorithm_rewards", {}))
                    decision = db.execute("SELECT payload FROM events WHERE scope=? AND id=?",
                                          (scope, observation.get("decision_id", ""))).fetchone()
                    if decision:
                        adapters.update(json.loads(decision[0]).get("algorithm_ids", []))
                    for algorithm_id in adapters or {""}:
                        affected_performance.add((row["capability"], algorithm_id))
                db.executemany("DELETE FROM strategy_observations WHERE scope=? AND id=?",
                               [(scope, identity) for identity in invalidated_strategies])
            if "strategy_evidence" in tables:
                db.executemany("DELETE FROM strategy_evidence WHERE scope=? AND receipt_id=?",
                               [(scope, identity) for identity in invalidated_strategies])
            cleared = set()
            for capability, algorithm_id in affected_performance:
                # Existing blended aggregates cannot subtract one old reward
                # reliably. Clear only the affected preference statistics while
                # preserving measured executions, failures and elapsed time.
                rows = db.execute("SELECT algorithm_id,payload FROM performance WHERE scope=? AND capability=?" +
                                  (" AND algorithm_id=?" if algorithm_id else ""),
                                  (scope, capability, algorithm_id) if algorithm_id else (scope, capability)).fetchall()
                for row in rows:
                    value = json.loads(row["payload"])
                    value.update(rewards=[], observations=[])
                    db.execute("UPDATE performance SET payload=? WHERE scope=? AND capability=? AND algorithm_id=?",
                               (canonical(value), scope, capability, row["algorithm_id"]))
                    cleared.add((capability, row["algorithm_id"]))
            # strategy_receipts stay immutable: revoked experience must not be
            # accepted again merely because its observation was removed.
        return {"feedback": len(invalidated_feedback), "models": invalidated_models,
                "strategy_observations": len(invalidated_strategies), "performance_rewards_cleared": len(cleared)}

    def forget(self, scope):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("feedback", "feedback_receipts", "models", "champions", "promotions", "performance", "events", "pins", "training_progress", "learning_jobs", "behavior_receipts"):
                db.execute("DELETE FROM " + table + " WHERE scope=?", (scope,))
            existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("source_collections", "source_members", "source_items", "source_terms", "source_progress", "strategy_observations", "strategy_receipts", "strategy_evidence"):
                if table in existing:
                    db.execute("DELETE FROM " + table + " WHERE scope=?", (scope,))
        return {"status": "forgotten", "summary": "The selected scope's learned features, models and decisions were removed. Audit evidence is retained."}

    def prune(self, scope, capability):
        config = self.config()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            pinned = set()
            for row in db.execute("SELECT payload FROM pins WHERE scope=?", (scope,)):
                for identities in json.loads(row[0]).get("model_ids", {}).values():
                    pinned.update(identities)
            active = {row[0] for row in db.execute("SELECT model_id FROM champions WHERE scope=?", (scope,))}
            rows = db.execute("SELECT id,payload FROM models WHERE scope=? AND capability=? ORDER BY created_at DESC", (scope, capability)).fetchall()
            keep = active | pinned | {row["id"] for row in rows[:config["max_models"]]}
            for row in rows:
                if row["id"] not in keep:
                    db.execute("DELETE FROM models WHERE scope=? AND id=?", (scope, row["id"]))
            retained_feedback = set()
            for row in rows:
                if row["id"] in keep:
                    value = json.loads(row["payload"])
                    retained_feedback.update(value.get("training_ids", []) + value.get("holdout_ids", []))
            fresh = {row["id"] for row in self._sample_rows(db, scope, capability, config["max_training_samples"], config["replay_groups"])}
            fresh.update(row[0] for row in db.execute("SELECT id FROM feedback WHERE scope=? AND capability=? AND source='imported_pending' ORDER BY seq DESC LIMIT ?",
                                                    (scope, capability, config["max_training_samples"])))
            for row in db.execute("SELECT id FROM feedback WHERE scope=? AND capability=?", (scope, capability)).fetchall():
                if row[0] not in fresh and row[0] not in retained_feedback:
                    db.execute("DELETE FROM feedback WHERE scope=? AND id=?", (scope, row[0]))

    def compact(self, scope):
        """Apply retention, checkpoint the journal and reclaim unused DB pages.

        Small hashed receipt IDs are retained so forgotten replay-window rows
        cannot be submitted again as new experience. Active/pinned lineage is
        retained independently of the moving replay window.
        """
        before = self.path.stat().st_size
        for capability in self.capabilities_with_feedback(scope):
            self.prune(scope, capability)
        maximum = self.config()["max_events"]
        with self.db() as db:
            db.execute("DELETE FROM events WHERE scope=? AND seq NOT IN (SELECT seq FROM events WHERE scope=? ORDER BY seq DESC LIMIT ?)",
                       (scope, scope, maximum))
            db.execute("DELETE FROM learning_jobs WHERE scope=? AND state IN ('completed','cancelled','failed') "
                       "AND id NOT IN (SELECT id FROM learning_jobs WHERE scope=? ORDER BY updated_at DESC LIMIT ?)",
                       (scope, scope, maximum))
        with self.db() as db:
            checkpoint = tuple(db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
            # VACUUM is intentionally outside a write transaction and only
            # exposed through the coordinator's maintenance exclusion.
            db.execute("VACUUM")
        return {"status": "compacted", "before_bytes": before, "after_bytes": self.path.stat().st_size,
                "checkpoint_busy": bool(checkpoint[0]), "anti_replay_receipts_retained": True,
                "summary": "Reclaimed unused learning storage while retaining active model evidence and replay protection."}

    def performance(self, scope, capability):
        with self.db() as db:
            rows = db.execute("SELECT algorithm_id,payload FROM performance WHERE scope=? AND capability=?", (scope, capability)).fetchall()
        return {row["algorithm_id"]: json.loads(row["payload"]) for row in rows}

    def observe_performance(self, scope, capability, algorithm_id, *, duration_ms=0., reward=None, failed=False, context=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM performance WHERE scope=? AND capability=? AND algorithm_id=?", (scope, capability, algorithm_id)).fetchone()
            value = json.loads(row[0]) if row else {"executions": 0, "failures": 0, "duration_ms": 0., "rewards": [], "observations": []}
            if duration_ms or failed:
                value["executions"] += 1
                value["failures"] += int(failed)
                value["duration_ms"] += max(0., float(duration_ms))
            if reward is not None:
                if not math.isfinite(float(reward)) or not 0 <= float(reward) <= 1:
                    raise ValueError("Measured usefulness must be between zero and one.")
                value["rewards"] = (value["rewards"] + [float(reward)])[-200:]
                value["observations"] = (value["observations"] + [{"context": context or {}, "reward": float(reward)}])[-200:]
            db.execute("INSERT OR REPLACE INTO performance VALUES(?,?,?,?)", (scope, capability, algorithm_id, canonical(value)))
        return value

    def pin(self, scope, run_id, snapshot):
        if not isinstance(run_id, str) or not run_id:
            return clean(snapshot)
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO pins VALUES(?,?,?)", (scope, run_id, canonical(snapshot)))
            result = json.loads(db.execute("SELECT payload FROM pins WHERE scope=? AND run_id=?", (scope, run_id)).fetchone()[0])
        return result

    def counts(self, scope):
        with self.db() as db:
            return {"decisions": db.execute("SELECT count(*) FROM events WHERE scope=? AND kind='decision'", (scope,)).fetchone()[0],
                    "feedback": db.execute("SELECT count(*) FROM feedback WHERE scope=? AND valid=1", (scope,)).fetchone()[0],
                    "models": db.execute("SELECT count(*) FROM models WHERE scope=?", (scope,)).fetchone()[0],
                    "active_models": db.execute("SELECT count(*) FROM champions WHERE scope=?", (scope,)).fetchone()[0]}
