"""Public protocol and transaction tests for Maximum Experience workspace profiles."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import atomic_json
from getittaxed.intelligence.store import digest
from getittaxed.modes import MODES
from getittaxed.service import Application
from getittaxed.workspace_settings import Profiles, forecast_options


class MaximumProfiles(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root / "state")
        self.addCleanup(self.app.shutdown)
        self.call = self.app.dispatch

    def request(self, method="settings", **params):
        return self.call("workspace." + method, params)

    def apply(self, method="save", **params):
        preview = self.request(method, **params, preview=True)["preview"]
        self.assertIn("consequences", preview)
        return self.request(method, **params, confirmation=preview["token"])

    def test_complete_mode_specific_registry_and_default_execution_isolation(self):
        with (
            patch.object(self.app.store.credentials, "get", side_effect=AssertionError),
            patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError),
        ):
            for mode in MODES:
                info = self.request(mode=mode)
                self.assertEqual(list(range(1, 51)), [c["id"] for c in info["categories"]])
                self.assertTrue(all(c["destination"] and c["description"] for c in info["categories"]))
                controls = {item["key"]: item for c in info["categories"] for item in c["controls"]}
                self.assertEqual("offline", controls["network_mode"]["default"])
                self.assertFalse(controls["allow_remote_ai"]["default"])
                self.assertIn("behavior_enabled", controls)
                self.assertFalse(set(controls) & {"api_key", "organization_id", "user_id", "endpoint"})
                keys = {f["key"] for f in info["schema"]}
                self.assertEqual(keys, {k for c in info["categories"] for k in c["keys"]})
                self.assertEqual(keys, set(info["defaults"]))
                self.assertEqual(keys, set(info["effective"]))
                self.assertEqual(info["defaults"], info["effective"])
                self.assertEqual({}, info["saved"])
                for field in info["schema"]:
                    self.assertIn(mode, field["modes"])
                    self.assertTrue(field["description"])
                    self.assertEqual(info["factory_version"], field["factory_version"])
                    self.assertTrue(set(field["depends_on"]) <= keys)
                self.assertEqual(mode != "deterministic", "planner_profile" in keys)
                actual = info["effective"]
                self.assertEqual(
                    ("maximum", "system", "#3956DC", "automatic", "auto", 0),
                    tuple(
                        actual[k]
                        for k in ("adaptation_level", "theme", "accent", "worker_selection", "frequency", "horizon")
                    ),
                )
                self.assertTrue(
                    all(
                        actual[k]
                        for k in (
                            "adaptive_contrast",
                            "adaptive_layout",
                            "dynamic_components",
                            "show_charts",
                            "auto_evidence",
                        )
                    )
                )
                self.assertFalse(any(actual[k] for k in ("personalize_ui", "remember_history", "track_forecasts")))
                self.assertEqual({}, forecast_options(actual))
                json.dumps(info, allow_nan=False)
            self.assertEqual("deterministic", self.call("workspace.run", {"prompt": "help"})["mode"])
            for key in (
                "planner_profile",
                "max_tokens_per_run",
                "allow_remote_ai",
                "network_mode",
                "disable_verification",
                "api_key",
            ):
                with self.assertRaises(ValueError):
                    self.request("save", mode="deterministic", values={key: True})

    def test_search_levels_and_local_multi_change_instruction_require_exact_preview(self):
        simple, advanced, expert = (
            {f["key"] for f in self.request(level=level)["schema"]} for level in ("simple", "advanced", "expert")
        )
        self.assertTrue(simple < advanced < expert)
        self.assertIn("font_size", {f["key"] for f in self.request(search="How do I make text bigger?")["schema"]})
        self.assertIn(
            "Credentials and endpoints", {f["label"] for f in self.request(search="credentials")["categories"]}
        )
        with patch("getittaxed.workspace.ProviderGateway", side_effect=AssertionError):
            phrase = "Use a blue accent and reduce motion"
            review = self.request("save", instruction=phrase, preview=True)
            self.assertEqual("#3956DC", review["effective"]["accent"])
            self.assertEqual({"accent", "motion"}, {r["key"] for r in review["preview"]["changes"]})
            self.assertFalse(Profiles(self.app).path.exists())
            with self.assertRaises(ValueError):
                self.request("save", instruction=phrase)
            with self.assertRaises(ValueError):
                self.request("save", instruction="Set theme to dark", confirmation=review["preview"]["token"])
            self.request("save", values={"theme": "light"})
            with self.assertRaises(ValueError):
                self.request("save", instruction=phrase, confirmation=review["preview"]["token"])
            applied = self.apply(instruction=phrase)["effective"]
            self.assertEqual(("#2563EB", "reduced"), (applied["accent"], applied["motion"]))
            self.assertEqual(16, self.apply(instruction="increase font size by 2")["effective"]["font_size"])
            self.assertFalse(self.apply(instruction="turn off charts")["effective"]["show_charts"])
            for command in (
                "turn on personalization",
                "enable remember history",
                "disable independent verification",
                "set theme to light and change network to cloud",
                "set theme to light and set theme to dark",
                "set max workers to 2%",
                "set accent to javascript:bad",
            ):
                with self.subTest(command=command), self.assertRaises(ValueError):
                    self.request("save", instruction=command, preview=True)

    def test_four_layers_isolation_inheritance_duplication_and_undo(self):
        scope = {"mode": "hybrid", "company": "Synthetic One", "workspace_id": "Research"}
        self.request("save", scope="global", values={"font_size": 15})
        self.request("save", mode="hybrid", values={"font_size": 17, "remember_history": True})
        self.request("save", mode="hybrid", company="Synthetic One", values={"font_size": 19})
        custom = self.request("save", **scope, values={"font_size": 21})
        self.assertEqual(
            [14, 19, 21, 21], [custom[k]["font_size"] for k in ("defaults", "inherited", "saved", "effective")]
        )
        self.assertEqual("workspace", custom["origins"]["font_size"])
        self.assertEqual(15, self.request()["effective"]["font_size"])
        self.assertEqual(
            17, self.request(mode="hybrid", company="Synthetic Two", workspace_id="Research")["effective"]["font_size"]
        )
        self.assertEqual(
            19, self.request(mode="hybrid", company="Synthetic One", workspace_id="Other")["effective"]["font_size"]
        )
        copied = self.apply(
            mode="deterministic", company="Synthetic One", workspace_id="Research", copy_from_mode="hybrid"
        )
        self.assertEqual(21, copied["effective"]["font_size"])
        self.assertFalse(copied["effective"]["remember_history"])
        self.assertNotIn("Synthetic One", Profiles(self.app).path.read_text())
        self.assertEqual(19, self.request("reset", **scope, key="font_size")["effective"]["font_size"])
        with self.assertRaises(ValueError):
            self.request("save", mode="agentic", preset="undo", preview=True)
        self.assertEqual(21, self.apply(**scope, preset="undo")["effective"]["font_size"])
        self.assertFalse(self.request(**scope)["undo_available"])

    def test_dependent_adaptation_locks_retain_manual_choices(self):
        locked = self.request(
            "save", values={"lock_layout": True, "adaptation_level": "static", "recommendation_frequency": "frequent"}
        )
        for key in ("dynamic_components", "adaptive_layout", "auto_evidence"):
            self.assertFalse(locked["effective"][key])
            self.assertTrue(locked["configured"][key])
            self.assertIn(key, locked["reasons"])
        self.assertEqual("off", locked["effective"]["recommendation_frequency"])
        for level, want in (
            ("minimal", "occasional"),
            ("balanced", "normal"),
            ("advanced", "frequent"),
            ("maximum", "frequent"),
        ):
            entry = self.request("save", values={"adaptation_level": level})
            self.assertEqual(want, entry["effective"]["recommendation_frequency"])
            self.assertFalse(entry["effective"]["adaptive_layout"])
            self.assertTrue(entry["effective"]["dynamic_components"])
        self.assertTrue(self.request("reset", key="lock_layout")["effective"]["adaptive_layout"])

    def test_deadlines_accept_bounded_fractional_seconds_in_all_modes(self):
        for mode in MODES:
            values = {"task_timeout_seconds": 71.5, "run_timeout_seconds": 602.125}
            profile = self.request("save", mode=mode, values=values)
            self.assertEqual(values, profile["saved"])
            self.assertEqual(set(values), {f["key"] for f in profile["schema"] if f["type"] == "number"})
            self.assertEqual(71.5, Profiles(self.app).execution(mode, {})["task_timeout_seconds"])
            changed = self.apply(mode=mode, instruction="set task timeout seconds to 8.125")
            self.assertEqual(8.125, changed["effective"]["task_timeout_seconds"])
            for invalid in (False, 0.9999, 604800.01, float("nan"), float("inf"), "71.5"):
                with self.assertRaises(ValueError):
                    self.request("save", mode=mode, values={"task_timeout_seconds": invalid})

    def test_partial_reset_never_enables_tracking_through_parent_inheritance(self):
        consent = {"remember_history": True, "personalize_ui": True, "track_forecasts": True}
        self.request("save", values=consent)
        refused = dict.fromkeys(consent, False)
        self.request("save", company="A", values={**refused, "font_size": 18})
        for args in ({"key": "remember_history"}, {"category": "Interaction history"}, {"group": "intelligence"}, {}):
            profile = self.apply("reset", company="A", **args)
            self.assertFalse(any(profile["effective"][key] for key in consent))
        self.assertEqual(refused, profile["saved"])
        self.assertEqual(consent, self.request()["saved"])

    def test_noop_preserves_undo_across_scopes_and_revisions(self):
        state = self.request("save", mode="agentic", values={"theme": "dark"})
        previous = Profiles(self.app).path.read_bytes()
        self.request("save", company="Empty", values={})
        self.request("reset", workspace_id="New", key="font_size")
        self.assertEqual(previous, Profiles(self.app).path.read_bytes())
        with self.assertRaises(ValueError):
            self.request("save", revision=state["revision"] - 1, values={"theme": "light"})
        self.assertEqual("system", self.apply(mode="agentic", preset="undo")["effective"]["theme"])

    def test_composite_appearance_request_never_conveys_behavior_permissions(self):
        text = (
            "Make the interface dark, use a blue accent, reduce visual animations, increase the text size, "
            "make tables more compact and remember these settings for future audits."
        )
        expected = {"theme": "dark", "accent": "#2563EB", "motion": "reduced", "font_size": 15, "density": "compact"}
        for mode in MODES:
            proposal = self.request("save", mode=mode, instruction=text, preview=True)["preview"]
            self.assertEqual(expected, {item["key"]: item["after"] for item in proposal["changes"]})
            saved = self.request("save", mode=mode, instruction=text, confirmation=proposal["token"])
            self.assertEqual(expected, saved["saved"])
            self.assertFalse(
                any(saved["effective"][k] for k in ("personalize_ui", "remember_history", "track_forecasts"))
            )
            with self.assertRaises(ValueError):
                self.request("save", mode=mode, instruction=text + " and permit tracking", preview=True)

    def test_history_permission_suggestions_rejection_recovery_and_namespace(self):
        self.request("save", values={"personalize_ui": True, "remember_history": True})
        profile = Profiles(self.app)
        for _ in range(2):
            profile.history("deterministic", {}, {"action": "forecast", "prompt": "synthetic"})
        self.assertIsNone(profile.suggest("deterministic", {}, "forecast"))
        self.call(
            "intelligence.configure",
            {
                "config": {
                    "behavior_enabled": True,
                    "behavior_personalization": True,
                    "enabled": True,
                    "auto_learn": True,
                }
            },
        )

        def suggestion():
            return Profiles(self.app).suggest("deterministic", {}, "forecast")

        self.assertEqual({"preferred_component": "chart"}, suggestion()["changes"])
        self.assertIn("2 forecast", suggestion()["reason"])
        self.assertIsNone(Profiles(self.app).suggest("deterministic", {"workspace_id": "B"}, "forecast"))
        self.apply(preset="reject", action="forecast")
        self.assertIsNone(suggestion())
        self.apply(preset="undo")
        self.assertIsNotNone(suggestion())
        self.request("save", values={"lock_components": True})
        self.assertIsNone(suggestion())
        self.apply("reset", group="intelligence")
        self.assertIsNone(suggestion())
        self.assertEqual(2, len(profile.history("deterministic", {})))

    def test_activation_and_multiple_forecasting_resolutions(self):
        current = self.request(
            "save",
            values={
                "frequency": "minutely",
                "horizon": 52600000,
                "interval_size": 52600000,
                "working_days": "1,2,3,4,5",
                "holidays": "2000-02-29,2100-03-01",
                "rolling_days": 8,
                "frequencies": "weekly,monthly",
            },
        )["effective"]
        self.assertEqual(52600000, current["horizon"])
        self.assertEqual(
            {
                "frequencies": ["minutely", "weekly", "monthly"],
                "working_days": [1, 2, 3, 4, 5],
                "holidays": ["2000-02-29", "2100-03-01"],
            },
            forecast_options(current),
        )
        self.assertEqual(8, forecast_options(dict(current, frequency="rolling"))["rolling_days"])
        self.assertEqual(52600000, forecast_options(dict(current, frequency="custom"))["interval_size"])
        self.assertEqual(0, self.request("save", values={"horizon": 0})["effective"]["horizon"])

    def test_invalid_transactions_leave_previous_bytes_and_all_layers_usable(self):
        self.request("save", company="A", workspace_id="B", values={"theme": "scheduled", "light_hour": 9})
        profile = Profiles(self.app)
        previous = profile.path.read_bytes()
        for bad in (
            {"theme": "dark", "font_size": False},
            {"text_scale_pct": 75},
            {"accent": "#12X456"},
            {"chart_currency": "USD20"},
            {"chart_currency": "javascript"},
            {"dashboard_layout": "chart:12,chart:22,"},
            {"dashboard_layout": "chart:99,"},
            {"font_family": "http://example.test/"},
            {"working_days": "1,1"},
            {"working_days": ""},
            {"holidays": "2100-02-29"},
            {"custom_boundaries": "2026-03-01,2025-03-02"},
            {"frequencies": "monthly,unknown"},
            {"horizon": -1},
            {"dark_hour": 9},
        ):
            with self.subTest(values=bad), self.assertRaises(ValueError):
                self.request("save", values=bad)
            self.assertEqual(previous, profile.path.read_bytes())
        for method, bad in (
            ("reset", {"typo": 1}),
            ("reset", {"all_modes": False}),
            ("reset", {"all_modes": True}),
            ("save", {"copy_from_mode": None, "preview": True}),
            ("save", {"values": {"theme": "dark"}, "level": "unknown"}),
        ):
            with self.assertRaises(ValueError):
                self.request(method, **bad)
            self.assertEqual(previous, profile.path.read_bytes())

    def test_scope_and_factory_reset_atomic_interruption_and_recovery(self):
        protected = [self.root / name for name in ("source.csv", "audit.xlsx", "credential-marker", "learning-marker")]
        for p in protected:
            p.write_bytes(b"synthetic fixture")
        self.request(
            "save", values={"adaptation_level": "static", "theme": "dark", "horizon": 1200, "remember_history": True}
        )
        self.request("save", mode="agentic", values={"theme": "light"})
        self.request("save", mode="hybrid", company="A", workspace_id="Q", values={"font_size": 28})
        profile = Profiles(self.app)
        profile.history("deterministic", {}, {"action": "analytics", "prompt": "Synthetic question"})
        history = profile.history_path("deterministic", {})
        protected.append(history)
        baseline = [p.read_bytes() for p in protected]
        adjusted = self.apply("reset", group="appearance")["effective"]
        self.assertEqual(
            ("static", "system", 1200), (adjusted["adaptation_level"], adjusted["theme"], adjusted["horizon"])
        )
        self.assertEqual("maximum", self.apply("reset", group="intelligence")["effective"]["adaptation_level"])
        previous = profile.path.read_bytes()
        review = self.request("reset", all_modes=True, preview=True)
        keys = [row["key"] for row in review["preview"]["changes"]]
        self.assertTrue(any(key.startswith("agentic ") and key.endswith("theme") for key in keys))
        self.assertTrue(any(key.startswith("hybrid ") and key.endswith("font_size") for key in keys))
        with (
            patch("getittaxed.config._replace_with_retry", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            self.request("reset", all_modes=True, confirmation=review["preview"]["token"])
        self.assertEqual(previous, profile.path.read_bytes())
        restored = self.request("reset", all_modes=True, confirmation=review["preview"]["token"])
        self.assertEqual("maximum", restored["effective"]["adaptation_level"])
        self.assertEqual(restored["defaults"], restored["effective"])
        self.assertEqual({}, self.request(mode="hybrid", company="A", workspace_id="Q")["saved"])
        self.assertEqual({}, self.request(mode="agentic")["saved"])
        self.assertEqual(baseline, [p.read_bytes() for p in protected])
        self.apply(preset="undo")
        self.assertEqual("light", self.request(mode="agentic")["effective"]["theme"])

    def test_legacy_migration_and_permission_safe_exports(self):
        profile = Profiles(self.app)
        old = profile.root / "profiles.json"
        atomic_json(
            old,
            {"version": 1, "global": {"theme": "dark"}, "profiles": {"deterministic": {"horizon": 6}}, "companies": {}},
        )
        original = old.read_bytes()
        self.assertEqual(6, self.request()["effective"]["horizon"])
        self.request("save", values={"remember_history": True, "track_forecasts": True, "personalize_ui": True})
        self.assertEqual(original, old.read_bytes())
        path = self.root / "backup.json"
        self.request(export_path=str(path))
        exported = json.loads(path.read_text())
        self.assertEqual({"theme": "dark", "horizon": 6}, exported["values"])
        self.assertEqual(2, exported["schema"])
        self.request("reset")
        self.assertEqual(6, self.apply(import_path=str(path))["effective"]["horizon"])
        self.assertFalse(self.request()["effective"]["remember_history"])
        for values in ({"horizon": 6, "personalize_ui": True}, {"unknown": 1}, {"default_mode": "agentic"}):
            atomic_json(path, {"schema": 1, "mode": "deterministic", "values": values, "sha256": digest(values)})
            with self.assertRaises(ValueError):
                self.request("save", import_path=str(path))

    def test_resource_advice_preserves_explicit_choices(self):
        with patch(
            "getittaxed.workspace_settings.recommend_workers",
            return_value={"recommended_workers": 1, "memory": {"available_bytes": 500 * 1024**2}},
        ):
            initial = self.request("save", values={"worker_selection": "manual", "max_workers": 4, "material": "glass"})
            self.assertEqual(1, initial["recommended"]["max_workers"])
            self.assertEqual("solid", initial["recommended"]["material"])
            self.assertEqual(4, initial["effective"]["max_workers"])
            advised = self.apply(preset="recommended")
            self.assertEqual("glass", advised["effective"]["material"])
            self.assertEqual("reduced", advised["effective"]["motion"])
            self.assertFalse(advised["effective"]["gradients"])
