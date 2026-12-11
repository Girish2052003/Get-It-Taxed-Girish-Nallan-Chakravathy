"""Recover optional learning work and quarantine corrupt learned artifacts."""
from __future__ import annotations

import json

from getittaxed.intelligence.store import FEATURE_VERSION, canonical, now


class LearningRecovery:
    def __init__(self, service):
        self.service, self.store = service, service.store
        with self.store.db() as database:
            database.execute("CREATE TABLE IF NOT EXISTS alia_quarantine (id TEXT PRIMARY KEY, "
                             "scope TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL, "
                             "created_at TEXT NOT NULL, payload TEXT NOT NULL)")

    def recover_jobs(self):
        # Called only by the process holding scheduler.lock. A second desktop
        # cannot mistake the daemon's actively running fit for a crashed one.
        return {"recovered_jobs": self.store.recover_training_jobs(), "success_assumed": False}

    def inspect(self, *, cancelled=lambda: False, maximum=128):
        if type(maximum) is not int or not 1 <= maximum <= 1024:
            raise ValueError("Learning recovery requires a bounded inspection population.")
        config = self.service.config()
        interrupted = lambda: cancelled() or self.service.config() != config
        current = self.store.scope(config=config)
        scopes = self.store.namespace_scopes(current)
        inspected = quarantined = restored = 0
        byte_budget = min(64 * 1024**2, config["max_memory_mb"] * 1024**2 // 4)
        replacements = []
        for scope in scopes:
            if interrupted() or inspected >= maximum:
                break
            with self.store.db() as database:
                candidates = [dict(row) for row in database.execute(
                    "SELECT id,length(payload) AS bytes FROM models WHERE scope=? ORDER BY status='active' DESC,created_at DESC LIMIT ?",
                    (scope["key"], maximum - inspected))]
            for candidate in candidates:
                if interrupted():
                    break
                inspected += 1
                if candidate["bytes"] > byte_budget:
                    continue
                with self.store.db() as database:
                    current_row = database.execute("SELECT * FROM models WHERE id=? AND scope=?",
                                                   (candidate["id"], scope["key"])).fetchone()
                if current_row is None:
                    continue
                row = dict(current_row)
                try:
                    model = self.store._model_from_row(row)
                except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                    with self.store.db() as database:
                        database.execute("BEGIN IMMEDIATE")
                        # A concurrent replacement invalidates this inspection.
                        present = database.execute("SELECT payload FROM models WHERE id=? AND scope=?",
                                                   (row["id"], row["scope"])).fetchone()
                        if not present or present[0] != row["payload"]:
                            continue
                        database.execute("INSERT OR IGNORE INTO alia_quarantine VALUES(?,?,?,?,?,?)",
                            (row["id"], row["scope"], "model", "integrity_mismatch", now(), canonical(row)))
                        database.execute("DELETE FROM champions WHERE scope=? AND model_id=?", (row["scope"], row["id"]))
                        database.execute("DELETE FROM models WHERE scope=? AND id=?", (row["scope"], row["id"]))
                    quarantined += 1
                    replacements.append((scope, row["capability"], row["algorithm_id"]))
                    continue
                try:
                    implementation = self.service.registry.get(model["algorithm_id"]).spec.implementation_version
                    compatible = (model.get("feature_version") == FEATURE_VERSION
                        and model.get("implementation_version") == implementation
                        and model.get("metrics", {}).get("evaluation", {}).get("version") == 2)
                except ValueError:
                    compatible = False
                # Privacy withdrawal is a present execution gate, not evidence
                # that intact retained model bytes became incompatible.
                if model["status"] == "active" and not compatible:
                    with self.store.db() as database:
                        database.execute("UPDATE models SET status='incompatible' WHERE id=? AND scope=?",
                                         (row["id"], row["scope"]))
                        database.execute("DELETE FROM champions WHERE scope=? AND model_id=?", (row["scope"], row["id"]))
                    quarantined += 1
                    replacements.append((scope, row["capability"], row["algorithm_id"]))
        for scope, capability, algorithm in replacements:
            if interrupted() or not self.service.config()["auto_promote"]:
                break
            if algorithm in self.service.config()["disabled_algorithms"]:
                continue
            with self.store.db() as database:
                candidates = [row[0] for row in database.execute(
                    "SELECT id FROM models WHERE scope=? AND capability=? AND algorithm_id=? "
                    "AND status IN ('retired','evaluated') AND length(payload)<=? ORDER BY created_at DESC LIMIT 8",
                    (scope["key"], capability, algorithm, byte_budget))]
            for identity in candidates:
                if interrupted():
                    break
                try:
                    model = self.store.model(scope["key"], identity)
                    # These immutable artifacts already passed local held-out
                    # evaluation. Reactivation rechecks valid training lineage;
                    # recovery never blesses imported or newly fitted bytes.
                    if self.service._model_allowed(model) and model.get("metrics", {}).get("accepted") and not interrupted():
                        self.store.activate(scope["key"], identity, rollback=True)
                        restored += 1
                        break
                except (ValueError, KeyError, TypeError):
                    continue
        return {"state": "cancelled" if interrupted() else "completed", "inspected": inspected,
                "quarantined": quarantined, "restored": restored, "audit_evidence_changed": False}

    def status(self):
        scope = self.store.scope()
        scopes = self.store.namespace_scopes(scope)
        total = 0
        with self.store.db() as database:
            for value in scopes:
                total += database.execute("SELECT count(*) FROM alia_quarantine WHERE scope=?", (value["key"],)).fetchone()[0]
        return {"quarantined_artifacts": total}
