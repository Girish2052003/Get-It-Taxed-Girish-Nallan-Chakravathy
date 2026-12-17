"""Offline contract checks only. These never imply Windows inference acceptance."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from getittaxed.control_service import ToolError, _clean
from getittaxed.providers import ProviderGateway
from getittaxed.service import Application
from scripts.measure_control_coverage import verified
from scripts.paired_ollama import MODEL, REQUIRED, Trial, mentions_history, verify_paired


class FixtureContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.source = root / "source"
        self.source.mkdir()
        self.app = Application(root / "private", recover=False)
        self.addCleanup(self.app.shutdown)
        self.receipt = {}
        self.trial = Trial(self.app, self.source, lambda: 10, self.receipt)

    def test_controller_discovers_every_target(self):
        for operation in REQUIRED:
            details = self.trial.control.call("describe", {"operation": operation})
            self.assertEqual(details["name"], operation)
        self.assertEqual(self.receipt["verified"], {})

    def test_guide_mentions_an_expected_page_in_natural_language(self):
        for answer in ("History", "Open the History page.", "Your previous audits are under ‘history’."):
            self.assertTrue(mentions_history(answer))
        for answer in ("", "Prehistory", "Settings", None):
            self.assertFalse(mentions_history(answer))

    def test_keyless_profile_and_bounded_provider_request(self):
        settings = self.app.store.get()
        endpoint = self.app.local_models.state["endpoint"]
        identity = "paired-validation"
        settings["profiles"] = [{"id": identity, "name": "Local · " + MODEL,
            "model": MODEL, "protocol": "ollama", "base_url": endpoint, "managed_local": True,
            "capabilities": {"structured_output": True, "reasoning_efforts": []}, "api_key": ""}]
        settings["roles"] = dict.fromkeys(("planner", "verifier", "repair"), identity)
        settings = self.app.store.save(settings)
        profile = self.trial.tune(settings, settings["profiles"][0])
        self.assertNotIn("api_key", profile)
        self.assertEqual(_clean(profile), profile)
        gateway = ProviderGateway(self.app.store.get(), self.app.store.credentials)
        prepared = gateway.prepare_json_request("planner", "Help", "Which page?", {
            "type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]})
        self.assertFalse(prepared["profile"].get("api_key"))
        self.assertEqual(prepared["url"], endpoint + "/api/chat")
        self.assertEqual(prepared["body"]["options"]["num_ctx"], 1024)
        self.assertEqual(prepared["body"]["options"]["num_predict"], 128)
        self.assertFalse(prepared["body"]["think"])
        self.assertEqual(self.receipt["inference_responses"], 0)
        self.assertEqual(self.receipt["verified"], {})

    def test_ordered_cancellation_does_not_import(self):
        path = self.source / "unused.gguf"
        path.write_bytes(b"Never consumed by the worker.")
        self.trial.cancel_import(path)
        self.assertEqual(set(self.receipt["verified"]), {"models.local.cancel"})
        self.assertEqual(self.app.local_models.state["imports"], [])
        self.assertEqual(self.app.local_models.state["job"]["state"], "cancelled")
        self.assertFalse(self.app.local_models.is_busy)
        verified("models.local.cancel")
        self.assertFalse(self.receipt["passed"])
        self.assertNotIn(str(path), json.dumps(self.receipt))

    def test_failed_import_is_not_proof(self):
        path = self.source / "invalid.gguf"
        path.write_bytes(b"Wrong file.")
        with self.assertRaisesRegex(AssertionError, "Unexpected import outcome"):
            self.trial.job("import", model=MODEL, path=str(path))
        self.assertEqual(self.receipt["verified"], {})
        self.assertFalse(self.receipt["passed"])

    def test_unrelated_deletes_and_external_paths_blocked(self):
        path = self.source.parent / "other.gguf"
        path.write_bytes(b"Different unapproved source.")
        with self.assertRaises(ToolError):
            self.trial.call("models.local.import", model=MODEL, path=str(path))
        with self.assertRaises(ToolError):
            self.trial.call("models.local.delete", model="not-our-fixture")
        self.assertEqual(self.receipt["delete_approvals"], 0)
        self.assertIsNone(self.app.local_models.thread)

    def test_network_policy_must_remain_offline(self):
        self.app.store.save({**self.app.store.get(), "network_mode": "online"})
        with self.assertRaisesRegex(AssertionError, "remain offline"):
            self.trial.call("models.local.snapshot")
        self.assertEqual(self.receipt["calls"], [])

    def test_existing_application_data_is_refused(self):
        message = "Expected an unused" if os.name == "nt" else "requires native Windows"
        with self.assertRaisesRegex(AssertionError, message):
            verify_paired(self.app.data_dir, self.source / "not-present.gguf", 1, "", lambda: 10, {})

    def test_foreign_request_cannot_be_marked_verified(self):
        with self.assertRaisesRegex(AssertionError, "Missing a completed"):
            self.trial.checked("guide.ask", expected_page="History")
        self.assertEqual(self.receipt["verified"], {})


if __name__ == "__main__":
    unittest.main()
