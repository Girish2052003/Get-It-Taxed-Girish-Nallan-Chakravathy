"""Portable snapshot identity checks must retain actual mutation detection."""
from collections import OrderedDict
import hashlib
import os
import stat
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from getittaxed import sources


class SourceSnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "rows.csv"
        self.path.write_bytes(b"ID,Amount\n001,1.25\n")
        self.cache = self.root / "cache"
        self.cache.mkdir()

    def test_windows_path_creation_time_and_handle_change_time_are_not_compared(self):
        # CPython Windows 3.12.10 _Py_fstat_noraise keeps ChangeTime, while
        # win32_xstat replaces ctime with birthtime. Both refer to the SAME file.
        # Reproduce that API distinction on every CI platform, without dropping
        # ctime checks within either API or pretending a source value changed.
        original = os.fstat

        def handle_change_time(descriptor):
            value = original(descriptor)
            names = ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns")
            result = SimpleNamespace(**{name: getattr(value, name) for name in names})
            result.st_ctime_ns += 1000000000
            return result

        verified = OrderedDict()
        with patch.object(sources.os, "fstat", side_effect=handle_change_time):
            first = sources._snapshot(self.path, self.cache, verified)
            second = sources._snapshot(self.path, self.cache, verified)
        self.assertEqual(first, second)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), first[0])
        self.assertEqual(self.path.read_bytes(), first[1].read_bytes())

    def test_previously_edited_real_file_is_a_stable_input(self):
        # Also exercise native Windows APIs in CI: creation predates a metadata
        # update, making the incompatible ctime meanings observable there.
        self.path.write_bytes(b"ID,Amount\n001,7.89\n")
        stamp = self.path.stat()
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns - 1000000000))
        digest, snapshot = sources._snapshot(self.path, self.cache)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.path.read_bytes(), snapshot.read_bytes())

    def test_real_same_size_mutation_with_restored_mtime_is_rejected(self):
        original = hashlib.file_digest
        before = self.path.stat()

        def change_after_hash(stream, algorithm):
            result = original(stream, algorithm)
            self.path.write_bytes(b"ID,Amount\n001,9.99\n")
            os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result

        with patch.object(sources.hashlib, "file_digest", side_effect=change_after_hash):
            with self.assertRaisesRegex(ValueError, "changed during snapshot"):
                sources._snapshot(self.path, self.cache)
        self.assertEqual([], list(self.cache.iterdir()))

    def test_path_replaced_between_reads_is_rejected_even_with_identical_bytes(self):
        replacement = self.root / "replacement.csv"
        replacement.write_bytes(self.path.read_bytes())
        stamp = self.path.stat()
        os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        original, reads = Path.open, 0

        def replace_before_second_open(path, *args, **kwargs):
            nonlocal reads
            if path == self.path and args and args[0] == "rb":
                reads += 1
                if reads == 2:
                    # The first read handle has closed, so Windows permits the
                    # real rename. The new path has equal bytes and mtime but
                    # a different file identity; a digest alone cannot see it.
                    os.replace(replacement, self.path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", new=replace_before_second_open):
            with self.assertRaisesRegex(ValueError, "changed during snapshot"):
                sources._snapshot(self.path, self.cache)
        self.assertEqual(2, reads)
        self.assertEqual([], list(self.cache.iterdir()))

    def test_copy_corruption_is_rejected_independently_of_source_metadata(self):
        def corrupt_copy(source, destination):
            destination.write(source.read().replace(b"1.25", b"9.99"))

        with patch.object(sources.shutil, "copyfileobj", side_effect=corrupt_copy):
            with self.assertRaisesRegex(ValueError, "changed during snapshot"):
                sources._snapshot(self.path, self.cache)
        self.assertEqual([], list(self.cache.iterdir()))

    def test_windows_reparse_directory_is_not_traversed_and_file_is_not_read(self):
        # index_sources resolves the selected root. Windows temporary paths can
        # use an 8.3 alias while resolve() returns the full account name; the
        # injected metadata and read tracking must identify the same paths.
        selected = (self.root / "selected").resolve()
        selected.mkdir()
        redirected = selected / "junction"
        redirected.mkdir()
        (redirected / "outside.csv").write_bytes(self.path.read_bytes())
        placeholder = selected / "placeholder.csv"
        placeholder.write_bytes(self.path.read_bytes())
        original_stat, original_open = Path.stat, Path.open
        reads, metadata_reads = [], []

        def reparse_status(path, *args, **kwargs):
            value = original_stat(path, *args, **kwargs)
            if path in {redirected, placeholder}:
                metadata_reads.append((path, kwargs.get("follow_symlinks")))
                if kwargs.get("follow_symlinks") is False:
                    return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)
            return value

        def tracked_open(path, *args, **kwargs):
            reads.append(path)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "stat", new=reparse_status), patch.object(Path, "open", new=tracked_open):
            # Exercise an alternate spelling even where there is no native
            # Windows temporary-directory alias.
            inventory = sources.index_sources(selected / ".." / selected.name, self.cache)
        self.assertCountEqual([(redirected, False), (placeholder, False)], metadata_reads)
        self.assertEqual([], inventory["tables"])
        self.assertEqual(["placeholder.csv"], [entry["path"] for entry in inventory["files"]])
        self.assertEqual("processing_failure", inventory["files"][0]["status"])
        self.assertIsNone(inventory["files"][0]["sha256"])
        self.assertTrue(any(error["path"] == "junction" and error["category"] == "unsupported"
                            for error in inventory["errors"]))
        self.assertFalse(any(path == placeholder or redirected in path.parents for path in reads))

    def test_reparse_attribute_is_distinct_from_regular_file_or_symbolic_link(self):
        self.assertTrue(sources._redirected_source(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)))
        self.assertTrue(sources._redirected_source(SimpleNamespace(st_mode=stat.S_IFLNK)))
        self.assertFalse(sources._redirected_source(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x20)))


if __name__ == "__main__":
    unittest.main()
