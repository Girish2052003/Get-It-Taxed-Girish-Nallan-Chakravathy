"""Portable integrity boundaries; native execution is tested by Windows CI."""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
import zipfile

MODULE = Path(__file__).resolve().parents[2] / "scripts/verify_installer_architecture.py"
SPEC = importlib.util.spec_from_file_location("installer_architecture_validation", MODULE)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class InstallerPayloadIntegrityTests(unittest.TestCase):
    def test_x86_installer_selection_distinguishes_native_windows_and_wow64(self):
        self.assertEqual(installer.installation_execution("x86", "auto", "win-x86", True), "native")
        self.assertEqual(installer.installation_execution("x64", "x86", "win-x86", True), "wow64_compatibility")
        self.assertEqual(installer.installation_execution("x64", "auto", "win-x64", True), "native")
        self.assertEqual(installer.installation_execution("arm64", "x64", "win-x64", True), "emulated_compatibility")
        for case in (("x64", "auto", "win-x86", True), ("arm64", "x86", "win-x86", True),
                     ("x86", "x64", "win-x64", True), ("x64", "x86", "win-x86", False)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                installer.installation_execution(*case)

    def fixture(self):
        # These deliberately are NOT executable PE binaries. Manifest tests
        # may inspect them; full preparation must reject them before packaging.
        files = {name: b"synthetic non-executable component" for name in installer.REQUIRED_FILES}
        files["app/engine/getittaxed/__init__.py"] = b'__version__ = "1.2.3"\n'
        files["app/engine/getittaxed/release-platform.txt"] = b"win-x64\n"
        manifest = {"version": "1.2.3", "platform": "win-x64", "files": {
            name: hashlib.sha256(value).hexdigest() for name, value in files.items()}}
        files["manifest.json"] = json.dumps(manifest).encode()
        files["GetItTaxed.Launcher.exe"] = b"not an executable launcher"
        return files, manifest

    @staticmethod
    def archive(files, extras=()):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, value in [*files.items(), *extras]:
                archive.writestr(name, value)
        buffer.seek(0)
        return zipfile.ZipFile(buffer)

    def test_exact_manifest_population_and_current_release_identity(self):
        files, manifest = self.fixture()
        with self.archive(files) as archive:
            checked, entries = installer.validate_portable(archive, "win-x64", "1.2.3")
        self.assertEqual(checked, manifest)
        self.assertEqual(set(entries), set(files))
        for field, value in (("version", "1.2.2"), ("platform", "win-arm64")):
            changed = copy.deepcopy(manifest)
            changed[field] = value
            altered = {**files, "manifest.json": json.dumps(changed).encode()}
            with self.subTest(field=field), self.archive(altered) as archive:
                with self.assertRaisesRegex(ValueError, "version or platform"):
                    installer.validate_portable(archive, "win-x64", "1.2.3")

    def test_hashes_marker_and_engine_identity_cannot_be_relabelled(self):
        for name, value in (("app/engine/python.exe", b"changed bytes"),
                            ("app/engine/getittaxed/release-platform.txt", b"win-arm64\n"),
                            ("app/engine/getittaxed/__init__.py", b'__version__ = "0.2.0"\n')):
            files, manifest = self.fixture()
            files[name] = value
            # A manifest-only relabel must still fail the independently
            # embedded architecture/version. Runtime bytes test keeps old hash.
            if name != "app/engine/python.exe":
                manifest["files"][name] = hashlib.sha256(value).hexdigest()
                files["manifest.json"] = json.dumps(manifest).encode()
            with self.subTest(name=name), self.archive(files) as archive:
                with self.assertRaises(ValueError):
                    installer.validate_portable(archive, "win-x64", "1.2.3")

    def test_producer_archive_gate_rejects_smoke_lock_without_weakening_file_integrity(self):
        files, _ = self.fixture()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "portable.zip"
            with self.archive(files, [("update.lock", b"")]) as archive:
                path.write_bytes(archive.fp.getvalue())
            with self.assertRaisesRegex(ValueError, "Portable archives contain only"):
                installer.inspect_portable(path, "win-x64", "1.2.3")
            with self.archive(files) as archive:
                path.write_bytes(archive.fp.getvalue())
            checked = installer.inspect_portable(path, "win-x64", "1.2.3")
            self.assertTrue(checked["exact_archive_population_verified"])
            self.assertFalse(checked["native_execution_tested_by_inspection"])
            self.assertEqual(checked["archive_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            with self.archive({**files, "app/engine/python.exe": b"changed after manifest"}) as archive:
                path.write_bytes(archive.fp.getvalue())
            with self.assertRaisesRegex(ValueError, "bytes differ"):
                installer.inspect_portable(path, "win-x64", "1.2.3")

    def test_archive_paths_and_native_payload_population_are_closed(self):
        files, _ = self.fixture()
        for name in ("../outside.txt", "app/../outside.txt", "app\\outside.txt", "app/engine/python.exe:stream",
                     "app/AUX.txt", "app//unlisted.pyd", "app/odd?.dll", "app/ENGINE/PYTHON.EXE",
                     "app/unlisted.pyd", "unexpected-root.dll"):
            with self.subTest(name=name), self.archive(files, [(name, b"unlisted bytes")]) as archive:
                with self.assertRaises(ValueError):
                    installer.validate_portable(archive, "win-x64", "1.2.3")
        link = zipfile.ZipInfo("app/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.archive(files, [(link, b"../../outside")]) as archive:
            with self.assertRaisesRegex(ValueError, "links"):
                installer.validate_portable(archive, "win-x64", "1.2.3")

    def test_windows_path_names_must_already_be_unambiguous(self):
        for name in ("app//module.pyd", "app/odd?.dll", 'app/odd".dll', "app/odd*.dll", "app/a|b.dll",
                     "app/a\n.dll", "app/a\t.dll"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    installer.safe_member(name)

    def test_preparation_rejects_non_native_binaries_and_only_cleans_its_own_tree(self):
        files, _ = self.fixture()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "portable.zip"
            with self.archive(files) as archive:
                archive_path.write_bytes(archive.fp.getvalue())
            target = root / "new-payload"
            with self.assertRaises(ValueError):
                installer.prepare_portable(archive_path, target, "win-x64", "1.2.3")
            self.assertFalse(target.exists(), "Failed PE inspection left a partial payload tree")
            target.mkdir()
            keep = target / "existing-user-file.txt"
            keep.write_bytes(b"never delete preexisting destinations")
            with self.assertRaisesRegex(ValueError, "new destination"):
                installer.prepare_portable(archive_path, target, "win-x64", "1.2.3")
            self.assertEqual(keep.read_bytes(), b"never delete preexisting destinations")

    def test_installed_population_rejects_stale_native_extensions(self):
        files, manifest = self.fixture()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, value in files.items():
                target = root / ("package-manifest.json" if name == "manifest.json" else name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(value)
            self.assertEqual(installer.installed_population(root, "win-x64"), manifest)
            stale = root / "app/engine/obsolete_architecture.pyd"
            stale.write_bytes(b"old native extension")
            with self.assertRaisesRegex(AssertionError, "stale, missing, or unlisted"):
                installer.installed_population(root, "win-x64")


if __name__ == "__main__":
    unittest.main()
