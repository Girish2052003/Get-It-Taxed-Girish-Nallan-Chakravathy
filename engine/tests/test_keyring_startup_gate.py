"""The native Linux fixture must not D-Bus-activate a competing keyring daemon."""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import verify_native_credentials as native


@unittest.skipUnless(importlib.util.find_spec("jeepney"), "Linux native fixture requires its optional D-Bus library")
class KeyringStartupGate(unittest.TestCase):
    def run_wait(self, *, names=None, pid=417, uid=719, process_exit=None, timeout=1,
                 aliases=None, locked=("b", False), owners=None, rpc_failure=None):
        from jeepney.low_level import HeaderFields, MessageType
        clock = [0.0]
        process = SimpleNamespace(pid=417, poll=Mock(return_value=process_exit))
        connection = SimpleNamespace(close=Mock(), send_and_get_reply=Mock())
        bus = SimpleNamespace(NameHasOwner=Mock(side_effect=names or [(True,)]),
                              GetNameOwner=Mock(side_effect=owners, return_value=(":1.42",)),
                              GetConnectionUnixProcessID=Mock(return_value=(pid,)),
                              GetConnectionUnixUser=Mock(return_value=(uid,)))
        pending_aliases = iter(aliases or ["/org/freedesktop/secrets/collection/login"])
        def advance(value):
            clock[0] += value
        def reply(message, *, timeout):
            self.assertTrue(bus.GetConnectionUnixProcessID.called,
                            "A service call before PID binding can auto-activate another daemon")
            self.assertEqual(message.header.fields[HeaderFields.destination], ":1.42",
                             "Readiness must bind the authenticated unique owner, not the activatable alias")
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 1 - clock[0])
            if rpc_failure:
                raise rpc_failure
            if message.header.fields[HeaderFields.member] == "ReadAlias":
                self.assertEqual(message.body, ("default",))
                body = (next(pending_aliases),)
            else:
                self.assertEqual(message.body, ("org.freedesktop.Secret.Collection", "Locked"))
                body = (locked,)
            return SimpleNamespace(header=SimpleNamespace(message_type=MessageType.method_return), body=body)
        connection.send_and_get_reply.side_effect = reply
        with ExitStack() as context:
            context.enter_context(patch("jeepney.io.blocking.open_dbus_connection", return_value=connection))
            context.enter_context(patch("jeepney.io.blocking.Proxy", return_value=bus))
            context.enter_context(patch.object(native.os, "geteuid", return_value=719, create=True))
            context.enter_context(patch.object(native.time, "monotonic", side_effect=lambda: clock[0]))
            context.enter_context(patch.object(native.time, "sleep", side_effect=advance))
            try:
                result = native._probe_owned_secret_service(process, timeout=timeout)
            except Exception:
                self.assertTrue(connection.close.called)
                raise
        self.assertTrue(connection.close.called)
        return result, connection, bus

    def test_waits_for_owned_registration_without_autoactivating_another_daemon(self):
        result, connection, bus = self.run_wait(names=[(False,), (False,), (True,)])
        self.assertEqual(connection.send_and_get_reply.call_count, 2)
        self.assertEqual(bus.NameHasOwner.call_count, 3)
        self.assertEqual(result["owner_pid"], 417)
        self.assertEqual(result["owner_unique_name"], ":1.42")
        self.assertTrue(result["readiness_probed_on_unique_owner_with_deadline"])

    def test_waits_for_persistent_default_collection_on_the_same_unique_owner(self):
        result, connection, bus = self.run_wait(names=[(True,), (True,)],
                                               aliases=["/", "/org/freedesktop/secrets/collection/login"])
        self.assertEqual(connection.send_and_get_reply.call_count, 3)
        self.assertEqual(result["owner_pid"], 417)

    def test_stalled_readiness_rpc_has_a_deadline_and_closes_connection(self):
        with self.assertRaises(TimeoutError):
            self.run_wait(rpc_failure=TimeoutError("Fixture RPC deadline expired"))

    def test_owner_replacement_cannot_pass_the_readiness_gate(self):
        with self.assertRaisesRegex(RuntimeError, "owner changed"):
            self.run_wait(owners=[(":1.42",), (":1.43",)])

    def test_invalid_lock_metadata_cannot_pass_as_a_boolean(self):
        with self.assertRaisesRegex(RuntimeError, "lock metadata"):
            self.run_wait(locked=("b", 0))

    def test_temporary_default_collection_cannot_pass_persistence_gate(self):
        with self.assertRaisesRegex(RuntimeError, "not persistent"):
            self.run_wait(aliases=["/org/freedesktop/secrets/collection/session"])

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "The Linux fixture requires local Unix sockets")
    def test_authenticated_bus_with_stalled_hello_is_killed_at_complete_deadline(self):
        # A real child reaches Jeepney's internal Hello (after successful SASL)
        # and a local fake bus withholds its reply. The whole probe must end.
        hello = threading.Event()
        release = threading.Event()
        try:
            listener = socket.socket(socket.AF_UNIX)
        except PermissionError:
            self.skipTest("This environment does not permit the native local socket fixture")
        with tempfile.TemporaryDirectory() as temporary, listener:
            path = str(Path(temporary) / "bus")
            listener.bind(path)
            listener.listen(1)
            listener.settimeout(4)

            def stalled_bus():
                try:
                    client, _ = listener.accept()
                    with client:
                        client.settimeout(4)
                        pending = bytearray()
                        while b"\r\n" not in pending:
                            part = client.recv(1024)
                            if not part:
                                return
                            pending.extend(part)
                        if b"AUTH EXTERNAL" not in pending:
                            return
                        client.sendall(b"OK 1234567890abcdef1234567890abcdef\r\n")
                        pending.clear()
                        while b"BEGIN\r\n" not in pending:
                            part = client.recv(1024)
                            if not part:
                                return
                            pending.extend(part)
                        binary = pending.split(b"BEGIN\r\n", 1)[1]
                        if not binary:
                            binary = client.recv(4096)
                        if binary:
                            hello.set()
                        release.wait(4)
                except (OSError, TimeoutError):
                    pass

            thread = threading.Thread(target=stalled_bus, daemon=True)
            thread.start()
            process = SimpleNamespace(pid=os.getpid(), poll=lambda: None)
            started = time.monotonic()
            try:
                with patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=" + path}), \
                     self.assertRaisesRegex(RuntimeError, "complete connection deadline"):
                    native.wait_owned_secret_service(process, timeout=2)
                self.assertTrue(hello.is_set(), "The child must reach the post-authentication Hello stall")
                self.assertLess(time.monotonic() - started, 4)
            finally:
                release.set()
                thread.join(4)

    def test_entire_probe_child_is_supervised_even_before_connection_returns(self):
        original_run = subprocess.run

        def stalled_connection(command, **kwargs):
            self.assertIn("--probe-keyring-owner", command)
            # A real stalled subprocess represents any unbounded library setup
            # before open_dbus_connection returns. The parent must reap it.
            return original_run([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)

        process = SimpleNamespace(pid=os.getpid(), poll=lambda: None)
        started = time.monotonic()
        with patch.object(native.subprocess, "run", side_effect=stalled_connection), \
             self.assertRaisesRegex(RuntimeError, "complete connection deadline"):
            native.wait_owned_secret_service(process, timeout=0.25)
        self.assertLess(time.monotonic() - started, 2)

    def test_foreign_daemon_is_rejected_before_collection_or_secret_calls(self):
        with self.assertRaisesRegex(RuntimeError, "owned daemon"):
            self.run_wait(pid=418)

    def test_missing_service_times_out_without_invoking_secret_service(self):
        with self.assertRaisesRegex(RuntimeError, "ready"):
            self.run_wait(names=[(False,)] * 100, timeout=0.1)

    def test_exited_process_cannot_pass_even_if_the_bus_has_an_owner(self):
        with self.assertRaisesRegex(RuntimeError, "exited"):
            self.run_wait(process_exit=0)


if __name__ == "__main__":
    unittest.main()
