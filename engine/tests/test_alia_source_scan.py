"""Fresh source hints must not trust stale directory-enumeration metadata."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from getittaxed.intelligence.alia.operational_runtime import _tree_signature


class SourceScanHints(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="alia-source-scan-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.source = self.parent / "source"
        self.source.mkdir()
        self.item = self.source / "entry"

    def cached_entries(self):
        with os.scandir(self.source) as scan:
            entries = list(scan)
        for entry in entries:
            # Use actual DirEntry objects and their actual cached stat results.
            entry.stat(follow_symlinks=False)
        return entries

    @contextmanager
    def enumeration(self, entries, *, allow_children=True):
        original_scandir = os.scandir

        @contextmanager
        def scan(directory):
            if Path(directory) == self.source:
                yield iter(entries)
            else:
                if not allow_children:
                    raise AssertionError("An excluded entry must never be traversed.")
                with original_scandir(directory) as actual:
                    yield actual

        with patch("getittaxed.intelligence.alia.operational_runtime.os.scandir", scan):
            yield

    @contextmanager
    def observed_stat(self, value):
        original_stat = os.stat
        calls = []

        def observe(path, *args, **kwargs):
            if not isinstance(path, int) and Path(path) == self.item:
                calls.append(kwargs)
                if isinstance(value, OSError):
                    raise value
                return value
            return original_stat(path, *args, **kwargs)

        with patch("getittaxed.intelligence.alia.operational_runtime.os.stat", observe):
            yield calls

    def test_stale_enumeration_cannot_distort_the_current_hint(self):
        self.item.write_bytes(b"synthetic")
        entries = self.cached_entries()
        before = entries[0].stat(follow_symlinks=False)
        os.utime(self.item, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        self.assertNotEqual(before.st_mtime_ns, self.item.stat().st_mtime_ns)
        current = _tree_signature(self.source, 8)
        with self.enumeration(entries):
            cached_enumeration = _tree_signature(self.source, 8)
        self.assertEqual(current, cached_enumeration)
        self.assertEqual(1, current["entries"])
        self.assertEqual(len(b"synthetic"), current["bytes"])

    def test_a_real_same_size_edit_still_changes_the_hint(self):
        self.item.write_bytes(b"original")
        first = _tree_signature(self.source, 8)
        before = self.item.stat()
        self.item.write_bytes(b"modified")
        os.utime(self.item, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
        second = _tree_signature(self.source, 8)
        self.assertEqual(first["entries"], second["entries"])
        self.assertEqual(first["bytes"], second["bytes"])
        self.assertNotEqual(first["sha256"], second["sha256"])

    def test_every_existing_metadata_field_remains_in_the_hint(self):
        self.item.write_bytes(b"synthetic")
        observed = self.item.stat()
        fields = {name: getattr(observed, name) for name in ("st_mode", "st_size", "st_mtime_ns", "st_ctime_ns")}
        fields["st_file_attributes"] = 0
        with self.observed_stat(SimpleNamespace(**fields)):
            baseline = _tree_signature(self.source, 8)
        changes = {"st_mode": fields["st_mode"] ^ stat.S_IWUSR, "st_size": fields["st_size"] + 1,
                   "st_mtime_ns": fields["st_mtime_ns"] + 1, "st_ctime_ns": fields["st_ctime_ns"] + 1}
        for name, value in changes.items():
            with self.subTest(field=name), self.observed_stat(SimpleNamespace(**{**fields, name: value})):
                changed = _tree_signature(self.source, 8)
            self.assertNotEqual(baseline["sha256"], changed["sha256"])

    def test_cached_regular_file_replaced_by_directory_uses_the_current_type(self):
        self.item.write_bytes(b"old")
        entries = self.cached_entries()
        self.item.unlink()
        self.item.mkdir()
        (self.item / "child.txt").write_bytes(b"current")
        with self.enumeration(entries):
            result = _tree_signature(self.source, 8)
        self.assertEqual(2, result["entries"])
        self.assertEqual(len(b"current"), result["bytes"])

    def test_cached_directory_replaced_by_regular_file_uses_the_current_type(self):
        self.item.mkdir()
        entries = self.cached_entries()
        self.item.rmdir()
        self.item.write_bytes(b"current")
        with self.enumeration(entries, allow_children=False):
            result = _tree_signature(self.source, 8)
        self.assertEqual(1, result["entries"])
        self.assertEqual(len(b"current"), result["bytes"])

    def test_cached_directory_replaced_by_a_link_is_never_followed(self):
        self.item.mkdir()
        entries = self.cached_entries()
        self.item.rmdir()
        outside = self.parent / "outside"
        outside.mkdir()
        (outside / "excluded.txt").write_bytes(b"must not be scanned")
        try:
            self.item.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Creating an isolated directory symlink is unavailable on this host.")
        with self.enumeration(entries, allow_children=False):
            result = _tree_signature(self.source, 8)
        self.assertEqual(1, result["entries"])
        self.assertEqual(0, result["bytes"])

    def test_current_reparse_attributes_block_a_stale_ordinary_entry(self):
        self.item.write_bytes(b"old")
        entries = self.cached_entries()
        before = self.item.stat()
        reparse = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_size=before.st_size,
                                  st_mtime_ns=before.st_mtime_ns, st_ctime_ns=before.st_ctime_ns,
                                  st_file_attributes=0x400)
        with self.enumeration(entries, allow_children=False), self.observed_stat(reparse) as calls:
            result = _tree_signature(self.source, 8)
        self.assertEqual(1, result["reparse_points"])
        self.assertEqual(1, result["entries"])
        self.assertEqual(0, result["bytes"])
        self.assertEqual([{"follow_symlinks": False}], calls)

    def test_a_disappeared_entry_does_not_reuse_cached_metadata(self):
        self.item.write_bytes(b"removed")
        entries = self.cached_entries()
        self.item.unlink()
        with self.enumeration(entries), self.assertRaises(FileNotFoundError):
            _tree_signature(self.source, 8)

    def test_unavailable_fresh_metadata_is_not_retried_or_hidden(self):
        self.item.write_bytes(b"unreadable")
        entries = self.cached_entries()
        error = PermissionError("synthetic metadata denial")
        with self.enumeration(entries), self.observed_stat(error) as calls:
            with self.assertRaises(PermissionError) as failure:
                _tree_signature(self.source, 8)
        self.assertIs(error, failure.exception)
        self.assertEqual([{"follow_symlinks": False}], calls)

    def test_entry_budget_is_preserved(self):
        self.item.mkdir()
        (self.item / "child.txt").write_bytes(b"bounded")
        with self.assertRaisesRegex(ValueError, "entry budget"):
            _tree_signature(self.source, 1)

    def test_cancellation_before_and_during_the_walk_is_preserved(self):
        self.item.write_bytes(b"one")
        (self.source / "other").write_bytes(b"two")
        for stop_at in (1, 3):
            calls = 0

            def cancelled():
                nonlocal calls
                calls += 1
                return calls >= stop_at

            with self.subTest(stop_at=stop_at), self.assertRaisesRegex(InterruptedError, "yielded"):
                _tree_signature(self.source, 8, cancelled=cancelled)
            self.assertEqual(stop_at, calls)


if __name__ == "__main__":
    unittest.main()
