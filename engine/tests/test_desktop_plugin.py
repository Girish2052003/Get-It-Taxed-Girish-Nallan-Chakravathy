"""One local decision, no ZIP dependency, verifiable liveness and revocation."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from getittaxed import desktop_plugin as plugin
from getittaxed import __version__
from getittaxed.assistant_connection import _selection
from getittaxed.config import atomic_json
from getittaxed.service import Application


class DesktopPlugin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "Workspace w ą"
        self.home.mkdir()
        substitute = patch.object(Path, "home", return_value=self.home)
        substitute.start()
        self.addCleanup(substitute.stop)
        self.app = Application(self.home / "state")
        self.addCleanup(self.app.shutdown)
        self.path = _selection(self.app.data_dir)
        self.catalog = self.home / ".agents/plugins/marketplace.json"
        self.approve = dict(full_control=True, share_results=True, confirmed=True,
                            first_row_headings=False, template_path="", source_path="", output_dir="")

    def pair(self):
        return self.app.dispatch("assistant.pair", self.approve)

    def test_preparation_does_not_authorize_or_touch_host_before_approval(self):
        self.app.start_desktop_assistant()
        self.assertIsNone(self.app.control_pipe.current)
        self.assertTrue((self.path.parent / "prepared.json").exists())
        for field in ("confirmed", "full_control", "share_results"):
            for value in (False, 1, None):
                with self.assertRaises(ValueError):
                    self.app.dispatch("assistant.pair", {**self.approve, field: value})
        for method in ("assistant.export", "assistant.repair"):
            with self.assertRaises(ValueError):
                self.app.dispatch(method, {} if method.endswith("export") else {"confirmed": True})
        self.assertFalse(self.path.exists())
        self.assertFalse(self.catalog.exists())

    def test_repeated_pair_and_repair_reuse_grant_and_export_only_on_request(self):
        first = self.pair()
        self.assertEqual(first["state"], "prepared")
        self.assertIn("%20", first["install_url"])
        self.assertEqual(first["package"], "")
        self.assertFalse(list(self.home.rglob("*.zip")))
        original = self.path.read_bytes()
        self.assertTrue(self.pair()["marketplace"])
        config = Path(first["config_path"])
        self.assertEqual(hashlib.sha256(config.read_bytes()).hexdigest(), first["config_sha256"])
        config.unlink()
        self.assertEqual(self.app.dispatch("assistant.status", {})["state"], "repair")
        self.app.dispatch("assistant.repair", {"confirmed": True})
        self.assertEqual(hashlib.sha256(config.read_bytes()).hexdigest(), first["config_sha256"])
        target = self.app.dispatch("assistant.export", {})["package"]
        self.assertEqual(target, self.app.dispatch("assistant.export", {})["package"])
        self.assertEqual(self.path.read_bytes(), original)
        with zipfile.ZipFile(target) as archive:
            for name in archive.namelist():
                self.assertEqual(archive.read(name), (config.parent / name).read_bytes())
                self.assertNotIn(json.loads(original)["pipe_secret"].encode(), archive.read(name))

    def test_foreign_catalog_is_preserved_and_export_still_works(self):
        self.catalog.parent.mkdir(parents=True)
        self.catalog.write_bytes(b"broken user data")
        state = self.pair()
        self.assertEqual(state["state"], "repair")
        self.assertFalse(state["marketplace"])
        self.assertFalse(state["install_url"])
        self.assertTrue(Path(self.app.dispatch("assistant.export", {})["package"]).is_file())
        self.app.dispatch("assistant.stop", {"confirmed": True})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.catalog.read_bytes(), b"broken user data")

    def test_status_uses_current_session_version_and_recent_activity_only(self):
        self.pair()
        grant = json.loads(self.path.read_bytes())
        plugin.mark_seen(self.app.data_dir, grant)
        def state():
            return self.app.dispatch("assistant.status", {})["state"]
        self.assertEqual(state(), "active")
        monitor = self.path.parent / "connection.json"
        event = json.loads(monitor.read_bytes())
        event["last_seen_utc"] = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
        atomic_json(monitor, event)
        self.assertEqual(state(), "idle")
        atomic_json(monitor, {**event, "version": __version__ + "-old"})
        self.assertEqual(state(), "prepared")
        atomic_json(monitor, {**event, "id": "stale"})
        self.assertEqual(state(), "prepared")
        plugin.on_startup(self.app)
        self.assertEqual(grant, json.loads(self.path.read_bytes()))

    def test_emergency_stop_withdraws_even_when_activity_history_damaged(self):
        self.pair()
        log = self.path.parent / "activity.json"
        self.assertEqual(json.loads(log.read_bytes())[-1]["operation"], "assistant.pair")
        log.write_text("invalid")
        cancel = threading.Event()
        with patch.object(self.app, "workspace_cancel", cancel):
            result = self.app.dispatch("assistant.stop", {"confirmed": True})
        self.assertFalse(self.path.exists())
        self.assertTrue(cancel.is_set())
        self.assertEqual(result["cancel_requested"], 1)
        self.assertFalse(result["connected"])
        self.assertNotIn("get-it-taxed", self.catalog.read_text())
        self.assertIn("activity", result["message"])

    def test_existing_full_zip_is_not_upgraded_on_startup(self):
        old = self.app.dispatch("assistant.connect", self.approve)
        plugin.on_startup(self.app)
        self.assertFalse(self.catalog.exists())
        self.assertEqual(self.app.dispatch("assistant.status", {})["package"], old["package"])
        self.assertFalse(json.loads(self.path.read_bytes()).get("autonomous"))
        before = self.path.read_bytes()
        self.pair()
        self.assertNotEqual(self.path.read_bytes(), before)
        self.assertTrue(json.loads(self.path.read_bytes())["autonomous"])
