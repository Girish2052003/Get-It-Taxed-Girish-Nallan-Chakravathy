"""The publisher, payload and HTTP transport here are all synthetic."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from engine.tests.update_fixtures import release_payload, write_payload
from getittaxed import __version__
from getittaxed.automatic_updates import STABLE_UPDATE_FEED, PublisherChannel
from getittaxed.plugin_maintenance import _register
from getittaxed.service import Application
from getittaxed.updates import UpdateError, canonical, sha256_file


class AutomaticUpdates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.app = Application(self.root / "user", recover=False)
        self.addCleanup(self.app.shutdown)
        self.controller = self.enterContext(patch.object(self.app, "_update_controller")).return_value
        self.requests = []
        factory = httpx.Client
        self.enterContext(patch("getittaxed.updates.httpx.Client", side_effect=lambda **kw:
                              factory(transport=httpx.MockTransport(self.handle), **kw)))
        self.configure()

    def configure(self, platform="win-x64"):
        self.install = self.root / ("installed-" + platform)
        self.platform = platform
        write_payload(self.install, platform, content=b"original")
        (self.install / "GetItTaxed.Launcher.exe").write_bytes(b"synthetic launcher")
        self.channel = PublisherChannel(self.app.data_dir, install_root=self.install)
        self.channel.public_key = self.pub
        self.app.maintenance.publisher = self.channel
        self.publish("9.0.0")

    def sign(self, value):
        return base64.b64encode(self.key.sign(canonical(value))).decode()

    def publish(self, version, *, bundled_key=None):
        payload = release_payload(self.platform, content=version.encode())
        payload["app/engine/getittaxed/release-public-key.txt"] = (bundled_key or self.pub).encode() + b"\n"
        manifest = {"version": version, "platform": self.platform, "files":
                    {k: hashlib.sha256(v).hexdigest() for k, v in payload.items()}}
        package = self.root / "package.gitu"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", self.sign(manifest))
            for name, value in payload.items():
                archive.writestr(name, value)
        self.data = package.read_bytes()
        release = {"version": version, "platform": self.platform, "sha256": sha256_file(package),
                   "download_url": "https://publisher.example/download.gitu"}
        self.envelope = {"release": release, "signature": self.sign(release)}

    def handle(self, request):
        self.requests.append(str(request.url))
        self.assertEqual(request.method, "GET")
        self.assertFalse(request.content)
        self.assertNotIn("authorization", request.headers)
        if str(request.url) == STABLE_UPDATE_FEED:
            return httpx.Response(200, json={"releases": {self.platform: self.envelope}})
        self.assertEqual(str(request.url), "https://publisher.example/download.gitu")
        return httpx.Response(200, content=self.data)

    def fetch(self):
        return self.app.dispatch("updates.automatic.fetch", {})

    def install_update(self):
        return self.app.dispatch("updates.automatic.install", {})

    def restart(self):
        app = Application(self.app.data_dir, recover=False)
        self.addCleanup(app.shutdown)
        app.maintenance.publisher = PublisherChannel(app.data_dir, install_root=self.install)
        app.maintenance.publisher.public_key = self.pub
        return app

    def test_signed_check_does_not_download_and_gates_new_audits_only(self):
        active = {"existing": (threading.Event(), None)}
        with patch.object(self.app, "active", active):
            result = self.app.dispatch("updates.automatic.check", {})
            self.assertEqual(set(result), {"available", "platform", "version", "message", "recovery_hold"})
            self.assertTrue(result["available"])
            self.assertFalse(result["recovery_hold"])
            self.assertEqual((result["version"], result["platform"]), ("9.0.0", "win-x64"))
            self.assertFalse(active["existing"][0].is_set())
            self.assertTrue(self.app.dispatch("audit.cancel", {"run_id": "existing"})["cancellation_requested"])
        self.assertEqual(self.requests, [STABLE_UPDATE_FEED])
        self.assertIsNone(self.channel.pending)
        self.assertFalse(list((self.app.data_dir / "updates").glob("*.gitu")))
        for call, args in (("audit.start", {}), ("audit.resume", {"run_id": "paused"}),
                           ("audit.reconfigure", {"run_id": "paused", "settings": {}})):
            with self.subTest(call=call), self.assertRaisesRegex(UpdateError, "required.*9.0.0"):
                self.app.dispatch(call, args)
        self.assertEqual(self.app.dispatch("history.list", {}), {"runs": []})
        self.assertTrue(self.fetch()["ready"])
        self.assertTrue(self.install_update()["restart_required"])

    def test_offline_restart_reauthenticates_signed_update_and_reuses_verified_download(self):
        peer = self.restart()
        peer.maintenance.publisher.require_current()
        self.assertTrue(self.fetch()["ready"])
        with self.assertRaisesRegex(UpdateError, "required"):
            peer.start({})
        restarted = self.restart()
        with patch.object(self, "handle", side_effect=httpx.ConnectError("offline")):
            known = restarted.dispatch("updates.automatic.check", {})
            self.assertTrue(known["available"])
            self.assertEqual(known["version"], "9.0.0")
            with self.assertRaisesRegex(UpdateError, "required"):
                restarted.dispatch("audit.start", {})
            self.assertTrue(restarted.dispatch("updates.automatic.fetch", {})["ready"])
        self.assertEqual(self.requests, [STABLE_UPDATE_FEED, "https://publisher.example/download.gitu"])

    def test_offline_without_verified_release_or_with_forged_cache_does_not_block(self):
        path = self.channel._required_path(self.platform)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.envelope["release"]["version"] = "9.0.1"
        path.write_text(json.dumps({"releases": {self.platform: self.envelope}}))
        with patch.object(self, "handle", side_effect=httpx.ConnectError("offline")):
            with self.assertRaisesRegex(UpdateError, "reached"):
                self.app.dispatch("updates.automatic.check", {})
            self.channel.require_current()
            path.unlink()
            self.channel.require_current()
        with self.assertRaisesRegex(UpdateError, "signature"):
            self.app.dispatch("updates.automatic.check", {})
        self.assertFalse(path.exists())

    def test_rejected_feed_preserves_verified_requirement_for_discovery_only(self):
        self.assertTrue(self.app.dispatch("updates.automatic.check", {})["available"])
        restarted = self.restart()
        self.envelope["release"]["version"] = "9.0.2"
        invalid = json.dumps({"releases": {self.platform: self.envelope}}).encode()
        for content in (invalid, b"{", b'{"releases":[]}', b"[" * 2000):
            with self.subTest(content=content[:40]), patch.object(
                    self, "handle", return_value=httpx.Response(200, content=content)) as handler:
                known = restarted.dispatch("updates.automatic.check", {})
                self.assertTrue(known["available"])
                self.assertEqual(known["version"], "9.0.0")
                self.assertIn("retry", known["message"].lower())
                with self.assertRaisesRegex(UpdateError, "required.*9.0.0"):
                    restarted.dispatch("audit.start", {})
                with self.assertRaises(UpdateError):
                    restarted.dispatch("updates.automatic.fetch", {"retry": True})
                self.assertEqual([str(call.args[0].url) for call in handler.call_args_list],
                                 [STABLE_UPDATE_FEED, STABLE_UPDATE_FEED])
                self.assertIsNone(restarted.maintenance.publisher.pending)

    def test_same_version_correction_checked_by_another_process_blocks_old_staging(self):
        self.assertTrue(self.fetch()["ready"])
        self.envelope["release"]["sha256"] = "a" * 64
        self.envelope["signature"] = self.sign(self.envelope["release"])
        self.assertTrue(self.restart().dispatch("updates.automatic.check", {})["available"])
        with self.assertRaisesRegex(UpdateError, "changed"):
            self.install_update()
        self.assertFalse((self.install / "update-transaction.json").exists())

    def test_required_version_does_not_regress_or_stage_outdated_bytes(self):
        self.assertTrue(self.fetch()["ready"])
        self.publish("9.0.1")
        self.assertEqual(self.app.dispatch("updates.automatic.check", {})["version"], "9.0.1")
        with self.assertRaisesRegex(UpdateError, "changed"):
            self.install_update()
        self.publish(__version__)
        self.assertEqual(self.app.dispatch("updates.automatic.check", {})["version"], "9.0.1")
        self.assertFalse((self.install / "update-transaction.json").exists())

    def test_recovery_hold_requires_explicit_local_retry(self):
        self.channel._journal().write_text(json.dumps({"platform": self.platform, "version": "9.0.0"}))
        held = self.app.dispatch("updates.automatic.check", {})
        self.assertTrue(held["available"] and held["recovery_hold"])
        self.assertFalse(self.fetch()["ready"])
        self.assertEqual(self.requests, [STABLE_UPDATE_FEED, STABLE_UPDATE_FEED])
        for values in ({"retry": "true"}, {"retry": 1}, {"retry": True, "url": "https://other.invalid"}):
            with self.assertRaises(ValueError):
                self.app.dispatch("updates.automatic.fetch", values)
        with self.assertRaises(ValueError):
            self.app.dispatch("updates.automatic.check", {"retry": True})
        self.assertTrue(self.app.dispatch("updates.automatic.fetch", {"retry": True})["ready"])
        self.assertTrue(self.install_update()["restart_required"])

    def test_malformed_recovery_record_holds_until_explicit_retry(self):
        marker = self.channel._journal()
        for bad in (b"{", b"[]", b'{"platform":[]}', b'{"platform":"win-x64","version":"?"}', b"x" * 4097):
            with self.subTest(record=bad[:40]):
                marker.write_bytes(bad)
                held = self.app.dispatch("updates.automatic.check", {})
                self.assertTrue(held["available"] and held["recovery_hold"])
                self.assertEqual(held["version"], "9.0.0")
                self.assertFalse(self.fetch()["ready"])
        self.assertEqual(set(self.requests), {STABLE_UPDATE_FEED})
        self.assertTrue(self.app.dispatch("updates.automatic.fetch", {"retry": True})["ready"])
        self.assertTrue(self.install_update()["restart_required"])
        self.assertEqual(json.loads(marker.read_text()), {"platform": self.platform, "version": "9.0.0"})

    def test_byte_verification_staging_backup_and_handoff_events(self):
        events = []
        self.app.emit = events.append
        self.assertTrue(self.fetch()["ready"])
        self.assertTrue(self.install_update()["restart_required"])
        progress = [value["data"] for value in events if value["event"] == "updates.progress"]
        self.assertEqual(set(item["stage"] for item in progress),
                         {"check", "download", "verify", "ready", "inspect", "stage", "backup", "activate"})
        self.assertTrue(all(type(item["percent"]) is int and type(item["indeterminate"]) is bool
                            and item["message"] and str(self.root) not in item["message"] for item in progress))
        self.assertTrue(any(f"{len(self.data):,} of {len(self.data):,} bytes" in v["message"] for v in progress))
        percentages = [item["percent"] for item in progress]
        self.assertEqual(percentages, sorted(percentages))
        self.assertEqual((percentages[0], percentages[-1]), (0, 90))

    def test_signed_staging_does_not_change_audit_privacy_or_activate_inline(self):
        saved = self.app.store.get()
        self.assertEqual(saved["network_mode"], "offline")
        saved["updates"].update(auto_check=False, auto_download=False, manifest_url="https://other.invalid",
                                trusted_public_key="ignored")
        self.app.store.save(saved)
        before = (self.app.data_dir / "settings.json").read_bytes()
        desktop = self.install / "app/GetItTaxed.Desktop.exe"
        previous = sha256_file(desktop)
        self.assertTrue(self.fetch()["ready"])
        self.assertEqual(self.requests, [STABLE_UPDATE_FEED, "https://publisher.example/download.gitu"])
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertTrue(self.install_update()["restart_required"])
        self.controller.quiesce_for_update.assert_called_once()
        journal = json.loads((self.install / "update-transaction.json").read_text())
        self.assertEqual(journal["state"], "prepared")
        self.assertEqual(journal["platform"], "win-x64")
        self.assertEqual(previous, sha256_file(desktop))
        self.assertEqual(before, (self.app.data_dir / "settings.json").read_bytes())
        self.assertEqual(before, (self.app.data_dir / "update-backup/settings.json").read_bytes())
        with self.assertRaisesRegex(UpdateError, "restart"):
            self.app.dispatch("audit.start", {})

    def test_arm64_waits_for_audit_and_retries_after_busy_workspace(self):
        self.configure("win-arm64")
        self.assertTrue(self.fetch()["ready"])
        for attr, value in (("active", {"run": True}), ("workspace_cancel", threading.Event()),
                            ("reconfiguring", "run"), ("intelligence_busy", True)):
            with self.subTest(attr=attr), patch.object(self.app, attr, value):
                with self.assertRaisesRegex(ValueError, "Finish"):
                    self.install_update()
        self.controller.quiesce_for_update.assert_not_called()
        self.assertTrue(self.install_update()["restart_required"])
        self.assertEqual(json.loads((self.install / "update-transaction.json").read_text())["platform"], "win-arm64")

    def test_no_candidates_on_discontinued_builds_and_no_implicit_downgrade(self):
        for platform in ("win-x86", "osx-x64", "linux-arm64"):
            self.configure(platform)
            self.assertFalse(self.fetch()["ready"])
        self.assertEqual(self.requests, [])
        self.configure()
        for version in ("0.1.0", __version__):
            self.publish(version)
            self.assertFalse(self.fetch()["ready"])
        self.assertEqual(self.requests, [STABLE_UPDATE_FEED] * 2)

    def test_untrusted_or_changed_payload_cannot_create_transaction(self):
        self.envelope["release"]["version"] = "9.0.1"
        with self.assertRaisesRegex(UpdateError, "signature"):
            self.fetch()
        self.publish("9.0.0")
        self.data += b"tamper"
        with self.assertRaisesRegex(UpdateError, "hash"):
            self.fetch()
        self.publish("9.0.0")
        self.assertTrue(self.fetch()["ready"])
        path, = (self.app.data_dir / "updates").glob("*.gitu")
        self.publish("9.0.1")
        path.write_bytes(self.data)
        with self.assertRaisesRegex(UpdateError, "changed"):
            self.install_update()
        self.controller.resume_after_update_failure.assert_called_once()
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertTrue(self.fetch()["ready"])

    def test_automatic_channel_requires_a_signed_platform_entry(self):
        release = self.envelope["release"].copy()
        del release["platform"]
        legacy = {"release": release, "signature": self.sign(release)}
        with patch.object(self, "handle", return_value=httpx.Response(200, json=legacy)):
            with self.assertRaisesRegex(UpdateError, "No signed update"):
                self.fetch()
        self.assertIsNone(self.channel.pending)

    def test_signed_package_cannot_replace_the_builtin_publisher(self):
        alternate = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        self.publish("9.0.0", bundled_key=base64.b64encode(alternate).decode())
        self.assertTrue(self.fetch()["ready"])
        with self.assertRaisesRegex(UpdateError, "publisher installer"):
            self.install_update()
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertFalse((self.install / ".update-staging").exists())

    def test_failed_or_reverted_version_is_not_automatically_retried(self):
        self.fetch()
        self.install_update()
        # Simulate the independent launcher having restored the previous program.
        (self.install / "update-transaction.json").unlink()
        restarted = Application(self.app.data_dir, recover=False)
        self.addCleanup(restarted.shutdown)
        restarted.maintenance.publisher = PublisherChannel(self.app.data_dir, install_root=self.install)
        restarted.maintenance.publisher.public_key = self.pub
        response = restarted.dispatch("updates.automatic.fetch", {})
        self.assertFalse(response["ready"])
        self.assertTrue(response["recovery_hold"])
        self.publish("9.0.1")
        self.assertTrue(restarted.dispatch("updates.automatic.fetch", {})["ready"])

    def test_offline_failure_retries_without_changing_trust_or_busy_state(self):
        with patch.object(self.channel, "check", side_effect=UpdateError("offline")):
            with self.assertRaisesRegex(UpdateError, "offline"):
                self.fetch()
        with self.assertRaises(ValueError):
            self.app.dispatch("updates.automatic.fetch", {"manifest_url": "https://other.invalid/"})
        with self.assertRaises(ValueError):
            self.app.dispatch("updates.automatic.install", {"package_path": "injected"})
        self.assertTrue(self.fetch()["ready"])

    def test_reject_concurrent_staging_and_block_second_writer_during_install(self):
        self.fetch()
        def refused():
            with self.assertRaisesRegex(UpdateError, "restart"):
                self.app.dispatch("settings.save", {})
        self.controller.quiesce_for_update.side_effect = refused
        self.assertTrue(self.install_update()["restart_required"])
        self.controller.quiesce_for_update.assert_called_once()

    def test_isolated_audit_holds_lease_and_stale_locks_do_not_block_restart(self):
        self.fetch()
        with _register(self.install, "audit"):
            with self.assertRaisesRegex(ValueError, "assistant audit"):
                self.install_update()
            self.assertFalse((self.install / "update-transaction.json").exists())
        (self.install / ".update-clients/reader-1234567").write_bytes(b"0")
        self.fetch()
        self.assertTrue(self.install_update()["restart_required"])
        journal = json.loads((self.install / "update-transaction.json").read_text())
        self.assertNotIn(1234567, journal["wait_pids"])
        with self.assertRaisesRegex(ValueError, "restarting"):
            _register(self.install, "reader")

    def test_idle_process_exits_with_an_open_client_pipe_on_signed_activation(self):
        self.fetch()
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from getittaxed import plugin_maintenance
from getittaxed.stdio_transport import isolated_protocol_input
plugin_maintenance._installed_root = lambda: Path(sys.argv[1])
with isolated_protocol_input(sys.stdin) as wire, plugin_maintenance.plugin_input(wire.buffer) as reader:
    while line := reader.readline(16):
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
"""
        with subprocess.Popen([sys.executable, "-B", "-u", "-c", script, str(self.install),
                               str(Path(__file__).resolve().parents[1])],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as plugin:
            plugin.stdin.write(b"first\nsecond\npartial")
            plugin.stdin.flush()
            replies = []
            reader = threading.Thread(target=lambda: replies.extend([plugin.stdout.readline(),
                                                                     plugin.stdout.readline()]), daemon=True)
            reader.start()
            reader.join(15)
            self.assertEqual(replies, [b"first\n", b"second\n"])
            self.assertTrue(self.install_update()["restart_required"])
            journal = json.loads((self.install / "update-transaction.json").read_text())
            self.assertIn(plugin.pid, journal["wait_pids"])
            self.assertEqual(plugin.wait(timeout=8), 0)
            self.assertFalse(plugin.stdin.closed)


if __name__ == "__main__":
    unittest.main()
