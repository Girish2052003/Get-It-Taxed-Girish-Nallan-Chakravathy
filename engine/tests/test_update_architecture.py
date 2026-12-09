"""Architecture separation is checked using signed, structurally valid PE fixtures.

No fixture in this module is a runnable application or a native execution claim.
"""
import base64
import hashlib
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed.architecture import PLATFORM_MARKER
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateError, UpdateManager, canonical, sha256_file
from engine.tests.update_fixtures import pe_header, release_payload, write_payload


class UpdateArchitectureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.settings = {**DEFAULTS, "updates": {"trusted_public_key": public, "manifest_url": "http://127.0.0.1/feed"}}

    def manager(self, platform="win-x64", **kwargs):
        root = self.root / platform
        write_payload(root, platform, content=b"installed")
        (root / "GetItTaxed.Launcher.exe").write_bytes(b"test never executes this launcher")
        return UpdateManager(self.root / "data", self.settings, install_root=root, **kwargs)

    def envelope(self, payload):
        return {"release": payload, "signature": base64.b64encode(self.key.sign(canonical(payload))).decode()}

    def release(self, platform=None, version="9.0.0", sha="a" * 64):
        value = {"version": version, "download_url": "http://127.0.0.1/package", "sha256": sha, "release_notes": "test"}
        if platform is not None:
            value["platform"] = platform
        return value

    def feed(self):
        value = self.envelope(self.release())
        value["releases"] = {p: self.envelope(self.release(p)) for p in ("win-x64", "win-arm64", "win-x86")}
        return value

    def serve(self, data, package=None):
        def responder(request):
            return httpx.Response(200, json=data) if request.url.path == "/feed" else httpx.Response(200, content=package)
        client = httpx.Client(transport=httpx.MockTransport(responder))
        self.addCleanup(client.close)
        return patch("getittaxed.updates.httpx.Client", return_value=client)

    def package(self, platform, *, overrides=None, marker=True, version="9.0.0"):
        payload = release_payload(platform, marker=marker)
        payload.update(overrides or {})
        manifest = {"version": version, "platform": platform,
                    "files": {name: hashlib.sha256(value).hexdigest() for name, value in payload.items()}}
        target = self.root / (platform + ".gitu")
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", base64.b64encode(self.key.sign(canonical(manifest))))
            for name, value in payload.items():
                archive.writestr(name, value)
        return target

    def test_extended_feed_selects_installed_payload_and_verifies_each_signature(self):
        feed = self.feed()
        for platform in ("win-x64", "win-arm64", "win-x86"):
            manager = self.manager(platform)
            with self.serve(feed):
                result = manager.check()
            self.assertTrue(result["available"])
            self.assertEqual(result["platform"], platform)
        feed["releases"]["win-arm64"]["release"]["download_url"] = "http://127.0.0.1/changed"
        with self.serve(feed), self.assertRaisesRegex(UpdateError, "signature"):
            self.manager("win-arm64").check()

    def test_arm_cannot_fallback_to_legacy_or_use_a_signature_for_the_other_platform(self):
        manager = self.manager("win-arm64", inspection_platform="win-x64")
        with self.serve(self.envelope(self.release())), self.assertRaisesRegex(UpdateError, "No signed update"):
            manager.check()
        feed = self.feed()
        feed["releases"]["win-arm64"] = feed["releases"]["win-x64"]
        with self.serve(feed), self.assertRaisesRegex(UpdateError, "installed platform"):
            manager.check()

    def test_x64_legacy_feed_and_markerless_package_remain_compatible(self):
        manager = self.manager()
        (manager.install_root / "app" / PLATFORM_MARKER).unlink()
        with self.serve(self.envelope(self.release())):
            self.assertEqual(manager.check()["platform"], "win-x64")
        self.assertTrue(manager.inspect(self.package("win-x64", marker=False))["verified"])

    def test_x86_signed_updates_keep_the_installed_architecture_and_reject_x64_relabelling(self):
        manager = self.manager("win-x86")
        self.assertTrue(manager.inspect(self.package("win-x86"))["verified"])
        with self.serve(self.envelope(self.release())), self.assertRaisesRegex(UpdateError, "No signed update"):
            manager.check()
        for override in ({"app/engine/python.exe": pe_header("x64")},
                         {"app/" + PLATFORM_MARKER: b"win-x64\n"}):
            with self.subTest(override=list(override)), self.assertRaises(UpdateError):
                manager.inspect(self.package("win-x86", overrides=override))
        manager.install(self.package("win-x86"))
        journal = manager.install_root / "update-transaction.json"
        self.assertEqual(json.loads(journal.read_text())["platform"], "win-x86")

    def test_signed_manifest_cannot_relabel_native_components_or_marker(self):
        manager = self.manager("win-arm64")
        for overrides in ({"app/engine/python.exe": pe_header("x64")},
                          {"app/" + PLATFORM_MARKER: b"win-x64\n"}):
            with self.subTest(overrides=list(overrides)), self.assertRaisesRegex(UpdateError, "component|marker"):
                manager.inspect(self.package("win-arm64", overrides=overrides))

    def test_publisher_inspection_override_never_authorizes_cross_architecture_install(self):
        manager = self.manager("win-x64", inspection_platform="win-arm64")
        package = self.package("win-arm64")
        self.assertTrue(manager.inspect(package)["verified"])
        before = sha256_file(manager.install_root / "app/GetItTaxed.Desktop.exe")
        with self.assertRaisesRegex(UpdateError, "cannot change"):
            manager.install(package)
        self.assertEqual(sha256_file(manager.install_root / "app/GetItTaxed.Desktop.exe"), before)
        self.assertFalse((manager.install_root / "update-transaction.json").exists())
        self.assertFalse((manager.install_root / ".update-staging").exists())

    def test_arm_baseline_and_transaction_pin_the_architecture_and_reject_foreign_rollback(self):
        manager = self.manager("win-arm64")
        manager._current_receipt(manager.install_root)
        baseline = json.loads((manager.install_root / "app/installed-release.json").read_text())
        self.assertEqual(baseline["platform"], "win-arm64")
        manager.install(self.package("win-arm64"))
        journal = manager.install_root / "update-transaction.json"
        self.assertEqual(json.loads(journal.read_text())["platform"], "win-arm64")
        journal.unlink()
        temporary = self.root / "other-version"
        payload = write_payload(temporary, "win-x64")
        previous = manager.install_root / "rollback"
        shutil.move(temporary / "app", previous)
        atomic_json(previous / "installed-release.json", {"version": "0.2.0", "platform": "win-x64",
                    "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()}})
        with self.assertRaisesRegex(UpdateError, "cannot change"):
            manager.rollback()
        self.assertFalse(journal.exists())

    def test_download_checks_signed_version_against_actual_package_before_retaining_it(self):
        manager = self.manager("win-arm64")
        package = self.package("win-arm64")
        feed = self.feed()
        feed["releases"]["win-arm64"] = self.envelope(self.release("win-arm64", version="9.0.1", sha=sha256_file(package)))
        # A fresh client is needed for each separate HTTP operation.
        factory = httpx.Client
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=feed) if request.url.path == "/feed" else httpx.Response(200, content=package.read_bytes())))
        with patch("getittaxed.updates.httpx.Client", side_effect=client), self.assertRaisesRegex(UpdateError, "version or platform"):
            manager.download()
        self.assertEqual(list((manager.data_dir / "updates").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
