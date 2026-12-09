"""Build-only object pruning does not relax native executable inspection.

These inert ELF header fixtures test path, content and diagnostic boundaries.
The pinned publisher archive is separately inspected by the native build gate.
"""
import hashlib
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import posix_runtime


class PosixRuntimeArtifactTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Native packagers pass a canonical owned build root. macOS commonly
        # gives TemporaryDirectory a /var alias for /private/var; normalize the
        # test-owned location without relaxing the production link rejection.
        self.root = Path(temporary.name).resolve()
        self.relative = "lib/python3.12/config-3.12-aarch64-linux-gnu/python.o"
        content = bytearray(64)
        content[:7] = b"\x7fELF\x02\x01\x01"
        struct.pack_into("<HHI", content, 16, 1, 183, 1)
        struct.pack_into("<H", content, 52, 64)
        self.object_bytes = bytes(content)

    def reviewed_fixture(self):
        return {
            self.relative: {
                "platform": "linux-arm64", "bytes": len(self.object_bytes),
                "sha256": hashlib.sha256(self.object_bytes).hexdigest(),
                "archive_sha256": posix_runtime.runtime_metadata("linux-arm64")["sha256"],
                "reason": "Synthetic interpreter link-input fixture",
            }
        }

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_unloadable_elf_object_is_rejected_with_exact_payload_path(self):
        self.write("app/engine/runtime/" + self.relative, self.object_bytes)
        with self.assertRaisesRegex(ValueError, r"app/engine/runtime/.*/python\.o.*unsupported architecture or image type"):
            posix_runtime.verify_native_files(self.root, "linux-arm64")

    def test_changed_reviewed_object_fails_before_pruning_anything(self):
        candidate = self.write(self.relative, self.object_bytes)
        installer = self.write("lib/python3.12/site-packages/pip/__init__.py", b"installer fixture")
        with self.assertRaisesRegex(ValueError, r"reviewed.*python\.o|python\.o.*reviewed"):
            posix_runtime.prune_build_tools(self.root)
        self.assertEqual(candidate.read_bytes(), self.object_bytes)
        self.assertTrue(installer.is_file())

    def test_only_an_explicit_matching_object_is_removed_and_content_bound(self):
        # A controlled, inert allowlist exercises matching/removal without
        # putting a vendor binary in the test suite or claiming its execution.
        reviewed = self.reviewed_fixture()
        candidate = self.write(self.relative, self.object_bytes)
        unexpected = self.write("lib/unreviewed.o", self.object_bytes)
        with patch.object(posix_runtime, "REVIEWED_BUILD_OBJECTS", reviewed):
            result = posix_runtime.prune_build_tools(self.root)
        self.assertFalse(candidate.exists())
        self.assertEqual(unexpected.read_bytes(), self.object_bytes)
        self.assertEqual(result["removed_paths"], [self.relative])
        self.assertEqual(result["reviewed_build_objects"], [{"path": self.relative, **reviewed[self.relative]}])
        with self.assertRaisesRegex(ValueError, r"lib/unreviewed\.o"):
            posix_runtime.verify_native_files(self.root, "linux-arm64")

    @unittest.skipIf(os.name == "nt", "This POSIX directory-link boundary requires ordinary symlink creation.")
    def test_arbitrary_runtime_alias_is_rejected_before_removing_reviewed_content(self):
        candidate = self.write(self.relative, self.object_bytes)
        installer = self.write("lib/python3.12/site-packages/pip/__init__.py", b"installer fixture")
        alias = self.root / "untrusted-runtime-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with patch.object(posix_runtime, "REVIEWED_BUILD_OBJECTS", self.reviewed_fixture()):
            with self.assertRaisesRegex(ValueError, "not an ordinary file"):
                posix_runtime.prune_build_tools(alias)
        self.assertEqual(candidate.read_bytes(), self.object_bytes)
        self.assertEqual(installer.read_bytes(), b"installer fixture")
        self.assertTrue(alias.is_symlink())


if __name__ == "__main__":
    unittest.main()
