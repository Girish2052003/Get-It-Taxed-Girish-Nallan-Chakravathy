"""Authenticated control through update preparation, using disposable installations.

The loopback feed is signed with a fresh test key. The launcher and PE fixtures
are inert. Check the prepared transaction and desktop handoff here. Native
activation and post-restart recovery are separate installed Windows tests.
"""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import httpx

from engine.tests.update_fixtures import release_payload, write_payload
from getittaxed.assistant_connection import _authorized, _read_selection, _selection
from getittaxed.automatic_updates import PublisherChannel, STABLE_UPDATE_FEED
from getittaxed.control_service import Control, ToolError
from getittaxed.service import Application
from getittaxed.updates import canonical, sha256_file
from scripts.measure_control_coverage import verified


class PairedUpdateFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.install = home / "installed"
        self.platform = "win-x64"
        self.version = "9.0.0"
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        write_payload(self.install, self.platform, content=b"original")
        self.launcher = self.install / "GetItTaxed.Launcher.exe"
        self.launcher.write_bytes(b"non-executable fixture")
        self.desktop = self.install / "app/GetItTaxed.Desktop.exe"
        self.before = sha256_file(self.desktop)
        self.events, self.prompts = [], []
        self.allow = False
        self.app = Application(home / "user", self.events.append, recover=False)
        self.addCleanup(self.app.shutdown)
        self.channel = PublisherChannel(self.app.data_dir, install_root=self.install)
        self.channel.public_key = self.public
        self.app.maintenance.publisher = self.channel
        with patch.object(Path, "home", return_value=home):
            self.app.dispatch("assistant.pair", {"confirmed": True, "full_control": True, "share_results": True,
                "template_path": "", "source_path": "", "output_dir": "", "first_row_headings": False})
        path = _selection(self.app.data_dir)
        initial = _read_selection(path)
        grant = json.loads(initial)
        self.assertTrue(grant["autonomous"])
        self.control = Control(self.app, grant, lambda: _read_selection(path) == initial and
                               _authorized(grant, self.app.memory._namespace()), self.confirm)
        self.package = home / "publisher.gitu"
        payload = release_payload(self.platform, content=b"new build")
        payload["app/engine/getittaxed/release-public-key.txt"] = self.public.encode()
        self.manifest = self.receipt(payload, self.version)
        with zipfile.ZipFile(self.package, "w") as archive:
            archive.writestr("manifest.json", canonical(self.manifest))
            archive.writestr("signature.ed25519", self.signature(self.manifest))
            for name, value in payload.items():
                archive.writestr(name, value)

    def confirm(self, op, params):
        self.prompts.append(op.name)
        return self.allow

    def receipt(self, payload, version):
        return {"version": version, "platform": self.platform,
                "files": {k: hashlib.sha256(v).hexdigest() for k, v in payload.items()}}

    def signature(self, value):
        return base64.b64encode(self.key.sign(canonical(value))).decode()

    def feed(self, address):
        release = {"version": self.version, "platform": self.platform,
                   "sha256": sha256_file(self.package), "download_url": address}
        return {"releases": {self.platform: {"release": release, "signature": self.signature(release)}}}

    def loopback(self):
        routes, visits = {}, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                visits.append(self.path)
                if self.path not in routes or self.headers.get("Authorization"):
                    self.send_error(403)
                    return
                body = routes[self.path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        origin = "http://127.0.0.1:" + str(server.server_port)
        routes["/feed.json"] = canonical(self.feed(origin + "/release.gitu"))
        routes["/release.gitu"] = self.package.read_bytes()
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        settings = self.app.store.get()
        settings["updates"].update(manifest_url=origin + "/feed.json", trusted_public_key=self.public)
        self.app.store.save(settings)
        self.assertEqual(self.app.store.get()["updates"]["manifest_url"], origin + "/feed.json")
        return routes, visits

    def call(self, operation, **params):
        tool = "query" if operation in ("updates.check", "updates.inspect") else "execute"
        return self.control.call(tool, {"operation": operation, "parameters": params})

    def assert_prepared(self, operation, result, manifest):
        rollback = operation == "updates.rollback"
        self.assertTrue(result["restart_required"])
        self.assertNotIn("activation_executable", result)
        self.assertEqual(result["version"], "previous" if rollback else self.version)
        self.assertTrue(self.app.maintenance.replacing)
        journal = json.loads((self.install / "update-transaction.json").read_bytes())
        self.assertEqual(journal["operation"], "rollback" if rollback else "install")
        self.assertEqual(journal["state"], "prepared")
        self.assertEqual(journal["platform"], self.platform)
        self.assertEqual(journal["incoming"], "rollback" if rollback else ".update-staging/app")
        incoming = self.install / journal["incoming"]
        receipt = incoming / "installed-release.json"
        self.assertEqual(journal["manifest_sha256"], sha256_file(receipt))
        self.assertEqual(json.loads(receipt.read_bytes()), manifest)
        for name, digest in manifest["files"].items():
            self.assertEqual(sha256_file(incoming / name.removeprefix("app/")), digest)
        self.assertEqual(sha256_file(self.desktop), self.before)
        self.assertIn({"event": "assistant.changed", "data": {"method": operation, "restart_required": True,
                      "activation_executable": str(self.launcher)}}, self.events)
        self.assertEqual(self.control._history()[-1]["event"], "completed")


class PairedUpdates(PairedUpdateFixture):
    def test_signed_loopback_check_download_inspect_and_stage_after_local_review(self):
        _, visits = self.loopback()
        release = self.call("updates.check")
        self.assertTrue(release["available"] and release["verified"])
        self.assertEqual(release["sha256"], sha256_file(self.package))
        self.assertEqual(visits, ["/feed.json"])
        verified("updates.check")
        path = self.call("updates.download")["package_path"]
        self.assertTrue(Path(path).is_relative_to(self.app.data_dir / "updates"))
        self.assertEqual(Path(path).read_bytes(), self.package.read_bytes())
        self.assertEqual(visits, ["/feed.json", "/feed.json", "/release.gitu"])
        verified("updates.download")
        info = self.call("updates.inspect", package_path=path)
        self.assertTrue(info["verified"] and info["compatible"])
        self.assertEqual(info["manifest"], self.manifest)
        verified("updates.inspect")
        with self.assertRaisesRegex(ToolError, "confirmation"):
            self.call("updates.install", package_path=path)
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.allow = True
        staged = self.call("updates.install", package_path=path)
        self.assert_prepared("updates.install", staged, self.manifest)
        self.assertEqual(self.prompts, ["updates.install", "updates.install"])
        self.assertEqual((self.app.data_dir / "update-backup/settings.json").read_bytes(),
                         (self.app.data_dir / "settings.json").read_bytes())
        verified("updates.install")

    def test_rollback_prepares_verified_previous_tree_only_after_local_review(self):
        old = self.install / "rollback"
        payload = write_payload(self.install / "old", self.platform, content=b"previous")
        (self.install / "old/app").rename(old)
        manifest = self.receipt(payload, "0.8.3")
        (old / "installed-release.json").write_bytes(canonical(manifest))
        with self.assertRaisesRegex(ToolError, "confirmation"):
            self.call("updates.rollback")
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.allow = True
        staged = self.call("updates.rollback")
        self.assert_prepared("updates.rollback", staged, manifest)
        self.assertEqual(self.prompts, ["updates.rollback", "updates.rollback"])
        verified("updates.rollback")

    def test_automatic_install_from_authenticated_pending_file_waits_for_idle(self):
        # Seed the publisher's pending slot from a real signed release and
        # verified local download. No request goes to the public publisher.
        self.loopback()
        release = self.call("updates.check")
        downloaded = self.call("updates.download")
        self.assertTrue(release["verified"])
        self.assertEqual(sha256_file(downloaded["package_path"]), release["sha256"])
        self.channel.pending = (release, downloaded["package_path"])
        self.app.workspace_cancel = threading.Event()
        try:
            with self.assertRaises(ToolError):
                self.call("updates.automatic.install")
            self.assertFalse((self.install / "update-transaction.json").exists())
        finally:
            self.app.workspace_cancel = None
        result = self.call("updates.automatic.install")
        self.assert_prepared("updates.automatic.install", result, self.manifest)
        self.assertIsNone(self.channel.pending)
        self.assertEqual(self.prompts, [])
        verified("updates.automatic.install")

    def test_simulated_https_transport_on_publisher_fetch_then_install(self):
        visitors = []
        address = "https://publisher.invalid/release.gitu"

        def respond(request):
            self.assertNotIn("authorization", request.headers)
            self.assertFalse(request.content)
            visitors.append(str(request.url))
            if str(request.url) == STABLE_UPDATE_FEED:
                return httpx.Response(200, json=self.feed(address))
            self.assertEqual(str(request.url), address)
            return httpx.Response(200, content=self.package.read_bytes())

        client = httpx.Client
        with patch("getittaxed.updates.httpx.Client", side_effect=lambda **kw:
                   client(transport=httpx.MockTransport(respond), **kw)):
            ready = self.call("updates.automatic.fetch")
            self.assertTrue(ready["ready"])
            self.assertEqual(visitors, [STABLE_UPDATE_FEED, address])
            self.assertEqual(sha256_file(self.channel.pending[1]), sha256_file(self.package))
            self.assertFalse((self.install / "update-transaction.json").exists())
            result = self.call("updates.automatic.install")
        self.assert_prepared("updates.automatic.install", result, self.manifest)
        self.assertEqual(self.prompts, [])

    def test_changed_signature_blocks_download_and_staging(self):
        routes, visits = self.loopback()
        feed = json.loads(routes["/feed.json"])
        feed["releases"][self.platform]["release"]["version"] = "9.0.1"
        routes["/feed.json"] = canonical(feed)
        with self.assertRaises(ToolError):
            self.call("updates.download")
        self.assertEqual(visits, ["/feed.json"])
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertEqual(self.control._history()[-1]["event"], "failed_or_denied")
