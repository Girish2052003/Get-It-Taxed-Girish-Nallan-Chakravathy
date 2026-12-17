"""Use only disposable homes. No ChatGPT cache or user settings are installation inputs."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from getittaxed import personal_marketplace as market


class PersonalMarketplace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "Girish Å & #100%"
        self.home.mkdir()
        self.catalog = self.home / ".agents/plugins/marketplace.json"
        self.root = self.home / ".codex/plugins/get-it-taxed"
        self.files = {
            "plugin.json": b'{"name":"get-it-taxed","version":"0.9.0"}',
            "mcp.json": b'{"mcpServers":{"get-it-taxed":{"type":"stdio","command":"example"}}}',
            "skills/get-it-taxed/SKILL.md": b"Use the approved local connection.",
        }
        self.original = {"name": "my-personal-plugins", "interface": {"displayName": "Omat lisäosat"},
                         "custom": {"nested": [False, 1, None]},
                         "plugins": [{"name": "other", "source": "./plugins/other", "future": {"x": 1}},
                                     {"name": "global", "source": {"source": "npm", "package": "@user/name"}}]}
        self.entry = {"name": "get-it-taxed", "source": {"source": "local", "path": "./.codex/plugins/get-it-taxed"},
                      "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                      "category": "Productivity"}

    def seed(self, catalog):
        self.catalog.parent.mkdir(parents=True, exist_ok=True)
        self.catalog.write_bytes(json.dumps(catalog, ensure_ascii=False).encode())

    def test_registration_encodes_absolute_personal_marketplace_and_keeps_host_choices(self):
        self.seed(self.original)
        host = self.home / ".codex/config.toml"
        cache = self.home / ".codex/plugins/cache/my-personal-plugins/get-it-taxed/local/mcp.json"
        cache.parent.mkdir(parents=True)
        host.write_bytes(b'[plugins."get-it-taxed@my-personal-plugins"]\nenabled = false\n')
        cache.write_bytes(b"host-owned cached copy")
        self.addCleanup(self.assert_host_untouched, {path: path.read_bytes() for path in (host, cache)})
        expected = {"marketplace": True, "marketplace_path": str(self.catalog),
                    "install_url": "codex://plugins/get-it-taxed?marketplacePath=" + quote(str(self.catalog), safe=""),
                    "config_path": str(self.root / "mcp.json")}
        self.assertEqual(market.install(self.home, self.files), expected)
        self.assertEqual(market.inspect_marketplace(self.home, self.files), expected)
        manifest = copy.deepcopy(self.original)
        manifest["plugins"].append(self.entry)
        self.assertEqual(json.loads(self.catalog.read_bytes()), manifest)
        self.assertEqual({name: (self.root / name).read_bytes() for name in self.files}, self.files)
        self.assertEqual(market.remove(self.home), dict(expected, marketplace=False))
        self.assertEqual(json.loads(self.catalog.read_bytes()), self.original)
        self.assertFalse(self.root.exists())
        self.assertFalse(market.remove(self.home)["marketplace"])

    def assert_host_untouched(self, expected):
        for path, data in expected.items():
            self.assertEqual(path.read_bytes(), data)

    def test_status_is_read_only_and_startup_is_idempotent(self):
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
        self.assertFalse(market.remove(self.home)["marketplace"])
        self.assertEqual(list(self.home.iterdir()), [])
        result = market.install(self.home, self.files)
        self.assertEqual(json.loads(self.catalog.read_bytes())["plugins"], [self.entry])
        with patch.object(market, "_change", side_effect=AssertionError("Unnecessary write")):
            self.assertEqual(market.install(self.home, self.files, repair=True), result)
            self.assertEqual(market.install(self.home, self.files), result)

    def test_repair_replaces_only_owned_files_and_recovers_missing_registration(self):
        market.install(self.home, self.files)
        (self.root / "mcp.json").write_bytes(b"broken")
        (self.root / "skills/get-it-taxed/SKILL.md").unlink()
        self.seed(self.original)
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
        self.assertTrue(market.install(self.home, self.files, repair=True)["marketplace"])
        self.assertEqual((self.root / "mcp.json").read_bytes(), self.files["mcp.json"])
        self.assertEqual(json.loads(self.catalog.read_bytes())["plugins"], self.original["plugins"] + [self.entry])
        revised = {**self.files, "plugin.json": b'{"name":"get-it-taxed","version":"0.9.1"}'}
        market.install(self.home, revised)
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
        self.assertTrue(market.inspect_marketplace(self.home, revised)["marketplace"])

    def test_revoke_with_missing_source_or_preserved_user_files(self):
        market.install(self.home, self.files)
        import shutil
        shutil.rmtree(self.root)
        self.assertTrue(market.install(self.home, self.files, repair=True)["marketplace"])
        shutil.rmtree(self.root)
        self.assertFalse(market.remove(self.home)["marketplace"])
        self.assertEqual(json.loads(self.catalog.read_bytes())["plugins"], [])
        market.install(self.home, self.files)
        (self.root / "mcp.json").unlink()
        mine = self.root / "personal.txt"
        mine.write_bytes(b"notes")
        edited = self.root / "plugin.json"
        edited.write_bytes(b"personal copy")
        market.remove(self.home)
        self.assertEqual(json.loads(self.catalog.read_bytes())["plugins"], [])
        self.assertEqual(mine.read_bytes(), b"notes")
        self.assertEqual(edited.read_bytes(), b"personal copy")
        with self.assertRaises(ValueError):
            market.install(self.home, self.files, repair=True)

    def test_reject_duplicate_malformed_and_ambiguous_sources(self):
        self.catalog.parent.mkdir(parents=True)
        for data in (b"{", b'{"name":"a","plugins":[],"plugins":[]}', b'{"name":"a","plugins":[],"bad":NaN}',
                     b'{"name":"a","plugins":[{"name":"a","source":false}]}',
                     b'{"name":"a","plugins":[{"name":"a","source":{"source":"local"}}]}',
                     b'{"name":"a","plugins":{}}', b'{"plugins":[]}',
                     json.dumps({"name": "mine", "plugins": [*self.original["plugins"]]*2}).encode(),
                     json.dumps({"name": "mine", "plugins": [dict(self.entry, name="alias")]}).encode(),
                     json.dumps({"name": "mine", "plugins": [self.entry]}).encode()):
            with self.subTest(data=data):
                self.catalog.write_bytes(data)
                with self.assertRaises(ValueError):
                    market.install(self.home, self.files, repair=True)
                self.assertEqual(self.catalog.read_bytes(), data)
                self.assertFalse(self.root.exists())

    def test_unowned_entry_and_policy_changes_are_never_overwritten_or_removed(self):
        self.seed(self.original)
        market.install(self.home, self.files)
        for altered in (dict(self.entry, source="./foreign"),
                        dict(self.entry, policy={"installation": "NOT_AVAILABLE"})):
            self.seed(dict(self.original, plugins=[altered]))
            before = self.catalog.read_bytes()
            self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
            with self.assertRaises(ValueError):
                market.install(self.home, self.files, repair=True)
            with self.assertRaises(ValueError):
                market.remove(self.home)
            self.assertEqual(self.catalog.read_bytes(), before)

    def test_redirected_files_and_invalid_package_paths_are_refused(self):
        with self.assertRaises(ValueError):
            market.install(self.home, {**self.files, "../rogue": b"unsafe"})
        market.install(self.home, self.files)
        target = self.root / "mcp.json"
        victim = self.home / "unrelated.txt"
        victim.write_bytes(b"keep")
        target.unlink()
        os.link(victim, target)
        for operation in (lambda: market.install(self.home, self.files, repair=True), lambda: market.remove(self.home)):
            with self.assertRaises(ValueError):
                operation()
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
        self.assertEqual(victim.read_bytes(), b"keep")

    def test_symlink_ancestor_does_not_redirect_new_files(self):
        self.home = self.home.parent
        other = self.home / "outside"
        other.mkdir()
        try:
            (self.home / ".agents").symlink_to(other, target_is_directory=True)
        except OSError as error:
            if os.name != "nt" or error.winerror != 1314:
                raise
            # A directory junction has the same reparse-point restriction and
            # does not require the Windows symbolic-link creation privilege.
            import subprocess
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(self.home / ".agents"), str(other)],
                           capture_output=True, check=True)
        with self.assertRaises(ValueError):
            market.install(self.home, self.files)
        self.assertEqual(list(other.iterdir()), [])

    def test_failed_registration_rolls_back_source_and_receipt(self):
        self.seed(self.original)
        before = self.catalog.read_bytes()
        original = market._change
        def fail_catalog(path, old, new):
            if path == self.catalog:
                raise PermissionError("busy")
            original(path, old, new)
        with patch.object(market, "_change", side_effect=fail_catalog), self.assertRaises(PermissionError):
            market.install(self.home, self.files)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertTrue(market.install(self.home, self.files)["marketplace"])
        new_files = {**self.files, "plugin.json": b"updated manifest", "mcp.json": b"updated server"}
        def fail_server(path, old, new):
            if path == self.root / "mcp.json":
                raise OSError("disk full")
            original(path, old, new)
        with patch.object(market, "_change", side_effect=fail_server), self.assertRaises(OSError):
            market.install(self.home, new_files)
        self.assertTrue(market.inspect_marketplace(self.home, self.files)["marketplace"])

    def test_intervening_marketplace_edit_is_never_lost(self):
        self.seed(self.original)
        edit = {**self.original, "user_change": "edited during setup"}
        original = market._change
        def edit_catalog(path, old, new):
            if path == self.catalog:
                self.seed(edit)
            original(path, old, new)
        with patch.object(market, "_change", side_effect=edit_catalog), self.assertRaises(ValueError):
            market.install(self.home, self.files)
        self.assertEqual(json.loads(self.catalog.read_bytes()), edit)
        self.assertFalse(self.root.exists())

    def test_changed_ownership_token_fails_closed_even_for_repair(self):
        market.install(self.home, self.files)
        original = self.catalog.read_bytes()
        (self.root / ".get-it-taxed-owner").write_bytes(b"foreign")
        for operation in (lambda: market.install(self.home, self.files, repair=True), lambda: market.remove(self.home)):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual(self.catalog.read_bytes(), original)
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])

    def test_only_exact_owned_duplicate_entries_are_reconciled(self):
        self.seed(self.original)
        market.install(self.home, self.files)
        duplicate = dict(self.original, plugins=[self.entry, *self.original["plugins"], self.entry])
        self.seed(duplicate)
        self.assertFalse(market.inspect_marketplace(self.home, self.files)["marketplace"])
        self.assertEqual(market.refresh(self.home, self.files, lambda: True), "duplicates_removed")
        self.assertEqual(json.loads(self.catalog.read_bytes())["plugins"], duplicate["plugins"][:-1])
        duplicate["plugins"][-1] = dict(self.entry, source="./foreign")
        self.seed(duplicate)
        before = self.catalog.read_bytes()
        with self.assertRaises(ValueError):
            market.install(self.home, self.files, repair=True)
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_cache_redirect_is_never_followed_or_modified(self):
        market.install(self.home, self.files)
        folder = self.home / ".codex/plugins/cache/local-personal/get-it-taxed/local"
        folder.mkdir(parents=True)
        outside = self.home / "outside"
        outside.write_bytes(b"private host data")
        os.link(outside, folder / "mcp.json")
        self.assertEqual(market.inspect_cache(self.home, self.files), {"state": "unverified", "copies": []})
        market.remove(self.home)
        self.assertEqual(outside.read_bytes(), b"private host data")
        self.assertTrue((folder / "mcp.json").samefile(outside))

    def test_unrelated_or_unsafe_marketplace_names_never_become_paths(self):
        market.install(self.home, self.files)
        catalog = json.loads(self.catalog.read_bytes())
        for name in ("../../other", "foreign", "C:\\User", "CON", "COM1", "other/market"):
            with self.subTest(name=name):
                self.seed({**catalog, "name": name})
                self.assertEqual(market.refresh(self.home, self.files, lambda: True), "registration_missing")
                with patch.object(market.os, "scandir", side_effect=AssertionError("unexpected host cache access")):
                    self.assertEqual(market.inspect_cache(self.home, self.files)["state"], "unverified")
                self.assertEqual(json.loads(self.catalog.read_bytes())["name"], name)

    def test_permission_lost_before_lock_never_modifies_the_source(self):
        market.install(self.home, self.files)
        permit = iter((True, False))
        changed = {**self.files, "mcp.json": b"changed"}
        self.assertEqual(market.refresh(self.home, changed, lambda: next(permit)), "withdrawn")
        self.assertEqual((self.root / "mcp.json").read_bytes(), self.files["mcp.json"])
