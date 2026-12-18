"""Portable integrity boundaries; native execution is tested by Windows CI."""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

MODULE = Path(__file__).resolve().parents[2] / "scripts/verify_installer_architecture.py"
SPEC = importlib.util.spec_from_file_location("installer_architecture_validation", MODULE)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)
from plugin_assets import PLUGIN_FILES


class InstallerPayloadIntegrityTests(unittest.TestCase):
    def test_shortcuts_group_the_window_and_keep_the_recovery_launcher(self):
        root = MODULE.parents[1]
        source = (root / "desktop/GetItTaxed.Desktop/TaskbarShortcut.cs").read_text(encoding="utf-8")
        identity = re.search(r'const string Identity = "([^"]+)"', source).group(1)
        installer_script = (root / "packaging/installer.iss").read_text(encoding="utf-8-sig")
        icons = installer_script.split("[Icons]", 1)[1].split("[Run]", 1)[0]
        links = [line for line in icons.splitlines() if line.startswith("Name: ")]
        for folder in ("group", "autodesktop"):
            matches = [line for line in links if line.startswith(f'Name: "{{{folder}}}\\Get It Taxed"')]
            self.assertEqual(len(matches), 1)
            self.assertIn(f'AppUserModelID: "{identity}"', matches[0])
            self.assertIn(r'Filename: "{app}\GetItTaxed.Launcher.exe"', matches[0])

    @unittest.skipUnless(importlib.util.find_spec("duckdb"), "Actual legacy DuckDB fixture requires the historical 64-bit backend")
    def test_x86_legacy_guard_requires_specific_rejection_and_unchanged_files(self):
        # This checks the native gate's actual legacy fixture and preservation
        # evidence, not execution of Inno Setup on this host. Windows CI performs
        # the installation attempt before feeding its files/log into this gate.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app, data = root / "app", root / "private"
            app.mkdir(); data.mkdir()
            program = app / "existing-reader.exe"
            program.write_bytes(b"retained native application")
            settings = data / "settings.json"
            settings.write_text('{"provider":"user-selected"}', encoding="utf-8")
            seeded = subprocess.run([sys.executable, "-B", "-c", installer.LEGACY_MIGRATION_SEED, str(data)],
                                    capture_output=True, text=True, timeout=30, check=True)
            legacy = json.loads(seeded.stdout.strip().splitlines()[-1])
            self.assertEqual(legacy["legacy_records_checked"], 1)
            self.assertEqual(Path(legacy["path"]).read_bytes()[8:12], b"DUCK")
            before_app, before_data = installer.retained_data_files(app), installer.retained_data_files(data)
            log = root / "installer.log"
            log.write_text("GetItTaxed x86 history preflight: Retained legacy audit indexes require the 64-bit historical source reader.", encoding="utf-8")
            proof = installer.verify_legacy_rejection(log, app, data, before_app, before_data, legacy)
            self.assertTrue(proof["migration_rejected"])
            self.assertFalse(proof["legacy_source_commitments_rewritten"])
            # An unrelated failed install is not acceptance of the migration
            # guard, nor is rejection after any existing state was changed.
            log.write_text("Unrelated install error", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "specific historical-reader"):
                installer.verify_legacy_rejection(log, app, data, before_app, before_data, legacy)
            log.write_text("Retained legacy audit indexes", encoding="utf-8")
            for path in (program, settings, Path(legacy["path"])):
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                with self.subTest(path=path.name), self.assertRaisesRegex(AssertionError, "changed existing"):
                    installer.verify_legacy_rejection(log, app, data, before_app, before_data, legacy)
                path.write_bytes(original)
            with self.assertRaisesRegex(AssertionError, "lacked observed records"):
                installer.verify_legacy_rejection(log, app, data, before_app, before_data,
                                                  {**legacy, "legacy_records_checked": 0})

    def test_x86_installer_selection_distinguishes_native_windows_and_wow64(self):
        self.assertEqual(installer.installation_execution("x86", "auto", "win-x86", True), "native")
        self.assertEqual(installer.installation_execution("x64", "x86", "win-x86", True), "wow64_compatibility")
        self.assertEqual(installer.installation_execution("x64", "auto", "win-x64", True), "native")
        self.assertEqual(installer.installation_execution("arm64", "x64", "win-x64", True), "emulated_compatibility")
        for case in (("x64", "auto", "win-x86", True), ("arm64", "x86", "win-x86", True),
                     ("x86", "x64", "win-x64", True), ("x64", "x86", "win-x86", False)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                installer.installation_execution(*case)

    def fixture(self, version="1.2.3", platform="win-x64"):
        # These deliberately are NOT executable PE binaries. Manifest tests
        # may inspect them; full preparation must reject them before packaging.
        files = {name: b"synthetic non-executable component" for name in installer.REQUIRED_FILES}
        if installer.windows64_only(version):
            files.update({"app/" + name: b"synthetic plugin template" for name in PLUGIN_FILES})
        if installer.version_components(version) >= (0, 9, 2):
            files.update({name: b"synthetic embedded control" for name in installer.webview_files(platform)})
        files["app/engine/getittaxed/__init__.py"] = f'__version__ = "{version}"\n'.encode("ascii")
        files["app/engine/getittaxed/release-platform.txt"] = (platform + "\n").encode("ascii")
        manifest = {"version": version, "platform": platform, "files": {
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

    def test_plugin_population_is_required_even_with_a_recomputed_manifest(self):
        files, manifest = self.fixture(version="0.8.3")
        with self.archive(files) as archive:
            installer.validate_portable(archive, "win-x64", "0.8.3")
        for missing in PLUGIN_FILES:
            files, manifest = self.fixture(version="0.9.0")
            files.pop("app/" + missing)
            manifest["files"].pop("app/" + missing)
            files["manifest.json"] = json.dumps(manifest).encode()
            with self.subTest(missing=missing), self.archive(files) as archive:
                with self.assertRaisesRegex(ValueError, "Plugin source"):
                    installer.validate_portable(archive, "win-x64", "0.9.0")

    def test_embedded_control_requires_current_loaders_and_notices_only_since_092(self):
        for platform in ("win-x64", "win-arm64"):
            for version in ("0.9.1", "0.9.2"):
                files, _ = self.fixture(version, platform)
                with self.archive(files) as archive:
                    installer.validate_portable(archive, platform, version)
            for name in installer.webview_files(platform):
                invalid = dict(files)
                del invalid[name]
                with self.subTest(platform=platform, missing=name), self.assertRaisesRegex(ValueError, "WebView2"):
                    installer.check_webview(invalid, platform, "0.9.2")
            for name in ("app/WebView2Loader.dll", "app/runtimes/win-x86/native/WebView2Loader.dll"):
                with self.subTest(platform=platform, bad=name), self.assertRaisesRegex(ValueError, "WebView2"):
                    installer.check_webview({**files, name: b"foreign loader"}, platform, "0.9.2")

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
            self.assertEqual(checked["manifest_sha256"], hashlib.sha256(files["manifest.json"]).hexdigest())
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

    def test_setup_and_installed_payload_bind_to_same_universal_assembly(self):
        # Historical universal installers contained all three architectures.
        files, manifest = self.fixture(version="0.8.3")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, value in files.items():
                target = root / ("package-manifest.json" if name == "manifest.json" else name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(value)
            setup = root / "test-setup.exe"
            setup.write_bytes(b"synthetic setup")
            path = root / "universal-build.json"
            payloads = [dict(platform=platform, version=manifest["version"], archive_sha256=str(index)*64,
                             application_files=len(manifest["files"]),
                             launcher_sha256=installer.sha256_file(root / "GetItTaxed.Launcher.exe"),
                             manifest_sha256=installer.sha256_file(root / "package-manifest.json"))
                        for index, platform in enumerate(installer.PLATFORMS)]
            receipt = dict(schema=1, assembly_status="compiled", x86_included=True, version=manifest["version"],
                           setup_sha256=installer.sha256_file(setup), payloads=payloads)
            path.write_text(json.dumps(receipt), encoding="utf-8-sig")
            assembly = installer.checked_windows_assembly(setup, x86_included=True)
            self.assertEqual(assembly["assembly_receipt_sha256"], installer.sha256_file(path))
            inputs = assembly["input_portable_commitments"]
            self.assertEqual(set(inputs), set(installer.PLATFORMS))
            installer.check_installed_payload(root, manifest, inputs["win-x64"])
            for name in ("package-manifest.json", "GetItTaxed.Launcher.exe"):
                target = root / name
                original = target.read_bytes()
                target.write_bytes(original + b" ")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    installer.check_installed_payload(root, manifest, inputs["win-x64"])
                target.write_bytes(original)
            for change in (dict(payloads=payloads[:-1]), dict(payloads=payloads+[payloads[0]]),
                           dict(setup_sha256="b"*64), dict(version="0.0.0"), dict(x86_included=1)):
                path.write_text(json.dumps({**receipt, **change}), encoding="utf-8")
                with self.subTest(change=change), self.assertRaises(ValueError):
                    installer.checked_windows_assembly(setup, x86_included=True)


if __name__ == "__main__":
    unittest.main()
