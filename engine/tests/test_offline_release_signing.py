"""Private temporary test key and inert synthetic PE headers. No live release access."""
import base64
import hashlib
import json
from functools import partial
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from engine.tests import test_acceptance_alia_receipt as fixture
from engine.tests.test_windows_runtime_packaging import pe_fixture
from engine.tests.update_fixtures import release_payload

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import acceptance_artifacts
from plugin_assets import PLUGIN_FILES
from verify_alia_installation import engine_sources
from combine_update_feeds import portable_asset, verify_combined
import prepare_signed_release as offline
from stamp_acceptance_version import stamp
from verify_installer_architecture import webview_files
from windows_runtime import MACHINES


class OfflineReleaseSigning(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.release = self.directory / "release"
        self.acceptance = self.directory / "acceptance"
        self.key = self.directory / "testing-only.pem"
        self.release.mkdir()
        private = Ed25519PrivateKey.generate()
        self.key.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
        self.public = base64.b64encode(private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
        self.repo = self.directory / "source"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        bodies = {
            **{name: "synthetic plugin template\n" for name in PLUGIN_FILES},
            "engine/getittaxed/__init__.py": '__version__ = "0.9.3"\n',
            "engine/getittaxed/__main__.py": "# synthetic\n",
            "engine/getittaxed/service.py": "# synthetic\n",
            "engine/getittaxed/release-public-key.txt": self.public,
            "scripts/verify_alia_installation.py": "# synthetic\n",
            "desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj": "<Version>0.9.3</Version>",
            "desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj": "<Version>0.9.3</Version>",
            "packaging/installer.iss": '#define AppVersion "0.9.3"',
            "publisher/v0.5.0/feed.json": "{}",
            "updates/stable.json": "{}",
            "updates/stable-v2.json": '{"version":"0.9.0"}',
            "updates/stable-v3.json": '{"version":"0.9.2"}',
            "publisher/v0.9.2/acceptance-v0.9.3/x64/feed.json": '{"historical_trial":true}',
            "publisher/current.json": '{"version":"0.9.2"}',
        }
        for name, value in bodies.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value.encode())
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Synthetic input")
        self.source = self.git("rev-parse","HEAD")
        (self.release / "BUILD-RECEIPT.txt").write_text(
            f"Source commit: {self.source}\nVersion: 0.9.3\nBuild and acceptance workflow: https://github.com/Test/Fixture/actions/runs/10\n")
        targets = ("win-x64", "win-arm64")
        with (self.release / "SHA256SUMS.txt").open("w") as checks:
            for platform in targets:
                path = self.portable(self.release, "0.9.3", platform)
                checks.write(offline.sha256(path) + "  " + path.name + "\n")
        stamp_path = self.directory / "stamp.json"
        stamp(self.repo, self.source, "0.9.3", "0.9.4", stamp_path)
        for platform in targets:
            folder = self.acceptance / ("Trust-acceptance-" + platform)
            folder.mkdir(parents=True)
            archive = self.portable(folder, "0.9.4", platform)
            engine = acceptance_artifacts.verify_engine_population(archive, self.repo, self.source, "0.9.3")
            source = acceptance_artifacts.installed_alia_source(self.repo, self.source, engine)
            fixture.AcceptanceInstalledAlia().native_receipts(folder, source, platform, "0.9.4")
            acceptance_artifacts.finalize(folder, self.repo, stamp_path, platform)
        self.git("restore", ".")
        root = patch.object(offline, "ROOT", self.repo)
        version = patch.object(offline, "__version__", "0.9.3")
        # The fixture upgrades a synthetic 0.9.2 client. Keep the real
        # version comparison while isolating it from the live release history.
        history = patch.object(offline, "require_newer_release",
                               partial(offline.require_newer_release, previous_versions=("0.9.2",)))
        for p in (root, version, history):
            p.start()
            self.addCleanup(p.stop)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def portable(self, folder, version, platform):
        data = release_payload(platform)
        data.update({name: b"synthetic SDK fixture" for name in webview_files(platform)})
        data.update({"app/" + name: (self.repo / name).read_bytes() for name in PLUGIN_FILES})
        native = pe_fixture(MACHINES[platform[4:]])
        for name in list(data):
            if name.endswith((".dll", ".exe")):
                data[name] = native
            if name.endswith(".py"):
                data[name] = (self.repo / name[4:]).read_bytes()
        data["app/engine/getittaxed/release-public-key.txt"] = self.public.encode()
        for lib in ("app/coreclr.dll", "app/clrjit.dll", "app/hostfxr.dll", "app/engine/python3.dll",
                    "app/engine/msvcp140.dll", "app/engine/vcruntime140.dll",
                    "app/engine/Lib/site-packages/_cffi_backend.pyd", "app/engine/Lib/site-packages/lxml/etree.pyd",
                    "app/engine/Lib/site-packages/cryptography/hazmat/bindings/_rust.pyd",
                    "app/engine/Lib/site-packages/_duckdb.pyd"):
            data[lib] = native
        manifest = {"version": version, "platform": platform, "min_engine_version": "0.9.0",
                    "files": {name: hashlib.sha256(value).hexdigest() for name,value in data.items()}}
        path = folder / portable_asset(version, platform)
        with zipfile.ZipFile(path, "w") as archive:
            for name, value in data.items():
                archive.writestr(name, value)
            archive.writestr("GetItTaxed.Launcher.exe",native)
            archive.writestr("manifest.json",json.dumps(manifest))
        return path

    def prepare(self):
        return offline.prepare(self.release, self.acceptance, 15, self.key, "Test/Fixture")

    def test_plugin_bytes_are_pinned_to_git_for_production_and_acceptance(self):
        for stamped in (False, True):
            folder = self.acceptance / "Trust-acceptance-win-x64" if stamped else self.release
            package = folder / portable_asset("0.9.4" if stamped else "0.9.3", "win-x64")
            def verify(path):
                return acceptance_artifacts.verify_engine_population(
                    path, self.repo, self.source, "0.9.3", stamped=stamped)
            identity = verify(package)
            installed = engine_sources(self.repo / "engine/getittaxed")
            with zipfile.ZipFile(package) as archive:
                payload = {name: archive.read(name) for name in archive.namelist()}
            for name in PLUGIN_FILES:
                self.assertEqual(identity[name], installed[name])
                with self.subTest(stamped=stamped, name=name):
                    changed = self.directory / "changed.zip"
                    with zipfile.ZipFile(changed, "w") as archive:
                        for item, body in payload.items():
                            if item == "app/" + name:
                                body = body.replace(b"\n", b"\r\n")
                            archive.writestr(item, body)
                    with self.assertRaisesRegex(ValueError, "Plugin bytes"):
                        verify(changed)

    def test_reconstruct_four_packages_without_touching_live_feed_or_publishing_key(self):
        result = self.prepare()
        self.assertFalse(result["published"])
        self.assertEqual(result["source_commit"], self.source)
        staged = self.repo / "publisher/v0.9.3"
        self.assertEqual(verify_combined(staged, self.public)["platforms"], ["win-arm64", "win-x64"])
        self.assertEqual(len(list(staged.rglob("signature.ed25519"))), 4)
        self.assertEqual(json.loads((self.repo / "publisher/current.json").read_bytes()), {"version":"0.9.3"})
        self.assertEqual((self.repo / "updates/stable-v2.json").read_text(), '{"version":"0.9.0"}')
        self.assertEqual((self.repo / "updates/stable-v3.json").read_text(), '{"version":"0.9.2"}')
        archived = self.repo / "publisher/v0.9.2/acceptance-v0.9.3/x64/feed.json"
        self.assertEqual(archived.read_text(), '{"historical_trial":true}')
        self.assertEqual(len(list((staged / "acceptance-v0.9.4").rglob("signature.ed25519"))), 2)
        self.assertFalse(list(self.repo.rglob("*.gitu")))
        self.assertFalse(any(b"PRIVATE KEY" in p.read_bytes() for p in staged.rglob("*") if p.is_file()))

    def test_changed_release_bytes_and_altered_acceptance_are_rejected(self):
        original = self.release / portable_asset("0.9.3","win-x64")
        payload = original.read_bytes()
        original.write_bytes(payload+b"changed")
        with self.assertRaisesRegex(ValueError, "verified build receipt"):
            self.prepare()
        original.write_bytes(payload)
        proof = self.acceptance / "Trust-acceptance-win-arm64/update-validation.json"
        proof.write_text('{"passed":false}')
        with self.assertRaisesRegex(ValueError, "update/recovery"):
            self.prepare()
        self.assertFalse((self.repo / "publisher/v0.9.3").exists())
        self.assertEqual(json.loads((self.repo / "publisher/current.json").read_bytes()), {"version":"0.9.2"})
