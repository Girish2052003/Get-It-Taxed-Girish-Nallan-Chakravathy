"""Once-authorized catalogue provisioning through the existing pack manager."""
from __future__ import annotations

from datetime import datetime, timezone
import shutil
import time

from getittaxed.intelligence.library_packs import runtime_identity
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
    # This commitment is over complete validated entries, including executable
    # hashes, URLs, distributions, platform, ABI, and declared byte population.
    return {"sha256": digest(sources), "sources": sources, "count": len(sources)}


class AutonomousProvisioning:
    def __init__(self, service, settings_getter, policy, *, active_audit=lambda: False, manager=None):
        self.service, self.settings_getter, self.policy = service, settings_getter, policy
        self.active_audit = active_audit
        self.root = private_root(service.store.data_dir)
        self.path = self.root / "provisioning-budget.json"
        self.manager = manager or MLProvisioner(service, settings_getter, self._cancelled)
        self._stop = False
        self._commitment = None
        self._resource_override = None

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
        return bool(self._stop or self.active_audit() or not current["autonomous_provisioning"]
                    or not current["proactive"] or not config["enabled"]
                    or (self._commitment is not None and current["catalogue_sha256"] != self._commitment))

    def _budget(self):
        state = read_private_json(self.path, default={"version": 1, "operations": []}, limit=1024**2)
        if state.get("version") != 1 or not isinstance(state.get("operations"), list) or len(state["operations"]) > 1024:
            raise ValueError("The durable library download budget is incompatible.")
        return state

    def tick(self, *, resources=None, cancelled=lambda: False):
        self._resource_override = resources
        policy = self.policy.get()
        if self._cancelled() or cancelled():
            return {"state": "deferred", "reason": "permission_or_foreground"}
        if self.settings_getter().get("network_mode") != "online":
            return {"state": "local_fallback", "reason": "network_permission", "downloads_started": 0}
        config = self.service.config()
        measured = resources if resources is not None else self.service.background.resource_probe(config)
        if self._resource_gate(config, measured):
            return {"state": "deferred", "reason": "hardware_headroom"}
        catalogue = catalogue_snapshot(self.service.store.data_dir)
        if not catalogue["sources"] or catalogue["sha256"] != policy["catalogue_sha256"]:
            return {"state": "local_fallback", "reason": "catalogue_not_authorized", "downloads_started": 0}
        self._commitment = catalogue["sha256"]
        # Revalidate every entry with the established registry/admission schema.
        self.manager.configure(catalogue["sources"])
        identity = runtime_identity()
        missing = {item["id"] for item in self.service.registry.catalogue(config) if not item["available"]}
        packs = {item["id"] for item in self.service.library_packs.status()["packs"] if item.get("state") == "ready"}
        candidates = [source for source in catalogue["sources"]
                      if source["platform"] == identity["platform"] and source.get("python") == identity["python"]
                      and type(source.get("bytes")) is int and source["bytes"] <= policy["max_pack_bytes"]
                      and source["sha256"] not in packs and missing.intersection(source["algorithms"])]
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
                if shutil.disk_usage(self.root).free < source["bytes"] * 3 + policy["min_free_disk_mb"] * 1024**2:
                    continue
                selected = source
                operation = {"sha256": source["sha256"], "day": day, "bytes": source["bytes"],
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
                receipt = self.manager.start("install", {"source_id": selected["id"], "consent": True},
                                             byte_budget=selected["bytes"])
                operation["job_id"] = receipt["job_id"]
                while self.manager.busy:
                    latest = self.service.config()
                    observed = resources if resources is not None else self.service.background.resource_probe(latest)
                    if self._cancelled() or cancelled() or self._resource_gate(latest, observed):
                        self.manager.cancel()
                    self.manager.thread.join(timeout=.1)
                job = self.manager.status()["job"]
                operation["state"] = job["state"]
        except Exception as exc:
            operation.update(state="failed", reason=type(exc).__name__)
        finally:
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
                "bundled_fallback_available": True}

    def cancel(self):
        self._stop = True
        if self.manager.busy:
            self.manager.cancel()

    def close(self):
        self.cancel()
        self.manager.close()
