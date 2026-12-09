import base64
import copy
import hashlib
import json
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from openpyxl import load_workbook

from getittaxed.config import ConfigurationError, DEFAULTS, SettingsStore, check_endpoint
from getittaxed.contracts import PlanError
from getittaxed.demo import create_demo
from getittaxed.planning import complete_coverage, structural_plan_check
from getittaxed.providers import Budget, ProviderError, ProviderGateway
from getittaxed.service import Application
from getittaxed.updates import REQUIRED_RELEASE_FILES, UpdateError, UpdateManager, canonical
from engine.tests.update_fixtures import release_payload, write_payload
from getittaxed.workbooks import inspect_template


def profile(protocol="openai_chat"):
    return {"id": "model", "name": "Test", "protocol": protocol, "base_url": "http://127.0.0.1:12345/v1", "model": "user-selected-model", "max_output_tokens": 2000,
            "capabilities": {"reasoning_efforts": ["low", "high"], "structured_output": False}}


class ConfigurationTests(unittest.TestCase):
    @patch.dict(os.environ, {"GETITTAXED_DEVELOPMENT_CREDENTIALS": "memory"})
    def test_api_secret_never_serialized_and_removal_clears(self):
        with tempfile.TemporaryDirectory() as path:
            store = SettingsStore(path)
            conf = copy.deepcopy(DEFAULTS)
            p = profile()
            p["api_key"] = "test-secret-not-a-real-credential"
            conf["profiles"] = [p]
            result = store.save(conf)
            self.assertTrue(result["profiles"][0]["has_api_key"])
            self.assertNotIn("test-secret", store.path.read_text())
            self.assertNotIn("api_key", {k for k in result["profiles"][0] if k != "has_api_key"})
            conf["profiles"] = []
            store.save(conf)
            self.assertEqual(store.credentials.get("model"), "")

    def test_offline_and_remote_consent_are_enforced(self):
        check_endpoint("http://localhost:11434", DEFAULTS)
        check_endpoint("http://127.0.0.1:11434", DEFAULTS)
        for endpoint in ("https://example.com", "http://192.168.1.20", "https://127.0.0.1.example.com"):
            with self.assertRaises(ConfigurationError):
                check_endpoint(endpoint, DEFAULTS)
        with self.assertRaises(ConfigurationError):
            check_endpoint("https://example.com", {**DEFAULTS, "network_mode": "online"})
        check_endpoint("https://example.com", {**DEFAULTS, "network_mode": "online", "allow_remote_ai": True})

    def test_settings_validate_and_hide_advanced_credentials(self):
        with tempfile.TemporaryDirectory() as path:
            store = SettingsStore(path)
            with self.assertRaises(ConfigurationError):
                store.save({**DEFAULTS, "max_workers": 0})
            p = profile()
            p["extra_body"] = {"options": {"api_key": "bad"}}
            with self.assertRaises(ConfigurationError):
                store.save({**DEFAULTS, "profiles": [p]})


class ProviderTests(unittest.TestCase):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}

    def test_all_protocols_and_parameter_mapping(self):
        for protocol in ("openai_chat", "openai_responses", "anthropic", "gemini", "ollama"):
            calls = []
            def transport(request):
                calls.append(json.loads(request.content))
                text = '{"ok":true}'
                values = {"openai_chat": {"choices": [{"message": {"content": text}}]},
                          "openai_responses": {"output": [{"content": [{"type": "output_text", "text": text}]}]},
                          "anthropic": {"content": [{"type": "text", "text": text}]},
                          "gemini": {"candidates": [{"content": {"parts": [{"text": text}]}}]},
                          "ollama": {"message": {"content": text}}}
                return httpx.Response(200, json=values[protocol])
            p = profile(protocol)
            p["reasoning_effort"] = "high"
            gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(transport))
            self.assertEqual(gateway.request_json("planner", "system", "user", self.schema, profile=p), {"ok": True})
            body = calls[0]
            if protocol == "openai_chat": self.assertEqual(body["reasoning_effort"], "high")
            if protocol == "openai_responses": self.assertEqual(body["reasoning"]["effort"], "high")
            if protocol == "anthropic": self.assertEqual(body["output_config"]["effort"], "high")
            if protocol == "gemini": self.assertEqual(body["generationConfig"]["thinkingConfig"]["thinkingLevel"], "high")
            if protocol == "ollama": self.assertEqual(body["think"], "high")

    def test_no_silent_fallback_no_budget_override_and_invalid_json(self):
        gateway = ProviderGateway({**DEFAULTS, "profiles": [profile()], "roles": {"planner": "model"}})
        with self.assertRaises(ProviderError): gateway.role_profile("verifier")
        for extra in ({"messages": []}, {"max_output_tokens": 999999}, {"generationConfig": {"maxOutputTokens": 999999}}):
            with self.assertRaises(ProviderError):
                gateway.request_json("planner", "s", "u", self.schema, profile={**profile(), "extra_body": extra})
        bad = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"choices": [{"message": {"content": "invented output"}}]})))
        with self.assertRaises(ProviderError): bad.request_json("planner", "s", "u", self.schema, profile=profile())
        budget = Budget(1, 100)
        budget.reserve("hello", 10)
        with self.assertRaises(ProviderError): budget.reserve("again", 10)

    def test_remote_request_rejected_before_transport(self):
        calls = []
        gateway = ProviderGateway(DEFAULTS, transport=httpx.MockTransport(lambda r: calls.append(r)))
        with self.assertRaises(ConfigurationError):
            gateway.test({**profile(), "base_url": "https://cloud.example/v1"})
        self.assertEqual(calls, [])

    def test_explicit_blank_key_does_not_restore_saved_key(self):
        class Credentials:
            def get(self, identity):
                return "saved-test-key"

        calls = []
        def transport(request):
            calls.append(dict(request.headers))
            if request.method == "GET":
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

        gateway = ProviderGateway(DEFAULTS, credentials=Credentials(), transport=httpx.MockTransport(transport))
        gateway.test({**profile(), "api_key": ""})
        gateway.list_models({**profile(), "api_key": ""})
        self.assertTrue(all("authorization" not in headers for headers in calls))
        gateway.test(profile())
        self.assertEqual(calls[-1]["authorization"], "Bearer saved-test-key")


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.settings = {**DEFAULTS, "updates": {"trusted_public_key": self.public}}

    def make_package(self, name="package.gitu", tamper=False, extra=None):
        payload = release_payload()
        if extra: payload[extra] = b"synthetic unsafe path"
        files = {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()}
        manifest = {"version": "9.0.0", "platform": "win-x64", "min_engine_version": "0.1.0", "files": files}
        signature = base64.b64encode(self.key.sign(canonical(manifest))).decode()
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("signature.ed25519", signature)
            for file, data in payload.items(): archive.writestr(file, b"tampered" if tamper else data)
        return path

    def test_signature_hash_path_and_active_audit_gates(self):
        manager = UpdateManager(self.root, self.settings, install_root=self.root / "installation", inspection_platform="win-x64")
        self.assertTrue(manager.inspect(self.make_package())["verified"])
        with self.assertRaises(UpdateError): manager.inspect(self.make_package("tampered.gitu", True))
        with self.assertRaises(UpdateError): manager.inspect(self.make_package("unsafe.gitu", extra="app/../outside.exe"))
        active = UpdateManager(self.root, self.settings, active=lambda: True, install_root=self.root)
        with self.assertRaises(UpdateError): active.install(self.make_package())
        (self.root / "installation" / "app").mkdir(parents=True)
        (self.root / "installation" / "GetItTaxed.Launcher.exe").write_bytes(b"launcher")
        previous = write_payload(self.root / "installation", content=b"old")
        staged = manager.install(self.make_package())
        self.assertTrue(staged["restart_required"])
        self.assertEqual((self.root / "installation" / "app" / "GetItTaxed.Desktop.exe").read_bytes(), previous["app/GetItTaxed.Desktop.exe"])
        self.assertTrue(Path(staged["activation_executable"]).is_file())
        journal = json.loads((self.root / "installation" / "update-transaction.json").read_text())
        self.assertEqual(journal["state"], "prepared")

    def test_different_signer_and_no_feed(self):
        wrong = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        manager = UpdateManager(self.root, {**DEFAULTS, "updates": {"trusted_public_key": base64.b64encode(wrong).decode()}})
        with self.assertRaises(UpdateError): manager.inspect(self.make_package())
        self.assertFalse(manager.check()["available"])


class EndToEndTests(unittest.TestCase):
    def test_full_offline_demo_and_cell_ledger(self):
        with tempfile.TemporaryDirectory() as temp:
            app = Application(temp)
            try:
                run = app.dispatch("demo.start", {})["run_id"]
                deadline = time.monotonic() + 90
                while run in app.active and time.monotonic() < deadline:
                    time.sleep(.05)
                record = app.record(run)
                self.assertEqual(record["status"], "verified", record.get("issues"))
                self.assertEqual(record["summary"]["repairs"], 0)
                self.assertEqual(record["summary"]["branches"], 2)
                self.assertEqual(record["summary"]["unresolved_cells"], 0)
                for path in record["reports"]:
                    book = load_workbook(path, data_only=True)
                    self.assertEqual(book["Summary"]["B1"].value, 2)
                    self.assertIn(str(book["Summary"]["B2"].value), {"300.3", "550.55"})
                    self.assertEqual(load_workbook(path)["Summary"]["B3"].value, "=B2/B1")
                started_attempts = sum(event["kind"] == "attempt.started" for event in app.ledger.events(run))
                same = app.resume(run)
                self.assertEqual(same["run_id"], run)
                deadline = time.monotonic() + 90
                while run in app.active and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertNotIn(run, app.active)
                readmitted = app.record(run)
                self.assertEqual("verified", readmitted["status"], readmitted.get("issues"))
                self.assertEqual(record["reports"], readmitted["reports"])
                self.assertEqual(started_attempts,
                                 sum(event["kind"] == "attempt.started" for event in app.ledger.events(run)))
                diagnostics = Path(temp) / "support.zip"
                app.dispatch("diagnostics.export", {"output_path": str(diagnostics)})
                with zipfile.ZipFile(diagnostics) as z:
                    self.assertNotIn("Example Trading", z.read("diagnostics.json").decode())
            finally:
                app.shutdown()

    def test_template_change_invalidates_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = create_demo(temp)
            plan = json.loads(Path(paths["plan_path"]).read_text())
            book = load_workbook(paths["template_path"])
            book["Scope and instructions"]["B4"] = "Quantity >= 25"
            book.save(paths["template_path"])
            template = inspect_template(paths["template_path"])
            with self.assertRaisesRegex(PlanError, "different template"):
                structural_plan_check(plan, template, {"tables": []})


if __name__ == "__main__":
    unittest.main()
