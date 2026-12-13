"""Exports must stay outside protected roots even when new leaf names are unresolved."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.analytics_export import save
from getittaxed.forecast_evidence import _path
from getittaxed.paths import within_protected_path


class ExportBoundaryTests(unittest.TestCase):
    def assert_protected(self, target, root):
        self.assertTrue(within_protected_path(target, root))
        with self.assertRaisesRegex(ValueError, "outside the source"):
            _path(target, root)
        with self.assertRaisesRegex(ValueError, "outside the source"):
            save(target, root, {"verification": {"passed": True}})
        self.assertFalse(target.exists())

    def test_existing_short_directory_with_nonexistent_child_filename(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            long, short = base / "runneradmin", base / "ALIAS~7"
            for home in (long, short):
                (home / "input" / "nested").mkdir(parents=True)
            original = Path.resolve

            def resolve(path, strict=False):
                # Model Windows leaving the short spelling for a new file.
                if path.is_relative_to(short) and path.is_dir():
                    path = long / path.relative_to(short)
                return original(path, strict=strict)

            with patch.object(Path, "resolve", resolve):
                target = short / "input" / "nested" / "new.xlsx"
                self.assert_protected(target, long / "input")
                self.assert_protected(target, short / "input")
                self.assertTrue(within_protected_path(target / "future.xlsx", long / "input"))
                self.assertEqual(_path(short / "outside.xlsx", long / "input"), short / "outside.xlsx")

    def test_redirect_is_still_refused_outside_source(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            source, other, link = base / "input", base / "input-copy", base / "link"
            source.mkdir()
            other.mkdir()
            self.assertEqual(_path(other / "new.xlsx", source), other / "new.xlsx")
            try:
                link.symlink_to(other, target_is_directory=True)
            except OSError as exc:
                self.skipTest(str(exc))
            with self.assertRaisesRegex(ValueError, "linked"):
                _path(link / "new.xlsx", source)

    @unittest.skipUnless(os.name == "nt", "Windows 8.3 filesystem names")
    def test_native_short_name_never_authorizes_nested_export(self):
        import ctypes
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve() / "GIT Protected source directory"
            root.mkdir()
            buffer = ctypes.create_unicode_buffer(32768)
            length = ctypes.windll.kernel32.GetShortPathNameW(str(root), buffer, len(buffer))
            if not 0 < length < len(buffer) or Path(buffer.value) == root:
                self.skipTest("Short names unavailable on this volume")
            self.assert_protected(Path(buffer.value) / "new.xlsx", root)
