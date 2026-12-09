"""Native gate protocol/UI-policy checks; real OS persistence remains in CI."""
from __future__ import annotations

from contextlib import ExitStack
import ctypes
from pathlib import Path
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.verify_native_credentials import macos_fixture_without_optional_ui, unlock_owned_gnome_keyring


class ControlChannel:
    def __init__(self, *, peer_pid=417, peer_uid=719, response=None):
        self.peer = struct.pack("=iII", peer_pid, peer_uid, peer_uid)
        self.response = bytearray(struct.pack(">II", 8, 0) if response is None else response)
        self.sent = []
        self.closed = False
        self.read_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def settimeout(self, seconds):
        self.timeout = seconds

    def connect(self, path):
        self.path = path

    def getsockopt(self, *_):
        return self.peer

    def sendall(self, value):
        self.sent.append(value)

    def recv(self, count):
        self.read_count += 1
        value = bytes(self.response[:min(count, 1)])
        del self.response[:len(value)]
        return value


class NativeCredentialGateTests(unittest.TestCase):
    def test_macos_optional_dialog_policy_is_scoped_and_restored_even_on_failure(self):
        for original in (0, 1):
            for fail in (False, True):
                with self.subTest(original=original, fail=fail):
                    states = []
                    def get_state(pointer):
                        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ubyte))[0] = original
                        return 0
                    def set_state(value):
                        states.append(int(value))
                        return 0
                    api = SimpleNamespace(SecKeychainGetUserInteractionAllowed=get_state, SecKeychainSetUserInteractionAllowed=set_state)
                    def check(status):
                        self.assertEqual(status, 0)
                    backend = SimpleNamespace(_load=lambda: None, _security=api, _check=check)
                    try:
                        with macos_fixture_without_optional_ui(backend):
                            self.assertEqual(states, [0])
                            if fail:
                                raise RuntimeError("synthetic fixture failure")
                    except RuntimeError as exc:
                        self.assertTrue(fail)
                        self.assertEqual(str(exc), "synthetic fixture failure")
                    self.assertEqual(states, [0, original])
                    self.assertEqual(api.SecKeychainGetUserInteractionAllowed.argtypes, [ctypes.POINTER(ctypes.c_ubyte)])
                    self.assertEqual(api.SecKeychainSetUserInteractionAllowed.argtypes, [ctypes.c_ubyte])

    def test_macos_cannot_continue_if_disabling_optional_dialogs_is_denied(self):
        states = []
        def get_state(pointer):
            ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ubyte))[0] = 1
            return 0
        def set_state(value):
            states.append(int(value))
            return -25308 if not value else 0
        def check(status):
            if status:
                raise RuntimeError("Native interaction policy denied")
        api = SimpleNamespace(SecKeychainGetUserInteractionAllowed=get_state, SecKeychainSetUserInteractionAllowed=set_state)
        backend = SimpleNamespace(_load=lambda: None, _security=api, _check=check)
        with self.assertRaisesRegex(RuntimeError, "policy denied"):
            with macos_fixture_without_optional_ui(backend):
                self.fail("Denied interaction policy cannot enter the keychain fixture.")
        self.assertEqual(states, [0, 1])

    def run_unlock(self, channel, *, mode=stat.S_IFSOCK | 0o600, owner=719):
        with ExitStack() as context:
            context.enter_context(patch("scripts.verify_native_credentials.os.geteuid", return_value=719, create=True))
            context.enter_context(patch("scripts.verify_native_credentials.socket.AF_UNIX", 1, create=True))
            context.enter_context(patch("scripts.verify_native_credentials.socket.SO_PEERCRED", 17, create=True))
            context.enter_context(patch("scripts.verify_native_credentials.socket.socket", return_value=channel))
            context.enter_context(patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=owner)))
            unlock_owned_gnome_keyring("isolated-fixture", b"generated-test-password", 417)

    def test_existing_owned_daemon_receives_framed_password_and_fragmented_ack(self):
        channel = ControlChannel()
        self.run_unlock(channel)
        self.assertEqual(channel.sent, [b"\0" + struct.pack(">III", 35, 1, 23) + b"generated-test-password"])
        self.assertEqual(channel.timeout, 15)
        self.assertEqual(channel.path, str(Path("isolated-fixture") / "control"))
        self.assertTrue(channel.closed)
        self.assertEqual(channel.read_count, 8)

    def test_foreign_socket_or_peer_cannot_receive_fixture_password(self):
        for changes in ({"peer_pid": 418}, {"peer_uid": 720}):
            with self.subTest(changes=changes):
                channel = ControlChannel(**changes)
                with self.assertRaisesRegex(RuntimeError, "owned daemon"):
                    self.run_unlock(channel)
                self.assertEqual(channel.sent, [])
                self.assertTrue(channel.closed)
        for mode, owner in ((stat.S_IFLNK | 0o777, 719), (stat.S_IFREG | 0o600, 719), (stat.S_IFSOCK | 0o600, 720)):
            with self.subTest(mode=mode, owner=owner):
                channel = ControlChannel()
                with self.assertRaisesRegex(RuntimeError, "owned ordinary socket"):
                    self.run_unlock(channel, mode=mode, owner=owner)
                self.assertEqual(channel.sent, [])

    def test_denial_truncation_and_invalid_response_size_never_claim_unlock(self):
        cases = ((struct.pack(">II", 8, 1), "rejected"), (b"\0\0", "incomplete"),
                 (struct.pack(">I", 4), "size"), (struct.pack(">I", 2**32 - 1), "size"))
        for response, error in cases:
            with self.subTest(response=response):
                channel = ControlChannel(response=response)
                with self.assertRaisesRegex(RuntimeError, error):
                    self.run_unlock(channel)
                self.assertTrue(channel.closed)
                self.assertLessEqual(channel.read_count, 8)


if __name__ == "__main__":
    unittest.main()
