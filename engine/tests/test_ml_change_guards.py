"""Cached hashes need a live Windows change signal as well as fresh stats."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from engine.tests.test_ml_library_packs import archive
from getittaxed.intelligence import file_changes, library_packs
from getittaxed.intelligence.algorithms import optional
from getittaxed.intelligence.library_packs import LibraryPacks
from getittaxed.intelligence.service import IntelligenceService


class ObservedChanges:
    def __init__(self, path, identity):
        self.identity = identity
        self.changed = self.closed = False

    def unchanged(self):
        return not self.changed and not self.closed

    def close(self):
        self.closed = True


class ChangeGuardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.packs = LibraryPacks(self.root / "app")
        self.addCleanup(self.packs.close)
        self.addCleanup(optional.discard_local_asset_cache, under=self.root)
        self.windows = SimpleNamespace(**vars(os))
        self.windows.name = "nt"
        self.archive = self.root / "probe.gitml"
        archive(self.archive, {"probe.py": b"VALUE=1\n"})

    def model(self):
        root = self.root / "model"
        root.mkdir()
        path = root / "model.safetensors"
        path.write_bytes(b"first bytes")
        files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()}
        commitment = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return path, {"local_asset": {"path": str(root), "sha256": commitment, "files": files}}

    def test_windows_notification_invalidates_same_size_restored_mtime_pack(self):
        original_signature = library_packs.signature
        # Windows ctime is creation time. Hide Linux's extra change-time
        # evidence so this test proves notification-driven invalidation.
        def creation_time_signature(observed):
            value = list(original_signature(observed))
            value[4] = 0
            return tuple(value)
        with patch.object(library_packs, "os", self.windows), \
                patch.object(library_packs, "signature", side_effect=creation_time_signature), \
                patch.object(file_changes, "WindowsDirectoryChanges", ObservedChanges):
            receipt = self.packs.import_pack(self.archive)
            path = Path(receipt["site_packages"]) / "probe.py"
            old = path.stat()
            before = library_packs.signature(old)
            guard = self.packs._change_guards[receipt["id"]]
            with patch.object(library_packs, "file_digest", side_effect=AssertionError("unchanged pack rehashed")):
                self.assertEqual([receipt["site_packages"]], self.packs.paths())
            path.write_bytes(b"VALUE=2\n")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertEqual(before, library_packs.signature(path.stat()))
            guard.changed = True
            self.assertEqual([], self.packs.paths())
            self.assertTrue(guard.closed)
            self.assertFalse(self.packs._cache)

    def test_unavailable_guard_forces_fresh_hashes_and_signal_during_hash_rejects_receipt(self):
        with patch.object(library_packs, "os", self.windows), \
                patch.object(file_changes, "WindowsDirectoryChanges", side_effect=OSError("unavailable")):
            receipt = self.packs.import_pack(self.archive)
            with patch.object(library_packs, "file_digest", wraps=library_packs.file_digest) as hashed:
                self.assertEqual([receipt["site_packages"]], self.packs.paths())
                self.assertEqual([receipt["site_packages"]], self.packs.paths())
            self.assertEqual(2, hashed.call_count)
            self.assertFalse(self.packs._cache)
        original = library_packs.file_digest
        def change_during_hash(path):
            result = original(path)
            self.packs._change_guards[receipt["id"]].changed = True
            return result
        with patch.object(library_packs, "os", self.windows), \
                patch.object(file_changes, "WindowsDirectoryChanges", ObservedChanges), \
                patch.object(library_packs, "file_digest", side_effect=change_during_hash):
            status = self.packs.status()
        self.assertEqual("invalid", status["packs"][0]["state"])
        self.assertIn("changed during", status["packs"][0]["reason"])
        self.assertFalse(self.packs._cache)
        self.assertFalse(self.packs._change_guards)

    def test_windows_model_guard_rejects_content_when_timestamp_fingerprint_is_identical(self):
        path, config = self.model()
        original_stat = Path.stat
        with patch.object(optional, "os", self.windows), \
                patch.object(file_changes, "WindowsDirectoryChanges", ObservedChanges):
            self.assertEqual("content_hashes_verified", optional.local_asset(config)[1])
            key = next(key for key in optional._ASSET_GUARDS if key[0] == str(path.parent))
            guard = optional._ASSET_GUARDS[key]
            old = path.stat()
            path.write_bytes(b"other bytes")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            guard.changed = True
            def same_metadata(candidate, *args, **kwargs):
                return old if candidate == path else original_stat(candidate, *args, **kwargs)
            with patch.object(Path, "stat", same_metadata):
                with self.assertRaisesRegex(ValueError, "admitted hash"):
                    optional.local_asset(config)
            self.assertTrue(guard.closed)
            self.assertNotIn(key, optional._ASSET_CACHE)
            self.assertNotIn(key, optional._ASSET_GUARDS)

    def test_native_handle_is_nonblocking_and_closed_on_failure_or_shutdown(self):
        kernel = SimpleNamespace(FindFirstChangeNotificationW=Mock(return_value=42),
            WaitForSingleObject=Mock(return_value=258), FindCloseChangeNotification=Mock(return_value=True),
            GetDriveTypeW=Mock(return_value=3))
        with patch.object(file_changes.ctypes, "WinDLL", return_value=kernel, create=True):
            guard = file_changes.WindowsDirectoryChanges(self.root, (str(self.root), 1, 2))
            self.assertTrue(guard.unchanged())
            kernel.WaitForSingleObject.assert_called_once_with(42, 0)
            kernel.WaitForSingleObject.return_value = 0xFFFFFFFF
            self.assertFalse(file_changes.guard_unchanged(guard))
            guard.close()
            guard.close()
            kernel.FindCloseChangeNotification.assert_called_once_with(42)
        path, config = self.model()
        service = IntelligenceService(self.root / "owner")
        self.addCleanup(service.close)
        service.store.configure({"local_assets": {"sentence_transformer": config["local_asset"]}})
        with patch.object(optional, "os", self.windows), \
                patch.object(file_changes, "WindowsDirectoryChanges", ObservedChanges):
            optional.local_asset(config)
            guards = [guard for key, guard in optional._ASSET_GUARDS.items() if key[0] == str(path.parent)]
            service.close()
        self.assertTrue(guards and all(guard.closed for guard in guards))
        self.assertFalse(any(key[0] == str(path.parent) for key in optional._ASSET_CACHE))

    def test_explicit_and_finalizer_closure_wait_until_native_poll_returns(self):
        for automatic in (False, True):
            with self.subTest(automatic_finalizer=automatic):
                entered, release, closing, closed = (threading.Event() for _ in range(4))
                operations, results, errors = [], [], []

                def wait(handle, timeout):
                    operations.append("wait_entered")
                    entered.set()
                    if not release.wait(2):
                        raise AssertionError("The bounded native-wait probe was not released")
                    operations.append("wait_returned")
                    return 258

                def close(handle):
                    operations.append("handle_closed")
                    closed.set()
                    return True

                kernel = SimpleNamespace(FindFirstChangeNotificationW=Mock(return_value=42),
                    WaitForSingleObject=Mock(side_effect=wait), FindCloseChangeNotification=Mock(side_effect=close),
                    GetDriveTypeW=Mock(return_value=3))
                with patch.object(file_changes.ctypes, "WinDLL", return_value=kernel, create=True):
                    guard = file_changes.WindowsDirectoryChanges(self.root, (str(self.root), 1, 2))

                def poll():
                    try:
                        results.append(guard.unchanged())
                    except BaseException as exc:
                        errors.append(exc)

                def finish():
                    closing.set()
                    try:
                        (guard._finalizer if automatic else guard.close)()
                    except BaseException as exc:
                        errors.append(exc)

                observer, closer = threading.Thread(target=poll), threading.Thread(target=finish)
                observer.start()
                closer_started = False
                try:
                    self.assertTrue(entered.wait(1))
                    closer.start()
                    closer_started = True
                    self.assertTrue(closing.wait(1))
                    self.assertFalse(closed.wait(.05), "A native handle closed while its wait was pending")
                finally:
                    release.set()
                    observer.join(2)
                    if closer_started:
                        closer.join(2)
                    guard.close()
                self.assertFalse(observer.is_alive())
                self.assertFalse(closer.is_alive())
                self.assertEqual([], errors)
                self.assertEqual(1, len(results))
                self.assertEqual(["wait_entered", "wait_returned", "handle_closed"], operations)
                self.assertFalse(guard.unchanged())
                kernel.FindCloseChangeNotification.assert_called_once_with(42)
                kernel.WaitForSingleObject.assert_called_once_with(42, 0)

    @unittest.skipUnless(os.name == "nt", "Requires the actual Windows change-notification API")
    def test_native_windows_pack_notification_rejects_same_size_restored_mtime_write(self):
        receipt = self.packs.import_pack(self.archive)
        self.assertIn(receipt["id"], self.packs._change_guards)
        path = Path(receipt["site_packages"]) / "probe.py"
        old = path.stat()
        path.write_bytes(b"VALUE=2\n")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual([], self.packs.paths())

    @unittest.skipUnless(os.name == "nt", "Requires the actual Windows change-notification API")
    def test_native_windows_model_notification_rejects_same_size_restored_mtime_write(self):
        path, config = self.model()
        optional.local_asset(config)
        self.assertTrue(any(key[0] == str(path.parent) for key in optional._ASSET_GUARDS))
        old = path.stat()
        path.write_bytes(b"other bytes")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "admitted hash"):
            optional.local_asset(config)


if __name__ == "__main__":
    unittest.main()
