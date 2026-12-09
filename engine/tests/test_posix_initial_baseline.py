"""The known initial release must not become a fresh snapshot of changed bytes."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from getittaxed import __version__
from getittaxed.architecture import native_payload_files
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateError, UpdateManager, sha256_file
from engine.tests.update_fixtures import write_payload


class InitialBaselineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def installation(self, name="initial", target="linux-x64"):
        root = self.root / name
        payload = write_payload(root, target)
        manifest = {"version": __version__, "platform": target, "launcher_protocol": 1,
                    "created_at": "2026-01-01T00:00:00+00:00", "release_notes": "Synthetic original installer commitment",
                    "files": {path: hashlib.sha256(data).hexdigest() for path, data in payload.items()}}
        if not target.startswith("win-"):
            manifest["executable_files"] = ["app/" + path for path in native_payload_files(target)]
        atomic_json(root / "manifest.json", manifest)
        manager = UpdateManager(root / "user-data", DEFAULTS, install_root=root)
        return root, manifest, manager

    @unittest.skipIf(os.name == "nt", "NTFS does not establish native POSIX permission bits")
    def test_valid_original_manifest_is_preserved_instead_of_regenerated(self):
        for target in ("linux-x64", "linux-arm64", "osx-x64", "osx-arm64"):
            with self.subTest(target=target):
                root, manifest, manager = self.installation(target, target)
                before = (root / "manifest.json").read_bytes()
                manager._current_receipt(root)
                recorded = json.loads((root / "app/installed-release.json").read_text())
                self.assertEqual(recorded, {**manifest, "receipt": "installed baseline"})
                self.assertEqual((root / "manifest.json").read_bytes(), before)

    @unittest.skipIf(os.name == "nt", "NTFS does not establish native POSIX permission bits")
    def test_changed_initial_bytes_permissions_and_population_cannot_be_blessed(self):
        for change in ("bytes", "permission", "extra", "missing", "cache", "symlink"):
            with self.subTest(change=change):
                root, manifest, manager = self.installation(change)
                path = root / "app/engine/getittaxed/service.py"
                if change == "bytes":
                    path.write_bytes(b"corrupt initial application")
                elif change == "permission":
                    path.chmod(0o755)
                elif change == "extra":
                    (root / "app/unlisted.py").write_bytes(b"extra")
                elif change == "missing":
                    path.unlink()
                elif change == "cache":
                    cache = root / "app/engine/getittaxed/__pycache__"
                    cache.mkdir()
                    (cache / "unreviewed.pyc").write_bytes(b"extra executable content")
                else:
                    original = root / "outside.py"
                    original.write_bytes(path.read_bytes())
                    path.unlink()
                    path.symlink_to(original)
                with self.assertRaises(UpdateError):
                    manager._current_receipt(root)
                self.assertFalse((root / "app/installed-release.json").exists())
                self.assertEqual(json.loads((root / "manifest.json").read_text()), manifest)
                if change == "cache":
                    self.assertTrue((cache / "unreviewed.pyc").is_file())

    @unittest.skipIf(os.name == "nt", "NTFS does not establish native POSIX permission bits")
    def test_missing_or_changed_initial_identity_is_not_a_snapshot_fallback(self):
        for change in ("missing", "version", "platform", "permission_declaration", "file_digest"):
            with self.subTest(change=change):
                root, manifest, manager = self.installation(change)
                altered = copy.deepcopy(manifest)
                if change == "missing":
                    (root / "manifest.json").unlink()
                else:
                    if change == "version":
                        altered["version"] = "0.0.0"
                    elif change == "platform":
                        altered["platform"] = "osx-x64"
                    elif change == "permission_declaration":
                        altered["executable_files"] = []
                    else:
                        altered["files"]["app/engine/getittaxed/service.py"] = "0" * 64
                    atomic_json(root / "manifest.json", altered)
                with self.assertRaises(UpdateError):
                    manager._current_receipt(root)
                self.assertFalse((root / "app/installed-release.json").exists())

    def test_legacy_windows_without_initial_manifest_keeps_snapshot_compatibility(self):
        root = self.root / "legacy-windows"
        write_payload(root, "win-x64", marker=False)
        manager = UpdateManager(root / "user-data", DEFAULTS, install_root=root)
        manager._current_receipt(root)
        recorded = json.loads((root / "app/installed-release.json").read_text())
        self.assertEqual(recorded["platform"], "win-x64")
        self.assertEqual(recorded["receipt"], "installed baseline")
        self.assertEqual(recorded["files"]["app/GetItTaxed.Desktop.exe"], sha256_file(root / "app/GetItTaxed.Desktop.exe"))


if __name__ == "__main__":
    unittest.main()
