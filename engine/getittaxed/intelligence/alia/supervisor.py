"""One coordinated scheduler around the existing durable AICL training jobs."""
from __future__ import annotations

import threading
import time

from .lifecycle import FileLock, OwnershipBusy
from .recovery import LearningRecovery


class ProactiveSupervisor:
    def __init__(self, service, policy, coordination, *, settings_getter,
                 active_audit=lambda: False, persistent=False):
        self.service, self.policy, self.coordination = service, policy, coordination
        self.settings_getter, self.active_audit = settings_getter, active_audit
        self.persistent = persistent
        self.background = service.background
        self.owner = None
        self.recovery = None
        self.provisioning = None
        self.operations = None
        self._last = {"state": "not_started"}
        self._recover_at = self._experiment_at = 0.
        self._last_wall = time.time()
        self._resume_count = 0
        self._recover_count = 0
        self._experiment_cursor = 0
        self._stop = threading.Event()
        self._thread = None
        self.background.active_audit = self.cancelled

    def cancelled(self):
        return bool(self._stop.is_set() or self.active_audit() or self.coordination.foreground_pending()
                    or (self.coordination.root / "update-quiescence.json").exists()
                    or (self.persistent and not self.policy.authorized(self.service))
                    or (not self.persistent and self.policy.authorized(self.service)))

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.background._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="GetItTaxed-ALIA-scheduler")
        # Preserve AICL's existing status/close interface while this supervisor
        # supplies the process ownership and proactive scheduling around it.
        self.background._thread = self._thread
        self._thread.start()

    def _acquire_owner(self):
        if self.owner is not None:
            return True
        try:
            self.owner = FileLock(self.coordination.root / "scheduler.lock").acquire()
        except OwnershipBusy:
            self._last = {"state": "deferred", "reason": "another_scheduler_owns_learning"}
            return False
        try:
            with self.coordination.work():
                self.recovery = LearningRecovery(self.service)
                self._recover_count += self.recovery.recover_jobs()["recovered_jobs"]
                cognitive = getattr(self.service, "cognitive", None)
                if cognitive is not None:
                    from .operational_runtime import OperationalRuntime
                    self.operations = OperationalRuntime(self.service, policy=self.policy)
                    self.operations.recover()
                    for scope in self.service.store.namespace_scopes(self.service.store.scope()):
                        if self.cancelled():
                            break
                        cognitive.automl.recover(scope["key"])
        except OwnershipBusy:
            self.owner.close()
            self.owner = None
            return False
        return True

    def _experiment(self, cognitive):
        config = self.service.config()
        deadline = time.monotonic() + min(30, config["training_timeout_ms"] * config["max_algorithms"] / 1000)
        cancelled = lambda: self.cancelled() or time.monotonic() >= deadline
        scopes = self.service.store.namespace_scopes(self.service.store.scope())
        if not scopes:
            return
        cursor = self._experiment_cursor
        start = cursor % len(scopes)
        ordered = scopes[start:] + scopes[:start]
        for offset, scope in enumerate(ordered[:8]):
            if cancelled():
                break
            context = {"company": scope["company"], "branch": scope.get("branch", ""), "expected_scope": scope["key"]}
            cognitive.observe_behavior(context, cancelled=cancelled)
            if not cancelled():
                cognitive.observe_strategies(context, cancelled=cancelled)
            capabilities = self.service.store.capabilities_with_feedback(scope["key"])
            self._experiment_cursor = cursor + offset + 1
            if capabilities and not cancelled():
                capability = capabilities[(self._experiment_cursor // len(scopes)) % len(capabilities)]
                optimized = cognitive.optimize({**context, "capability": capability}, cancelled=cancelled)
                self._last["experiment"] = {key: value for key, value in optimized.items() if key in {"status", "state"}}
                trials = optimized.get("trials", [])
                self._last["experiment"]["trial_count"] = len(trials) if isinstance(trials, list) else 0
                self._last["experiment"]["promoted"] = bool(optimized.get("promoted"))
                break

    def tick(self, *, resources=None):
        if not self._acquire_owner():
            return self._last
        wall = time.time()
        if wall - self._last_wall > max(60, self.service.config()["background_poll_seconds"] * 5):
            self._resume_count += 1
            probe = self.background.resource_probe
            if hasattr(probe, "cached"):
                probe.cached = None
            self._recover_at = 0.
        self._last_wall = wall
        if self.cancelled():
            self._last = {"state": "deferred", "reason": "foreground_or_permission_gate"}
            return self._last
        try:
            with self.coordination.work():
                config = self.service.config()
                measured = resources if resources is not None else self.background.resource_probe(config)
                reason = self.background._gate(config, measured)
                if reason:
                    self._last = {"state": "deferred", "reason": reason}
                    return self._last
                self.background._schedule_existing(config)
                result = self.background.tick(resources=resources)
                if resources is None:
                    measured = self.background.resource_probe(self.service.config())
                self._last = {key: value for key, value in result.items() if key in {"state", "reason", "job_id"}}
                # Training runs first. Additional optional work has the same
                # current privacy, idle, power, CPU, and foreground gates.
                policy = self.policy.get()
                if policy["proactive"] and not self.cancelled():
                    if self.operations is not None:
                        operation = self.operations.tick(resources=measured, cancelled=self.cancelled)
                        self._last["operations"] = {key: value for key, value in operation.items()
                            if key in {"status", "reason", "job_id", "kind", "result", "resource_adaptation"}}
                    if time.monotonic() >= self._recover_at:
                        recovered = self.recovery.inspect(cancelled=self.cancelled)
                        self._recover_at = time.monotonic() + policy["recovery_interval_seconds"]
                        self._last["recovery"] = recovered
                    cognitive = getattr(self.service, "cognitive", None)
                    if cognitive is not None and time.monotonic() >= self._experiment_at and not self.cancelled():
                        self._experiment_at = time.monotonic() + policy["experiment_interval_seconds"]
                        self._experiment(cognitive)
                    # Local model preparation uses existing background-work
                    # consent even while future network downloads are off.
                    if not self.cancelled():
                        if self.provisioning is None:
                            from .provisioning import AutonomousProvisioning
                            self.provisioning = AutonomousProvisioning(self.service, self.settings_getter,
                                self.policy, active_audit=self.cancelled)
                        self._last["provisioning"] = self.provisioning.tick(resources=resources, cancelled=self.cancelled)
                return self._last
        except OwnershipBusy:
            self._last = {"state": "deferred", "reason": "foreground_owns_resources"}
            return self._last

    def _run(self):
        try:
            while not self._stop.is_set() and not self.background._stop.is_set():
                try:
                    if not self.persistent and self.policy.authorized(self.service):
                        self._last = {"state": "handed_over", "reason": "persistent_runtime_authorized"}
                        break
                    self.tick()
                    delay = self.service.config()["background_poll_seconds"]
                except Exception as exc:
                    self._last = {"state": "failed", "reason": type(exc).__name__, "audit_available": True}
                    delay = 5
                self.background._wake.wait(delay)
                self.background._wake.clear()
        finally:
            if self.provisioning is not None:
                self.provisioning.close()
            if self.owner is not None:
                self.owner.close()
                self.owner = None

    def status(self):
        return {"state": self._last.get("state", "not_started"), "last": dict(self._last),
                "running": bool(self._thread and self._thread.is_alive()),
                "owns_scheduler": self.owner is not None, "persistent": self.persistent,
                "recovered_jobs": self._recover_count, "resume_observations": self._resume_count,
                "active_job": self.background._current_job}

    def close(self):
        self._stop.set()
        self.background._stop.set()
        self.background.wake()
        if self.provisioning is not None:
            self.provisioning.cancel()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self.background.executor.close()
        if self._thread is None or not self._thread.is_alive():
            if self.owner is not None:
                self.owner.close()
                self.owner = None
