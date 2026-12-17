"""Simulate local ChatGPT caches and abrupt process loss only in disposable profiles."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from getittaxed import __version__, desktop_plugin as plugin, personal_marketplace as market
from getittaxed.assistant_connection import _selection, serve_connection
from getittaxed.control_service import Control
from getittaxed.service import Application


class PluginLifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.app = Application(self.home / "state")
        self.addCleanup(self.app.shutdown)
        self.path = _selection(self.app.data_dir)
        self.catalog = self.home / ".agents/plugins/marketplace.json"
        self.root = self.home / market.SOURCE
        self.options = dict(full_control=True, share_results=True, confirmed=True,
                            first_row_headings=False, template_path="", source_path="", output_dir="")
        self.assertEqual(plugin.on_startup(self.app)["maintenance"], "not_authorized")
        self.approved = self.app.dispatch("assistant.pair", self.options)
        self.original = self.path.read_bytes()
        self.grant = json.loads(self.original)
        self.files = plugin.bound_files(self.grant["id"])
        self.cache = self.home / ".codex/plugins/cache/local-personal/get-it-taxed"

    def status(self):
        return self.app.dispatch("assistant.status", {})

    def simulate_cache(self, files=None, label="local"):
        directory = self.cache / label
        for name, value in (self.files if files is None else files).items():
            file = directory / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(value)
        return directory

    def test_activity_and_version_come_from_live_tools_not_cache_presence(self):
        self.assertEqual(self.approved["cache_state"], "missing")
        self.simulate_cache()
        state = self.status()
        self.assertEqual(state["state"], "prepared")
        self.assertEqual(state["cache_state"], "current")
        self.assertFalse(state["refresh_required"])
        self.assertEqual(state["lifecycle"]["cache"]["copies"][0]["config_sha256"],
                         hashlib.sha256(self.files["mcp.json"]).hexdigest())
        control = Control(self.app, self.grant, lambda: self.path.read_bytes() == self.original)
        info = control.call("info", {})
        self.assertEqual(info["version"], __version__)
        self.assertEqual(info["operation_count"], control.call("search", {})["total"])
        plugin.mark_seen(self.app.data_dir, self.grant)
        self.assertEqual(self.status()["state"], "active")

    def test_upgrade_rollback_and_stale_metadata_keep_compatible_approval(self):
        cached = self.simulate_cache()
        before = (cached / "plugin.json").read_bytes()
        revised = {**json.loads(before), "version": "2.0.0"}
        templates = {**plugin._source(), "plugin.json": json.dumps(revised).encode()}
        with patch.object(plugin, "__version__", "99.0.0"), patch.object(plugin, "_source", side_effect=templates.copy):
            step = plugin.on_startup(self.app)
            self.assertEqual(step["transition"], "upgrade")
            self.assertEqual(step["maintenance"], "refreshed")
            status = self.status()
            self.assertEqual(status["version"], "99.0.0")
            self.assertEqual(status["cache_state"], "stale")
            self.assertTrue(status["refresh_required"])
            cached_info = status["lifecycle"]["cache"]["copies"][0]
            self.assertTrue(cached_info["binding_current"])
            self.assertEqual(cached_info["reason"], "plugin_version")
            self.assertEqual((cached / "plugin.json").read_bytes(), before)
            self.assertEqual(self.path.read_bytes(), self.original)
        step = plugin.on_startup(self.app)
        self.assertEqual(step["transition"], "rollback")
        self.assertEqual(step["previous_app"], "99.0.0")
        self.assertEqual(self.status()["cache_state"], "current")
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(list(self.home.rglob("*.zip")))

    def test_relocation_regenerates_engine_binding_and_invalidates_old_export(self):
        cached = self.simulate_cache()
        plugin.mark_seen(self.app.data_dir, self.grant)
        exported = self.app.dispatch("assistant.export", {})["package"]
        moved = str(self.home / "new location/app/engine/python.exe")
        with patch.object(sys, "executable", moved):
            self.assertEqual(plugin.on_startup(self.app)["transition"], "relocated")
            status = self.status()
            self.assertEqual(status["state"], "prepared")
            self.assertEqual(status["package"], "")
            self.assertTrue(Path(exported).is_file())
            self.assertEqual(status["lifecycle"]["cache"]["copies"][0]["reason"], "launch_location")
            self.assertNotIn(str(self.home), json.dumps(status["lifecycle"]))
            self.assertNotIn(self.grant["id"], json.dumps(status["lifecycle"]))
            self.assertEqual(Path(status["config_path"]).read_bytes(), plugin.bound_files(self.grant["id"])["mcp.json"])
        self.assertEqual((cached / "mcp.json").read_bytes(), self.files["mcp.json"])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_reinstall_after_removal_does_not_authorize_an_expired_copy(self):
        cached = self.simulate_cache()
        self.app.dispatch("assistant.disconnect", {"confirmed": True})
        plugin.on_startup(self.app)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.root.exists())
        self.assertTrue((cached / "mcp.json").exists())
        status = self.app.dispatch("assistant.pair", self.options)
        self.assertTrue(status["marketplace"])
        self.assertEqual(status["lifecycle"]["cache"]["copies"][0]["reason"], "expired_binding")
        with self.assertRaisesRegex(ValueError, "expired"):
            serve_connection(self.app.data_dir, self.grant["id"], io.BytesIO(), io.BytesIO())
        self.assertNotEqual(json.loads(self.path.read_bytes())["id"], self.grant["id"])

    def test_deleted_entry_needs_explicit_repair_and_missing_grant_never_returns(self):
        market.remove(self.home)
        self.assertEqual(plugin.on_startup(self.app)["maintenance"], "registration_missing")
        self.assertFalse(self.root.exists())
        self.assertTrue(self.app.dispatch("assistant.repair", {"confirmed": True})["marketplace"])
        self.path.unlink()
        (self.root / "mcp.json").unlink()
        plugin.on_startup(self.app)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root / "mcp.json").exists())
        with self.assertRaises(ValueError):
            self.app.dispatch("assistant.repair", {"confirmed": True})

    def test_multiple_copies_and_changed_skill_are_reported_without_cleanup(self):
        local = self.simulate_cache()
        old = self.simulate_cache({**self.files, plugin.SKILL_PATH: b"old instructions"}, "0.9.0")
        self.simulate_cache({"mcp.json": b"private file"}, "foreign")
        status = self.status()
        self.assertEqual(status["cache_state"], "multiple")
        self.assertEqual({row["reason"] for row in status["lifecycle"]["cache"]["copies"]},
                         {"current", "source_changed"})
        self.assertNotIn("private file", json.dumps(status))
        self.app.dispatch("assistant.repair", {"confirmed": True})
        self.assertEqual((old / plugin.SKILL_PATH).read_bytes(), b"old instructions")
        self.assertEqual((local / "mcp.json").read_bytes(), self.files["mcp.json"])

    def test_restores_only_owned_missing_files_and_blocks_unrecognized_edits(self):
        shutil.rmtree(self.root)
        self.assertEqual(plugin.on_startup(self.app)["maintenance"], "restored")
        self.assertEqual((self.root / "mcp.json").read_bytes(), self.files["mcp.json"])
        (self.root / "mcp.json").write_bytes(b"edited")
        with self.assertRaises(ValueError):
            plugin.on_startup(self.app)
        self.assertEqual((self.root / "mcp.json").read_bytes(), b"edited")
        self.assertEqual(self.status()["state"], "repair")
        self.app.dispatch("assistant.repair", {"confirmed": True})
        self.assertEqual(self.path.read_bytes(), self.original)

    def interrupt(self, action):
        script = """
import os,sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from getittaxed import personal_marketplace as app
home=Path(sys.argv[2])
def interrupted(ordered):
    for path,before,after in ordered:
        if before!=after:
            app._change(path,before,after)
            if path.name in ('plugin.json','marketplace.json'):
                os._exit(79)
app._commit=interrupted
if sys.argv[3]=='install':
    files={name:(home/app.SOURCE/name).read_bytes() for name in app.FILES}
    files['plugin.json']=b'{"name":"get-it-taxed","version":"2.2.0"}'
    files[app.FILES[2]]=b'new skills'
    app.install(home, files)
else:
    app.remove(home)
"""
        process = subprocess.run([sys.executable, "-B", "-c", script, str(Path(__file__).resolve().parents[1]),
                                  str(self.home), action], timeout=60, capture_output=True)
        self.assertEqual(process.returncode, 79, process.stderr)

    def test_crash_mid_upgrade_is_recoverable_from_the_installed_version(self):
        self.interrupt("install")
        self.assertNotEqual((self.root / "plugin.json").read_bytes(), self.files["plugin.json"])
        self.assertEqual(self.status()["state"], "repair")
        self.assertEqual(plugin.on_startup(self.app)["maintenance"], "recovered")
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(self.status()["marketplace"])

    def test_crash_mid_revocation_finishes_cleanup_without_recreating_access(self):
        self.path.unlink()
        self.interrupt("remove")
        self.assertTrue(self.root.exists())
        plugin.on_startup(self.app)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.path.exists())
        self.assertFalse(json.loads(self.catalog.read_bytes())["plugins"])
        self.assertTrue(self.app.dispatch("assistant.pair", self.options)["marketplace"])
