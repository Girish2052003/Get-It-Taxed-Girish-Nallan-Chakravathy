"""Shutdown releases learned-model handles without relying on a live database."""
from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence.algorithms import optional


class ObservedAssetGuard:
    def __init__(self):
        self.closed = False
        self.close_count = 0

    def unchanged(self):
        return not self.closed

    def close(self):
        self.closed = True
        self.close_count += 1


class IntelligenceShutdownTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.addCleanup(optional.discard_local_asset_cache, under=self.root)

    def admitted_asset(self, name):
        root = self.root / name
        root.mkdir()
        payload = b"synthetic model data"
        (root / "weights.safetensors").write_bytes(payload)
        asset = {"path": str(root), "files": {
            "weights.safetensors": hashlib.sha256(payload).hexdigest()}}
        guard = ObservedAssetGuard()
        with patch.object(optional, "current_change_guard", return_value=(guard, False)):
            optional.local_asset({"local_asset": asset})
        return asset, guard

    def test_shutdown_after_data_removal_neither_opens_nor_recreates_store(self):
        with tempfile.TemporaryDirectory() as data:
            service = IntelligenceService(data)
        with patch.object(service.store, "db", side_effect=AssertionError("Shutdown reopened the database")):
            service.close()
            service.close()
        self.assertFalse(Path(data).exists())
        self.assertFalse(service.background.running)
        self.assertIsNone(service.executor.process)

    def test_unavailable_store_still_releases_previously_configured_external_assets(self):
        service = IntelligenceService(self.root / "owner")
        asset, owned = self.admitted_asset("owned-model")
        _, unrelated = self.admitted_asset("another-service-model")
        # Provisioning can configure the store directly. A later removal must
        # not make its outstanding native handle invisible to shutdown.
        service.store.configure({"local_assets": {"sentence_transformer": asset}})
        service.store.configure({"local_assets": {}})
        with patch.object(service.store, "db", side_effect=sqlite3.OperationalError("store unavailable")):
            service.close()
            service.close()
        self.assertTrue(owned.closed)
        self.assertEqual(owned.close_count, 1)
        self.assertFalse(unrelated.closed)
        self.assertFalse(any(key[0] == asset["path"] for key in optional._ASSET_CACHE))

    def test_normal_config_errors_remain_visible_while_cleanup_is_database_independent(self):
        service = IntelligenceService(self.root / "owner")
        service.store.configure({"behavior_enabled": False})
        with patch.object(service.store, "db", side_effect=sqlite3.OperationalError("store unavailable")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "store unavailable"):
                service.config()
            service.close()

    def test_cleanup_releases_asset_handles_even_if_background_shutdown_fails(self):
        service = IntelligenceService(self.root / "owner")
        asset, owned = self.admitted_asset("owned-model")
        service.store.configure({"local_assets": {"sentence_transformer": asset}})
        with patch.object(service.background, "close", side_effect=RuntimeError("background shutdown failed")):
            with self.assertRaisesRegex(RuntimeError, "background shutdown failed"):
                service.close()
        self.assertTrue(owned.closed)
        service.close()


if __name__ == "__main__":
    unittest.main()
