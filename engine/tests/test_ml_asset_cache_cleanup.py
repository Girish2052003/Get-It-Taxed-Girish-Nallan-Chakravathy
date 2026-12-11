"""Rejected model paths release their own original handles, never link targets."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engine.tests.test_ml_change_guards import ObservedChanges
from getittaxed.intelligence import file_changes
from getittaxed.intelligence.algorithms import optional


class AssetCacheCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.addCleanup(optional.discard_local_asset_cache, under=self.root)
        windows = SimpleNamespace(**vars(os))
        windows.name = "nt"
        self.windows = patch.object(optional, "os", windows)
        self.guards = patch.object(file_changes, "WindowsDirectoryChanges", ObservedChanges)
        self.windows.start()
        self.guards.start()
        self.addCleanup(self.windows.stop)
        self.addCleanup(self.guards.stop)

    def admit(self, relative):
        root = self.root / relative
        root.mkdir(parents=True)
        payload = b"synthetic model weights"
        (root / "weights.safetensors").write_bytes(payload)
        files = {"weights.safetensors": hashlib.sha256(payload).hexdigest()}
        commitment = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        config = {"local_asset": {"path": str(root), "sha256": commitment, "files": files}}
        optional.local_asset(config)
        key = next(key for key in optional._ASSET_GUARDS if key[0] == str(root))
        return root, config, key, optional._ASSET_GUARDS[key]

    def make_link(self, alias, target):
        try:
            alias.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("This OS user cannot create directory links")

    def assert_released(self, key, guard):
        self.assertTrue(guard.closed)
        self.assertNotIn(key, optional._ASSET_GUARDS)
        self.assertNotIn(key, optional._ASSET_CACHE)

    def test_rejected_root_link_drops_original_identity_and_retains_target_handle(self):
        root, config, key, guard = self.admit("owned")
        target, _, target_key, target_guard = self.admit("independent")
        root.rename(self.root / "moved")
        self.make_link(root, target)
        with patch.object(Path, "resolve", side_effect=AssertionError("Rejected path was followed")):
            with self.assertRaisesRegex(ValueError, "link|reparse|junction"):
                optional.local_asset(config)
        self.assert_released(key, guard)
        self.assertIs(target_guard, optional._ASSET_GUARDS[target_key])
        self.assertIn(target_key, optional._ASSET_CACHE)
        self.assertFalse(target_guard.closed)

    def test_rejected_ancestor_link_drops_original_identity_and_retains_target_handle(self):
        root, config, key, guard = self.admit("owned/model")
        target, _, target_key, target_guard = self.admit("independent/model")
        root.parent.rename(self.root / "moved")
        self.make_link(root.parent, target.parent)
        with patch.object(Path, "resolve", side_effect=AssertionError("Rejected ancestor was followed")):
            with self.assertRaisesRegex(ValueError, "link|reparse|junction"):
                optional.local_asset(config)
        self.assert_released(key, guard)
        self.assertIs(target_guard, optional._ASSET_GUARDS[target_key])
        self.assertFalse(target_guard.closed)

    def test_rejected_path_uses_original_guard_spelling_when_canonical_key_differs(self):
        root, config, key, guard = self.admit("owned")
        # Native Windows short names can differ from canonical cache keys.
        # Preserve that originally validated spelling in the guard's identity.
        spelling = self.root / "original-spelling"
        guard.identity = (str(spelling), *guard.identity[1:])
        config["local_asset"]["path"] = str(spelling)
        self.make_link(spelling, root)
        with patch.object(Path, "resolve", side_effect=AssertionError("Rejected spelling was followed")):
            with self.assertRaisesRegex(ValueError, "link|reparse|junction"):
                optional.local_asset(config)
        self.assert_released(key, guard)


if __name__ == "__main__":
    unittest.main()
