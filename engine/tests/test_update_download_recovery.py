"""Exercise byte-stream interruptions against signed packages, without executing fixtures."""
import base64
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed.config import DEFAULTS
from getittaxed.updates import UpdateError, UpdateManager, canonical, sha256_file
from engine.tests.update_fixtures import release_payload, write_payload


class Interrupted(httpx.SyncByteStream):
    def __init__(self, data):
        self.data = data

    def __iter__(self):
        yield self.data
        raise httpx.ReadError("controlled interruption")


class UpdateDownloadRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = Ed25519PrivateKey.generate()
        public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.settings = {**DEFAULTS, "updates": {"trusted_public_key": public, "manifest_url": "http://127.0.0.1/feed"}}
        payload = release_payload()
        manifest = {"version": "9.0.0", "platform": "win-x64", "files": {name: hashlib.sha256(value).hexdigest() for name, value in payload.items()}}
        package = self.root / "source.gitu"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", base64.b64encode(self.key.sign(canonical(manifest))))
            for name, value in payload.items():
                archive.writestr(name, value)
        self.package = package.read_bytes()
        release = {"version": "9.0.0", "platform": "win-x64", "sha256": sha256_file(package), "download_url": "http://127.0.0.1/file"}
        envelope = {"release": release, "signature": base64.b64encode(self.key.sign(canonical(release))).decode()}
        self.feed = {"releases": {"win-x64": envelope}}
        write_payload(self.root / "install")
        self.manager = UpdateManager(self.root / "data", self.settings, install_root=self.root / "install")
        self.before = sha256_file(self.root / "install/app/GetItTaxed.Desktop.exe")
        self.calls = []

    def transport(self, asset):
        factory = httpx.Client
        def handler(request):
            if request.url.path == "/feed":
                return httpx.Response(200, json=self.feed)
            self.calls.append(request)
            return asset(request)
        return patch("getittaxed.updates.httpx.Client", side_effect=lambda **kwargs: factory(transport=httpx.MockTransport(handler), **kwargs))

    def partial_response(self, request):
        offset = int(request.headers["Range"].removeprefix("bytes=").removesuffix("-"))
        return httpx.Response(206, headers={"ETag": '"same"', "Content-Range": f"bytes {offset}-{len(self.package)-1}/{len(self.package)}"}, content=self.package[offset:])

    def unchanged(self):
        self.assertEqual(sha256_file(self.root / "install/app/GetItTaxed.Desktop.exe"), self.before)
        self.assertFalse((self.root / "install/update-transaction.json").exists())

    def test_interrupted_transfer_resumes_exact_offset_and_authenticates_complete_bytes(self):
        events = []
        self.manager.progress = events.append
        def asset(request):
            if len(self.calls) == 1:
                return httpx.Response(200, headers={"ETag": '"same"'}, stream=Interrupted(self.package[:143]))
            self.assertEqual(request.headers["Range"], "bytes=143-")
            self.assertEqual(request.headers["If-Range"], '"same"')
            return self.partial_response(request)
        with self.transport(asset):
            result = self.manager.download()
        self.assertEqual(Path(result["package_path"]).read_bytes(), self.package)
        self.assertEqual(len(self.calls), 2)
        messages = [event["data"] for event in events if event["event"] == "updates.progress"]
        self.assertTrue(any(item["indeterminate"] and "Total size unavailable" in item["message"]
                            for item in messages))
        self.assertTrue(any(not item["indeterminate"] and f"143 of {len(self.package):,} bytes" in item["message"]
                            for item in messages))
        self.assertTrue(any(item["stage"] == "verify" for item in messages))
        self.assertEqual(len(list((self.root / "data/updates").iterdir())), 1)
        self.unchanged()

    def test_retry_after_restart_keeps_partial_only_for_the_same_signed_commitment(self):
        def asset(request):
            if len(self.calls) == 1:
                return httpx.Response(200, headers={"ETag": '"same"'}, stream=Interrupted(self.package[:85]))
            raise httpx.ConnectError("controlled offline interval")
        with self.transport(asset), self.assertRaisesRegex(UpdateError, "retained for Retry"):
            self.manager.download()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(next((self.root / "data/updates").glob("*.part")).read_bytes(), self.package[:85])
        restarted = UpdateManager(self.manager.data_dir, self.settings, install_root=self.manager.install_root)
        with self.transport(self.partial_response):
            result = restarted.download()
        self.assertEqual(self.calls[-1].headers["Range"], "bytes=85-")
        self.assertEqual(Path(result["package_path"]).read_bytes(), self.package)
        self.unchanged()

    def test_server_without_range_support_restarts_without_concatenating_full_response(self):
        def asset(request):
            if len(self.calls) == 1:
                return httpx.Response(200, stream=Interrupted(self.package[:35]))
            self.assertEqual(request.headers["Range"], "bytes=35-")
            return httpx.Response(200, content=self.package)
        with self.transport(asset):
            result = self.manager.download()
        self.assertEqual(Path(result["package_path"]).read_bytes(), self.package)
        self.unchanged()

    def test_wrong_content_range_is_rejected_and_no_partial_is_reused(self):
        def asset(request):
            if len(self.calls) == 1:
                return httpx.Response(200, stream=Interrupted(self.package[:35]))
            return httpx.Response(206, headers={"Content-Range": f"bytes 0-{len(self.package)-1}/{len(self.package)}"}, content=self.package)
        with self.transport(asset), self.assertRaisesRegex(UpdateError, "inconsistent partial"):
            self.manager.download()
        self.assertEqual(list((self.root / "data/updates").iterdir()), [])
        self.unchanged()

    def test_resumed_complete_file_still_requires_signed_hash(self):
        def asset(request):
            if len(self.calls) == 1:
                return httpx.Response(200, stream=Interrupted(b"bad" + self.package[3:35]))
            return self.partial_response(request)
        with self.transport(asset), self.assertRaisesRegex(UpdateError, "signed release hash"):
            self.manager.download()
        self.assertEqual(list((self.root / "data/updates").iterdir()), [])
        self.unchanged()


if __name__ == "__main__":
    unittest.main()
