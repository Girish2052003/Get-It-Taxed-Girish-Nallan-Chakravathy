"""Optional packs are explicit, bounded, recoverable and useful offline."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from getittaxed import __version__
from getittaxed.config import atomic_json
from getittaxed.intelligence.provisioning import MLProvisioner, ProvisionCancelled
from getittaxed.intelligence.service import IntelligenceService
from getittaxed.intelligence.library_packs import runtime_identity
from engine.tests.test_ml_library_packs import archive


class MLProvisioningTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = IntelligenceService(self.root / "app")
        self.addCleanup(self.service.close)
        self.manager = MLProvisioner(self.service, lambda: {"network_mode": "offline"})
        self.addCleanup(self.manager.close)

    def settle(self, manager=None):
        manager = manager or self.manager
        manager.thread.join(10)
        self.assertFalse(manager.busy)
        return manager.status()["job"]

    def test_offline_import_discovery_remove_and_no_silent_download(self):
        suggestions = self.manager.recommendations()
        self.assertTrue(suggestions["groups"])
        self.assertEqual(0, suggestions["downloads_started"])
        self.assertFalse(suggestions["network_used"])
        path = self.root / "synthetic.gitml"
        fingerprint = archive(path, {"synthetic_probe.py": b"VALUE=42\n"})
        with self.assertRaisesRegex(ValueError, "Explicitly"):
            self.manager.start("import", {"path": str(path)})
        with self.assertRaisesRegex(ValueError, "Online"):
            self.manager.start("download", {"url": "https://example.com/pack", "sha256": fingerprint, "consent": True})
        self.manager.start("import", {"path": str(path), "sha256": fingerprint, "consent": True})
        job = self.settle()
        self.assertEqual("completed", job["state"], job)
        self.assertEqual(1, len(self.manager.status()["packs"]))
        self.manager.start("remove", {"pack_id": job["result"]["id"], "consent": True})
        self.assertEqual("completed", self.settle()["state"])
        self.assertEqual([], self.manager.status()["packs"])

    def test_bad_pack_and_cancelled_import_are_not_success(self):
        path = self.root / "bad.gitml"
        archive(path, {"synthetic_probe.py": b"VALUE=42\n"})
        self.manager.start("import", {"path": str(path), "sha256": "0" * 64, "consent": True})
        self.assertEqual("failed", self.settle()["state"])
        self.assertEqual([], self.manager.status()["packs"])
        entered, release = threading.Event(), threading.Event()
        original = self.service.library_packs.import_pack
        def delayed(*args, **kwargs):
            entered.set()
            release.wait(5)
            return original(*args, **kwargs)
        with patch.object(self.service.library_packs, "import_pack", delayed):
            self.manager.start("import", {"path": str(path), "consent": True})
            self.assertTrue(entered.wait(5))
            self.manager.cancel()
            release.set()
            self.assertEqual("cancelled", self.settle()["state"])
        self.assertEqual([], self.manager.status()["packs"])

    def test_restart_recovers_running_as_interrupted(self):
        atomic_json(self.manager.path, {"version": 1, "sources": [], "job": {"id": "previous", "state": "running"}})
        restarted = MLProvisioner(self.service, lambda: {"network_mode": "offline"})
        try:
            self.assertEqual("interrupted", restarted.status()["job"]["state"])
        finally:
            restarted.close()

    def test_model_asset_hashes_are_pinned_without_importing_code(self):
        path = self.root / "model"
        path.mkdir()
        (path / "model.safetensors").write_bytes(b"synthetic weights for hash admission only")
        (path / "config.json").write_text("{}")
        self.manager.start("asset", {"algorithm_id": "sentence_transformer", "path": str(path), "consent": True})
        job = self.settle()
        self.assertEqual("completed", job["state"], job)
        asset = self.service.config()["local_assets"]["sentence_transformer"]
        self.assertEqual(2, len(asset["files"]))
        from getittaxed.intelligence.algorithms.optional import local_asset
        local_asset({"local_asset": asset})
        (path / "config.json").write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, "hash"):
            local_asset({"local_asset": asset})

    def test_configured_download_requires_real_registry_and_platform(self):
        with self.assertRaises(ValueError):
            self.manager.configure([{"id": "x", "title": "x", "url": "https://example.com/x", "sha256": "a" * 64,
                "platform": "linux-x64", "algorithms": ["not_registered"]}])
        with self.assertRaises(ValueError):
            self.manager._url("https://user:password@example.com/x")
        manager = MLProvisioner(self.service, lambda: {"network_mode": "offline"}, active_audit=lambda: True)
        try:
            with self.assertRaisesRegex(ValueError, "active audit"):
                manager.start("import", {"path": "anything", "consent": True})
        finally:
            manager.close()

    def test_published_discovery_is_explicit_platform_bound_and_does_not_download_code(self):
        runtime = runtime_identity()
        source = {"id": "synthetic", "title": "Synthetic discovery only", "url": "https://example.com/pack.gitml",
                  "sha256": "a" * 64, "bytes": 1234, "algorithms": ["lightgbm"], **runtime, "distributions": []}
        catalogue = {"schema": 1, "kind": "get-it-taxed-optional-ml-catalogue", "application_version": __version__,
                     "packs": [source, {**source, "id": "foreign", "platform": "win-x86" if runtime["platform"] != "win-x86" else "linux-x64"}]}
        calls = []
        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(200, json=catalogue)
        client = httpx.Client
        manager = MLProvisioner(self.service, lambda: {"network_mode": "online"})
        try:
            with patch("getittaxed.intelligence.provisioning.httpx.Client", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw)):
                with self.assertRaisesRegex(ValueError, "Explicitly"):
                    manager.start("discover", {})
                self.assertEqual([], calls)
                manager.start("discover", {"url": "https://example.com/catalogue", "consent": True})
                job = self.settle(manager)
                self.assertEqual("completed", job["state"], job)
                self.assertEqual(1, job["result"]["compatible_packs"])
                self.assertEqual(0, job["result"]["packages_downloaded"])
                self.assertEqual(["synthetic"], [s["id"] for s in manager.status()["sources"]])
                self.assertEqual(["https://example.com/catalogue"], calls)
                catalogue["application_version"] = "0.0.0"
                manager.start("discover", {"url": "https://example.com/catalogue", "consent": True})
                self.assertEqual("failed", self.settle(manager)["state"])
                self.assertEqual(["synthetic"], [s["id"] for s in manager.status()["sources"]])
                self.assertEqual([], manager.status()["packs"])
        finally:
            manager.close()


if __name__ == "__main__":
    unittest.main()
