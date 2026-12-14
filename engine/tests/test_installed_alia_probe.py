"""Synthetic receipt validation and real local probe primitive regressions.

These unit fixtures do not certify an installed release, registry, user service
manager, login event, or reboot. Native packaging must execute the actual probe.
"""
from __future__ import annotations

import copy
import ctypes
import errno
import io
import ntpath
import os
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import verify_alia_installation as probe
from verify_v06_requirements import CANDIDATE


def receipt_fixture(platform="win-x64", source=None):
    """Validator-only sample; never written as a native acceptance artifact."""
    source = source or {"source_commit": "1" * 40, "source_hash_format": "utf8-lf",
                        "engine_sha256": {"engine/getittaxed/__init__.py": "2" * 64},
                        "acceptance_script_sha256": "3" * 64}
    linux = platform.startswith("linux-")
    root = "/synthetic-installed" if linux else "C:/synthetic-installed"
    argv = [root + ("/app/engine/runtime/bin/python3.12" if linux else "/app/engine/pythonw.exe"),
            "-B", "-X", "utf8", root + "/app/engine/getittaxed/intelligence/alia/runtime.py",
            "supervise", "--data-dir", root + "/synthetic-data"]
    registration = {"backend": "linux_user_systemd" if linux else "windows_current_user_run",
                    "before_registered": False, "registered": True, "after_registered": False,
                    "command_sha256": probe.digest(argv), "registration_sha256": "4" * 64,
                    "installed_target_verified": True, "target_argv": argv}
    if linux:
        registration.update(manager_observed=True, unit_enabled=True, fragment_matches=True)
    else:
        serialized = subprocess.list2cmdline(argv)
        registration.update(serialized_command_utf16_units=len(serialized.encode("utf-16-le")) // 2,
                            registration_sha256=probe.digest(serialized), invocation="windows_create_process_run_value")
    result = {"schema_version": 1, "kind": "installed_alia_lifecycle", "passed": True,
              "platform": platform, "application_version": CANDIDATE, "source_identity": copy.deepcopy(source),
              "installed_engine_sha256": copy.deepcopy(source["engine_sha256"]),
              "runtime_architecture": {"process_platform": platform, "native_platform": platform,
                  "emulated": None if linux else False,
                  "source": "fixture; running process ELF" if linux else "fixture-native-process"},
              "execution_mode": "matching_linux_abi" if linux else "native",
              "native_execution": None if linux else True, "private_runtime_sha256": "5" * 64,
              "running_executable_verified": True, "scope": "installed_command_and_process_loss",
              "synthetic_workload": True, "resource_observations_overridden": False,
              "os_login_event_observed": False, "os_reboot_observed": False, "gui_close_observed": False,
              "workload": {"background_idle_seconds": 86400, "background_max_attempts": 4, "initial_job_state": "running",
                           "initial_job_attempts": 1, "post_owner_training_completion_claimed": False},
              "registration": registration, "observations": [],
              "cleanup": {key: True for key in ("policy_revoked", "registration_removed", "owned_processes_exited",
                           "locks_released", "ipc_unavailable", "authentication_material_removed")}}
    for index, name in enumerate(probe.STAGES[:-1]):
        state = {"scope_key": "6" * 64, "feedback_sha256": "7" * 64, "background_max_attempts": 4,
                 "model_ids": ["8" * 64], "models_sha256": "9" * 64,
                 "job": {"id": "a" * 64, "scope": "6" * 64, "capability": "workflow_prediction", "target_seq": 16,
                         "state": "running" if name == "all_processes_lost" else "queued",
                         "attempts": 1 if index < 3 else 2 if index == 3 else 3}}
        row = {"stage": name, "elapsed_seconds": float(index), "retained_state": state,
               "startup_command_sha256": registration["command_sha256"]}
        if name == "all_processes_lost":
            row.update(terminated_daemon_pid=102, terminated_supervisor_pid=201,
                       daemon_alive=False, supervisor_alive=False, daemon_lock_held=False, supervisor_lock_held=False)
        else:
            row["runtime"] = {"pid": 101 if index < 3 else 102 if index == 3 else 103,
                              "generation": ("b" if index < 3 else "c" if index == 3 else "d") * 32,
                              "version": CANDIDATE, "protocol": 1, "authenticated": True,
                              "independent_of_desktop": True, "scheduler_running": True,
                              "persistent": True, "owns_scheduler": True, "recovered_jobs": 1}
            row["supervisor_pid"] = 202 if name == "registered_restart" else 201
        if name == "registered_start":
            row.update(unauthenticated_request_rejected=True, duplicate_start_preserved_singleton=True, duplicate_start_returncode=0)
        elif name == "owner_connected":
            row.update(owner_pid=301, owner_entrypoint="getittaxed host")
        elif name == "owner_exited":
            row.update(owner_pid=301, owner_returncode=0, owner_alive=False)
        elif name == "daemon_recovered":
            row.update(terminated_daemon_pid=101, durable_restart_failures=1)
        elif name == "registered_restart":
            row["registration_invoked_again"] = True
        result["observations"].append(row)
    result["observations"].append({"stage": "revoked", "elapsed_seconds": 6., "persistent_runtime": False,
        "login_startup": False, "registered": False, "daemon_lock_held": False, "supervisor_lock_held": False})
    return result


class InstalledReceiptContract(unittest.TestCase):
    def validate(self, value):
        return probe.validate_result(value, value["platform"], CANDIDATE, expected_source=receipt_fixture()["source_identity"])

    def test_exact_native_and_environment_scoped_linux_receipts_validate(self):
        for platform in sorted(probe.PLATFORMS):
            with self.subTest(platform=platform):
                self.validate(receipt_fixture(platform))

    def test_explicit_wow64_is_not_relabelled_native_windows(self):
        value = receipt_fixture("win-x86")
        value["runtime_architecture"].update(native_platform="win-x64", emulated=True)
        value.update(execution_mode="wow64_compatibility", native_execution=False)
        self.validate(value)
        value["native_execution"] = True
        with self.assertRaises(ValueError):
            self.validate(value)

    def test_flags_only_and_missing_native_identity_never_validate(self):
        with self.assertRaises(ValueError):
            self.validate({"platform": "win-x64", "passed": True})
        value = receipt_fixture()
        value["runtime_architecture"] = {}
        with self.assertRaises(ValueError):
            self.validate(value)

    def test_source_population_probe_and_commit_are_bound(self):
        for field in ("source_commit", "acceptance_script_sha256", "engine_sha256"):
            value = receipt_fixture()
            value["source_identity"][field] = {} if field == "engine_sha256" else "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate(value)
        value = receipt_fixture()
        value["installed_engine_sha256"]["engine/getittaxed/injected.py"] = "0" * 64
        with self.assertRaises(ValueError):
            self.validate(value)

    def test_development_command_and_unusable_run_value_are_rejected(self):
        for changed in ("development_path", "long_run_value"):
            value = receipt_fixture()
            if changed == "development_path":
                value["registration"]["target_argv"][4] = "C:/checkout/engine/getittaxed/intelligence/alia/runtime.py"
                value["registration"]["command_sha256"] = probe.digest(value["registration"]["target_argv"])
            else:
                value["registration"]["serialized_command_utf16_units"] = 261
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.validate(value)

    def test_long_registered_shortcut_requires_exact_readback_and_shell_invocation(self):
        value = receipt_fixture()
        registration = value["registration"]
        argv = registration["target_argv"]
        argv[7] += "/" + "long-retained-data-directory-" * 8
        content = {"shortcut_target": ntpath.normpath(argv[0]), "shortcut_arguments": subprocess.list2cmdline(argv[1:]),
                   "shortcut_working_directory": ntpath.dirname(ntpath.normpath(argv[0])), "shortcut_sha256": "e" * 64}
        registration.update(content, backend="windows_current_user_startup_folder",
                            serialized_command_utf16_units=len(subprocess.list2cmdline(argv).encode("utf-16-le")) // 2,
                            registration_sha256=probe.digest(content), command_sha256=probe.digest(argv),
                            shortcut_current_user_folder=True, invocation="windows_shell_execute_shortcut")
        for row in value["observations"][:-1]:
            row["startup_command_sha256"] = registration["command_sha256"]
        self.validate(value)
        for key, changed in (("shortcut_arguments", "wrong data"), ("shortcut_current_user_folder", False),
                             ("invocation", "windows_create_process_run_value"), ("shortcut_sha256", "0" * 64)):
            mutated = copy.deepcopy(value)
            mutated["registration"][key] = changed
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(mutated)

    def test_unobserved_boot_gui_or_fake_resource_claim_is_rejected(self):
        for key in ("os_login_event_observed", "os_reboot_observed", "gui_close_observed", "resource_observations_overridden"):
            value = receipt_fixture()
            value[key] = True
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(value)

    def test_retained_scope_model_and_job_cannot_be_substituted_after_crash(self):
        for section, key in (("state", "scope_key"), ("state", "feedback_sha256"), ("state", "model_ids"),
                             ("state", "models_sha256"), ("job", "id"), ("job", "target_seq")):
            value = receipt_fixture()
            target = value["observations"][3]["retained_state"]
            if section == "job":
                target = target["job"]
            target[key] = ["0" * 64] if key == "model_ids" else 17 if key == "target_seq" else "0" * 64
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(value)

    def test_owner_exit_and_actual_worker_supervisor_loss_are_required(self):
        mutations = ((2, "owner_alive", True), (2, "owner_returncode", 1),
                     (3, "terminated_daemon_pid", 999), (3, "supervisor_pid", 999),
                     (4, "daemon_alive", True), (4, "supervisor_lock_held", True),
                     (5, "registration_invoked_again", False))
        for index, key, changed in mutations:
            value = receipt_fixture()
            value["observations"][index][key] = changed
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                self.validate(value)
        value = receipt_fixture()
        value["observations"][3]["runtime"]["generation"] = "b" * 32
        with self.assertRaises(ValueError):
            self.validate(value)

    def test_claimed_job_must_be_requeued_with_preserved_attempt_count(self):
        for index, key, changed in ((0, "attempts", 2), (3, "attempts", 1), (3, "state", "running"),
                                    (4, "state", "queued"), (5, "attempts", 1), (5, "state", "failed")):
            value = receipt_fixture()
            value["observations"][index]["retained_state"]["job"][key] = changed
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                self.validate(value)
        for field in ("workload", "retained_state"):
            value = receipt_fixture()
            target = value["workload"] if field == "workload" else value["observations"][5]["retained_state"]
            target["background_max_attempts"] = 3
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate(value)

    def test_missing_reordered_stage_or_partial_cleanup_is_never_passed(self):
        value = receipt_fixture()
        value["observations"].pop(2)
        with self.assertRaises(ValueError):
            self.validate(value)
        for key in receipt_fixture()["cleanup"]:
            value = receipt_fixture()
            value["cleanup"][key] = False
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(value)


class ProbePrimitives(unittest.TestCase):
    def test_bad_authentication_requires_observed_close_not_a_timeout(self):
        connection = MagicMock()
        connection.__enter__.return_value = connection
        client = SimpleNamespace(root=Path("synthetic-private"))
        with patch("socket.create_connection", return_value=connection), \
                patch("getittaxed.intelligence.alia.lifecycle.read_private_json", return_value={"port": 12345}), \
                patch("getittaxed.intelligence.alia.runtime._receive", return_value={"version": CANDIDATE}), \
                patch("getittaxed.intelligence.alia.runtime._send"):
            connection.recv.return_value = b""
            self.assertTrue(probe.rejected_unauthenticated_request(client))
            connection.recv.return_value = b"x"
            self.assertFalse(probe.rejected_unauthenticated_request(client))
            connection.recv.side_effect = TimeoutError("synthetic timeout")
            with self.assertRaises(TimeoutError):
                probe.rejected_unauthenticated_request(client)

    def test_source_text_normalizes_only_line_endings_and_population_is_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "__init__.py").write_bytes(b"first\r\nsecond\r\n")
            (root / "release-public-key.txt").write_text("synthetic-public-only\n")
            original = probe.engine_sources(root)
            (root / "__init__.py").write_bytes(b"first\nsecond\n")
            self.assertEqual(original, probe.engine_sources(root))
            (root / "additional.py").write_text("x=1\n")
            self.assertNotEqual(original, probe.engine_sources(root))

    @unittest.skipUnless(os.name == "nt" or sys.platform.startswith("linux"), "Requires supported native process handles")
    def test_held_process_kill_targets_only_the_verified_private_child(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        held = None
        try:
            with self.assertRaises(ValueError):
                probe.NativeProcess(process.pid, [Path(__file__)])
            self.assertIsNone(process.poll())
            held = probe.NativeProcess(process.pid, [Path(sys.executable)])
            self.assertTrue(held.alive())
            held.kill()
            self.assertFalse(held.alive())
            held.kill()  # a second termination cannot target a recycled PID
            process.wait(timeout=5)
        finally:
            if held:
                held.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def test_fixture_has_actual_fitted_model_feedback_and_claimed_job(self):
        from getittaxed.intelligence.store import LearningStore
        with tempfile.TemporaryDirectory() as temporary:
            fixture = probe.seed_work(Path(temporary))
            initial = probe.retained_state(temporary, fixture)
            self.assertEqual(initial["job"]["state"], "running")
            self.assertTrue(initial["model_ids"])
            store = LearningStore(temporary)
            self.assertEqual(store.recover_training_jobs(), 1)
            recovered = probe.retained_state(temporary, fixture)
            self.assertEqual(recovered["job"]["state"], "queued")
            for key in ("scope_key", "feedback_sha256", "models_sha256", "model_ids"):
                self.assertEqual(initial[key], recovered[key])
            probe.claim_work(temporary, fixture, 2)
            self.assertEqual(probe.retained_state(temporary, fixture)["job"]["attempts"], 2)

    def test_three_interrupted_claims_need_the_disclosed_fixture_budget_and_exhaustion_stays_strict(self):
        from getittaxed.intelligence.store import LearningStore
        for budget in (3, 4):
            with self.subTest(budget=budget), tempfile.TemporaryDirectory() as temporary:
                store = LearningStore(temporary)
                self.assertEqual(store.config()["background_max_attempts"], 3, "The production default must remain unchanged")
                fixture = probe.seed_work(Path(temporary))
                self.assertEqual(fixture["background_max_attempts"], 4)
                store.configure({"background_max_attempts": budget})
                for attempt in range(1, budget + 1):
                    self.assertEqual(store.recover_training_jobs(), 1)
                    state = probe.retained_state(temporary, fixture)
                    self.assertEqual(state["job"]["attempts"], attempt)
                    self.assertEqual(state["job"]["state"], "failed" if attempt == budget else "queued")
                    if attempt < budget:
                        probe.claim_work(temporary, fixture, attempt + 1)
                self.assertIsNone(store.claim_training_job([fixture["scope_key"]]))

    @unittest.skipIf(os.name == "nt", "The production Windows helper has its own native tests")
    def test_existing_registration_is_never_owned_or_removed_by_failed_probe(self):
        with tempfile.TemporaryDirectory() as temporary:
            registration = probe.StartupRegistration(Path(temporary) / "data", temporary)
            registration.unit_path = Path(temporary) / "existing.service"
            registration.unit_path.write_text("existing unrelated content")
            with patch.object(registration.startup, "status", return_value={"registered": False}), \
                    patch.object(registration.startup, "configure") as configure:
                with self.assertRaises(ValueError):
                    registration.register()
                registration.remove()
            configure.assert_not_called()
            self.assertEqual(registration.unit_path.read_text(), "existing unrelated content")


class WindowsTerminationRace(unittest.TestCase):
    def held_process(self, statuses, *, termination_succeeds=False, error=5):
        """Drive only OS boundary replies; use the actual kill/alive methods."""
        held = object.__new__(probe.NativeProcess)
        held.pid, held.handle = 12345, 0x123456
        remaining = iter(statuses)
        last_error = {"value": 0}

        def wait(handle, timeout):
            self.assertEqual(0x123456, handle)
            observation = next(remaining)
            expected_timeout, status = observation if isinstance(observation, tuple) else (0, observation)
            self.assertEqual(expected_timeout, timeout)
            # A later OS call can replace the termination error. The caller
            # must capture that error before observing the retained handle.
            last_error["value"] = 87
            return status

        def terminate(handle, exit_code):
            self.assertEqual(0x123456, handle)
            self.assertEqual(91, exit_code)
            last_error["value"] = error
            return int(termination_succeeds)

        def winerror(code):
            failure = OSError(code, "Synthetic native termination error")
            failure.winerror = code
            return failure

        held.kernel = SimpleNamespace(WaitForSingleObject=MagicMock(side_effect=wait),
            TerminateProcess=MagicMock(side_effect=terminate),
            OpenProcess=MagicMock(side_effect=AssertionError("Never reopen a possibly recycled PID")),
            CloseHandle=MagicMock())
        held.ctypes = SimpleNamespace(get_last_error=MagicMock(side_effect=lambda: last_error["value"]),
                                      WinError=MagicMock(side_effect=winerror))
        return held

    def test_access_denied_waits_for_the_same_handle_to_signal_within_existing_allowance(self):
        held = self.held_process([258, (10_000, 0)])
        with patch.object(probe, "os", SimpleNamespace(name="nt")), \
                patch.object(probe, "wait_until", wraps=probe.wait_until) as final_wait:
            held.kill()
        held.kernel.TerminateProcess.assert_called_once_with(0x123456, 91)
        self.assertEqual(2, held.kernel.WaitForSingleObject.call_count)
        held.ctypes.get_last_error.assert_called_once_with()
        held.ctypes.WinError.assert_not_called()
        final_wait.assert_not_called()
        held.kernel.OpenProcess.assert_not_called()
        held.kernel.CloseHandle.assert_not_called()
        self.assertEqual(0x123456, held.handle)

    def test_access_denied_for_a_still_live_process_times_out_as_original_failure(self):
        held = self.held_process([258, (10_000, 258)])
        with patch.object(probe, "os", SimpleNamespace(name="nt")), \
                patch.object(probe, "wait_until") as final_wait, self.assertRaises(OSError) as raised:
            held.kill()
        self.assertEqual(5, raised.exception.winerror)
        self.assertEqual({"termination_error": 5, "wait_status": 258, "wait_bound_ms": 10_000},
                         raised.exception.native_termination)
        self.assertEqual(2, held.kernel.WaitForSingleObject.call_count)
        final_wait.assert_not_called()
        held.kernel.OpenProcess.assert_not_called()
        held.kernel.CloseHandle.assert_not_called()

    def test_unknown_exit_observation_cannot_hide_access_denied(self):
        for status in (0xFFFFFFFF, 0x80):
            with self.subTest(wait_status=status):
                held = self.held_process([258, (10_000, status)])
                with patch.object(probe, "os", SimpleNamespace(name="nt")), \
                        patch.object(probe, "wait_until") as final_wait, self.assertRaises(OSError) as raised:
                    held.kill()
                self.assertEqual(5, raised.exception.winerror, "Preserve the error captured before the status query")
                expected = {"termination_error": 5, "wait_status": status, "wait_bound_ms": 10_000}
                if status == 0xFFFFFFFF:
                    expected["wait_error"] = 87
                self.assertEqual(expected, raised.exception.native_termination)
                self.assertEqual(2 if status == 0xFFFFFFFF else 1, held.ctypes.get_last_error.call_count)
                self.assertEqual(2, held.kernel.WaitForSingleObject.call_count)
                final_wait.assert_not_called()
                held.kernel.OpenProcess.assert_not_called()

    def test_other_termination_errors_are_not_reclassified_as_success(self):
        for error in (6, 87):
            with self.subTest(native_error=error):
                held = self.held_process([258, 0], error=error)
                with patch.object(probe, "os", SimpleNamespace(name="nt")), \
                        patch.object(probe, "wait_until") as final_wait, self.assertRaises(OSError) as raised:
                    held.kill()
                self.assertEqual(error, raised.exception.winerror)
                self.assertEqual({"termination_error": error, "wait_bound_ms": 0}, raised.exception.native_termination)
                self.assertEqual(1, held.kernel.WaitForSingleObject.call_count)
                final_wait.assert_not_called()
                held.kernel.OpenProcess.assert_not_called()

    def test_successful_termination_still_requires_observed_exit(self):
        held = self.held_process([258, 258, 0], termination_succeeds=True)
        with patch.object(probe, "os", SimpleNamespace(name="nt")), \
                patch.object(probe, "wait_until", wraps=probe.wait_until) as final_wait:
            held.kill()
        self.assertEqual(3, held.kernel.WaitForSingleObject.call_count)
        held.ctypes.get_last_error.assert_not_called()
        final_wait.assert_called_once()
        held.kernel.OpenProcess.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Requires an actual retained Windows process handle")
    def test_real_child_exit_between_observation_and_termination_uses_held_handle(self):
        process = subprocess.Popen([sys.executable, "-B", "-c", "import sys; sys.stdin.buffer.read(1)"],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        held = None
        try:
            held = probe.NativeProcess(process.pid, [Path(sys.executable)])
            original_handle = held.handle
            original_terminate = held.kernel.TerminateProcess
            observed = []

            def finish_before_termination(handle, exit_code):
                self.assertEqual(original_handle, handle)
                process.stdin.write(b"x")
                process.stdin.flush()
                self.assertEqual(0, process.wait(timeout=10))
                # Exercise the real documented ERROR_ACCESS_DENIED outcome,
                # on the already-held handle after this exact child exits.
                outcome = original_terminate(handle, exit_code)
                error = held.ctypes.get_last_error()
                observed.append((bool(outcome), error))
                held.ctypes.set_last_error(error)
                return outcome

            with patch.object(held.kernel, "TerminateProcess", new=finish_before_termination):
                held.kill()
                self.assertFalse(held.alive())
                held.kill()  # An already-exited held process is not reopened.
            self.assertEqual([(False, 5)], observed)
            self.assertEqual(original_handle, held.handle)
        finally:
            if held is not None:
                held.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            process.stdin.close()

    @unittest.skipUnless(os.name == "nt", "Requires an actual retained Windows process handle")
    def test_injected_access_denied_waits_for_real_held_child_to_exit(self):
        process = subprocess.Popen([sys.executable, "-B", "-c", "import sys; sys.stdin.buffer.read(1)"],
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        held, operation = None, None
        waiting, finished = threading.Event(), threading.Event()
        failures, observations = [], []
        try:
            held = probe.NativeProcess(process.pid, [Path(sys.executable)])
            original_handle, original_wait = held.handle, held.kernel.WaitForSingleObject

            def injected_denial(handle, exit_code):
                self.assertEqual(original_handle, handle)
                self.assertEqual(91, exit_code)
                self.assertEqual(258, original_wait(handle, 0))
                # This error is injected; the retained-handle wait and delayed
                # natural process exit below are actual Windows observations.
                held.ctypes.set_last_error(5)
                return 0

            def observed_wait(handle, timeout):
                self.assertEqual(original_handle, handle)
                if timeout:
                    self.assertEqual(10_000, timeout)
                    self.assertEqual(258, original_wait(handle, 0))
                    waiting.set()
                status = original_wait(handle, timeout)
                observations.append((timeout, status))
                return status

            def terminate():
                try:
                    held.kill()
                except BaseException as error:
                    failures.append(error)
                finally:
                    finished.set()

            with patch.object(held.kernel, "TerminateProcess", new=injected_denial), \
                    patch.object(held.kernel, "WaitForSingleObject", new=observed_wait):
                operation = threading.Thread(target=terminate, daemon=True)
                operation.start()
                self.assertTrue(waiting.wait(5), "The exact retained handle must enter its bounded native wait.")
                self.assertEqual(258, original_wait(original_handle, 0))
                self.assertFalse(finished.wait(.05), "Access denied alone cannot establish that the held child exited.")
                process.stdin.write(b"x")
                process.stdin.flush()
                operation.join(10)
                self.assertFalse(operation.is_alive(), "The bounded native wait must finish after the actual child exits.")
                self.assertEqual([], failures)
            self.assertEqual(0, process.wait(timeout=10))
            self.assertEqual([(0, 258), (10_000, 0)], observations)
            self.assertFalse(held.alive())
            self.assertEqual(original_handle, held.handle)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            if operation is not None:
                operation.join(12)
            if held is not None:
                held.close()
            process.stdin.close()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux pidfd compatibility is specific to Linux")
class LinuxPidfdCompatibility(unittest.TestCase):
    def test_actual_owned_children_use_libc_and_verified_syscall_without_python_bindings(self):
        native = ctypes.CDLL(None, use_errno=True)
        for mode in ("libc", "syscall"):
            with self.subTest(mode=mode):
                target = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
                held = None
                library = native if mode == "libc" else SimpleNamespace(syscall=native.syscall)
                try:
                    with patch.object(os, "pidfd_open", None, create=True), \
                            patch.object(signal, "pidfd_send_signal", None, create=True), \
                            patch("ctypes.CDLL", return_value=library):
                        held = probe.NativeProcess(target.pid, [Path(sys.executable)])
                        self.assertFalse(os.get_inheritable(held.handle))
                        self.assertTrue(held.alive())
                        if mode == "libc" and hasattr(native, "pidfd_open"):
                            self.assertIsNotNone(held.pidfd.native_open)
                        if mode == "syscall":
                            self.assertIsNone(held.pidfd.native_open)
                            self.assertEqual(held.pidfd.syscalls, {"open": 434, "send_signal": 424})
                        held.kill()
                        self.assertFalse(held.alive())
                        self.assertIsNone(other.poll(), "A different real child must remain alive")
                        held.kill()
                    target.wait(timeout=5)
                finally:
                    if held:
                        held.close()
                    for process in (target, other):
                        if process.poll() is None:
                            process.kill()
                        process.wait(timeout=5)

    def test_native_errno_never_falls_back_to_bare_pid_signalling(self):
        def fail(code):
            def operation(*args):
                ctypes.set_errno(code)
                return -1
            return MagicMock(side_effect=operation)
        for code in (errno.ENOSYS, errno.EPERM, errno.ESRCH):
            library = SimpleNamespace(pidfd_open=fail(code), pidfd_send_signal=fail(code), syscall=MagicMock())
            with self.subTest(errno=code), patch.object(os, "pidfd_open", None, create=True), \
                    patch.object(signal, "pidfd_send_signal", None, create=True), \
                    patch("ctypes.CDLL", return_value=library), patch("os.kill") as bare_pid:
                api = probe.LinuxPidfd()
                with self.assertRaises(OSError) as caught:
                    api.open(123456)
                self.assertEqual(caught.exception.errno, code)
                with self.assertRaises(OSError) as caught:
                    api.send_signal(42, signal.SIGKILL)
                self.assertEqual(caught.exception.errno, code)
                library.syscall.assert_not_called()
                bare_pid.assert_not_called()

    def test_raw_syscall_errno_and_unsupported_abi_fail_closed(self):
        def rejected(*args):
            ctypes.set_errno(errno.ENOSYS)
            return -1
        library = SimpleNamespace(syscall=MagicMock(side_effect=rejected))
        with patch.object(os, "pidfd_open", None, create=True), \
                patch.object(signal, "pidfd_send_signal", None, create=True), \
                patch("ctypes.CDLL", return_value=library), patch("os.kill") as bare_pid:
            api = probe.LinuxPidfd()
            with self.assertRaises(OSError) as caught:
                api.open(123456)
            self.assertEqual(caught.exception.errno, errno.ENOSYS)
            with self.assertRaises(OSError) as caught:
                api.send_signal(42, signal.SIGKILL)
            self.assertEqual(caught.exception.errno, errno.ENOSYS)
            bare_pid.assert_not_called()
        invalid = b"\x7fELF\x01\x01\x01" + b"\0" * 13  # ELF32 is not an admitted raw-syscall ABI
        with patch.object(Path, "open", return_value=io.BytesIO(invalid)), self.assertRaises(ValueError):
            probe.linux_pidfd_syscalls()

    def test_pid_cannot_truncate_and_new_descriptor_closes_if_noninheritability_fails(self):
        target = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            api = probe.LinuxPidfd()
            with self.assertRaises(ValueError):
                api.open((1 << 32) + target.pid)
            real_close = os.close
            with patch("os.set_inheritable", side_effect=OSError(errno.EIO, "synthetic descriptor policy failure")), \
                    patch("os.close", wraps=real_close) as close:
                with self.assertRaises(OSError):
                    api.open(target.pid)
                close.assert_called_once()
                with self.assertRaises(OSError) as caught:
                    os.fstat(close.call_args.args[0])
                self.assertEqual(caught.exception.errno, errno.EBADF)
            self.assertIsNone(target.poll())
        finally:
            target.kill()
            target.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
