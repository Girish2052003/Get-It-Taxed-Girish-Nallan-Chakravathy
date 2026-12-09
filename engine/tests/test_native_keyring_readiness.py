"""E21 registration guarantees survive the complete bounded readiness gate.

The former availability helper could block during D-Bus connection or status.
Its ownership and nonactivation cases now exercise the same unique-owner RPC
fixture as the supervised implementation, including the original UID check.
"""
import sys
import unittest

from engine.tests import test_keyring_startup_gate as startup


@unittest.skipUnless(sys.platform.startswith("linux"), "GNOME Secret Service startup is Linux-specific")
class NativeKeyringReadinessTests(unittest.TestCase):
    def run_wait(self, **changes):
        return startup.KeyringStartupGate().run_wait(**changes)

    def test_slow_owned_registration_cannot_autoactivate_another_daemon(self):
        receipt, connection, bus = self.run_wait(names=[(False,), (False,), (True,)])
        self.assertEqual(bus.NameHasOwner.call_count, 3)
        self.assertEqual(connection.send_and_get_reply.call_count, 2)
        self.assertTrue(receipt["registration_observed_without_activation"])

    def test_already_registered_owned_daemon_reads_the_exact_persistent_collection(self):
        receipt, connection, bus = self.run_wait()
        self.assertEqual(receipt["owner_uid"], 719)
        self.assertEqual(connection.send_and_get_reply.call_count, 2)
        bus.GetConnectionUnixUser.assert_called_once()

    def test_an_unrelated_bus_owner_is_rejected_before_collection_access(self):
        for changes in ({"pid": 418}, {"uid": 720}, {"uid": True}, {"uid": "719"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(RuntimeError, "owned daemon"):
                self.run_wait(**changes)

    def test_a_child_that_exited_cannot_pass_by_using_another_running_service(self):
        with self.assertRaisesRegex(RuntimeError, "exited"):
            self.run_wait(process_exit=1)

    def test_missing_registration_times_out_without_a_collection_query(self):
        with self.assertRaisesRegex(RuntimeError, "ready"):
            self.run_wait(names=[(False,)] * 100, timeout=.03)

    def test_bus_registration_without_an_unlocked_collection_does_not_pass(self):
        with self.assertRaisesRegex(RuntimeError, "ready"):
            self.run_wait(names=[(True,)] * 100,
                          aliases=["/org/freedesktop/secrets/collection/login"] * 100,
                          locked=("b", True), timeout=.03)


if __name__ == "__main__":
    unittest.main()
