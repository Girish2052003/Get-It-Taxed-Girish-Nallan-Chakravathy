"""GNOME gate wire/authentication checks; native OS persistence remains in CI."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.verify_native_credentials import unlock_owned_gnome_keyring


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
    def run_unlock(self, channel, *, mode=stat.S_IFSOCK | 0o600, owner=719):
        with ExitStack() as context:
            context.enter_context(patch("scripts.verify_native_credentials.os.geteuid", return_value=719, create=True))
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
