import base64
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed.config import ConfigurationError, DEFAULTS
from getittaxed.updates import REQUIRED_RELEASE_FILES, UpdateError, UpdateManager, canonical, sha256_file


class ReleaseUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.settings = {**DEFAULTS, "updates": {"trusted_public_key": public}}
        self.manager = UpdateManager(self.root / "data", self.settings, install_root=self.root / "installation")

    def package(self, *, omit=None, extras=None):
        payload = {name: ("synthetic " + name).encode() for name in REQUIRED_RELEASE_FILES if name != omit}
        payload.update(extras or {})
        manifest = {"version": "0.2.0", "platform": "win-x64", "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()}}
        path = self.root / "update.gitu"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", base64.b64encode(self.key.sign(canonical(manifest))))
            for name, data in payload.items():
                archive.writestr(name, data)
        return path

    def installed(self):
        root = self.manager.install_root
        root.mkdir()
        (root / "GetItTaxed.Launcher.exe").write_bytes(b"stable startup component")
        for name in REQUIRED_RELEASE_FILES:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"previous installed version")
        return root

    def test_signed_desktop_without_runtime_is_rejected(self):
        for required in sorted(REQUIRED_RELEASE_FILES):
            with self.subTest(required=required):
                with self.assertRaisesRegex(UpdateError, "missing required"):
                    self.manager.inspect(self.package(omit=required))
        self.assertTrue(self.manager.inspect(self.package())["verified"])

    def test_release_cannot_supply_local_receipt(self):
        with self.assertRaisesRegex(UpdateError, "created locally"):
            self.manager.inspect(self.package(extras={"app/installed-release.json": b"{}"}))

    def test_prepared_transaction_does_not_replace_app_and_records_rollback_manifest(self):
        root = self.installed()
        before = sha256_file(root / "app/GetItTaxed.Desktop.exe")
        result = self.manager.install(self.package())
        self.assertEqual(sha256_file(root / "app/GetItTaxed.Desktop.exe"), before)
        self.assertEqual(Path(result["activation_executable"]), root / "GetItTaxed.Launcher.exe")
        journal = json.loads((root / "update-transaction.json").read_text())
        self.assertEqual(journal["incoming"], ".update-staging/app")
        self.assertEqual(journal["state"], "prepared")
        self.assertEqual(journal["manifest_sha256"], sha256_file(root / ".update-staging/app/installed-release.json"))
        previous = json.loads((root / "app/installed-release.json").read_text())
        self.assertTrue(REQUIRED_RELEASE_FILES <= previous["files"].keys())
        with self.assertRaisesRegex(UpdateError, "already prepared"):
            self.manager.install(self.package())

    def test_changed_rollback_is_rejected_before_journal(self):
        root = self.installed()
        self.manager._current_receipt(root)
        (root / "app").rename(root / "rollback")
        (root / "rollback/engine/getittaxed/__main__.py").write_bytes(b"corrupt")
        with self.assertRaisesRegex(UpdateError, "differs"):
            self.manager.rollback()
        self.assertFalse((root / "update-transaction.json").exists())

    def test_initial_baseline_removes_caches_but_never_cleans_recorded_releases(self):
        root = self.installed()
        cache = root / "app/engine/getittaxed/__pycache__"
        cache.mkdir()
        (cache / "service.cpython-312.pyc").write_bytes(b"generated cache")
        self.manager._current_receipt(root)
        self.assertFalse(cache.exists())
        receipt = (root / "app/installed-release.json").read_bytes()
        self.assertNotIn(b"__pycache__", receipt)
        cache.mkdir()
        (cache / "service.cpython-312.pyc").write_bytes(b"unexpected after receipt")
        self.manager._current_receipt(root)
        self.assertTrue(cache.exists(), "Recorded releases must fail their exact-file gate instead of blessing changes")
        self.assertEqual((root / "app/installed-release.json").read_bytes(), receipt)

    def test_redirects_are_bounded_and_network_policy_is_reapplied(self):
        calls = []
        def responder(request):
            calls.append(str(request.url))
            if request.url.path == "/feed":
                return httpx.Response(302, headers={"Location": "/asset"})
            return httpx.Response(200, content=b"signed data")
        with httpx.Client(transport=httpx.MockTransport(responder), follow_redirects=False) as client:
            with self.manager._get(client, "http://127.0.0.1/feed") as response:
                self.assertEqual(response.read(), b"signed data")
        self.assertEqual(len(calls), 2)
        calls.clear()
        def remote(request):
            calls.append(str(request.url))
            return httpx.Response(302, headers={"Location": "https://example.com/asset"})
        with httpx.Client(transport=httpx.MockTransport(remote), follow_redirects=False) as client:
            with self.assertRaises(ConfigurationError):
                with self.manager._get(client, "http://127.0.0.1/feed"):
                    self.fail("An offline redirect reached a remote server")
        self.assertEqual(len(calls), 1)
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"Location": "/again"}))) as client:
            with self.assertRaisesRegex(UpdateError, "too many"):
                with self.manager._get(client, "http://127.0.0.1/feed"):
                    self.fail("A redirect loop was accepted")

    def test_https_redirect_does_not_downgrade(self):
        manager = UpdateManager(self.root, {**self.settings, "network_mode": "online"})
        calls = []
        def responder(request):
            calls.append(str(request.url))
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/asset"})
        with httpx.Client(transport=httpx.MockTransport(responder)) as client:
            with self.assertRaisesRegex(UpdateError, "downgrade"):
                with manager._get(client, "https://example.com/feed"):
                    self.fail("HTTPS was downgraded")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
