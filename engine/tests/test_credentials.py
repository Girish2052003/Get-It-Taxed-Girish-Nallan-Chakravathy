"""Storage failure is explicit; unit doubles do not claim native persistence."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import DEFAULTS, ConfigurationError, CredentialStore, SettingsStore
from getittaxed.credential_backends import CredentialError, LinuxSecretService, MemoryCredentials, native_backend, status_value
from getittaxed.runtime_configuration import execution_settings, require_same_limits
from getittaxed.ledger import Ledger
from getittaxed.scheduler import run_tasks
from engine.tests.test_core import check_work, do_work, plan, task


class ControlledStore(MemoryCredentials):
    name = "controlled_unit_fixture"

    def __init__(self):
        super().__init__()
        self.locked = False

    def status(self):
        return status_value(self.name, available=True, locked=self.locked)

    def get(self, identity):
        if self.locked:
            raise CredentialError("Controlled fixture is locked.", state="locked")
        return super().get(identity)


class CredentialTests(unittest.TestCase):
    def test_development_memory_requires_explicit_request_and_packaged_rejects_it(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {"GETITTAXED_DEVELOPMENT_CREDENTIALS": "memory"}):
                backend = native_backend(root, packaged=False)
                self.assertEqual(backend.name, "development_session")
                self.assertFalse(backend.status()["persistent"])
                with self.assertRaisesRegex(CredentialError, "forbidden"):
                    native_backend(root, packaged=True)
            with patch.dict(os.environ, {}, clear=True), patch("getittaxed.credential_backends.sys.platform", "linux"):
                backend = native_backend(root, packaged=False)
                self.assertIsInstance(backend, LinuxSecretService)
                self.assertFalse(backend.status()["available"])
                with self.assertRaises(CredentialError):
                    backend.set("profile", "test-only-key")
                self.assertEqual(list(Path(root).iterdir()), [])

    @unittest.skipIf(os.name == "nt", "The controlled unit double exercises the POSIX selection path.")
    def test_locked_native_reference_remains_visible_without_secret_fallback(self):
        backend = ControlledStore()
        with tempfile.TemporaryDirectory() as root, patch("getittaxed.credential_backends.native_backend", return_value=backend):
            store = SettingsStore(root)
            profile = {"id": "keyed", "protocol": "openai_chat", "model": "user-selected", "base_url": "https://example.invalid/v1", "api_key": "non-production-secret"}
            store.save({**DEFAULTS, "profiles": [profile]})
            backend.locked = True
            locked = SettingsStore(root).get()
            self.assertEqual(locked["profiles"][0]["credential_state"], "locked")
            self.assertTrue(locked["profiles"][0]["has_api_key"])
            self.assertTrue(locked["credential_storage"]["requires_unlock"])
            with self.assertRaises(CredentialError):
                store.credentials.get("keyed")
            self.assertEqual(store.credentials.get("never-keyed"), "")
            self.assertNotIn("non-production-secret", "".join(p.read_text() for p in Path(root).iterdir()))
            self.assertFalse((Path(root) / "credentials.dpapi").exists())
            self.assertNotIn("credential_storage", json.loads(store.path.read_text()))
            self.assertNotIn("credential_state", json.loads(store.path.read_text())["profiles"][0])

    @unittest.skipIf(os.name == "nt", "The native Windows path keeps DPAPI.")
    def test_unavailable_store_rejects_key_save_without_claiming_session_storage(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {}, clear=True), patch("getittaxed.credential_backends.sys.platform", "linux"):
            store = SettingsStore(root)
            profile = {"id": "keyed", "protocol": "openai_chat", "model": "user-selected", "base_url": "https://example.invalid", "api_key": "non-production-secret"}
            with self.assertRaises(CredentialError):
                store.save({**DEFAULTS, "profiles": [profile]})
            self.assertFalse(store.path.exists())
            self.assertTrue(store.credentials.status()["persistent"])
            self.assertFalse(store.credentials.status()["available"])
            self.assertNotIn("non-production-secret", store.credentials.index_path.read_text())

    def test_storage_status_change_does_not_rerun_verified_work_or_reset_attempts(self):
        with tempfile.TemporaryDirectory() as root:
            settings = {"max_workers": 1, "profiles": [{"id": "selected", "has_api_key": True, "credential_state": "present"}],
                        "credential_storage": status_value("linux_secret_service", available=True, locked=False)}
            context = {"inventory": {"sha256": "b" * 64}, "scope": {"branch": "Synthetic"}, "settings": settings, "run_dir": root}
            ledger = Ledger(Path(root) / "ledger.sqlite")
            audit_plan = plan(task("one", 1, fail_checks=1))
            before = run_tasks(ledger, "credential-state", audit_plan, context, execute_task=do_work, verify_task=check_work)
            count = sum(event["kind"] == "attempt.started" for event in ledger.events("credential-state"))
            changed = copy.deepcopy(settings)
            changed["profiles"][0]["credential_state"] = "locked"
            changed["credential_storage"] = status_value("linux_secret_service", available=True, locked=True)
            require_same_limits(settings, changed)
            self.assertEqual(execution_settings(settings), execution_settings(changed))
            context["settings"] = changed
            after = run_tasks(ledger, "credential-state", audit_plan, context, execute_task=do_work, verify_task=check_work)
            self.assertEqual(before, after)
            self.assertEqual(after["attempts"], {"one": 2})
            self.assertEqual(sum(event["kind"] == "attempt.started" for event in ledger.events("credential-state")), count)

    def test_update_download_preference_is_explicit_and_boolean(self):
        with tempfile.TemporaryDirectory() as root:
            store = SettingsStore(root)
            self.assertFalse(store.get()["updates"]["auto_download"])
            self.assertTrue(store.save({**DEFAULTS, "updates": {"auto_check": True, "auto_download": True}})["updates"]["auto_download"])
            for value in ("true", 1, None):
                with self.assertRaises(ConfigurationError):
                    store.save({**DEFAULTS, "updates": {"auto_download": value}})

    def test_existing_run_missing_new_disabled_preference_can_change_models(self):
        older, current = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULTS)
        older["updates"].pop("auto_download")
        before = copy.deepcopy(older)
        require_same_limits(older, current)
        self.assertEqual(older, before, "Comparison must not rewrite retained run settings.")
        self.assertNotEqual(execution_settings(older), execution_settings(current),
                            "Persisted input fingerprints retain their original field population.")
        current["updates"]["auto_download"] = True
        with self.assertRaises(ValueError):
            require_same_limits(older, current)

    def test_bad_secret_shape_is_rejected_by_nonmutating_settings_preflight(self):
        with tempfile.TemporaryDirectory() as root:
            store = SettingsStore(root)
            profile = {"id": "keyed", "protocol": "openai_chat", "model": "user-selected", "base_url": "https://example.invalid", "api_key": 123}
            with self.assertRaisesRegex(ConfigurationError, "credential must be text"):
                store.save({**DEFAULTS, "profiles": [profile]}, validate_only=True)
            self.assertFalse(store.path.exists())
            self.assertFalse(store.credentials.index_path.exists())

    @unittest.skipUnless(os.name == "nt", "Native DPAPI verification requires Windows.")
    def test_native_windows_dpapi_persists_without_plaintext(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "credentials.dpapi"
            first = CredentialStore(path)
            first.set("fixture", "native-test-only-secret")
            self.assertNotIn(b"native-test-only-secret", path.read_bytes())
            self.assertEqual(CredentialStore(path).get("fixture"), "native-test-only-secret")
            first.set("fixture", None)
            self.assertEqual(CredentialStore(path).get("fixture"), "")


if __name__ == "__main__":
    unittest.main()
