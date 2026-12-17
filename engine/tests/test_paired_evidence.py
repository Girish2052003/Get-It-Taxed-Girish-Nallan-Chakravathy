"""Offline evidence from a real pairing under a disposable user home.

No sockets, third-party model requests, production credentials or real user
directories. The desktop event checks establish what the engine handed to WPF.
Windows installation tests separately establish the visual result.
"""
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook

from getittaxed import __version__
from getittaxed.assistant_connection import _authorized, _read_selection, _selection
from getittaxed.control_catalog import OPERATIONS
from getittaxed.control_service import Control, ToolError
from getittaxed.intelligence.library_packs import KIND, runtime_identity
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


class PairedEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home, self.output, self.source = (root / part for part in ("home", "output", "source"))
        for folder in (self.home, self.output, self.source):
            folder.mkdir()
        home = patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        template = root / "example.xlsx"
        book = Workbook()
        book.active["A1"] = "Write sum of Units in B5"
        book.save(template)
        book.close()
        self.events = []
        self.app = Application(root / "state", self.events.append)
        self.addCleanup(self.app.shutdown)
        local = self.app.dispatch("assistant.pair", {
            "confirmed": True, "full_control": True, "share_results": True,
            "template_path": str(template), "source_path": str(self.source),
            "output_dir": str(self.output), "first_row_headings": False})
        self.assertTrue(local["marketplace"])
        self.config = Path(local["config_path"])
        self.assertTrue(self.config.is_relative_to(self.home))
        self.path = _selection(self.app.data_dir)
        self.original = _read_selection(self.path)
        self.grant = json.loads(self.original)
        self.assertTrue(self.grant["autonomous"])
        self.assertEqual(self.grant["source_path"], str(self.source))
        self.control = Control(self.app, self.grant, self.approved, self.unexpected_prompt)

    def approved(self):
        return (self.path.is_file() and hmac.compare_digest(self.original, _read_selection(self.path))
                and _authorized(self.grant, self.app.memory._namespace()))

    def unexpected_prompt(self, op, params):
        self.fail(f"Unexpected local review for {op.name}")

    def call(self, operation, **params):
        tool = "query" if OPERATIONS[operation].effect_for(params) == "read" else "execute"
        output = self.control.call(tool, {"operation": operation, "parameters": params})
        if "json_text" not in output:
            return output
        parts = [output["json_text"]]
        while output["next_offset"] is not None:
            output = self.control.call("fragment", {"receipt": output["receipt"], "offset": output["next_offset"]})
            parts.append(output["json_text"])
        return json.loads("".join(parts))

    def test_registration_repair_and_local_recovery_archive(self):
        expected = self.config.read_bytes()
        self.assertIn(self.grant["id"], json.loads(expected)["mcpServers"]["get-it-taxed"]["args"])
        self.config.unlink()
        status = self.call("assistant.status")
        self.assertEqual(status["state"], "repair")
        self.assertFalse(status["marketplace"])
        self.assertNotIn(str(self.home), json.dumps(status))
        self.assertNotIn(self.grant["id"], json.dumps(status))
        verified("assistant.status")
        repaired = self.call("assistant.repair", confirmed=True)
        self.assertTrue(repaired["marketplace"])
        self.assertEqual(self.config.read_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), self.original)
        verified("assistant.repair")
        receipt = self.call("assistant.export")
        self.assertTrue(receipt["exported"])
        self.assertNotIn("package", receipt)
        archives = list((self.path.parent / "Plugins").glob("*.zip"))
        self.assertEqual(len(archives), 1)
        with zipfile.ZipFile(archives[0]) as package:
            self.assertIsNone(package.testzip())
            self.assertEqual(package.read("mcp.json"), expected)
            self.assertEqual(json.loads(package.read("plugin.json"))["name"], "get-it-taxed")
            for name in package.namelist():
                self.assertNotIn(self.grant["pipe_secret"].encode(), package.read(name))
                self.assertNotIn(str(self.source).encode(), package.read(name))
        self.assertEqual(self.path.read_bytes(), self.original)
        verified("assistant.export")

    def test_disconnect_removes_only_the_current_pairing(self):
        other = self.home / "other-user-file.txt"
        other.write_text("untouched")
        self.assertEqual(self.call("assistant.disconnect", confirmed=True),
                         {"connected": False, "state": "disconnected"})
        self.assertFalse(self.path.exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(other.read_text(), "untouched")
        self.assertFalse(self.app.dispatch("assistant.status", {})["connected"])
        with self.assertRaises(ToolError):
            self.control.call("info", {})
        verified("assistant.disconnect")

    def test_stop_withdraws_access_and_signals_a_real_active_job(self):
        # Keep the supervisor from retiring this run while observing its own
        # cancellation flag. Never hold the desktop lock while joining it.
        with self.app.lock:
            run = self.call("demo.start")["run_id"]
            cancel, worker = self.app.active[run]
            self.assertFalse(cancel.is_set())
            captured = self.app.record(run)
            self.assertTrue(captured["demonstration"])
            self.assertEqual(captured["run_id"], run)
            verified("demo.start")
            explanation = self.call("control.explain", run_id=run)
            self.assertEqual(explanation["mode"], captured["execution_mode"])
            self.assertEqual(explanation["engine_version"], captured["engine_version"])
            self.assertNotIn("source_path", explanation)
            self.assertNotIn("settings", explanation)
            verified("control.explain")
            self.assertFalse(self.call("assistant.stop", confirmed=True)["connected"])
            self.assertTrue(cancel.is_set())
        worker.join(timeout=60)
        self.assertFalse(worker.is_alive())
        self.assertNotIn(run, self.app.active)
        self.assertFalse(self.path.exists())
        with self.assertRaises(ToolError):
            self.control.call("search", {})
        verified("assistant.stop")

    def test_navigation_requests_reach_the_desktop_event_stream(self):
        self.app.dispatch("assistant.desktop", {"pages": ["Workspace", "History"], "current_page": "History",
                                                "navigation_locked": False, "pace": "Medium"})
        state = self.call("desktop.status")
        self.assertEqual(state["current_page"], "History")
        self.assertEqual(state["pages"], self.app.desktop_state["pages"])
        verified("desktop.status")
        for method, fields in (("desktop.navigate", {"page": "Workspace"}),
                               ("desktop.pace", {"pace": "Slow"}),
                               ("desktop.select", {"mode": "hybrid", "scope": "company", "company": "Example"})):
            self.events.clear()
            self.call(method, **fields)
            self.assertIn({"event": "assistant.changed", "data": {"method": method, **fields}}, self.events)
            # A request does not masquerade as an acknowledgement from the UI.
            self.assertEqual(self.app.desktop_state["current_page"], "History")
            verified(method)

    def test_private_diagnostics_and_native_credential_readiness(self):
        live = self.app.store.credentials.status()
        self.assertEqual(self.call("credentials.status")["backend"], live["backend"])
        verified("credentials.status")
        # Windows DPAPI already follows the signed-in user. Do not trigger an
        # interactive login on a developer machine with a locked keyring.
        if live.get("locked") is False and live["available"]:
            readiness = self.call("credentials.unlock")
            current = self.app.store.credentials.status()
            self.assertEqual(readiness, {k: current.get(k) for k in (
                "backend", "available", "persistent", "locked", "requires_unlock")})
            self.assertFalse(readiness["locked"])
            verified("credentials.unlock")
        health = self.call("control.health")
        self.assertEqual(health["version"], __version__)
        self.assertEqual(health["active_audits"], len(self.app.active))
        self.assertEqual(health["capabilities"], self.control.call("info", {})["operation_count"])
        verified("control.health")
        target = self.output / "support.zip"
        self.call("diagnostics.export", output_path=str(target))
        with zipfile.ZipFile(target) as bundle:
            raw = bundle.read("diagnostics.json")
            self.assertNotIn(self.grant["id"].encode(), raw)
            self.assertNotIn(self.grant["pipe_secret"].encode(), raw)
            self.assertNotIn(b"example.xlsx", raw)
            document = json.loads(raw)
            self.assertEqual(document["engine_version"], __version__)
            digest = document.pop("snapshot_sha256")
            document.pop("created_at")
            canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            self.assertEqual(hashlib.sha256(canonical.encode()).hexdigest(), digest)
        verified("diagnostics.export")
        activity = self.call("control.log")["entries"]
        disk = json.loads((self.path.parent / "activity.json").read_bytes())
        receipt = next(v for v in activity if v["operation"] == "diagnostics.export" and v["event"] == "completed")
        self.assertIn(receipt, disk)
        self.assertEqual(set(receipt), {"time", "operation", "event", "request_id"})
        verified("control.log")

    def test_both_pinned_offline_imports_preserve_the_admitted_file_bytes(self):
        # The local user configures two synthetic, data-only test packs with
        # distinct identities. This is deliberately unavailable through MCP.
        sources = []
        fixtures = []
        for index in range(2):
            payload = f"Approved offline library sample {index}".encode()
            name = f"paired_evidence_{index}/notice.txt"
            path = self.source / f"sample-{index}.gitml"
            manifest = {"schema": 1, "kind": KIND, **runtime_identity(), "distributions": [],
                        "files": {name: {"sha256": hashlib.sha256(payload).hexdigest(),
                                         "bytes": len(payload), "executable": False}}}
            with zipfile.ZipFile(path, "x") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("site-packages/" + name, payload)
            checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            sources.append({"id": f"paired-{index}", "title": f"Sample {index}", "kind": "library_pack",
                            "url": "https://example.invalid/" + path.name, "sha256": checksum,
                            "bytes": path.stat().st_size, "algorithms": ["lightgbm"], **runtime_identity()})
            fixtures.append((path, checksum, name, payload))
        self.app.dispatch("intelligence.provisioning.configure", {"sources": sources})
        catalog = self.call("intelligence.provisioning.status")
        self.assertEqual(catalog["sources"], sources)
        verified("intelligence.provisioning.status")
        for operation, (path, checksum, name, payload) in zip(
                ("intelligence.runtime.import", "intelligence.provisioning.import"), fixtures, strict=True):
            if operation == "intelligence.runtime.import":
                self.call(operation, path=str(path), sha256=checksum)
            else:
                launch = self.call(operation, path=str(path), sha256=checksum, consent=True)
                self.app.ml_provisioner.thread.join(timeout=60)
                self.assertFalse(self.app.ml_provisioner.thread.is_alive())
                job = self.app.ml_provisioner.status()["job"]
                self.assertEqual(job["id"], launch["job_id"])
                self.assertEqual(job["state"], "completed", job["summary"])
            inventory = self.call("intelligence.runtime.status")
            pack = next(entry for entry in inventory["packs"] if entry["id"] == checksum)
            self.assertEqual(pack["state"], "ready")
            self.assertEqual(pack["provenance"], "expected_sha256_verified")
            self.assertEqual((Path(pack["site_packages"]) / name).read_bytes(), payload)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), checksum)
            verified(operation)
            verified("intelligence.runtime.status")

    def test_untrusted_downloads_and_unverified_maintenance_cannot_start(self):
        path = self.source / "unapproved.zip"
        path.write_bytes(b"not an executable")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        for method, params in (
                ("models.local.runtime.import", {"path": str(path), "sha256": digest}),
                ("models.local.runtime.download", {"url": "https://example.invalid/runtime", "sha256": digest}),
                ("intelligence.provisioning.download", {"url": "https://example.invalid/test", "sha256": digest,
                                                       "consent": True}),
                ("updates.automatic.fetch", {"url": "https://example.invalid/update"}),
                ("updates.automatic.install", {})):
            with self.subTest(operation=method), self.assertRaises(ToolError):
                self.call(method, **params)
        self.assertIsNone(self.app.maintenance.publisher.pending)
        self.assertFalse(self.app.maintenance.replacing)
        self.assertFalse(self.app.local_models.is_busy)
