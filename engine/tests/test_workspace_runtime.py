"""Public service exercises of shared limits and recovery, without credential access."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import DEFAULTS, _replace_with_retry, atomic_json
from getittaxed.service import Application
from getittaxed.workspace_settings import RUNTIME, Profiles


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)
        self.path = self.app.store.path
        self.backup = Profiles(self.app).root / "runtime-recovery.json"
        self.original = copy.deepcopy(DEFAULTS)
        self.original.update(
            task_timeout_seconds=6.125,
            run_timeout_seconds=650,
            max_workers=8,
            planning_page_bytes=12000,
            max_tokens_per_run=65432,
            max_tool_calls=12,
            roles={"planner": "SharedLocal"},
            profiles=[
                {"id": "SharedLocal", "protocol": "ollama", "base_url": "http://127.0.0.1:5050", "model": "LocalOnly"}
            ],
            model_discovery={"auto_refresh": False, "auto_capabilities": False, "refresh_minutes": 380},
        )
        self.original["updates"].update(manifest_url="", feed_configured=True)
        atomic_json(self.path, self.original)

    def call(self, group="runtime", **params):
        return self.app.dispatch("workspace.reset", dict(mode="deterministic", group=group, **params))

    def apply(self, group="runtime", **params):
        token = self.call(group, preview=True, **params)["preview"]["token"]
        return self.call(group, confirmation=token, **params)

    def test_exact_restore_and_restart_preserve_models_privacy_and_overrides(self):
        self.app.dispatch("intelligence.configure", {"config": {"auto_learn": False, "behavior_enabled": False}})
        permission = self.app.intelligence.config()
        self.app.dispatch(
            "workspace.save", {"mode": "deterministic", "values": {"max_workers": 2, "worker_selection": "manual"}}
        )
        profile = Profiles(self.app).path
        previous = profile.read_bytes()
        original = self.path.read_bytes()
        with patch.object(self.app.store, "credentials") as vault:
            response = self.call(preview=True)
            self.assertEqual(original, self.path.read_bytes())
            self.assertFalse(self.backup.exists())
            preview = response["preview"]
            self.assertEqual(set(RUNTIME), {change["key"] for change in preview["changes"]})
            self.assertNotIn("SharedLocal", json.dumps(preview))
            with self.assertRaises(ValueError):
                self.call()
            restored = self.call(confirmation=preview["token"])
            self.assertTrue(restored["runtime_undo_available"])
            self.assertEqual(2, restored["effective"]["max_workers"])
            self.assertEqual("manual", restored["effective"]["worker_selection"])
            self.assertEqual("automatic", restored["inherited"]["worker_selection"])
            self.assertEqual([], vault.mock_calls)
        self.assertEqual(previous, profile.read_bytes())
        self.assertEqual(permission, self.app.intelligence.config())
        expected = {
            **self.original,
            **{key: DEFAULTS[key] for key in RUNTIME},
            "worker_selection": "automatic",
            "planning_page_selection": "automatic",
        }
        self.assertEqual(expected, json.loads(self.path.read_text()))
        self.assertNotIn("SharedLocal", self.backup.read_text())
        self.assertNotIn("127.0.0.1", self.backup.read_text())
        self.app.shutdown()
        self.app = Application(self.root)
        self.addCleanup(self.app.shutdown)
        self.assertTrue(self.app.dispatch("workspace.settings", {})["runtime_undo_available"])
        self.assertFalse(self.apply("runtime_undo")["runtime_undo_available"])
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual(previous, profile.read_bytes())
        self.assertEqual(permission, self.app.intelligence.config())
        with self.assertRaises(ValueError):
            self.call("runtime_undo", preview=True)

    def test_interruption_before_commit_and_after_replacement(self):
        original = self.path.read_bytes()

        def pre_commit(source, destination):
            if destination == self.path:
                raise OSError("interrupted before replacement")
            _replace_with_retry(source, destination)

        def post_commit(source, destination):
            _replace_with_retry(source, destination)
            if destination == self.path:
                raise OSError("interrupted after replacement")

        with patch("getittaxed.config._replace_with_retry", side_effect=OSError), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(original, self.path.read_bytes())
        with patch("getittaxed.config._replace_with_retry", side_effect=pre_commit), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(original, self.path.read_bytes())
        self.assertFalse(self.app.dispatch("workspace.settings", {})["runtime_undo_available"])
        with patch("getittaxed.config._replace_with_retry", side_effect=post_commit), self.assertRaises(OSError):
            self.apply()
        self.assertTrue(self.app.dispatch("workspace.settings", {})["runtime_undo_available"])
        after = self.path.read_bytes()
        with patch("getittaxed.config._replace_with_retry", side_effect=pre_commit), self.assertRaises(OSError):
            self.apply("runtime_undo")
        self.assertEqual(after, self.path.read_bytes())
        self.apply("runtime_undo")
        self.assertEqual(original, self.path.read_bytes())

    def test_stale_preview_outdated_recovery_and_malformed_requests(self):
        token = self.call(preview=True)["preview"]["token"]
        for invalid in ({"all_modes": True}, {"clear_history": True}, {"key": "theme"}, {"category": "Forecast"}):
            with self.assertRaises(ValueError):
                self.call(preview=True, **invalid)
        with patch.object(self.app, "intelligence_busy", True), self.assertRaises(ValueError):
            self.call(confirmation=token)
        atomic_json(self.path, {**self.original, "network_mode": "local"})
        previous = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.call(confirmation=token)
        self.assertEqual(previous, self.path.read_bytes())
        self.apply()
        record = json.loads(self.backup.read_text())
        record["limits"]["roles"] = {"planner": "Other"}
        atomic_json(self.backup, record)
        with self.assertRaises(ValueError):
            self.call("runtime_undo", preview=True)
        record["limits"].pop("roles")
        atomic_json(self.backup, record)
        token = self.call("runtime_undo", preview=True)["preview"]["token"]
        atomic_json(self.path, {**json.loads(self.path.read_text()), "network_mode": "offline"})
        previous = self.path.read_bytes()
        self.assertFalse(self.app.dispatch("workspace.settings", {})["runtime_undo_available"])
        with self.assertRaises(ValueError):
            self.call("runtime_undo", confirmation=token)
        self.assertEqual(previous, self.path.read_bytes())

    def test_missing_and_legacy_file_preserve_automatic_and_manual_semantics(self):
        self.path.unlink()
        self.assertEqual([], self.call(preview=True)["preview"]["changes"])
        self.assertFalse(self.apply()["runtime_undo_available"])
        self.assertFalse(self.path.exists())
        legacy = {"version": 1, "allow_remote_ai": False}
        atomic_json(self.path, legacy)
        self.assertEqual("automatic", self.apply()["effective"]["worker_selection"])
        self.assertEqual("manual", self.apply("runtime_undo")["effective"]["worker_selection"])
        self.assertEqual(legacy, json.loads(self.path.read_text()))
