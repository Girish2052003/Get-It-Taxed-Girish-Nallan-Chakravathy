"""Private loopback HTTPS acceptance for the paired updater and optional libraries.

Only the test-specific origins and client TLS context differ. Authentication,
authorization, network transfer, hashing, archive handling, local persistence,
and restart preparation run through the normal application. The disposable PE
fixtures are inert. No Windows activation or public service is exercised here.
"""
import json
from pathlib import Path
import ssl

import httpx

from engine.tests import test_paired_updates as paired_updates
from engine.tests.loopback_https import serve
from engine.tests.test_paired_models import data_pack
from getittaxed import __version__
from getittaxed.automatic_updates import PublisherChannel
from getittaxed.control_service import ToolError
from getittaxed.intelligence.provisioning import MLProvisioner
from getittaxed.intelligence.store import digest
from getittaxed.updates import canonical, sha256_file
from scripts.measure_control_coverage import verified


class PrivateLoopbackDelivery(paired_updates.PairedUpdateFixture):
    def setUp(self):
        super().setUp()
        self.origin, self.routes, self.visits, context = self.enterContext(serve(self.install.parent))
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

        class PrivatePublisher(PublisherChannel):
            def _client(self, **kwargs):
                return httpx.Client(verify=context, **kwargs)

        class PrivateLibraries(MLProvisioner):
            def _client(self, **kwargs):
                return httpx.Client(verify=context, **kwargs)

        self.channel = PrivatePublisher(self.app.data_dir, install_root=self.install)
        self.channel.public_key = self.public
        self.channel.settings["updates"]["manifest_url"] = self.origin + "/feed"
        self.app.maintenance.publisher = self.channel
        self.routes["/feed"] = canonical(self.feed(self.origin + "/release.gitu"))
        self.routes["/release.gitu"] = self.package.read_bytes()

        app = self.app
        app.ml_provisioner = PrivateLibraries(app.intelligence, app.store.get,
            ownership_factory=lambda: app._foreground("maintenance"),
            active_audit=lambda: bool(app.active or app.reconfiguring or app.local_models.is_busy or app.intelligence_busy))
        app.ml_provisioner._catalogue_url = self.origin + "/catalogue"
        payload, self.pack = data_pack()
        self.pack["url"] = self.origin + "/library.gitml"
        self.routes["/catalogue"] = canonical({"schema": 1, "kind": "get-it-taxed-optional-ml-catalogue",
                                             "application_version": __version__, "packs": [self.pack]})
        self.routes["/library.gitml"] = payload

    def test_private_loopback_automatic_fetch_installs_only_the_verified_pending_bytes(self):
        original = self.app.store.get()
        self.assertEqual(original["network_mode"], "offline")
        ready = self.call("updates.automatic.fetch")
        self.assertTrue(ready["ready"])
        self.assertEqual((ready["platform"], ready["version"]), (self.platform, self.version))
        self.assertEqual(self.visits, ["/feed", "/release.gitu"])
        release, package = self.channel.pending
        self.assertTrue(release["verified"])
        self.assertEqual(release["sha256"], sha256_file(self.package))
        self.assertEqual(Path(package).read_bytes(), self.package.read_bytes())
        self.assertTrue(Path(package).is_relative_to(self.app.data_dir / "updates"))
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertEqual(self.app.store.get(), original)
        verified("updates.automatic.fetch")
        result = self.call("updates.automatic.install")
        self.assert_prepared("updates.automatic.install", result, self.manifest)
        self.assertIsNone(self.channel.pending)
        self.assertEqual(self.prompts, [])
        self.assertEqual(self.visits, ["/feed", "/release.gitu"])
        verified("updates.automatic.install")

    def test_private_loopback_invalid_signature_or_modified_archive_cannot_stage(self):
        approved = self.routes["/feed"]
        invalid = json.loads(approved)
        invalid["releases"][self.platform]["release"]["version"] = "9.0.1"
        self.routes["/feed"] = canonical(invalid)
        with self.assertRaises(ToolError):
            self.call("updates.automatic.fetch")
        self.assertEqual(self.visits, ["/feed"])
        self.assertIsNone(self.channel.pending)
        self.routes["/feed"] = approved
        self.routes["/release.gitu"] += b"modified after signing"
        with self.assertRaises(ToolError):
            self.call("updates.automatic.fetch")
        self.assertEqual(self.visits, ["/feed", "/feed", "/release.gitu"])
        self.assertIsNone(self.channel.pending)
        self.assertFalse((self.install / "update-transaction.json").exists())
        self.assertFalse(list((self.app.data_dir / "updates").glob("*.gitu")))

    def status(self):
        return self.control.call("query", {"operation": "intelligence.provisioning.status"})

    def job(self, operation, *, expected="completed", **params):
        started = self.call(operation, consent=True, **params)
        self.app.ml_provisioner.thread.join(timeout=30)
        self.assertFalse(self.app.ml_provisioner.thread.is_alive())
        actual = self.status()["job"]
        self.assertEqual(actual["id"], started["job_id"])
        self.assertEqual(actual["state"], expected, actual.get("summary"))
        return actual

    def discover(self):
        self.app.store.save({**self.app.store.get(), "network_mode": "online"})
        found = self.job("intelligence.provisioning.discover")["result"]
        self.assertEqual(found["compatible_packs"], 1)
        self.assertEqual(found["packages_downloaded"], 0)
        self.assertEqual(self.visits, ["/catalogue"])
        self.assertEqual(self.status()["sources"], [self.pack])
        self.assertEqual(found["catalogue_sha256"], digest([self.pack]))
        self.assertEqual(self.status()["packs"], [])
        return found["catalogue_sha256"]

    def installed_file(self):
        installed, = self.status()["packs"]
        self.assertEqual(installed["id"], self.pack["sha256"])
        self.assertEqual(installed["state"], "ready")
        self.assertEqual(installed["provenance"], "expected_sha256_verified")
        notice = Path(installed["site_packages"]) / "paired/notice.txt"
        self.assertTrue(notice.is_relative_to(self.app.data_dir))
        self.assertEqual(notice.read_bytes(), b"Data only. No library code.")
        return notice

    def test_private_loopback_library_discovery_install_and_separate_pinned_download(self):
        reviewed = self.discover()
        verified("intelligence.provisioning.discover")
        self.job("intelligence.provisioning.install", source_id=self.pack["id"], catalogue_sha256=reviewed)
        self.assertEqual(self.visits, ["/catalogue", "/library.gitml"])
        notice = self.installed_file()
        verified("intelligence.provisioning.install")
        # A second positive result must come from newly transferred bytes.
        self.allow = True
        self.job("intelligence.provisioning.remove", pack_id=self.pack["sha256"])
        self.allow = False
        self.assertFalse(notice.exists())
        self.assertEqual(self.status()["packs"], [])
        self.job("intelligence.provisioning.download", url=self.pack["url"], sha256=self.pack["sha256"])
        self.assertEqual(self.visits, ["/catalogue", "/library.gitml", "/library.gitml"])
        self.installed_file()
        self.assertEqual(self.prompts, ["intelligence.provisioning.remove"])
        verified("intelligence.provisioning.download")

    def test_private_loopback_rejects_unreviewed_url_stale_catalogue_and_tampered_library(self):
        with self.assertRaises(ToolError):
            self.call("intelligence.provisioning.discover", consent=True)
        self.assertEqual(self.visits, [])
        self.discover()
        with self.assertRaises(ToolError):
            self.call("intelligence.provisioning.download", url=self.origin + "/other",
                      sha256=self.pack["sha256"], consent=True)
        with self.assertRaises(ToolError):
            self.call("intelligence.provisioning.install", source_id=self.pack["id"],
                      catalogue_sha256="0" * 64, consent=True)
        self.assertEqual(self.visits, ["/catalogue"])
        original = self.routes["/library.gitml"]
        self.routes["/library.gitml"] = bytes([original[0] ^ 1]) + original[1:]
        rejected = self.job("intelligence.provisioning.download", expected="failed",
                            url=self.pack["url"], sha256=self.pack["sha256"])
        self.assertIn("SHA-256", rejected["summary"])
        self.assertEqual(self.visits, ["/catalogue", "/library.gitml"])
        self.assertEqual(self.status()["packs"], [])
