"""Profile repair and consent checks using disposable application state."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.config import SettingsStore, check_endpoint
from getittaxed.modes import MODES
from getittaxed.service import Application, _network_policy
from getittaxed.workspace_settings import Profiles


class ProfileRecovery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch

    def request(self, method="settings", **arguments):
        return self.call("workspace." + method, arguments)

    def test_removed_routes_are_repairable_without_switching_providers(self):
        providers = [{"id": name, "model": name, "protocol": "openai_chat", "base_url": "http://127.0.0.1:9/v1"}
                     for name in ("shared", "specific")]
        shared = dict.fromkeys(("planner", "verifier", "repair"), "shared")
        self.app.store.save({"profiles": providers, "roles": shared})
        for mode in ("agentic", "hybrid"):
            self.request("save", mode=mode, values={"planner_profile": "specific", "theme": "dark"})
            self.request("save", mode=mode, company="A", values={"repair_profile": "specific"})
        self.app.store.save({"profiles": providers[:1], "roles": shared})
        self.app.shutdown()
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch
        with patch.object(self.app.store.credentials, "get", side_effect=AssertionError), \
                patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError):
            for mode in ("agentic", "hybrid"):
                with self.subTest(mode=mode):
                    view = self.request(mode=mode)
                    self.assertEqual("specific", view["configured"]["planner_profile"])
                    self.assertIn("unavailable", view["reasons"]["planner_profile"])
                    selector = next(f for f in view["schema"] if f["key"] == "planner_profile")
                    self.assertIn("specific", selector["options"])
                    self.assertNotIn("127.0.0.1", json.dumps(view))
                    self.request("save", mode=mode, values={"font_size": 22})
                    with self.assertRaises(ValueError):
                        self.request("save", mode=mode, values={"planner_profile": "specific"})
                    with self.assertRaises(ValueError):
                        self.request("save", mode=mode, values={"planner_profile": "other"})
                    with self.assertRaises(ValueError):
                        Profiles(self.app).execution(mode, {})
                    with self.assertRaises(ValueError):
                        self.call("audit.profile", {"execution_mode": mode, "company": "A"})
                    saved = self.request("reset", mode=mode, key="planner_profile")
                    self.assertEqual({"theme": "dark", "font_size": 22}, saved["saved"])
                    self.assertEqual(shared, Profiles(self.app).execution(mode, {})["roles"])
                    with self.assertRaises(ValueError):
                        Profiles(self.app).execution(mode, {"company": "A"})
                    self.request("save", mode=mode, company="A", values={"repair_profile": "shared"})
                    self.assertEqual(shared, Profiles(self.app).execution(mode, {"company": "A"})["roles"])
            self.assertNotIn("planner_profile", self.request(mode="deterministic")["editing"])

    def test_editor_and_relative_changes_target_global_layer_even_under_mode_override(self):
        self.request("save", scope="global", values={"font_size": 12, "remember_history": True})
        for index, mode in enumerate(MODES):
            self.request("save", mode=mode, values={"font_size": 21 + index, "remember_history": False})
            view = self.request(mode=mode, scope="global")
            self.assertEqual(12, view["editing"]["font_size"])
            self.assertTrue(view["editing"]["remember_history"])
            self.assertEqual(21 + index, view["effective"]["font_size"])
            self.assertFalse(view["effective"]["remember_history"])
            args = dict(mode=mode, scope="global", instruction="increase font size by 1")
            preview = self.request("save", **args, preview=True)["preview"]
            self.assertEqual(13, preview["changes"][0]["saved"])
            restored = self.request("save", **args, confirmation=preview["token"])
            self.assertEqual(13, restored["saved"]["font_size"])
            self.assertEqual(21 + index, restored["effective"]["font_size"])
            self.request("save", scope="global", values={"font_size": 12})

    def test_global_undo_consent_is_visible_even_when_this_mode_refuses(self):
        self.request("save", scope="global", values={"remember_history": True})
        self.request("save", mode="deterministic", values={"remember_history": False})
        review = self.request("reset", all_modes=True, preview=True)["preview"]
        self.assertTrue(any("global" in c["key"] and "remember_history" in c["key"] and c["before"] is True
                            for c in review["changes"]))
        self.request("reset", all_modes=True, confirmation=review["token"])
        undo = self.request("save", preset="undo", preview=True)["preview"]
        self.assertTrue(any("global" in c["key"] and "remember_history" in c["key"] and c["after"] is True
                            for c in undo["changes"]))
        self.assertTrue(any("remember_history" in msg for msg in undo["consequences"]))
        self.request("save", preset="undo", confirmation=undo["token"])
        self.assertFalse(self.request(mode="deterministic")["effective"]["remember_history"])
        self.assertTrue(self.request(mode="hybrid")["effective"]["remember_history"])

    def test_deterministic_reset_cannot_remove_hidden_assisted_mode_budgets(self):
        bounds = {"max_tokens_per_run": 97, "max_tool_calls": 2, "planning_page_bytes": 3096}
        self.request("save", mode="agentic", scope="global", values={**bounds, "theme": "dark"})
        context = dict(mode="deterministic", scope="global")
        review = self.request("reset", **context, preview=True)["preview"]
        self.assertEqual(["theme"], [c["key"] for c in review["changes"]])
        self.request("reset", **context, confirmation=review["token"])
        for mode in ("hybrid", "agentic"):
            self.assertEqual(bounds, self.request(mode=mode, scope="global")["saved"])
            actual = Profiles(self.app).execution(mode, {})
            self.assertEqual(bounds, {key: actual[key] for key in bounds})
        full = self.request("reset", **context, all_modes=True, preview=True)["preview"]
        for key in bounds:
            self.assertTrue(any("global" in c["key"] and c["key"].endswith(key) for c in full["changes"]))
        self.request("reset", **context, all_modes=True, confirmation=full["token"])
        self.assertEqual({}, self.request(mode="agentic", scope="global")["saved"])

    def test_learning_permission_changes_effective_tracking_without_erasing_the_preference(self):
        self.call("intelligence.configure", {"config": {"enabled": True, "auto_learn": False}})
        for mode in MODES:
            view = self.request("save", mode=mode, values={"track_forecasts": True})
            self.assertTrue(view["saved"]["track_forecasts"])
            self.assertFalse(view["effective"]["track_forecasts"])
            self.assertIn("track_forecasts", view["reasons"])
        self.call("intelligence.configure", {"config": {"enabled": True, "auto_learn": True}})
        for mode in MODES:
            self.assertTrue(self.request(mode=mode)["effective"]["track_forecasts"])

    def test_duplicate_or_mistyped_policy_never_grants_network_access(self):
        store = SettingsStore(self.root)
        with patch.object(store.credentials, "status", side_effect=AssertionError):
            for raw in ('{"allow_remote_ai":false,"allow_remote_ai":true}',
                        '{"network_mode":"offline","network_mode":"online"}',
                        '{"updates":{"auto_check":false,"auto_check":true}}',
                        '{"updates":{"auto_download":1}}', '{"model_discovery":{"auto_refresh":"false"}}',
                        '{"allow_remote_ai":"false"}', '{"allow_remote_ai":1}', '{"version":true}'):
                store.path.write_text(raw, encoding="utf-8")
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    store.public_config()
                self.assertEqual(raw, store.path.read_text(encoding="utf-8"))
            legacy = '{"model_discovery":{"auto_refresh":false},"updates":{"auto_check":false}}'
            store.path.write_text(legacy, encoding="utf-8")
            self.assertFalse(store.public_config()["model_discovery"]["auto_refresh"])
            self.assertFalse(store.public_config()["allow_remote_ai"])
            self.assertEqual(legacy, store.path.read_text(encoding="utf-8"))

    def test_resume_needs_two_explicit_boolean_consents(self):
        authorized = {"allow_remote_ai": True, "network_mode": "online"}
        endpoint = "https://example.invalid/v1"
        for value in (1, "false", "true", [True], {"authorized": True}):
            saved = dict(authorized, allow_remote_ai=value)
            with self.subTest(value=value):
                self.assertFalse(_network_policy(authorized, saved)["allow_remote_ai"])
                self.assertFalse(_network_policy(saved, authorized)["allow_remote_ai"])
                with self.assertRaises(ValueError):
                    check_endpoint(endpoint, saved)
        self.assertTrue(_network_policy(authorized, authorized)["allow_remote_ai"])
        check_endpoint(endpoint, authorized)
