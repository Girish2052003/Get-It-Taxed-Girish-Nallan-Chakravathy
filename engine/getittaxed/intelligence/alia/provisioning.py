"""Once-authorized catalogue provisioning through the existing pack manager."""
from __future__ import annotations

from datetime import datetime, timezone
import shutil
import time

from getittaxed.intelligence.library_packs import runtime_identity
from getittaxed.intelligence.algorithms.optional import dependencies, local_asset
from getittaxed.intelligence.provisioning import MLProvisioner
from getittaxed.intelligence.store import digest
from .lifecycle import FileLock, private_root, read_private_json, write_private_json


def catalogue_snapshot(data_dir):
    root = private_root(data_dir)
    state = read_private_json(root.parent / "provisioning" / "state.json",
                              default={"version": 1, "sources": []}, limit=1024**2)
    sources = state.get("sources")
    if state.get("version") != 1 or not isinstance(sources, list) or len(sources) > 200:
        raise ValueError("The configured library catalogue has an incompatible contract.")
    # Model entries also commit provenance, safe data content and exact expanded
    # populations. Adding one changes the whole reviewed catalogue commitment.
    return {"sha256": digest(sources), "sources": sources, "count": len(sources)}


class AutonomousProvisioning:
    def __init__(self, service, settings_getter, policy, *, active_audit=lambda: False, manager=None):
        self.service, self.settings_getter, self.policy = service, settings_getter, policy
        self.active_audit = active_audit
        self.root = private_root(service.store.data_dir)
        self.path = self.root / "provisioning-budget.json"
        self._automatic_job = False
        self.manager = manager or MLProvisioner(service, settings_getter, self._cancelled)
        if manager is not None:
            previous_gate = manager.active_audit
            manager.active_audit = lambda: previous_gate() or (self._automatic_job and self._cancelled())
        self._stop = False
        self._commitment = None
        self._resource_override = None
        self._operation = None
        self._warm_retry = {}

    @staticmethod
    def _resource_gate(config, resources):
        minimum = (config["memory_reserve_mb"] + config["background_min_memory_mb"]) * 1024**2
        if (resources.get("available_bytes") is None or resources["available_bytes"] < minimum
                or resources.get("cpu_percent") is None or resources["cpu_percent"] >= config["background_max_cpu_percent"]):
            return True
        if resources.get("on_ac") is not True:
            battery = resources.get("battery_percent")
            if resources.get("battery_present") is not False and battery is None:
                return True
            if battery is not None and battery <= config["background_min_battery_percent"]:
                return True
        return False

    def _cancelled(self):
        current = self.policy.get()
        config = self.service.config()
        stopped = bool(self._stop or self.active_audit() or not current["proactive"] or not config["enabled"]
                    or not config["auto_learn"] or not config["background_learning"]
                    or (self._operation == "download" and (not current["autonomous_provisioning"]
                        or self._commitment is not None and current["catalogue_sha256"] != self._commitment)))
        if stopped:
            return True
        return bool(self._commitment is not None and catalogue_snapshot(self.service.store.data_dir)["sha256"] != self._commitment)

    def _wait_job(self, resources, cancelled):
        while self.manager.busy:
            latest = self.service.config()
            observed = resources if resources is not None else self.service.background.resource_probe(latest)
            if self._cancelled() or cancelled() or self._resource_gate(latest, observed):
                self.manager.cancel()
            self.manager.thread.join(timeout=.1)
        return self.manager.status()["job"]

    def _warm_one(self, config, catalogue, resources, cancelled):
        """Use existing local-work consent; future network permission is separate."""
        selected = None
        for algorithm_id, asset in sorted(config["local_assets"].items()):
            if algorithm_id not in {"sentence_transformer", "cross_encoder"} or algorithm_id in config["disabled_algorithms"]:
                continue
            adapter = self.service.registry.get(algorithm_id)
            parameters = self.service.registry.parameters(algorithm_id, config)
            if self.service.executor.asset_readiness(adapter, parameters).get("warm"):
                return None  # Keep one useful resident model; do not cycle all assets.
            if not asset.get("sha256") or not asset.get("files") or dependencies(adapter.requires, parameters):
                continue
            provenance = asset.get("provenance", {})
            if not provenance.get("source") or not provenance.get("licence"):
                continue
            if asset.get("catalogue_source_id") and not any(source.get("kind") == "model_asset"
                    and source.get("id") == asset["catalogue_source_id"] and source.get("sha256") == asset.get("archive_sha256")
                    and source.get("content_sha256") == asset["sha256"] and source.get("algorithms") == [algorithm_id]
                    for source in catalogue["sources"]):
                continue
            key = (algorithm_id, asset["sha256"])
            retry = self._warm_retry.get(key, {})
            if retry.get("attempts", 0) >= 3 or retry.get("after", 0) > time.monotonic():
                continue
            selected = (algorithm_id, asset, key)
        if selected is None:
            return None
        algorithm_id, asset, key = selected
        self._warm_retry[key] = {"attempts": self._warm_retry.get(key, {}).get("attempts", 0) + 1,
                                 "after": time.monotonic() + 60}
        self._operation, self._commitment, self._automatic_job = "warm", catalogue["sha256"], True
        try:
            self.manager.start("warm", {"algorithm_id": algorithm_id, "asset_sha256": asset["sha256"],
                "catalogue_sha256": catalogue["sha256"], "consent": True}, autonomous=True)
            job = self._wait_job(resources, cancelled)
            result = (job.get("result") or {}).get("functional_evaluation", {})
            ready = self.service.executor.asset_readiness(adapter=self.service.registry.get(algorithm_id),
                config=self.service.registry.parameters(algorithm_id, self.service.config()))
            succeeded = result.get("passed") is True and ready.get("warm") is True
            if succeeded:
                self._warm_retry.pop(key, None)
            return {"state": "completed" if succeeded else job["state"] if job["state"] != "completed" else "unqualified",
                    "kind": "model_warm", "algorithm_id": algorithm_id, "downloads_started": 0,
                    "network_used": False, "runtime_readiness": ready, "qualification_budget_ms": 30000}
        finally:
            self._automatic_job = False
            self._operation, self._commitment = None, None

    def _budget(self):
        state = read_private_json(self.path, default={"version": 1, "operations": []}, limit=1024**2)
        if state.get("version") != 1 or not isinstance(state.get("operations"), list) or len(state["operations"]) > 1024:
            raise ValueError("The durable library download budget is incompatible.")
        return state

    def tick(self, *, resources=None, cancelled=lambda: False):
        if self.manager.busy:
            return {"state": "deferred", "reason": "provisioning_in_progress"}
        self._commitment = None
        self._operation = None
        self._resource_override = resources
        policy = self.policy.get()
        if self._cancelled() or cancelled():
            return {"state": "deferred", "reason": "permission_or_foreground"}
        config = self.service.config()
        measured = resources if resources is not None else self.service.background.resource_probe(config)
        if self._resource_gate(config, measured):
            return {"state": "deferred", "reason": "hardware_headroom"}
        catalogue = catalogue_snapshot(self.service.store.data_dir)
        self.manager.configure(catalogue["sources"])
        warmed = self._warm_one(config, catalogue, resources, cancelled)
        if warmed is not None:
            return warmed
        if not policy["autonomous_provisioning"]:
            return {"state": "deferred", "reason": "permission_or_foreground", "downloads_started": 0}
        if self.settings_getter().get("network_mode") != "online":
            return {"state": "local_fallback", "reason": "network_permission", "downloads_started": 0}
        if not catalogue["sources"] or catalogue["sha256"] != policy["catalogue_sha256"]:
            return {"state": "local_fallback", "reason": "catalogue_not_authorized", "downloads_started": 0}
        self._commitment = catalogue["sha256"]
        self._operation = "download"
        # Revalidate every entry with the established registry/admission schema.
        identity = runtime_identity()
        missing_libraries, missing_models = set(), set()
        for algorithm_id in {identity for source in catalogue["sources"] for identity in source["algorithms"]}:
            if algorithm_id in config["disabled_algorithms"]:
                continue
            adapter = self.service.registry.get(algorithm_id)
            parameters = self.service.registry.parameters(algorithm_id, config)
            if dependencies(getattr(adapter, "requires", ()), parameters):
                missing_libraries.add(algorithm_id)
            if getattr(adapter, "needs_asset", False):
                asset = config["local_assets"].get(algorithm_id)
                if not asset:
                    missing_models.add(algorithm_id)
                elif asset.get("catalogue_source_id"):
                    try:
                        local_asset(parameters)
                    except (OSError, ValueError):
                        missing_models.add(algorithm_id)
                # An explicit local-folder choice remains the user's choice;
                # absent libraries do not authorize replacing that model.
        packs = {item["id"] for item in self.service.library_packs.status()["packs"] if item.get("state") == "ready"}
        candidates = [source for source in catalogue["sources"]
                      if type(source.get("bytes")) is int and source["bytes"] <= policy["max_pack_bytes"]
                      and ((source.get("kind") == "model_asset" and source["platform"] in {"any", identity["platform"]}
                            and missing_models.intersection(source["algorithms"])
                            and source["extracted_bytes"] <= config["max_memory_mb"] * 1024**2)
                           or (source.get("kind", "library_pack") == "library_pack"
                               and source["platform"] == identity["platform"] and source.get("python") == identity["python"]
                               and source["sha256"] not in packs and missing_libraries.intersection(source["algorithms"])))]
        day = datetime.now(timezone.utc).date().isoformat()
        selected = operation = None
        with FileLock(self.root / "provisioning-budget.lock", timeout=2):
            state = self._budget()
            used = sum(row["bytes"] for row in state["operations"] if row["day"] == day)
            for source in sorted(candidates, key=lambda value: (value["bytes"], value["id"])):
                previous = [row for row in state["operations"] if row["sha256"] == source["sha256"]]
                if len(previous) >= 3 or (previous and previous[-1].get("retry_epoch", 0) > time.time()):
                    continue
                if used + source["bytes"] > policy["daily_download_bytes"]:
                    continue
                required = source["bytes"] * 2 + source.get("extracted_bytes", source["bytes"])
                if shutil.disk_usage(self.root).free < required + policy["min_free_disk_mb"] * 1024**2:
                    continue
                selected = source
                operation = {"sha256": source["sha256"], "day": day, "bytes": source["bytes"], "kind": source.get("kind", "library_pack"),
                             "state": "reserved", "attempt": len(previous) + 1,
                             "catalogue_sha256": catalogue["sha256"], "reserved_epoch": time.time()}
                state["operations"].append(operation)
                # Reservation is not refunded after failure/crash: interrupted
                # downloads cannot silently reset the daily network budget.
                write_private_json(self.path, state)
                break
        if selected is None:
            return {"state": "local_fallback", "reason": "no_eligible_pack_or_budget", "downloads_started": 0}
        try:
            if self._cancelled() or cancelled():
                operation["state"] = "cancelled"
            else:
                self._automatic_job = True
                receipt = self.manager.start("install", {"source_id": selected["id"], "consent": True, "catalogue_sha256": catalogue["sha256"]},
                                             byte_budget=selected["bytes"], autonomous=True)
                operation["job_id"] = receipt["job_id"]
                job = self._wait_job(resources, cancelled)
                operation["state"] = job["state"]
        except Exception as exc:
            operation.update(state="failed", reason=type(exc).__name__)
        finally:
            self._automatic_job = False
            operation["finished_epoch"] = time.time()
            operation["retry_epoch"] = time.time() + min(3600, 60 * 2 ** (operation["attempt"] - 1))
            with FileLock(self.root / "provisioning-budget.lock", timeout=2):
                state = self._budget()
                for index, row in enumerate(state["operations"]):
                    if row["sha256"] == operation["sha256"] and row["reserved_epoch"] == operation["reserved_epoch"]:
                        state["operations"][index] = operation
                        break
                write_private_json(self.path, state)
        return {"state": operation["state"], "downloads_started": 1,
                "reserved_bytes": operation["bytes"], "attempt": operation["attempt"],
                "kind": operation["kind"],
                "bundled_fallback_available": True}

    def cancel(self):
        self._stop = True
        if self.manager.busy:
            self.manager.cancel()

    def close(self):
        self.cancel()
        self.manager.close()
