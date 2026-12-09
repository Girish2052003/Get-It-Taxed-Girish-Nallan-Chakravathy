"""The native credential gate must not activate a rival Secret Service."""
import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_native_credentials.py"
spec = importlib.util.spec_from_file_location("credential_gate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class NativeCredentialReadinessTests(unittest.TestCase):
    def test_owner_query_targets_bus_not_secret_service(self):
        reply = subprocess.CompletedProcess([], 0, "method return\n   uint32 123\n", "")
        with patch.object(gate.shutil, "which", return_value="/usr/bin/dbus-send"), \
                patch.object(gate.subprocess, "run", return_value=reply) as run:
            self.assertEqual(gate.secret_service_owner(), 123)
        args = run.call_args.args[0]
        self.assertIn("--dest=org.freedesktop.DBus", args)
        self.assertIn("org.freedesktop.DBus.GetConnectionUnixProcessID", args)
        self.assertNotIn("--dest=org.freedesktop.secrets", args)

    def test_absence_is_not_an_activated_service(self):
        reply = subprocess.CompletedProcess([], 1, "", "Error org.freedesktop.DBus.Error.NameHasNoOwner")
        with patch.object(gate.shutil, "which", return_value="/usr/bin/dbus-send"), \
                patch.object(gate.subprocess, "run", return_value=reply):
            self.assertIsNone(gate.secret_service_owner())

    def test_backend_never_called_before_ownership(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        backend = Mock()
        observations = []
        def owner():
            observations.append("owner")
            return None if len(observations) == 1 else 123
        def status():
            observations.append("status")
            return {"available": True}
        backend.status.side_effect = status
        with patch.object(gate, "secret_service_owner", side_effect=owner), \
                patch.object(gate.time, "sleep"):
            gate.wait_for_owned_keyring(process, backend)
        self.assertEqual(observations, ["owner", "owner", "status", "owner"])

    def test_rival_owner_rejected_before_backend_call(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        backend = Mock()
        with patch.object(gate, "secret_service_owner", return_value=456):
            with self.assertRaisesRegex(RuntimeError, "unexpected process"):
                gate.wait_for_owned_keyring(process, backend)
        backend.status.assert_not_called()

    def test_owner_change_during_readiness_rejected(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        backend = Mock()
        backend.status.return_value = {"available": True}
        with patch.object(gate, "secret_service_owner", side_effect=[123, 456]):
            with self.assertRaisesRegex(RuntimeError, "ownership changed"):
                gate.wait_for_owned_keyring(process, backend)

    def test_daemon_exit_rejected_without_query(self):
        process = Mock(pid=123)
        process.poll.return_value = 1
        with patch.object(gate, "secret_service_owner") as owner:
            with self.assertRaisesRegex(RuntimeError, "exited"):
                gate.wait_for_owned_keyring(process, Mock())
        owner.assert_not_called()
