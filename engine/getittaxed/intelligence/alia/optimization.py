"""Measured incremental-index, cache and resource proposals.

Plans refer to the existing index and saved budgets. They never delete evidence,
change an active run's settings, infer GPU capacity from names, or start a model.
"""
from __future__ import annotations

import json
import math
import time

from ..source_index import INDEX_CONTRACT, SourceIndex, _member
from ..store import FEATURE_VERSION


def _quantity(value, *, default=None):
    if type(value) not in {int, float} or not math.isfinite(value) or value < 0:
        return default
    return value


def resource_proposal(config, telemetry, *, audit_active=False, operations=()):
    telemetry = telemetry if isinstance(telemetry, dict) else {}
    if audit_active:
        return {"status": "deferred", "reason": "audit_priority", "recommended_workers": 0,
                "configuration_changed": False, "active_run_changed": False}
    cores = _quantity(telemetry.get("available_cores"))
    available = _quantity(telemetry.get("available_bytes"))
    cpu = _quantity(telemetry.get("cpu_percent"))
    battery = _quantity(telemetry.get("battery_percent"))
    if cpu is not None and cpu > config["background_max_cpu_percent"]:
        return {"status": "deferred", "reason": "cpu_pressure", "recommended_workers": 0, "configuration_changed": False}
    if telemetry.get("on_battery") is True and battery is not None and battery < config["background_min_battery_percent"]:
        return {"status": "deferred", "reason": "battery_reserve", "recommended_workers": 0, "configuration_changed": False}
    if available is None or cores is None:
        return {"status": "unknown", "recommended_workers": 0, "reason": "resource_observation_incomplete",
                "configuration_changed": False, "missing": [key for key, value in (("available_bytes", available), ("available_cores", cores)) if value is None]}
    reserve = config["memory_reserve_mb"] * 1024 * 1024
    usable = max(0, available - reserve)
    observations = sorted(value for row in operations
                          if (value := _quantity(row.get("peak_memory_bytes"))) is not None and value > 0)
    # A measured p95 is explicitly an estimate, never a proof about future peaks.
    estimate = observations[max(0, math.ceil(.95 * len(observations)) - 1)] if observations else config["max_memory_mb"] * 1024 * 1024
    estimate = max(config["background_min_memory_mb"] * 1024 * 1024, math.ceil(estimate * 1.2))
    workers = min(config["max_algorithms"], max(0, int(cores)), int(usable // estimate))
    return {"status": "available" if workers else "deferred", "reason": "observed_headroom" if workers else "memory_reserve",
            "recommended_workers": workers, "estimated_bytes_per_worker": estimate, "usable_memory_bytes": int(usable),
            "observation_count": len(observations), "memory_basis": "observed_p95_plus_20_percent" if observations else "saved_worker_limit_plus_20_percent",
            "gpu_routing": "worker_native_admission_required" if config.get("neural_acceleration", False) else "cpu_by_policy",
            "gpu_execution_verified": False, "configuration_changed": False,
            "active_run_changed": False, "assumptions": "Future memory peaks may differ; the existing worker memory guard remains mandatory."}


def schedule_proposal(jobs, *, now_epoch=None, maximum=8):
    if not isinstance(jobs, list) or len(jobs) > 1024 or type(maximum) is not int or not 1 <= maximum <= 64:
        raise ValueError("Job scheduling requires a bounded population and concurrency ceiling.")
    observed = time.time() if now_epoch is None else float(now_epoch)
    priorities = {"audit": 1000., "recovery": 100., "source_refresh": 40., "evaluation": 20., "training": 10., "compaction": 5.}
    ready, deferred = [], []
    for row in jobs:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("Every scheduling candidate needs its durable job identity.")
        if row.get("state") not in {"queued", "deferred", "pending"} or row.get("dependencies_ready", True) is not True:
            deferred.append({"id": row["id"], "reason": "state_or_dependency"})
            continue
        created = _quantity(row.get("created_epoch"), default=observed)
        age = max(0., observed - created)
        cost = max(1., _quantity(row.get("predicted_duration_ms"), default=1000.))
        score = priorities.get(row.get("kind"), 1.) + min(100., age / 3600.) + 1000. / cost
        ready.append((score, row["id"]))
    ready.sort(key=lambda row: (-row[0], row[1]))
    return {"status": "available", "ranking": [identity for _, identity in ready],
            "proposed_start_ids": [identity for _, identity in ready[:maximum]], "deferred": deferred,
            "jobs_started": 0, "method": "audit_priority_ageing_and_measured_cost"}


class OperationalOptimization:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def incremental_plan(self, scope, inventory):
        collection = SourceIndex.collection(inventory)
        with self.store.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_members'").fetchone():
                old, progress, compatible = {}, {}, False
            else:
                previous = db.execute("SELECT contract,feature_version FROM source_collections WHERE scope=? AND collection=?",
                                      (scope, collection)).fetchone()
                compatible = bool(previous and previous[0] == INDEX_CONTRACT and previous[1] == FEATURE_VERSION)
                old = {row[0]: row[1] for row in db.execute("SELECT table_id,member FROM source_members WHERE scope=? AND collection=?", (scope, collection))}
                progress = {row[0]: {"visited": row[1], "complete": bool(row[2]), "member": row[3]} for row in db.execute(
                    "SELECT table_id,visited,complete,member FROM source_progress WHERE scope=? AND collection=?", (scope, collection))}
        maximum = self.service.config()["source_index_max_items"]
        tables = inventory.get("tables", [])
        if not isinstance(tables, list):
            raise ValueError("Incremental preparation needs the retained engine inventory.")
        changes, reused, resume = [], [], []
        ids = set()
        for table in tables[:maximum]:
            identity, member = str(table["id"]), _member(table)
            ids.add(identity)
            if not compatible or old.get(identity) != member:
                changes.append({"table_id": identity, "member": member, "reason": "new_or_changed_content_or_reader_contract"})
            else:
                reused.append(identity)
                prior = progress.get(identity, {})
                if prior.get("member") != member or not prior.get("complete"):
                    resume.append({"table_id": identity, "visited": prior.get("visited", 0)})
        bounded = len(tables) > maximum
        return {"status": "available", "collection": collection, "source_sha256": inventory.get("sha256"),
                "refresh": changes, "reusable": reused, "resume_coverage": resume,
                "removed": sorted(set(old) - ids) if not bounded else [], "bounded": bounded,
                "financial_population_coverage": False, "index_mutated": False,
                "summary": "Changed member commitments require refresh; unchanged partial members resume their existing coverage cursor."}

    def cache_plan(self, scope, *, pinned_ids=()):
        if not isinstance(pinned_ids, (list, tuple, set)) or len(pinned_ids) > 10000:
            raise ValueError("Pinned cache identities must be bounded.")
        config = self.service.config()
        maximum, byte_limit = config["source_index_max_items"], config["max_state_bytes"]
        with self.store.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_items'").fetchone():
                return {"status": "insufficient_data", "eviction_candidates": [], "index_mutated": False}
            rows = db.execute("SELECT id,collection,table_id,member,seen,length(CAST(payload AS BLOB)) AS bytes "
                              "FROM source_items WHERE scope=? ORDER BY seen DESC,id LIMIT ?", (scope, maximum + 10001)).fetchall()
            current = {(row[0], row[1]): row[2] for row in db.execute(
                "SELECT m.collection,m.table_id,m.member FROM source_members m "
                "JOIN source_collections c ON c.scope=m.scope AND c.collection=m.collection "
                "WHERE m.scope=? AND m.generation=c.generation", (scope,))}
        pinned = set(pinned_ids)
        protected = [row for row in rows if row["id"] in pinned]
        retained = {row["id"] for row in protected}
        used = sum(row["bytes"] for row in protected)
        evictions = []
        for row in rows:
            if row["id"] in pinned:
                continue
            stale = current.get((row["collection"], row["table_id"])) != row["member"]
            if stale or len(retained) >= maximum or used + row["bytes"] > byte_limit:
                evictions.append({"id": row["id"], "bytes": row["bytes"], "reason": "stale_member" if stale else "refresh_recency_budget"})
            else:
                retained.add(row["id"])
                used += row["bytes"]
        return {"status": "available", "retained_items": len(retained), "retained_feature_bytes": used,
                "eviction_candidates": evictions, "protected_items": len(protected),
                "budget_satisfied": used <= byte_limit and len(retained) <= maximum,
                "policy": "member_validity_then_observed_index_refresh_recency", "index_mutated": False,
                "financial_evidence_deleted": False, "bounded": len(rows) == maximum + 10001,
                "summary": "A proposal for the replaceable learning index; source evidence and pinned identities remain protected."}

    def measured_operations(self, scope):
        # Existing observed-operation labels are admitted by the engine, not by
        # clients supplying a claim that a proposed optimization was safe.
        samples = self.store.samples(scope, "workload_prediction")
        return [{"peak_memory_bytes": sample["metadata"].get("peak_memory_bytes")}
                for sample in samples if sample.get("source") == "observed_operation" and
                self.service._memory_evidence_valid(sample.get("evidence_ids", []), scope)]
