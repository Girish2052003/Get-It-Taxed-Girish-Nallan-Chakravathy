"""An owned native keyring must register before any autoactivating status call."""
from contextlib import ExitStack
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import verify_native_credentials as gate


@unittest.skipUnless(sys.platform.startswith("linux"), "GNOME Secret Service startup is Linux-specific")
class NativeKeyringReadinessTests(unittest.TestCase):
    def run_wait(self, *, registrations=(False, True), peer_pid=417, peer_uid=719,
                 exit_code=None, available=True, timeout=.3):
        observations = iter(registrations)
        current = {"registered": False, "closed": False, "status_reads": 0}

        def has_owner(name):
            self.assertEqual(name, "org.freedesktop.secrets")
            current["registered"] = next(observations, current["registered"])
            return (current["registered"],)

        def status():
            # A real collection query at this point autoactivates a second
            # daemon. Treat that externally observable race as a test failure.
            if not current["registered"]:
                raise AssertionError("A premature collection query would activate a competing daemon")
            if peer_pid != 417 or peer_uid != 719:
                raise AssertionError("A foreign keyring must not receive the fixture's credential request")
            current["status_reads"] += 1
            return {"available": available}

        bus = SimpleNamespace(NameHasOwner=has_owner, GetNameOwner=lambda name: (":1.42",),
                              GetConnectionUnixProcessID=lambda name: (peer_pid,),
                              GetConnectionUnixUser=lambda name: (peer_uid,))
        connection = SimpleNamespace(close=lambda: current.update(closed=True))
        process = SimpleNamespace(pid=417, poll=lambda: exit_code)
        backend = SimpleNamespace(status=status)
        wait = getattr(gate, "wait_for_owned_secret_service", None)
        self.assertTrue(callable(wait), "The fixture needs nonactivating owned-daemon readiness")
        with ExitStack() as context:
            context.enter_context(patch("secretstorage.dbus_init", return_value=connection))
            context.enter_context(patch("jeepney.io.blocking.Proxy", return_value=bus))
            context.enter_context(patch("scripts.verify_native_credentials.os.geteuid", return_value=719))
            try:
                wait(process, backend, timeout=timeout)
            finally:
                self.assertTrue(current["closed"], "Readiness must close its bus connection on every outcome")
        return current

    def test_slow_owned_registration_cannot_autoactivate_another_daemon(self):
        observed = self.run_wait(registrations=(False, False, True))
        self.assertEqual(observed["status_reads"], 1)

    def test_already_registered_owned_daemon_reaches_actual_backend_status(self):
        observed = self.run_wait(registrations=(True,))
        self.assertEqual(observed["status_reads"], 1)

    def test_an_unrelated_bus_owner_is_rejected_before_backend_access(self):
        for changes in ({"peer_pid": 418}, {"peer_uid": 720}):
            with self.subTest(changes=changes), self.assertRaisesRegex(RuntimeError, "owned daemon"):
                self.run_wait(registrations=(True,), **changes)

    def test_a_child_that_exited_cannot_pass_by_using_another_running_service(self):
        with self.assertRaisesRegex(RuntimeError, "exited"):
            self.run_wait(registrations=(True,), exit_code=1)

    def test_missing_registration_times_out_without_a_collection_query(self):
        with self.assertRaisesRegex(RuntimeError, "ready"):
            self.run_wait(registrations=(False,), timeout=.03)

    def test_bus_registration_without_a_persistent_collection_does_not_pass(self):
        with self.assertRaisesRegex(RuntimeError, "ready"):
            self.run_wait(registrations=(True,), available=False, timeout=.03)


if __name__ == "__main__":
    unittest.main()
