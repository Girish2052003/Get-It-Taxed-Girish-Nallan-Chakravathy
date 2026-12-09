"""Portable snapshot identity checks must retain actual mutation detection."""
from collections import OrderedDict
import hashlib
import os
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


if __name__ == "__main__":
    unittest.main()
