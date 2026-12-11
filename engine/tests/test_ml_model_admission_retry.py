"""A model notification may request one fresh proof, never stale acceptance."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.tests.test_ml_change_guards import ObservedChanges
from getittaxed.intelligence import file_changes
from getittaxed.intelligence.algorithms import optional


class ModelAdmissionRetryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.addCleanup(optional.discard_local_asset_cache, under=self.root)
        self.model, self.config = self.model_files("model")
        self.guards, self.reads = [], Counter()
        windows = SimpleNamespace(**vars(os))
        windows.name = "nt"
        self.enterContext(patch.object(optional, "os", windows))

        def watch(path, identity):
            guard = ObservedChanges(path, identity)
            guard.last_wait_result = 258
            self.guards.append(guard)
            return guard

        self.enterContext(patch.object(file_changes, "WindowsDirectoryChanges", side_effect=watch))
        self.real_open = Path.open

        def read(path, mode="r", *args, **kwargs):
            if mode == "rb" and path.is_relative_to(self.root):
                self.reads[path] += 1
            return self.real_open(path, mode, *args, **kwargs)

        self.enterContext(patch.object(Path, "open", read))

    def model_files(self, name):
        root = self.root / name
        root.mkdir()
        files = {}
        for name, payload in {"weights.safetensors": b"original tensor bytes", "config.json": b"{}"}.items():
            (root / name).write_bytes(payload)
            files[name] = hashlib.sha256(payload).hexdigest()
        commitment = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return root, {"local_asset": {"path": str(root), "sha256": commitment, "files": files}}

    def signal(self, guard):
        guard.changed = True
        guard.last_wait_result = 0
        return file_changes.guard_unchanged(guard)

    def assert_no_model_proof(self):
        self.assertFalse(any(key[0] == str(self.model) for key in optional._ASSET_CACHE))
        self.assertFalse(any(key[0] == str(self.model) for key in optional._ASSET_GUARDS))

    def test_one_notification_gets_new_guard_and_rehashes_every_pinned_file(self):
        checks = []

        def once(guard):
            checks.append(guard)
            return self.signal(guard) if len(checks) == 1 else file_changes.guard_unchanged(guard)

        with patch.object(optional, "guard_unchanged", side_effect=once):
            self.assertEqual(optional.local_asset(self.config)[1], "content_hashes_verified")
        self.assertEqual(len(self.guards), 2)
        self.assertTrue(self.guards[0].closed)
        self.assertFalse(self.guards[1].closed)
        self.assertIsNot(checks[0], checks[1])
        self.assertEqual({self.reads[self.model / name] for name in self.config["local_asset"]["files"]}, {2})

    def test_repeated_notifications_stop_after_two_complete_passes(self):
        with patch.object(optional, "guard_unchanged", side_effect=self.signal):
            with self.assertRaisesRegex(optional.AssetAdmissionChanged, "notification wait result 0"):
                optional.local_asset(self.config)
        self.assertEqual(len(self.guards), 2)
        self.assertTrue(all(guard.closed for guard in self.guards))
        self.assertEqual({self.reads[self.model / name] for name in self.config["local_asset"]["files"]}, {2})
        self.assert_no_model_proof()

    def test_actual_hash_failure_is_final_without_guard_retry(self):
        (self.model / "weights.safetensors").write_bytes(b"modified tensor bytes")
        with patch.object(optional, "guard_unchanged", side_effect=AssertionError("Hash failure cannot reach a notification retry")):
            with self.assertRaisesRegex(ValueError, "admitted hash"):
                optional.local_asset(self.config)
        self.assertEqual(len(self.guards), 1)
        self.assertEqual(self.reads[self.model / "weights.safetensors"], 1)
        self.assert_no_model_proof()

    def test_actual_population_and_aggregate_failures_are_final(self):
        extra = self.model / "extra.json"
        extra.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "population"):
            optional.local_asset(self.config)
        self.assertEqual(self.guards, [])
        extra.unlink()
        self.config["local_asset"]["sha256"] = "0" * 64
        with patch.object(optional, "guard_unchanged", side_effect=AssertionError("Aggregate failure cannot reach a notification retry")):
            with self.assertRaisesRegex(ValueError, "aggregate SHA-256"):
                optional.local_asset(self.config)
        self.assertEqual(len(self.guards), 1)
        self.assert_no_model_proof()

    def test_fingerprint_change_after_hashing_is_not_a_retryable_notification(self):
        target = self.model / "weights.safetensors"
        original_open = Path.open

        @contextmanager
        def change_after_read(path, mode="r", *args, **kwargs):
            with original_open(path, mode, *args, **kwargs) as stream:
                yield stream
            if path == target and mode == "rb":
                observed = path.stat()
                os.utime(path, ns=(observed.st_atime_ns, observed.st_mtime_ns + 2_000_000_000))

        with patch.object(Path, "open", change_after_read), \
                patch.object(optional, "guard_unchanged", side_effect=AssertionError("Changed stats cannot reach a notification retry")):
            with self.assertRaisesRegex(ValueError, "changed while") as raised:
                optional.local_asset(self.config)
        self.assertNotIsInstance(raised.exception, optional.AssetAdmissionChanged)
        self.assertEqual(len(self.guards), 1)
        self.assert_no_model_proof()

    def test_fresh_retry_rejects_changed_bytes_even_with_restored_mtime(self):
        target = self.model / "weights.safetensors"
        calls = []

        def mutate(guard):
            calls.append(guard)
            original = target.stat()
            target.write_bytes(b"modified tensor bytes")
            os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
            return self.signal(guard)

        with patch.object(optional, "guard_unchanged", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "admitted hash"):
                optional.local_asset(self.config)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.guards), 2)
        self.assertEqual(self.reads[target], 2)
        self.assertTrue(all(guard.closed for guard in self.guards))
        self.assert_no_model_proof()

    def test_cancellation_between_passes_is_not_retried_or_admitted(self):
        cancelled = []
        error = RuntimeError("Controlled cancellation")

        def notify(guard):
            cancelled.append(True)
            return self.signal(guard)

        def check_cancel():
            if cancelled:
                raise error

        with patch.object(optional, "guard_unchanged", side_effect=notify):
            with self.assertRaises(RuntimeError) as raised:
                optional.local_asset(self.config, check_cancel=check_cancel)
        self.assertIs(raised.exception, error)
        self.assertEqual(len(self.guards), 1)
        self.assertTrue(self.guards[0].closed)
        self.assert_no_model_proof()

    def test_retry_revalidates_root_links_before_opening_more_files(self):
        signalled = []
        original_linked = optional.linked

        def notify(guard):
            signalled.append(True)
            return self.signal(guard)

        def linked(path):
            return bool(signalled and path == self.model) or original_linked(path)

        with patch.object(optional, "guard_unchanged", side_effect=notify), \
                patch.object(optional, "linked", side_effect=linked):
            with self.assertRaisesRegex(ValueError, "links, junctions or reparse"):
                optional.local_asset(self.config)
        self.assertEqual(len(self.guards), 1)
        self.assertEqual({self.reads[self.model / name] for name in self.config["local_asset"]["files"]}, {1})
        self.assert_no_model_proof()

    def test_retry_discards_old_proof_and_preserves_unrelated_asset_owner(self):
        optional.local_asset(self.config)
        old = self.guards[0]
        independent, independent_config = self.model_files("independent")
        optional.local_asset(independent_config)
        other = self.guards[-1]
        old.changed = True
        checks = []

        def once(guard):
            checks.append(guard)
            return self.signal(guard) if len(checks) == 1 else file_changes.guard_unchanged(guard)

        with patch.object(optional, "guard_unchanged", side_effect=once):
            optional.local_asset(self.config)
        self.assertTrue(old.closed and checks[0].closed)
        self.assertFalse(checks[1].closed or other.closed)
        self.assertTrue(any(key[0] == str(independent) and value is other for key, value in optional._ASSET_GUARDS.items()))
        self.assertEqual({self.reads[self.model / name] for name in self.config["local_asset"]["files"]}, {3})

    def test_unavailable_guard_still_requires_fresh_hashes_on_every_admission(self):
        with patch.object(file_changes, "WindowsDirectoryChanges", side_effect=OSError("Guard unavailable")):
            optional.local_asset(self.config)
            optional.local_asset(self.config)
        self.assertEqual({self.reads[self.model / name] for name in self.config["local_asset"]["files"]}, {2})
        self.assert_no_model_proof()

    def test_guard_validation_and_cache_publication_are_atomic(self):
        validating, attempted = threading.Event(), threading.Event()
        overlapping, errors, replacements = [], [], []

        def replace_guard():
            try:
                if not validating.wait(2):
                    raise AssertionError("Admission never reached its final guard check")
                acquired = optional._ASSET_LOCK.acquire(blocking=False)
                overlapping.append(acquired)
                if not acquired:
                    # Let validation finish before waiting for its lock. This
                    # observes contention without a scheduling-delay guess.
                    attempted.set()
                    optional._ASSET_LOCK.acquire()
                try:
                    key = next(key for key in optional._ASSET_GUARDS if key[0] == str(self.model))
                    previous = optional._ASSET_GUARDS[key]
                    replacement = ObservedChanges(self.model, previous.identity)
                    replacements.append(replacement)
                    optional._ASSET_CACHE.pop(key, None)
                    previous.close()
                    optional._ASSET_GUARDS[key] = replacement
                finally:
                    optional._ASSET_LOCK.release()
            except BaseException as error:
                errors.append(error)
            finally:
                attempted.set()

        def unchanged(guard):
            proof = file_changes.guard_unchanged(guard)
            validating.set()
            if not attempted.wait(2):
                raise AssertionError("The competing admission never attempted its lock")
            return proof

        worker = threading.Thread(target=replace_guard)
        worker.start()
        try:
            with patch.object(optional, "guard_unchanged", side_effect=unchanged):
                optional.local_asset(self.config)
        finally:
            validating.set()
            worker.join(2)
        self.assertFalse(worker.is_alive(), "The competing admission did not finish")
        self.assertEqual(errors, [])
        self.assertEqual(overlapping, [False])
        self.assertEqual(len(replacements), 1)
        self.assertFalse(any(key[0] == str(self.model) for key in optional._ASSET_CACHE),
                         "Old hashes were published under a replacement guard")
        self.assertTrue(any(value is replacements[0] for value in optional._ASSET_GUARDS.values()))


if __name__ == "__main__":
    unittest.main()
