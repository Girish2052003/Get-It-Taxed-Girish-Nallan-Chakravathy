"""Synthetic native ownership, daemon lifetime, authentication and policy tests."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from contextlib import nullcontext
from types import SimpleNamespace
import uuid

from getittaxed import __version__
from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.alia.lifecycle import (
    Coordination, FileLock, LoginStartup, OwnershipBusy, RuntimeController, locked,
    read_private_json, write_private_json, runtime_command as production_runtime_command,
)
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.alia.recovery import LearningRecovery
from getittaxed.intelligence.alia.runtime import (
    MAX_FRAME, PersistentRuntime, RuntimeClient, RuntimeUnavailable, VersionMismatch,
    _receive, _send, _proof, authentication_key, persistent_authorized,
)
from getittaxed.intelligence.alia.supervisor import ProactiveSupervisor


AVAILABLE = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
             "battery_percent": None, "battery_present": False}


def wait_until(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError("The bounded synthetic runtime condition did not complete.")


class RuntimeFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="alia-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = IntelligenceService(self.root)
        self.addCleanup(self.service.close)
        self.policy = PolicyStore(self.root)
        self.coordination = Coordination(self.root)

    def examples(self):
        self.service.configure({"behavior_enabled": True, "min_training_samples": 8,
            "max_algorithms": 1, "background_idle_seconds": 1, "background_poll_seconds": 1,
            "background_retry_seconds": 1, "selection_mode": "single", "latency_weight": 0.,
            "exploration": 0., "disabled_algorithms": [row["id"] for row in self.service.algorithms()["algorithms"]
                                                       if row["id"] != "content_recommendation"]})
        for _ in range(4):
            self.service.record_behavior({"company": "synthetic company", "event": {
                "version": 1, "event_id": uuid.uuid4().hex, "session_id": uuid.uuid4().hex,
                "kind": "navigation", "page": "history", "previous_page": "audit"}})
        self.service.notify_activity(idle_ms=2000)
        return self.service.store.scope("synthetic company")["key"]

    def authorize(self):
        self.policy.configure({"persistent_runtime": True, "login_startup": False, "proactive": False},
                              consent=True, service=self.service)

    def controller(self):
        controller = RuntimeController(self.root, self.service, lambda: {"network_mode": "offline"})
        self.addCleanup(controller.close)
        return controller

    def stop_native(self, controller=None):
        self.policy.configure({"persistent_runtime": False})
        try:
            RuntimeClient(self.root).request("stop", allow_version_mismatch=True)
        except (OSError, ValueError, RuntimeError):
            pass
        wait_until(lambda: not locked(self.coordination.root / "daemon.lock")
                   and not locked(self.coordination.root / "supervisor.lock"))
        if controller is not None and controller._spawned is not None:
            controller._spawned.wait(timeout=5)


class PolicyAndOwnership(RuntimeFixture):
    def test_persistent_permission_poll_closes_allowed_denied_and_failed_database_reads(self):
        self.authorize()
        actual_connect = sqlite3.connect
        for enabled in (True, False):
            self.service.configure({"enabled": enabled})
            opened = []
            def observed_connect(*args, **kwargs):
                connection = actual_connect(*args, **kwargs)
                opened.append(connection)
                return connection
            with self.subTest(enabled=enabled), patch(
                    "getittaxed.intelligence.alia.runtime.sqlite3.connect", side_effect=observed_connect):
                self.assertEqual(enabled, persistent_authorized(self.root))
            self.assertEqual(1, len(opened))
            # Keep the actual object alive: GC cannot make this check pass.
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                opened[0].execute("SELECT 1")
        missing_schema = actual_connect(":memory:")
        with patch("getittaxed.intelligence.alia.runtime.sqlite3.connect", return_value=missing_schema):
            self.assertFalse(persistent_authorized(self.root))
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            missing_schema.execute("SELECT 1")

    def test_onboarding_recommends_enabled_but_retains_existing_refusals(self):
        self.service.configure({"enabled": False, "auto_learn": False, "behavior_enabled": False})
        before = self.service.config()
        status = self.policy.status(self.service)
        self.assertTrue(status["recommended_choices"]["behavior_enabled"])
        self.assertTrue(status["onboarding_required"])
        self.assertFalse(self.policy.authorized(self.service))
        self.assertEqual(self.service.config(), before)
        with self.assertRaises(ValueError):
            self.policy.configure({"persistent_runtime": True}, service=self.service)
        self.policy.configure({"persistent_runtime": True}, consent=True, service=self.service)
        self.assertEqual(self.service.config(), before)
        self.assertFalse(self.policy.authorized(self.service))
        self.policy.configure({"enabled": True, "behavior_enabled": True}, consent=True, service=self.service)
        self.assertTrue(self.policy.authorized(self.service))
        self.assertFalse(self.service.config()["auto_learn"])
        self.assertTrue(PolicyStore(self.root).get()["onboarding_completed"])

    def test_kernel_ownership_excludes_another_controller_and_recovers_on_close(self):
        first = self.coordination.foreground("audit")
        self.assertTrue(self.coordination.foreground_pending())
        with self.assertRaises(OwnershipBusy):
            Coordination(self.root).foreground("maintenance", timeout=.05)
        with self.assertRaises(OwnershipBusy):
            self.coordination.work().acquire()
        first.close()
        first.close()
        with Coordination(self.root).foreground("audit"):
            self.assertTrue(self.coordination.foreground_pending())
        self.assertFalse(self.coordination.foreground_pending())

    def test_audit_intent_preempts_running_fit_before_foreground_acquisition(self):
        scope = self.examples()
        entered, stopped = threading.Event(), threading.Event()
        def training(*args, cancelled, **kwargs):
            entered.set()
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not cancelled():
                time.sleep(.01)
            stopped.set()
            return {"status": "cancelled", "models": []}
        self.service.background.resource_probe = lambda config: AVAILABLE
        supervisor = ProactiveSupervisor(self.service, self.policy, self.coordination,
            settings_getter=lambda: {"network_mode": "offline"})
        self.addCleanup(supervisor.close)
        with patch.object(self.service.background.learner, "train", side_effect=training):
            supervisor.start()
            self.assertTrue(entered.wait(5))
            started = time.monotonic()
            with self.coordination.foreground("audit", timeout=3):
                self.assertTrue(stopped.is_set())
                self.assertIsNone(self.service.background._current_job)
                self.assertLess(time.monotonic() - started, 3)
                jobs = self.service.store.training_jobs(scope)
                self.assertEqual(jobs[0]["state"], "deferred")
                self.assertEqual(jobs[0]["attempts"], 1)
            supervisor.close()

    def test_single_scheduler_cannot_recover_another_live_training_claim(self):
        scope = self.examples()
        job = self.service.store.claim_training_job([scope])
        with FileLock(self.coordination.root / "scheduler.lock"):
            other = ProactiveSupervisor(self.service, self.policy, self.coordination,
                settings_getter=lambda: {"network_mode": "offline"})
            result = other.tick(resources=AVAILABLE)
            self.assertEqual(result["reason"], "another_scheduler_owns_learning")
            self.assertTrue(self.service.store.training_job_running(job["id"]))
            other.close()

    def test_recovered_branch_job_trains_only_its_original_branch(self):
        self.service.configure({"min_training_samples": 8, "max_algorithms": 1,
            "disabled_algorithms": [row["id"] for row in self.service.algorithms()["algorithms"]
                                    if row["id"] != "content_recommendation"]})
        for group in range(6):
            for label, action in ((1, "history"), (0, "providers")):
                self.service.record_feedback("personalization", {"arm": action, "action_" + action: 1}, label,
                    company="same company", branch="north", run_id="synthetic-group-" + str(group),
                    source="approved_preference", feedback_id=str(group) + action, defer_training=True,
                    evidence_ids=["approved-synthetic:" + str(group)])
        scope = self.service.store.scope("same company", branch="north")["key"]
        claim = self.service.store.claim_training_job([scope])
        self.assertEqual(claim["scope_identity"]["branch"], "north")
        self.service.notify_activity(idle_ms=60000)
        self.policy.configure({"proactive": False})
        supervisor = ProactiveSupervisor(self.service, self.policy, self.coordination,
            settings_getter=lambda: {"network_mode": "offline"})
        self.addCleanup(supervisor.close)
        result = supervisor.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "completed", result)
        self.assertTrue(self.service.store.champions(scope))
        self.assertEqual(self.service.store.champions(self.service.store.scope("same company")["key"]), [])
        self.assertEqual(self.service.store.champions(self.service.store.scope("same company", branch="south")["key"]), [])

    def test_resume_observation_refreshes_hardware_and_preserves_aicl_storage(self):
        class Probe:
            cached = {"cpu_percent": 99}
            def __call__(self, config):
                return AVAILABLE
        self.service.background.resource_probe = Probe()
        self.service.notify_activity(idle_ms=60000)
        self.policy.configure({"proactive": False})
        supervisor = ProactiveSupervisor(self.service, self.policy, self.coordination,
            settings_getter=lambda: {"network_mode": "offline"})
        self.addCleanup(supervisor.close)
        supervisor._last_wall -= 120
        supervisor.tick(resources=AVAILABLE)
        self.assertEqual(supervisor.status()["resume_observations"], 1)
        self.assertIsNone(self.service.background.resource_probe.cached)
        self.assertEqual(supervisor.service.store.path, self.service.store.path)

    def test_corrupt_learning_artifact_is_retained_in_quarantine_without_audit_mutation(self):
        scope = self.examples()
        result = self.service.background.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "completed", result)
        active = self.service.store.champions(scope)[0]
        with self.service.store.db() as database:
            payload = json.loads(database.execute("SELECT payload FROM models WHERE id=?", (active["id"],)).fetchone()[0])
            payload["state"] = {"corrupted_synthetic_fixture": True}
            database.execute("UPDATE models SET payload=? WHERE id=?", (json.dumps(payload), active["id"]))
        recovery = LearningRecovery(self.service)
        receipt = recovery.inspect()
        self.assertEqual(receipt["quarantined"], 1)
        self.assertFalse(receipt["audit_evidence_changed"])
        self.assertEqual(self.service.store.champions(scope), [])
        with self.service.store.db() as database:
            retained = database.execute("SELECT payload FROM alia_quarantine WHERE id=?", (active["id"],)).fetchone()[0]
        self.assertIn("corrupted_synthetic_fixture", retained)
        self.assertGreater(self.service.status("synthetic company")["counts"]["feedback"], 0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux user service registration contract")
    def test_linux_login_unit_escapes_paths_and_uses_current_user_manager(self):
        startup = LoginStartup(self.root / "space and %x", config_home=self.root / "config")
        with patch("getittaxed.intelligence.alia.lifecycle.subprocess.run") as run:
            run.return_value.returncode = 0
            status = startup.configure(True)
            self.assertTrue(status["registered"])
            self.assertTrue(all(call.args[0][1] == "--user" for call in run.call_args_list))
            self.assertTrue(all(call.kwargs["timeout"] <= 5 for call in run.call_args_list))
            unit = (self.root / "config/systemd/user" / (startup.identity + ".service")).read_text()
            self.assertIn("%%x", unit)
            self.assertIn("Restart=on-failure", unit)
            self.assertIn("StandardOutput=null", unit)
            self.assertIn("UMask=0077", unit)
            self.assertNotIn("User=root", unit)
            startup.configure(False)
            self.assertFalse((self.root / "config/systemd/user" / (startup.identity + ".service")).exists())

    def test_windows_startup_registration_is_confined_to_current_user(self):
        startup = LoginStartup(self.root)
        values, keys = {}, []
        def open_key(hive, path, reserved, permission):
            keys.append((hive, path, permission))
            return nullcontext("current-user-key")
        registry = SimpleNamespace(HKEY_CURRENT_USER="HKCU", KEY_SET_VALUE=2, KEY_QUERY_VALUE=1, REG_SZ=1,
            CreateKeyEx=open_key, OpenKey=open_key,
            SetValueEx=lambda key, name, reserved, kind, value: values.update({name: (value, kind)}),
            QueryValueEx=lambda key, name: values[name],
            DeleteValue=lambda key, name: values.pop(name))
        with patch("getittaxed.intelligence.alia.lifecycle.os", SimpleNamespace(name="nt")), \
             patch.dict(sys.modules, {"winreg": registry}), \
             patch("getittaxed.intelligence.alia.windows_startup.startup_folder", return_value=self.root / "Startup"), \
             patch("getittaxed.intelligence.alia.lifecycle.runtime_command",
                   return_value=[r"C:\Synthetic Program\pythonw.exe", r"C:\Synthetic Program\runtime.py", "supervise"]):
            self.assertTrue(startup.configure(True)["registered"])
            self.assertTrue(startup.status()["registered"])
            self.assertEqual({key[0] for key in keys}, {"HKCU"})
            self.assertTrue(all(key[1].endswith(r"CurrentVersion\Run") for key in keys))
            self.assertIn('"C:\\Synthetic Program\\pythonw.exe"', values[startup.identity][0])
            self.assertFalse(startup.configure(False)["registered"])
        self.assertEqual(values, {})


class AuthenticatedRuntime(RuntimeFixture):
    def start_thread_runtime(self):
        self.authorize()
        runtime = PersistentRuntime(self.root, service=self.service)
        thread = threading.Thread(target=runtime.run)
        thread.start()
        def cleanup():
            runtime.stop_event.set()
            thread.join(12)
            self.assertFalse(thread.is_alive())
        self.addCleanup(cleanup)
        def ready():
            try:
                return RuntimeClient(self.root).request("hello", timeout=.2)
            except (OSError, ValueError, RuntimeError):
                return False
        wait_until(ready)
        return runtime, RuntimeClient(self.root)

    def test_authenticated_json_rejects_replay_wrong_key_oversize_and_foreign_version(self):
        runtime, client = self.start_thread_runtime()
        endpoint = read_private_json(self.coordination.root / "endpoint.json")
        with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=1) as connection:
            challenge = _receive(connection)
            _send(connection, {"body": {"protocol": 1, "version": __version__, "method": "stop", "params": {}},
                               "proof": "0" * 64})
            self.assertEqual(connection.recv(1), b"")
        self.assertFalse(runtime.stop_event.is_set())
        with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=1) as connection:
            next_challenge = _receive(connection)
            self.assertNotEqual(challenge["challenge"], next_challenge["challenge"])
            connection.sendall(struct.pack("!I", MAX_FRAME + 1))
            self.assertEqual(connection.recv(1), b"")
        key = authentication_key(self.coordination.root)
        body = {"protocol": 1, "version": __version__, "method": "activity", "params": {"idle_ms": 60000}}
        with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=1) as connection:
            authenticated = _receive(connection)
            saved_request = {"body": body, "proof": _proof(key, authenticated["challenge"], "request", body)}
            _send(connection, saved_request)
            self.assertTrue(_receive(connection)["body"]["ok"])
        with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=1) as connection:
            _receive(connection)
            _send(connection, saved_request)
            self.assertEqual(connection.recv(1), b"")
        with self.assertRaises(VersionMismatch):
            RuntimeClient(self.root, expected_version="0.0.0").request("hello")
        self.assertEqual(client.request("hello")["version"], __version__)
        status = json.dumps(client.request("status"))
        self.assertNotIn(str(self.root), status)
        self.assertNotIn("ipc-key", status)
        self.assertFalse(runtime.stop_event.is_set())

    def test_runtime_accepts_only_activity_categories_and_no_private_payload(self):
        runtime, client = self.start_thread_runtime()
        with self.assertRaises(RuntimeUnavailable):
            client.request("activity", {"idle_ms": 1, "path": "/private/source.xlsx"})
        result = client.request("activity", {"idle_ms": 60000})
        self.assertFalse(result["stored"])
        self.assertGreaterEqual(self.service.background.status()["idle_seconds"], 60)
        self.assertEqual(self.service.store.events(self.service.store.scope()["key"]), [])

    def test_permission_withdrawal_stops_runtime_and_retains_queued_work(self):
        runtime, client = self.start_thread_runtime()
        self.service.configure({"enabled": False})
        wait_until(lambda: not locked(self.coordination.root / "daemon.lock"))
        self.assertFalse(self.policy.authorized(self.service))
        with self.assertRaises((OSError, ValueError, RuntimeError)):
            client.request("status")


class NativeDetachedRuntime(RuntimeFixture):
    def setUp(self):
        super().setUp()
        def fixture_command(data_dir, action="supervise"):
            value = production_runtime_command(data_dir, action)
            value[4] = str(Path(__file__).with_name("test_alia_runtime_process.py"))
            return value
        command = patch("getittaxed.intelligence.alia.lifecycle.runtime_command", side_effect=fixture_command)
        command.start()
        self.addCleanup(command.stop)

    def test_gui_close_preserves_real_learning_and_update_quiescence_stops_processes(self):
        scope = self.examples()
        claimed = self.service.store.claim_training_job([scope])
        self.assertEqual(claimed["attempts"], 1)
        self.authorize()
        controller = self.controller()
        self.addCleanup(self.stop_native, controller)
        started = controller.start()
        self.assertEqual(started["state"], "connected", started)
        generation = started["generation"]
        self.assertEqual(controller.start()["generation"], generation)
        controller.notify_activity(60000)
        # Closing the desktop's controller and service leaves no local learning
        # thread. The separately owned daemon must finish the durable job.
        controller.close()
        self.service.close()
        jobs = wait_until(lambda: (rows if (rows := self.service.store.training_jobs(scope))
                                  and rows[0]["state"] == "completed" else False), timeout=30)
        self.assertGreaterEqual(jobs[0]["attempts"], 2)
        remote = RuntimeClient(self.root).request("status")
        self.assertEqual(remote["generation"], generation)
        self.assertTrue(remote["independent_of_desktop"])
        self.assertGreaterEqual(remote["scheduler"]["recovered_jobs"], 1)
        replacement = self.controller()
        self.addCleanup(self.stop_native, replacement)
        quiescent = replacement.quiesce_for_update(timeout=15)
        self.assertEqual(quiescent["state"], "quiesced")
        self.assertFalse(locked(self.coordination.root / "daemon.lock"))
        self.assertFalse(locked(self.coordination.root / "supervisor.lock"))
        self.assertTrue(self.coordination.foreground_pending())
        resumed = replacement.resume_after_update_failure()
        self.assertEqual(resumed["state"], "connected", resumed)
        self.assertNotEqual(resumed["generation"], generation)
        self.assertFalse(self.coordination.foreground_pending())

    @unittest.skipUnless(hasattr(signal, "SIGKILL"), "Abrupt native process death is tested on POSIX")
    def test_crashed_daemon_restarts_with_same_scope_and_bounded_durable_budget(self):
        self.authorize()
        self.service.configure({"background_idle_seconds": 1, "background_poll_seconds": 1})
        controller = self.controller()
        self.addCleanup(self.stop_native, controller)
        first = controller.start()
        self.assertEqual(first["state"], "connected", first)
        endpoint = read_private_json(self.coordination.root / "endpoint.json")
        self.assertEqual(endpoint["generation"], first["generation"])
        os.kill(endpoint["pid"], signal.SIGKILL)
        def recovered():
            try:
                hello = RuntimeClient(self.root).request("hello", timeout=.3)
                return hello if hello["generation"] != first["generation"] else False
            except (OSError, ValueError, RuntimeError):
                return False
        second = wait_until(recovered, timeout=15)
        self.assertEqual(second["version"], __version__)
        restarts = read_private_json(self.coordination.root / "restarts.json")
        self.assertEqual(len(restarts["failures"]), 1)
        reopened = IntelligenceService(self.root)
        try:
            self.assertEqual(self.service.store.scope()["key"], reopened.store.scope()["key"])
        finally:
            reopened.close()


if __name__ == "__main__":
    unittest.main()
