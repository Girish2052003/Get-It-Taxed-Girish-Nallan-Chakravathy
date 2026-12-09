"""Synthetic archive/seed integrity; actual native execution has separate gates."""
import copy
import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from posix_runtime import extract_runtime, runtime_metadata


def load_installer():
    spec = importlib.util.spec_from_file_location("getittaxed_user_installer_fixture", ROOT / "packaging/posix/install_user.py")
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class RuntimeArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def archive(self, entries):
        path = self.root / "runtime.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, body, kind in entries:
                info = tarfile.TarInfo(name)
                info.mode = 0o755
                if kind in ("symlink", "hardlink"):
                    info.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
                    info.linkname = body
                    archive.addfile(info)
                else:
                    info.size = len(body)
                    archive.addfile(info, io.BytesIO(body))
        return path

    def test_internal_alias_chain_materializes_identical_regular_files(self):
        archive = self.archive([("python/bin/python3.12", b"verified publisher runtime", "file"),
                                ("python/bin/python3", "python3.12", "symlink"),
                                ("python/bin/python", "python3", "symlink"),
                                ("python/bin/hard", "python/bin/python3.12", "hardlink")])
        result = extract_runtime(archive, self.root / "installed")
        self.assertEqual(result["regular_files"], 4)
        self.assertEqual(len(result["materialized_aliases"]), 3)
        for path in (self.root / "installed/bin").iterdir():
            self.assertFalse(path.is_symlink())
            self.assertEqual(path.read_bytes(), b"verified publisher runtime")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)

    def test_escape_cycle_collisions_and_link_ancestors_fail_before_writing(self):
        cases = [
            [("python/bin/python", "../../../outside", "symlink")],
            [("python/bin/python", "/etc/passwd", "symlink")],
            [("python/bin/a", "b", "symlink"), ("python/bin/b", "a", "symlink")],
            [("python/bin/Python", b"a", "file"), ("python/bin/python", b"b", "file")],
            [("python/bin/a", "missing", "symlink")],
            [("python/bin/a", b"a", "file"), ("python/bin/a/child", b"b", "file")],
            [("python/../../outside", b"a", "file")],
        ]
        for entries in cases:
            with self.subTest(entries=entries):
                archive = self.archive(entries)
                destination = self.root / "refused"
                with self.assertRaises(ValueError):
                    extract_runtime(archive, destination)
                self.assertFalse(destination.exists())

    def test_terminal_database_exclusion_is_explicit_and_committed(self):
        archive = self.archive([("python/bin/python3.12", b"native", "file"),
                                ("python/share/terminfo/A/Name", b"one", "file"),
                                ("python/share/terminfo/a/name", b"two", "file")])
        with self.assertRaises(ValueError):
            extract_runtime(archive, self.root / "raw")
        result = extract_runtime(archive, self.root / "prepared", exclude_prefixes=("python/share/terminfo/",))
        self.assertEqual(result["regular_files"], 1)
        self.assertEqual(result["excluded_members"], 2)
        self.assertRegex(result["excluded_population_sha256"], r"^[0-9a-f]{64}$")

    def test_four_publisher_runtime_pins_have_distinct_native_targets(self):
        records = [runtime_metadata(platform) for platform in ("linux-x64", "linux-arm64", "osx-x64", "osx-arm64")]
        self.assertEqual(len({record["sha256"] for record in records}), 4)
        self.assertEqual(len({record["target"] for record in records}), 4)
        self.assertTrue(all("cpython-3.12.10+20250409" in record["filename"] for record in records))


@unittest.skipIf(os.name == "nt", "The Linux per-user installer uses POSIX locking and ownership.")
class UserSeedTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.installer = load_installer()
        self.seed = self.root / "seed"
        self.files = {name: b"synthetic component" for name in (
            "GetItTaxed", "bootstrap/launcher.py", "bootstrap/native_identity.py", "bootstrap/runtime/bin/python3.12",
            "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12")}
        self.files["app/engine/getittaxed/release-platform.txt"] = b"linux-x64\n"
        self.executable = ["GetItTaxed", "bootstrap/runtime/bin/python3.12", "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12"]
        app = {"version": "0.3.0", "platform": "linux-x64", "files": {name: hashlib.sha256(body).hexdigest() for name, body in self.files.items() if name.startswith("app/")},
               "executable_files": [name for name in self.executable if name.startswith("app/")]}
        self.files["manifest.json"] = json.dumps(app).encode()
        for name, body in self.files.items():
            target = self.seed / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            target.chmod(0o755 if name in self.executable else 0o644)
        self.manifest = {"schema": 1, "version": "0.3.0", "platform": "linux-x64", "files": {name: hashlib.sha256(body).hexdigest() for name, body in self.files.items()}, "executable_files": self.executable}
        (self.seed / "install-manifest.json").write_text(json.dumps(self.manifest))
        (self.seed / "install-manifest.json").chmod(0o644)

    def test_first_copy_is_verified_and_existing_updated_application_is_preserved(self):
        destination = self.root / "user/install"
        first = self.installer.install(self.seed, destination)
        self.assertTrue(first["created"])
        for name, body in self.files.items():
            self.assertEqual((destination / name).read_bytes(), body)
        (destination / "app/GetItTaxed.Desktop").write_bytes(b"later installed update must remain")
        (destination / "private-state-sentinel").write_bytes(b"state")
        second = self.installer.install(self.seed, destination)
        self.assertTrue(second["preserved_existing"])
        self.assertEqual((destination / "app/GetItTaxed.Desktop").read_bytes(), b"later installed update must remain")
        self.assertEqual((destination / "private-state-sentinel").read_bytes(), b"state")

    def test_tampered_extra_missing_permissions_and_symlinks_are_rejected(self):
        for mode in ("tamper", "extra", "missing", "permission", "link"):
            with self.subTest(mode=mode):
                altered = self.root / mode
                import shutil
                shutil.copytree(self.seed, altered)
                target = altered / "app/GetItTaxed.Desktop"
                if mode == "tamper": target.write_bytes(b"changed")
                if mode == "extra": (altered / "extra.txt").write_text("unlisted")
                if mode == "missing": target.unlink()
                if mode == "permission": target.chmod(0o644)
                if mode == "link":
                    target.unlink()
                    target.symlink_to(self.seed / "app/GetItTaxed.Desktop")
                destination = self.root / (mode + "-destination")
                with self.assertRaises(ValueError):
                    self.installer.install(altered, destination)
                self.assertFalse(destination.exists())

    def test_destination_cannot_redirect_through_a_user_symlink(self):
        outside = self.root / "outside"
        outside.mkdir()
        redirected = self.root / "redirected"
        redirected.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.installer.install(self.seed, redirected / "installation")
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
