"""Known macOS OS aliases do not authorize user links or path traversal."""
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from getittaxed.audit_memory import MemoryStore, checked_path
from getittaxed.paths import normalize_system_path


class SystemPathTests(unittest.TestCase):
    def metadata(self, path):
        value = str(path)
        if value in {"/var", "/tmp", "/etc"}:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=0)
        return SimpleNamespace(st_mode=stat.S_IFDIR | (0o1777 if value == "/private/tmp" else 0o755), st_uid=0)

    @unittest.skipIf(os.name == "nt", "POSIX lexical aliases are checked on POSIX test hosts")
    def test_only_observed_root_owned_macos_aliases_are_rewritten(self):
        with patch("getittaxed.paths.sys.platform", "darwin"), patch("getittaxed.paths.os.lstat", side_effect=self.metadata), \
             patch("getittaxed.paths.os.readlink", side_effect=lambda p: "private/" + Path(p).name):
            for name in ("var", "tmp", "etc"):
                self.assertEqual(normalize_system_path("/" + name + "/owned/data"), Path("/private") / name / "owned/data")
            self.assertEqual(normalize_system_path("/Users/user/alias/data"), Path("/Users/user/alias/data"))
        with patch("getittaxed.paths.sys.platform", "linux"):
            self.assertEqual(normalize_system_path("/var/data"), Path("/var/data"))

    @unittest.skipIf(os.name == "nt", "POSIX lexical aliases are checked on POSIX test hosts")
    def test_changed_target_owner_or_writable_parent_never_becomes_a_trusted_alias(self):
        for mutation in ("target", "owner", "parent", "destination_link"):
            def observation(path):
                value = self.metadata(path)
                if mutation == "owner" and str(path) == "/var":
                    value.st_uid = 501
                if mutation == "parent" and str(path) == "/private":
                    value.st_mode |= 0o002
                if mutation == "destination_link" and str(path) == "/private/var":
                    value.st_mode = stat.S_IFLNK | 0o777
                return value
            with self.subTest(mutation=mutation), patch("getittaxed.paths.sys.platform", "darwin"), \
                 patch("getittaxed.paths.os.lstat", side_effect=observation), \
                 patch("getittaxed.paths.os.readlink", return_value="/user/redirect" if mutation == "target" else "private/var"):
                with self.assertRaisesRegex(ValueError, "operating-system path alias"):
                    normalize_system_path("/var/folders/current")

    def test_parent_traversal_and_real_user_link_remain_rejected(self):
        with self.assertRaisesRegex(ValueError, "parent traversal"):
            normalize_system_path("somewhere/../data")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            real, link = root / "real", root / "link"
            real.mkdir()
            try:
                link.symlink_to(real, target_is_directory=True)
            except OSError:
                self.skipTest("This host cannot create a user symlink")
            with self.assertRaisesRegex(ValueError, "Symbolic links"):
                checked_path(link / "memory", directory=True, must_exist=False)

    @unittest.skipUnless(sys.platform == "darwin", "Actual OS alias acceptance runs on both native Mac hosts")
    def test_actual_macos_temporary_memory_roundtrip_uses_canonical_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = MemoryStore(Path(directory) / "state")
            self.assertEqual(memory.data_dir, (Path(directory) / "state").resolve())
            self.assertTrue(memory.db_path.is_file())


if __name__ == "__main__":
    unittest.main()
