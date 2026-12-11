"""Small, synthetic preservation fixtures for the actual installed upgrade gates.

The schema observer uses only sqlite3 and does not interpret legacy row payloads.
Learning imports happen inside the new installed interpreter, never in the old
client or the build harness. These examples express a preference, not an audit's
financial correctness.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3


LEARNING_COMPANY = "Synthetic Upgrade Learning"
LEARNING_CHECKS = ("new_intelligence_bytes_retained_through_rollback",
                   "new_intelligence_reused_after_reupgrade")
_ADDITIVE_SCHEMA = {
    "memory_intelligence_revocations": ("table", "memory_intelligence_revocations",
        "CREATE TABLE memory_intelligence_revocations(evidence_id TEXT PRIMARY KEY, created_at TEXT NOT NULL)"),
    "sqlite_autoindex_memory_intelligence_revocations_1": ("index", "memory_intelligence_revocations", None),
    "memory_entry_owners": ("table", "memory_entry_owners",
        "CREATE TABLE memory_entry_owners(entry_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, user_id TEXT NOT NULL)"),
    "sqlite_autoindex_memory_entry_owners_1": ("index", "memory_entry_owners", None),
    "memory_owner_namespace": ("index", "memory_entry_owners",
        "CREATE INDEX memory_owner_namespace ON memory_entry_owners(organization_id,user_id)"),
}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _cell(value):
    if isinstance(value, bytes):
        return {"sqlite_blob_hex": value.hex()}
    if isinstance(value, float):
        return {"sqlite_real_hex": value.hex()}
    return value


def file_fingerprints(directory):
    root = Path(directory)
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()}


def memory_snapshot(data_dir):
    """Capture every old schema object, column and row without rewriting it."""
    path = Path(data_dir).resolve() / "memory" / "memory.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database, database:
        database.execute("BEGIN")
        objects = {name: {"type": kind, "table": table, "sql": sql}
                   for kind, name, table, sql in database.execute(
                       "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")}
        tables = {}
        for name, item in objects.items():
            if item["type"] != "table":
                continue
            quoted = '"' + name.replace('"', '""') + '"'
            rows = sorted(_canonical([_cell(cell) for cell in row])
                          for row in database.execute("SELECT * FROM " + quoted))
            tables[name] = {"columns": [list(row) for row in database.execute("PRAGMA table_info(" + quoted + ")")],
                            "rows": len(rows), "rows_sha256": _digest(rows)}
    return {"objects": objects, "tables": tables}


def verify_memory_transition(before, after, before_files, after_files):
    """Permit the documented empty 0.5 tables while preserving all old data."""
    for name, item in before["objects"].items():
        if after["objects"].get(name) != item:
            raise AssertionError("An existing audit-memory schema object changed: " + name)
    for name, item in before["tables"].items():
        if after["tables"].get(name) != item:
            raise AssertionError("Existing audit-memory columns or rows changed: " + name)
    additions = set(after["objects"]) - set(before["objects"])
    if additions != set(_ADDITIVE_SCHEMA) - set(before["objects"]):
        raise AssertionError("The memory migration added an undocumented schema object or omitted a required object.")
    normalize = lambda value: re.sub(r"\s+", "", value).casefold() if value is not None else None
    for name in additions:
        item = after["objects"][name]
        kind, table, sql = _ADDITIVE_SCHEMA[name]
        if (item["type"], item["table"], normalize(item["sql"])) != (kind, table, normalize(sql)):
            raise AssertionError("The additive audit-memory schema differs from its declared form: " + name)
        if kind == "table" and after["tables"][name]["rows"] != 0:
            raise AssertionError("Migration inserted an owner or revocation into retained audit memory.")
    unchanged = lambda values: {name: value for name, value in values.items() if name != "memory.sqlite3"}
    if "memory.sqlite3" not in before_files or "memory.sqlite3" not in after_files or unchanged(before_files) != unchanged(after_files):
        raise AssertionError("The memory schema transition changed retained artifacts or other memory files.")
    return {"legacy_tables": len(before["tables"]), "legacy_rows": sum(t["rows"] for t in before["tables"].values()),
            "added_schema_objects": sorted(additions), "legacy_rows_and_schema_unchanged": True,
            "retained_artifact_bytes_unchanged": True}


def _features(index):
    return {"signal": float(index % 2), "other": (index % 3) / 10,
            "score": .8 if index % 2 else .2, "prediction": .9 if index % 2 else .1}


def seed_learning(data_dir, *, company=LEARNING_COMPANY):
    from getittaxed.intelligence.service import IntelligenceService

    service = IntelligenceService(data_dir)
    try:
        # Retain the legacy local namespace; the synthetic preference model has
        # its own company and cannot rerank the separate historical fixture.
        service.configure({"enabled": True, "organization_id": "local", "user_id": "local",
            "auto_learn": False, "auto_promote": True, "max_algorithms": 1,
            "max_runtime_ms": 5000, "training_timeout_ms": 10000, "min_training_samples": 8,
            "algorithm_parameters": {"online_sgd": {"epochs": 30, "learning_rate": .08}}})
        for index in range(64):
            result = service.record_feedback("memory_ranking", _features(index), index % 2,
                company=company, run_id="synthetic-upgrade-group-" + str(index // 8),
                evidence_ids=["synthetic:upgrade-preference:" + str(index)], source="approved_preference",
                feedback_id="synthetic-upgrade-preference-" + str(index), auto_train=False)
            if result["status"] != "recorded":
                raise AssertionError("The new installed client did not record the synthetic preference.")
        trained = service.dispatch("intelligence.train", {"company": company,
            "capability": "memory_ranking", "algorithm_id": "online_sgd"})
        if not any(model.get("status") == "active" for model in trained["models"]):
            raise AssertionError("The new installed client did not evaluate and activate its real learning model: " + str(trained))
    finally:
        service.close()
    return observe_learning(data_dir, company=company)


def observe_learning(data_dir, *, company=LEARNING_COMPANY):
    from getittaxed.intelligence.service import IntelligenceService

    service = IntelligenceService(data_dir)
    try:
        scope = service.store.scope(company)
        models = service.store.models(scope["key"], "memory_ranking", include_state=True)
        result = service.request("memory_ranking", {"items": [
            {"id": "unhelpful", "features": _features(0)}, {"id": "helpful", "features": _features(1)}]},
            company=company)
        if (result["status"] != "executed" or result["algorithms"] != ["online_sgd"]
                or not result["model_versions"] or result["ranking"][0] != "helpful"):
            raise AssertionError("The new installed client did not use its evaluated model for real predictions: " + str(result))
        return {"scope": scope, "config": service.config(), "models_sha256": _digest(models),
                "models": len(models), "feedback": service.status(company)["counts"]["feedback"],
                "model_versions": result["model_versions"], "scores": result["scores"], "ranking": result["ranking"],
                "actual_model_prediction": True, "financial_acceptance_claimed": False}
    finally:
        service.close()
