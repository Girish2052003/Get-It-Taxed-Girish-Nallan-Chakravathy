"""Synthetic trust/installer rejection tests; native release gates run separately."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from getittaxed.config import SettingsStore
from getittaxed.update_trust import LEGACY_UPDATE_FEED, TRANSITION_FEED, STABLE_UPDATE_FEED, migrate_builtin_update_settings

ROOT = Path(__file__).resolve().parents[2]


class UpdateSettingsMigrationTests(unittest.TestCase):
    def test_transition_feed_migrates_to_64_bit_channel(self):
        for url in (LEGACY_UPDATE_FEED, TRANSITION_FEED):
            self.assertTrue(migrate_builtin_update_settings({"manifest_url":url})["manifest_url"].endswith("/stable-v3.json"))
            settings = {"manifest_url":url, "trusted_public_key":"custom"}
            self.assertEqual(migrate_builtin_update_settings(settings), settings)

    def test_only_exact_builtin_feed_with_bundled_key_moves(self):
        original = {"manifest_url": LEGACY_UPDATE_FEED, "trusted_public_key": "", "auto_check": False,
                    "auto_download": True, "feed_configured": True, "future_preference": {"retain": 7}}
        migrated = migrate_builtin_update_settings(original)
        self.assertEqual(migrated, {**original, "manifest_url": STABLE_UPDATE_FEED})
        self.assertEqual(original["manifest_url"], LEGACY_UPDATE_FEED)
        for overrides in ({"manifest_url": "", "feed_configured": True},
                          {"manifest_url": "https://example.test/updates.json"},
                          {"trusted_public_key": "explicit-custom-public-key"},
                          {"manifest_url": LEGACY_UPDATE_FEED + "?custom=1"}):
            value = {**original, **overrides}
            self.assertEqual(migrate_builtin_update_settings(value), value)

    def test_settings_read_migrates_in_memory_without_rewriting_saved_preferences(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = {"profiles": [], "network_mode": "offline", "allow_remote_ai": False,
                        "updates": {"manifest_url": LEGACY_UPDATE_FEED, "trusted_public_key": "",
                                    "auto_check": False, "auto_download": False, "feed_configured": True}}
            path = root / "settings.json"
            path.write_text(json.dumps(original))
            before = path.read_bytes()
            self.assertEqual(SettingsStore(root).get()["updates"]["manifest_url"], STABLE_UPDATE_FEED)
            self.assertEqual(path.read_bytes(), before)
            original["updates"]["manifest_url"] = ""
            path.write_text(json.dumps(original))
            self.assertEqual(SettingsStore(root).get()["updates"]["manifest_url"], "")


@unittest.skipIf(os.name == "nt", "The per-user Linux installer uses POSIX locking and ownership.")
class ExplicitLinuxTrustHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        spec = importlib.util.spec_from_file_location("trust_handoff_installer_fixture", ROOT / "packaging/posix/install_user.py")
        self.installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.installer)
        self.old = self.seed("old", "0.5.0", b"o" * 32)
        self.new = self.seed("new", "0.6.0", b"n" * 32)
        self.destination = self.root / "installation"
        self.installer.install(self.old, self.destination)
        self.data = self.destination / "preserved-user-data"
        self.data.mkdir()
        self.sentinels = {"settings.json": b'{"updates":{"manifest_url":"custom","trusted_public_key":"custom"}}',
                          "memory.sqlite": b"synthetic memory and history", "models/state.json": b"synthetic trained model"}
        for name, body in self.sentinels.items():
            path = self.data / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(body)

    def seed(self, name, version, raw_key):
        root = self.root / name
        key = base64.b64encode(raw_key) + b"\n"
        files = {path: (name + ":" + path).encode() for path in (
            "GetItTaxed", "bootstrap/launcher.py", "bootstrap/native_identity.py", "bootstrap/runtime/bin/python3.12",
            "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12")}
        files.update({"app/engine/getittaxed/release-platform.txt": b"linux-x64\n",
                      "app/engine/getittaxed/release-public-key.txt": key, "bootstrap/release-public-key.txt": key})
        executable = ["GetItTaxed", "bootstrap/runtime/bin/python3.12", "app/GetItTaxed.Desktop", "app/engine/runtime/bin/python3.12"]
        manifest = {"version": version, "platform": "linux-x64",
                    "files": {path: hashlib.sha256(body).hexdigest() for path, body in files.items() if path.startswith("app/")},
                    "executable_files": [path for path in executable if path.startswith("app/")]}
        files["manifest.json"] = json.dumps(manifest).encode()
        for path, body in files.items():
            target = root / path; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(body)
            target.chmod(0o755 if path in executable else 0o644)
        installation = {"schema": 1, "version": version, "platform": "linux-x64",
                        "files": {path: hashlib.sha256(body).hexdigest() for path, body in files.items()},
                        "executable_files": executable}
        target = root / "install-manifest.json"; target.write_text(json.dumps(installation)); target.chmod(0o644)
        return root

    def assert_data_retained(self):
        self.assertEqual({path.relative_to(self.data).as_posix(): path.read_bytes()
                          for path in self.data.rglob("*") if path.is_file()}, self.sentinels)

    def test_new_seed_does_not_change_trust_without_explicit_handoff(self):
        result = self.installer.install(self.new, self.destination)
        self.assertTrue(result["preserved_existing"])
        self.assertEqual(self.installer.publisher_key(self.destination), self.installer.publisher_key(self.old))
        self.assert_data_retained()

    def test_explicit_handoff_changes_program_and_quarantines_old_rollback_only(self):
        rollback = self.destination / "rollback"; rollback.mkdir(); (rollback / "old-key-program").write_bytes(b"old")
        result = self.installer.install(self.new, self.destination, migrate_trust=True)
        self.assertTrue(result["publisher_trust_migrated"])
        self.assertFalse(result["user_data_replaced"])
        self.assertEqual(self.installer.publisher_key(self.destination), self.installer.publisher_key(self.new))
        backup = Path(result["previous_program_backup"])
        self.assertEqual((backup / "previous/rollback/old-key-program").read_bytes(), b"old")
        self.assertEqual(self.installer.publisher_key(backup / "previous"), self.installer.publisher_key(self.old))
        self.assertFalse(rollback.exists())
        self.assertFalse((self.destination / "update-transaction.json").exists())
        self.assert_data_retained()
        # An older seed cannot undo the explicit trust decision on next launch.
        self.installer.install(self.old, self.destination)
        self.assertEqual(self.installer.publisher_key(self.destination), self.installer.publisher_key(self.new))

    def test_copy_failure_restores_complete_previous_program_and_user_data(self):
        rename = self.installer.os.rename
        failed = False
        def fail_once(source, target):
            nonlocal failed
            if Path(source).name == "bootstrap" and Path(source).parent.name == "incoming" and not failed:
                failed = True
                raise OSError("synthetic interruption during trust handoff")
            return rename(source, target)
        with patch.object(self.installer.os, "rename", side_effect=fail_once):
            with self.assertRaisesRegex(OSError, "synthetic interruption"):
                self.installer.install(self.new, self.destination, migrate_trust=True)
        self.assertTrue(failed)
        self.assertEqual(self.installer.publisher_key(self.destination), self.installer.publisher_key(self.old))
        self.installer.verify_installed_seed(self.destination, self.installer.inspect_seed(self.old))
        self.assertFalse((self.destination / "update-transaction.json").exists())
        self.assert_data_retained()

    def test_running_application_pending_update_and_nonnewer_installer_are_refused(self):
        import fcntl
        with (self.destination / "update.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, "Close Get It Taxed"):
                self.installer.install(self.new, self.destination, migrate_trust=True)
        journal = self.destination / "update-transaction.json"; journal.write_text('{"schema":1,"action":"install"}')
        with self.assertRaisesRegex(ValueError, "pending application update"):
            self.installer.install(self.new, self.destination, migrate_trust=True)
        self.assertTrue(journal.exists()); journal.unlink()
        older = self.seed("older", "0.4.0", b"x" * 32)
        with self.assertRaisesRegex(ValueError, "newer trusted installer"):
            self.installer.install(older, self.destination, migrate_trust=True)
        self.assert_data_retained()

    def test_process_termination_during_replacement_recovers_on_explicit_installer_retry(self):
        code = """import importlib.util,os,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('installer_under_crash',sys.argv[1])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
original=module.os.rename
def interrupt(source,target):
 if Path(source).name=='bootstrap' and Path(source).parent.name=='incoming':
  os._exit(79)
 return original(source,target)
module.os.rename=interrupt
module.install(Path(sys.argv[2]),Path(sys.argv[3]),migrate_trust=True)
"""
        result = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT / "packaging/posix/install_user.py"),
                                 str(self.new), str(self.destination)], timeout=15, capture_output=True)
        self.assertEqual(result.returncode, 79, result.stderr.decode())
        self.assertTrue((self.destination / "update-transaction.json").exists())
        self.assert_data_retained()
        recovered = self.installer.install(self.new, self.destination, migrate_trust=True)
        self.assertTrue(recovered["publisher_trust_migrated"])
        self.assertEqual(recovered["from_version"], "0.5.0")
        self.assertEqual(self.installer.publisher_key(self.destination), self.installer.publisher_key(self.new))
        self.assertFalse((self.destination / "update-transaction.json").exists())
        self.assert_data_retained()


if __name__ == "__main__":
    unittest.main()
