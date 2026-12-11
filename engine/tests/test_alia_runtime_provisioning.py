"""Pinned catalogue permission and nonrefundable autonomous network budgets."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.alia.lifecycle import Coordination, OwnershipBusy, read_private_json
from getittaxed.intelligence.alia.policy import PolicyStore
from getittaxed.intelligence.alia.provisioning import AutonomousProvisioning, catalogue_snapshot
from getittaxed.intelligence.library_packs import runtime_identity
from getittaxed.intelligence.provisioning import MLProvisioner
from engine.tests.test_ml_library_packs import archive


AVAILABLE = {"cpu_percent": 2., "available_bytes": 8 * 1024**3, "on_ac": True,
             "battery_percent": None, "battery_present": False}


class AutonomousPacks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="alia-pack-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.service = IntelligenceService(self.root / "app")
        self.addCleanup(self.service.close)
        self.settings = {"network_mode": "online"}
        self.manager = MLProvisioner(self.service, lambda: self.settings)
        self.addCleanup(self.manager.close)
        self.policy = PolicyStore(self.service.store.data_dir)
        self.archive = self.root / "synthetic.gitml"
        fingerprint = archive(self.archive, {"synthetic_probe.py": b"VALUE=42\n"})
        self.payload = self.archive.read_bytes()
        self.source = {"id": "synthetic", "title": "Synthetic trusted pack", "url": "https://example.com/synthetic.gitml",
                       "sha256": fingerprint, "bytes": len(self.payload), "algorithms": ["lightgbm"], **runtime_identity()}
        self.manager.configure([self.source])
        self.automatic = AutonomousProvisioning(self.service, lambda: self.settings, self.policy, manager=self.manager)
        self.addCleanup(self.automatic.close)

    def authorize(self, **choices):
        self.policy.configure({"autonomous_provisioning": True, **choices}, consent=True,
            service=self.service, catalogue_sha256=catalogue_snapshot(self.service.store.data_dir)["sha256"])

    def network(self, response):
        client = httpx.Client
        return patch("getittaxed.intelligence.provisioning.httpx.Client",
            side_effect=lambda **kw: client(transport=httpx.MockTransport(response), **kw))

    def test_once_authorized_exact_pack_imports_through_existing_admission_and_is_not_repeated(self):
        self.authorize()
        calls = []
        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(200, content=self.payload)
        with self.network(respond):
            first = self.automatic.tick(resources=AVAILABLE)
            second = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(first["state"], "completed", first)
        self.assertEqual(first["reserved_bytes"], len(self.payload))
        self.assertEqual(second["downloads_started"], 0)
        self.assertEqual(calls, [self.source["url"]])
        self.assertEqual(len(self.service.library_packs.status()["packs"]), 1)
        budget = read_private_json(self.automatic.path)
        self.assertEqual(len(budget["operations"]), 1)
        self.assertEqual(budget["operations"][0]["state"], "completed")

    def test_current_privacy_catalogue_network_and_hardware_gates_prevent_downloads(self):
        with self.network(lambda request: self.fail("No network operation was authorized.")):
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["reason"], "permission_or_foreground")
            self.authorize()
            self.settings["network_mode"] = "offline"
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["reason"], "network_permission")
            self.settings["network_mode"] = "online"
            self.assertEqual(self.automatic.tick(resources={**AVAILABLE, "cpu_percent": 99})["reason"], "hardware_headroom")
            changed = {**self.source, "url": "https://example.com/changed.gitml"}
            self.manager.configure([changed])
            self.assertEqual(self.automatic.tick(resources=AVAILABLE)["reason"], "catalogue_not_authorized")
        self.assertEqual(self.service.library_packs.status()["packs"], [])

    def test_oversized_download_is_stopped_before_admission_and_consumes_reserved_budget(self):
        self.source["bytes"] = len(self.payload) - 1
        self.manager.configure([self.source])
        self.authorize()
        with self.network(lambda request: httpx.Response(200, content=self.payload)):
            result = self.automatic.tick(resources=AVAILABLE)
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(self.service.library_packs.status()["packs"], [])
        operations = read_private_json(self.automatic.path)["operations"]
        self.assertEqual(operations[0]["bytes"], len(self.payload) - 1)
        self.assertEqual(operations[0]["attempt"], 1)
        with self.network(lambda request: self.fail("The durable retry wait must survive a new manager.")):
            restarted = AutonomousProvisioning(self.service, lambda: self.settings, self.policy)
            try:
                self.assertEqual(restarted.tick(resources=AVAILABLE)["downloads_started"], 0)
            finally:
                restarted.close()

    def test_foreground_lease_is_held_until_async_manual_pack_admission_finishes(self):
        coordination = Coordination(self.service.store.data_dir)
        manager = MLProvisioner(self.service, lambda: self.settings,
                                ownership_factory=lambda: coordination.foreground("maintenance"))
        self.addCleanup(manager.close)
        entered, finish = threading.Event(), threading.Event()
        original = self.service.library_packs.import_pack
        def delayed(*args, **kwargs):
            entered.set()
            finish.wait(5)
            return original(*args, **kwargs)
        with patch.object(self.service.library_packs, "import_pack", side_effect=delayed):
            manager.start("import", {"path": str(self.archive), "consent": True})
            self.assertTrue(entered.wait(3))
            with self.assertRaises(OwnershipBusy):
                coordination.foreground("audit")
            # A second desktop reading status must not mark the live job as an
            # interrupted operation or lose the currently selected catalogue.
            observer = MLProvisioner(self.service, lambda: self.settings,
                                     ownership_factory=lambda: coordination.foreground("maintenance"))
            try:
                self.assertEqual(observer.status()["job"]["state"], "running")
            finally:
                observer.close()
            finish.set()
            manager.thread.join(5)
        self.assertEqual(manager.status()["job"]["state"], "completed")
        with coordination.foreground("audit"):
            pass

    def test_invalid_manual_operation_releases_its_foreground_reservation(self):
        coordination = Coordination(self.service.store.data_dir)
        manager = MLProvisioner(self.service, lambda: self.settings,
                                ownership_factory=lambda: coordination.foreground("maintenance"))
        self.addCleanup(manager.close)
        with self.assertRaises(ValueError):
            manager.start("install", {"source_id": "missing", "consent": True})
        self.assertFalse(coordination.foreground_pending())
        with coordination.foreground("audit"):
            pass

    def test_desktop_cancels_remote_owned_job_without_cancelling_a_later_job(self):
        coordination = Coordination(self.service.store.data_dir)
        manager = MLProvisioner(self.service, lambda: self.settings,
                                ownership_factory=lambda: coordination.foreground("maintenance"))
        observer = MLProvisioner(self.service, lambda: self.settings,
                                 ownership_factory=lambda: coordination.foreground("maintenance"))
        self.addCleanup(manager.close)
        self.addCleanup(observer.close)
        entered, finish = threading.Event(), threading.Event()
        original = self.service.library_packs.import_pack
        def delayed(*args, **kwargs):
            entered.set()
            finish.wait(5)
            return original(*args, **kwargs)
        with patch.object(self.service.library_packs, "import_pack", side_effect=delayed):
            manager.start("import", {"path": str(self.archive), "consent": True})
            self.assertTrue(entered.wait(3))
            self.assertTrue(observer.status()["busy"])
            observer.cancel()
            self.assertFalse(manager.cancelled.is_set())
            finish.set()
            manager.thread.join(5)
        self.assertEqual(manager.status()["job"]["state"], "cancelled")
        manager.start("import", {"path": str(self.archive), "consent": True})
        manager.thread.join(5)
        self.assertEqual(manager.status()["job"]["state"], "completed")

    def test_explicit_asset_provenance_is_retained_and_never_inferred(self):
        model = self.root / "model"
        model.mkdir()
        (model / "model.safetensors").write_bytes(b"synthetic fingerprint-only weights")
        (model / "config.json").write_text("{}")
        self.manager.dispatch("intelligence.provisioning.asset", {"algorithm_id": "sentence_transformer",
            "path": str(model), "consent": True})
        self.manager.thread.join(5)
        self.assertEqual(self.manager.status()["job"]["state"], "completed")
        self.assertNotIn("provenance", self.service.config()["local_assets"]["sentence_transformer"])
        declared = {"source": "https://example.com/published-model", "licence": "Synthetic test licence"}
        self.manager.dispatch("intelligence.provisioning.asset", {"algorithm_id": "sentence_transformer",
            "path": str(model), "consent": True, "provenance": declared})
        self.manager.thread.join(5)
        asset = self.service.config()["local_assets"]["sentence_transformer"]
        self.assertEqual(asset["provenance"], {**declared, "authority": "user_declared"})
        self.assertTrue(asset["sha256"])
        self.manager.dispatch("intelligence.provisioning.asset", {"algorithm_id": "sentence_transformer",
            "path": str(model), "consent": True,
            "provenance": {**declared, "source": "https://example.com/model?token=private"}})
        self.manager.thread.join(5)
        self.assertEqual(self.manager.status()["job"]["state"], "failed")
        self.assertEqual(self.service.config()["local_assets"]["sentence_transformer"], asset)


if __name__ == "__main__":
    unittest.main()
