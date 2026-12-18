"""One local decision, no ZIP dependency, verifiable liveness and revocation."""
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from getittaxed import desktop_plugin as plugin
from getittaxed import __version__
from getittaxed.assistant_connection import _selection, serve_connection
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

    def test_matching_local_handshake_is_not_a_completed_tool_call(self):
        initial = self.pair()
        grant = json.loads(self.path.read_bytes())
        self.assertTrue(initial["marketplace"])
        self.assertFalse(initial["plugin_contact_recent"])
        self.assertFalse(initial["tool_success_recent"])

        def exchange(request):
            wire = json.dumps({"jsonrpc": "2.0", "id": 1, **request}).encode() + b"\n"
            out = io.BytesIO()
            serve_connection(self.app.data_dir, grant["id"], io.BytesIO(wire), out)
            return json.loads(out.getvalue())

        def status():
            return self.app.dispatch("assistant.status", {})

        self.assertIn("error", exchange({"method": "initialize"}))
        self.assertFalse(status()["last_contact_utc"])
        self.assertIn("result", exchange({"method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "untrusted-client-identifier", "version": "1"}}}))
        state = status()
        self.assertTrue(state["plugin_contact_recent"])
        self.assertTrue(state["last_contact_utc"])
        self.assertFalse(state["tool_success_recent"])
        self.assertFalse(state["last_seen_utc"])
        self.assertEqual(state["state"], "prepared")
        contact = self.path.parent / "mcp-contact.json"
        receipt = json.loads(contact.read_bytes())
        self.assertNotIn("untrusted-client-identifier", json.dumps(receipt))
        self.assertNotIn(grant["pipe_secret"], json.dumps(receipt))
        plugin.mark_seen(self.app.data_dir, grant)
        self.assertTrue(status()["tool_success_recent"])
        past = datetime.now(timezone.utc) - timedelta(seconds=91)
        atomic_json(contact, {**receipt, "last_contact_utc": past.isoformat()})
        self.assertFalse(status()["plugin_contact_recent"])
        self.assertTrue(status()["tool_success_recent"])
        self.assertEqual(status()["last_contact_utc"], past.isoformat())
        for invalid in ({"id": "stale"}, {"version": "older"}, {"binding_sha256": "wrong"},
                        {"last_contact_utc": "invalid"}, {"last_contact_utc": "2099-01-01T00:00:00+00:00"}):
            atomic_json(contact, {**receipt, **invalid})
            self.assertFalse(status()["last_contact_utc"])
        self.assertIn("result", exchange({"method": "ping"}))
        self.assertTrue(status()["plugin_contact_recent"])
        self.app.dispatch("assistant.disconnect", {"confirmed": True})
        self.assertFalse(status()["connected"])
        fresh = self.pair()
        self.assertFalse(fresh["last_contact_utc"])
        self.assertFalse(fresh["last_seen_utc"])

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

    def test_pairing_ignores_stale_partial_and_unreachable_audit_selections(self):
        template = self.home / "sample.xlsx"
        source = self.home / "Input"
        source.mkdir()
        template.touch()
        valid = dict(self.approve, first_row_headings=True, template_path=str(template),
                     source_path=str(source), output_dir=str(self.home / "Reports"))
        state = self.app.dispatch("assistant.pair", valid)
        self.assertEqual(state["template_path"], str(template))
        self.assertFalse(state["selection_warning"])
        uid = json.loads(self.path.read_bytes())["id"]
        template.rename(self.home / "moved.xlsx")
        for choice in [valid, dict(valid, source_path=""), dict(valid, output_dir=""),
                       dict(valid, source_path=str(self.home / "Unavailable")),
                       dict(valid, template_path=r"\\unavailable\stale\book.xlsx")]:
            with self.subTest(selection=choice):
                result = self.app.dispatch("assistant.pair", choice)
                self.assertTrue(result["marketplace"])
                self.assertTrue(result["selection_warning"])
                grant = json.loads(self.path.read_bytes())
                self.assertNotEqual(uid, grant["id"])
                for key in ("template_path", "source_path", "output_dir", "first_row_headings"):
                    self.assertFalse(result[key])
                    self.assertFalse(grant[key])
                self.assertNotIn(str(template), result["selection_warning"])
        template.touch()
        state = self.app.dispatch("assistant.status", {})
        self.assertTrue(state["selection_warning"])
        self.assertFalse(state["template_path"])
        self.assertFalse(self.app.dispatch("assistant.repair", {"confirmed": True})["template_path"])
        self.assertFalse(self.app.dispatch("assistant.pair", valid)["selection_warning"])

    def test_file_free_pair_does_not_inspect_saved_inputs_or_weaken_zip_validation(self):
        with patch("getittaxed.assistant_connection.Workspace._preflight", side_effect=OSError) as preflight:
            self.assertTrue(self.pair()["marketplace"])
            preflight.assert_not_called()
            args = dict(self.approve, template_path=str(self.home / "unavailable.xlsx"),
                        source_path=str(self.home / "data"), output_dir=str(self.home / "output"))
            self.assertTrue(self.app.dispatch("assistant.pair", args)["selection_warning"])
            with self.assertRaises(OSError):
                self.app.dispatch("assistant.connect", args)
            with self.assertRaises(ValueError):
                self.app.dispatch("assistant.pair", dict(args, first_row_headings=1))
            self.assertFalse(self.pair()["selection_warning"])

    def test_stalled_local_drive_cannot_authorize_after_pairing_returns(self):
        from getittaxed.assistant_connection import _optional_inputs
        wait = threading.Event()
        args = dict(self.approve, template_path=str(self.home / "demo.xlsx"),
                    source_path=str(self.home / "data"), output_dir=str(self.home / "output"))
        try:
            with patch("getittaxed.assistant_connection.Workspace._preflight", side_effect=lambda: wait.wait(5)):
                result = _optional_inputs(self.app.data_dir, args, timeout=.05)
                self.assertTrue(result["selection_warning"])
                self.assertFalse(result["template_path"])
        finally:
            wait.set()
        self.assertFalse(self.path.exists())
