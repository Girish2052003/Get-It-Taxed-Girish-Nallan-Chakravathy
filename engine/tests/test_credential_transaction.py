"""Synthetic vault and settings failures. No OS keyring or provider account is used."""
import json
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.config import SettingsStore, _replace_with_retry
from getittaxed.credential_backends import CredentialError, MemoryCredentials


class _Vault(MemoryCredentials):
    # Exercise persistent presence metadata with an isolated in-memory backend.
    name = "transaction_fixture"


class CredentialTransactions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = SettingsStore(self.root)
        self.vault = self.store.credentials.backend = _Vault()
        self.old = {name: secrets.token_urlsafe(24) for name in ("replace", "remove", "keep")}
        self.new = {name: secrets.token_urlsafe(24) for name in ("replace", "add")}
        self.store.save(self.draft(self.old))
        self.settings = self.store.path.read_bytes()
        self.index = self.store.credentials.index_path.read_bytes()
        self.next = self.draft({**self.new, "keep": None})

    @staticmethod
    def draft(values):
        profiles = []
        for name, value in values.items():
            profile = dict(id=name, model=name, protocol="openai_chat", base_url="https://example.invalid")
            if value is not None:
                profile["api_key"] = value
            profiles.append(profile)
        return {"profiles": profiles}

    def check_private(self):
        for path in self.root.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                self.assertFalse(any(value.encode() in data for value in [*self.old.values(), *self.new.values()]))
        self.assertEqual([], list(self.root.glob(".writing-*")))

    def verify_original(self):
        self.assertTrue(self.old == self.vault.values)
        self.assertEqual(self.settings, self.store.path.read_bytes())
        self.assertEqual(self.index, self.store.credentials.index_path.read_bytes())
        self.check_private()

    def test_preflight_and_unrelated_edits_never_retrieve_saved_keys(self):
        with patch.object(self.vault, "get", side_effect=AssertionError), \
                patch.object(self.vault, "set", side_effect=AssertionError):
            preview = self.store.save(self.next, validate_only=True)
            self.assertFalse(any(secret in json.dumps(preview) for secret in self.new.values()))
            self.verify_original()
            unchanged = self.store.get()
            unchanged["run_timeout_seconds"] = 102
            self.store.save(unchanged)
            self.assertEqual(102, self.store.get()["run_timeout_seconds"])
        self.assertTrue(self.old == self.vault.values)
        self.check_private()

    def test_misplaced_credentials_are_rejected_before_public_read_or_save(self):
        private = self.new["add"]
        for field in ("api_key", "API-Key", "accessToken", "refresh_token", "ClientSecret", "X-API-Key"):
            for section in ("root", "nested", "advanced"):
                with self.subTest(field=field, section=section):
                    draft = self.draft({"keep": None})
                    if section == "root":
                        draft[field] = private
                    elif section == "nested":
                        draft["updates"] = {"custom": [{field: private}]}
                    else:
                        draft["profiles"][0]["extra_body"] = {"nested": {field: private}}
                    with patch.object(Path, "read_text", return_value=json.dumps(draft)), self.assertRaises(ValueError):
                        self.store.public_config()
                    with patch.object(self.vault, "set", side_effect=AssertionError), self.assertRaises(ValueError) as error:
                        self.store.save(draft)
                    self.assertNotIn(private, str(error.exception))
                    self.verify_original()

    def test_failed_settings_replace_restores_changed_removed_and_added_credentials(self):
        def replace(source, target):
            if target == self.store.path:
                raise OSError("synthetic write failure")
            _replace_with_retry(source, target)

        with patch("getittaxed.config._replace_with_retry", side_effect=replace), self.assertRaises(OSError):
            self.store.save(self.next)
        self.verify_original()

    def test_failed_read_of_last_affected_key_leaves_all_others_untouched(self):
        original = self.vault.get

        def read(name):
            if name == "remove":
                raise CredentialError("Synthetic locked entry.", state="locked")
            return original(name)

        with patch.object(self.vault, "get", side_effect=read), patch.object(self.vault, "set", side_effect=AssertionError), \
                self.assertRaises(CredentialError):
            self.store.save(self.next)
        self.verify_original()

    def test_vault_failure_after_mutation_rolls_back_the_failed_entry_too(self):
        original = self.vault.set

        def write(name, value):
            original(name, value)
            if name == "add" and value:
                raise CredentialError("Synthetic vault write failure.")

        with patch.object(self.vault, "set", side_effect=write), self.assertRaises(CredentialError):
            self.store.save(self.next)
        self.verify_original()

    def test_vault_recovery_failure_is_explicit_and_does_not_skip_other_entries(self):
        original = self.vault.set

        def write(name, value):
            if name == "add":
                raise CredentialError(self.new[name])
            original(name, value)

        with patch.object(self.vault, "set", side_effect=write), self.assertRaises(CredentialError) as error:
            self.store.save(self.next)
        self.assertIn("restor", str(error.exception).lower())
        self.assertFalse(any(secret in str(error.exception) for secret in self.new.values()))
        self.assertTrue(self.old == self.vault.values)
        self.assertEqual(self.settings, self.store.path.read_bytes())
        self.check_private()

    def test_error_after_committed_replacement_cannot_reconnect_old_key_to_new_profile(self):
        def replace(source, target):
            _replace_with_retry(source, target)
            if target == self.store.path:
                raise OSError("synthetic error after replacement")

        with patch("getittaxed.config._replace_with_retry", side_effect=replace), self.assertRaises(OSError):
            self.store.save(self.next)
        self.assertEqual({"add", "replace", "keep"}, {p["id"] for p in self.store.public_config()["profiles"]})
        self.assertTrue({**self.new, "keep": self.old["keep"]} == self.vault.values)
        self.check_private()
