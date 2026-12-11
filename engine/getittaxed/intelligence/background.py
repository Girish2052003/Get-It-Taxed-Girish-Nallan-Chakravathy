"""Durable, idle-time training using the existing evaluated model lifecycle."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .learning import LearningManager
from .resources import resources as memory_resources
from .runtime import LocalExecutor
from .store import FEATURE_VERSION


class ResourceProbe:
    """Bounded OS observations; unknown measurements remain explicit."""
    def __init__(self):
        self.previous_cpu = None
        self.cached = None
        self.measured_at = 0.

    def _cpu(self):
        total = idle = None
        try:
            if sys.platform.startswith("linux"):
                with Path("/proc/stat").open(encoding="ascii") as stream:
                    values = list(map(int, stream.readline().split()[1:9]))
                if len(values) >= 4:
                    idle = values[3] + (values[4] if len(values) > 4 else 0)
                    total = sum(values)
            elif os.name == "nt":
                from ctypes import wintypes
                idle_time, kernel_time, user_time = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
                function = ctypes.windll.kernel32.GetSystemTimes
                function.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3
                function.restype = wintypes.BOOL
                if function(ctypes.byref(idle_time), ctypes.byref(kernel_time), ctypes.byref(user_time)):
                    value = lambda item: (item.dwHighDateTime << 32) + item.dwLowDateTime
                    idle, total = value(idle_time), value(kernel_time) + value(user_time)
        except (OSError, ValueError, AttributeError):
            pass
        previous, self.previous_cpu = self.previous_cpu, (total, idle)
        if total is None or idle is None or previous is None or previous[0] is None or total <= previous[0]:
            return None
        return max(0., min(100., 100 * (1 - (idle - previous[1]) / (total - previous[0]))))

    @staticmethod
    def _power():
        try:
            if os.name == "nt":
                class Power(ctypes.Structure):
                    _fields_ = [(name, ctypes.c_ubyte) for name in ("ACLineStatus", "BatteryFlag", "BatteryLifePercent", "SystemStatusFlag")] + [
                        ("BatteryLifeTime", ctypes.c_uint32), ("BatteryFullLifeTime", ctypes.c_uint32)]
                value = Power()
                function = ctypes.windll.kernel32.GetSystemPowerStatus
                function.argtypes = [ctypes.POINTER(Power)]
                function.restype = ctypes.c_int
                if function(ctypes.byref(value)):
                    return {"on_ac": None if value.ACLineStatus == 255 else value.ACLineStatus == 1,
                            "battery_percent": None if value.BatteryLifePercent == 255 else value.BatteryLifePercent,
                            "battery_present": None if value.BatteryFlag == 255 else not bool(value.BatteryFlag & 128),
                            "power_source": "Windows GetSystemPowerStatus"}
            elif sys.platform.startswith("linux"):
                root = Path("/sys/class/power_supply")
                if root.is_dir():
                    batteries, online, detected = [], [], False
                    for device in root.iterdir():
                        kind = (device / "type").read_text(encoding="ascii").strip()
                        if kind == "Battery":
                            detected = True
                            batteries.append(float((device / "capacity").read_text(encoding="ascii").strip()))
                            status = (device / "status").read_text(encoding="ascii").strip()
                            if status in {"Charging", "Full"}:
                                online.append(True)
                        elif (device / "online").is_file():
                            online.append((device / "online").read_text(encoding="ascii").strip() == "1")
                    return {"on_ac": any(online) if online else not detected,
                            "battery_percent": min(batteries) if batteries else None,
                            "battery_present": detected, "power_source": "Linux power_supply"}
        except (OSError, ValueError, AttributeError):
            pass
        return {"on_ac": None, "battery_percent": None, "battery_present": None, "power_source": "unavailable"}

    def __call__(self, config):
        if self.cached is not None and time.monotonic() - self.measured_at < .5:
            return dict(self.cached)
        memory = memory_resources(config)
        self.cached = {"cpu_percent": self._cpu(), "available_bytes": memory.get("available_bytes"),
                       "worker_memory_budget_bytes": memory.get("worker_memory_budget_bytes"), **self._power()}
        self.measured_at = time.monotonic()
        return dict(self.cached)


class BackgroundLearning:
    def __init__(self, service, *, resource_probe=None, clock=None):
        self.service, self.store = service, service.store
        self.clock = clock or time.monotonic
        self.resource_probe = resource_probe or ResourceProbe()
        self.active_audit = lambda: False
        self.last_activity = self.clock()
        self._stop, self._wake = threading.Event(), threading.Event()
        self._tick_lock = threading.Lock()
        self._maintenance_guard = threading.Lock()
        self._maintenance_count = 0
        self._thread = None
        self._current_job = None
        self._last_scope = None
        self._last = {"state": "not_started", "reason": "The desktop host has not started idle learning."}
        # Training never shares an executor lock with audit inference.
        self.executor = LocalExecutor(dependency_paths=service.library_packs.paths)
        self.learner = LearningManager(self.store, service.registry, self.executor, model_allowed=service._model_allowed)

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def notify_activity(self, idle_ms=None):
        if idle_ms is not None and (type(idle_ms) is not int or not 0 <= idle_ms <= 86400000):
            raise ValueError("App idle time must be from zero to one day in milliseconds.")
        self.last_activity = self.clock() - (idle_ms or 0) / 1000
        self.wake()

    def wake(self):
        self._wake.set()

    def start(self, *, active_audit=None):
        if self.running:
            return
        self.active_audit = active_audit or (lambda: False)
        self.store.recover_training_jobs()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="GetItTaxed-idle-learning", daemon=True)
        self._thread.start()

    def _schedule_existing(self, config):
        if not config["enabled"] or not config["auto_learn"] or not config["background_learning"]:
            return
        current = self.store.scope(config=config)
        for scope in self.store.namespace_scopes(current):
            for capability in self.store.capabilities_with_feedback(scope["key"]):
                if capability == "personalization" and not config["behavior_enabled"]:
                    with self.store.db() as db:
                        independent = db.execute("SELECT 1 FROM feedback WHERE scope=? AND capability=? AND valid=1 "
                                                 "AND source!='implicit_preference' LIMIT 1", (scope["key"], capability)).fetchone()
                    if not independent:
                        continue
                scoped_config = {**config, "_scope_branch": scope["branch"]} if scope.get("branch") else config
                self.store.enqueue_training(scope["company"], capability, config=scoped_config)

    def _run(self):
        while not self._stop.is_set():
            try:
                config = self.store.config()
                self._schedule_existing(config)
                self.tick()
                delay = config["background_poll_seconds"]
            except Exception as exc:
                self._last = {"state": "failed", "reason": type(exc).__name__,
                              "summary": "Optional background learning stopped this attempt; audit work remains available."}
                delay = 5
            self._wake.wait(delay)
            self._wake.clear()

    def _gate(self, config, observed):
        if self._maintenance_count:
            return "learning_maintenance_active"
        if self._stop.is_set():
            return "application_closing"
        if not config["enabled"] or not config["auto_learn"] or not config["background_learning"]:
            return "learning_paused"
        if self.active_audit():
            return "audit_or_maintenance_active"
        if self.clock() - self.last_activity < config["background_idle_seconds"]:
            return "user_active"
        cpu = observed.get("cpu_percent")
        if cpu is None:
            return "cpu_measurement_unavailable"
        if cpu >= config["background_max_cpu_percent"]:
            return "cpu_busy"
        available = observed.get("available_bytes")
        minimum = (config["memory_reserve_mb"] + config["background_min_memory_mb"]) * 1024 * 1024
        if available is None:
            return "memory_measurement_unavailable"
        if available < minimum:
            return "memory_busy"
        if observed.get("on_ac") is not True:
            battery = observed.get("battery_percent")
            if observed.get("battery_present") is not False and battery is None:
                return "power_measurement_unavailable"
            if battery is not None and battery <= config["background_min_battery_percent"]:
                return "battery_low"
        return None

    def tick(self, *, resources=None):
        """Run at most one eligible job; injected observations make tests deterministic."""
        if not self._tick_lock.acquire(blocking=False):
            return {"state": "running", "job_id": self._current_job}
        job = None
        try:
            config = self.store.config()
            observed = resources if resources is not None else self.resource_probe(config)
            reason = self._gate(config, observed)
            if reason:
                self._last_scope = None
                self._last = {"state": "deferred", "reason": reason, "resources": observed}
                return self._last
            current = self.store.scope(config=config)
            scopes = self.store.namespace_scopes(current)
            job = self.store.claim_training_job([scope["key"] for scope in scopes])
            if job is None:
                self._last_scope = None
                self._last = {"state": "idle", "reason": "no_eligible_job", "resources": observed}
                return self._last
            self._current_job = job["id"]
            pause_reason = [None]

            def cancelled():
                latest = self.store.config()
                if (latest["organization_id"], latest["user_id"]) != (config["organization_id"], config["user_id"]):
                    pause_reason[0] = "workspace_changed"
                elif latest != config:
                    # In particular, turning automatic promotion off must take
                    # effect before a candidate becomes the active model.
                    pause_reason[0] = "learning_settings_changed"
                elif not self.store.training_job_running(job["id"]):
                    pause_reason[0] = "job_cancelled"
                elif job["capability"] == "personalization" and config["behavior_enabled"] and not latest["behavior_enabled"]:
                    pause_reason[0] = "interaction_permission_revoked"
                else:
                    measured = resources if resources is not None else self.resource_probe(latest)
                    pause_reason[0] = self._gate(latest, measured)
                return pause_reason[0] is not None

            if job.get("feature_version") != FEATURE_VERSION:
                result = {"status": "incompatible", "summary": "The pending job uses an old feature contract. Recollect current feedback."}
                receipt = self.store.finish_training_job(job, "failed", result)
            else:
                # Identity stays pinned to the job; present privacy/resource choices govern work.
                execution_config = {**config, "organization_id": job["scope_identity"]["organization_id"],
                                    "user_id": job["scope_identity"]["user_id"]}
                if job["scope_identity"].get("branch"):
                    execution_config["_scope_branch"] = job["scope_identity"]["branch"]
                try:
                    result = self.learner.train(job["company"], job["capability"], config=execution_config, cancelled=cancelled)
                except Exception as exc:
                    result = {"status": "failed", "summary": "Optional training failed: " + type(exc).__name__}
                outcome = result.get("status")
                if outcome == "completed" and not cancelled():
                    state = "completed"
                elif outcome in {"cancelled", "disabled", "insufficient_data"} or pause_reason[0]:
                    state = "deferred"
                else:
                    state = "failed" if job["attempts"] >= config["background_max_attempts"] else "deferred"
                # Lack of labels and resource pauses are not a successful fit.
                result["pause_reason"] = pause_reason[0]
                receipt = self.store.finish_training_job(job, state, result,
                    retry_after=0 if state == "completed" else config["background_retry_seconds"])
            self._last_scope = job["scope"]
            self._last = {**receipt, "result": result, "resources": observed}
            return self._last
        except Exception as exc:
            if job is not None:
                result = {"status": "failed", "summary": "The training coordinator failed: " + type(exc).__name__}
                self.store.finish_training_job(job, "failed", result)
            raise
        finally:
            self._current_job = None
            self._tick_lock.release()

    def status(self, company=""):
        scope = self.store.scope(company)["key"]
        jobs = [{key: value for key, value in job.items() if key not in {"config", "scope_identity"}}
                for job in self.store.training_jobs(scope)]
        last = self._last if self._last_scope in {None, scope} else {"state": "idle", "reason": "no_result_in_this_workspace"}
        active = self._current_job if self._current_job in {job["id"] for job in jobs} else None
        return {"running": self.running, "idle_seconds": max(0., self.clock() - self.last_activity),
                "last": last, "jobs": jobs, "active_job": active,
                "worker_startup": self.executor.last_startup,
                "summary": "Optional learning waits for app idle time and measured hardware headroom."}

    @contextmanager
    def maintenance(self, *, timeout=5):
        """Cancel optional work and exclude new claims while local files change."""
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 30:
            raise ValueError("Learning maintenance must use a bounded wait of at most 30 seconds.")
        with self._maintenance_guard:
            self._maintenance_count += 1
        self.wake()
        acquired = False
        try:
            acquired = self._tick_lock.acquire(timeout=timeout)
            if not acquired:
                raise TimeoutError("Optional learning has not stopped yet. No library or model files were changed.")
            self.executor.close()
            yield
        finally:
            if acquired:
                self._tick_lock.release()
            with self._maintenance_guard:
                self._maintenance_count -= 1
            self.wake()

    def close(self):
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        self.executor.close()
