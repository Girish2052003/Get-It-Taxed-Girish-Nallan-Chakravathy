"""Offline checks for paired queries against the desktop's real local services.

The disposable engine has no marketplace registration, model server or provider.
Only the explicitly selected queries below run. New catalogue entries never
become executable test inputs automatically.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from engine.tests.test_consolidation import inputs
from getittaxed import __version__
from getittaxed.control_service import Control
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


class ControlReads(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        case = inputs(self.root)
        self.source = case["source"]
        self.output = self.root / "reports"
        self.output.mkdir()
        self.paths = dict(template_path=str(case["template"]), source_path=str(self.source),
                          output_dir=str(self.output))
        self.app = Application(self.root / "private")
        self.addCleanup(self.app.shutdown)
        self.control = Control(self.app, dict(self.paths, confirmed=True, full_control=True,
                                              share_results=True, autonomous=True),
                               lambda: True, lambda op, params: False)

    def query(self, name, **params):
        reply = self.control.call("query", {"operation": name, "parameters": params})
        if "json_text" not in reply:
            return reply
        parts = [reply["json_text"]]
        while reply["next_offset"] is not None:
            self.assertEqual(reply["next_offset"], sum(map(len, parts)))
            reply = self.control.call("fragment", {"receipt": reply["receipt"], "offset": reply["next_offset"]})
            parts.append(reply["json_text"])
        return json.loads("".join(parts))

    def compare(self, name, *fields, **params):
        """Compare a read with the independently dispatched desktop view.

        For changing observations (idle time, available memory) and redacted
        fields, check only the declared stable portion of the response.
        """
        desktop = self.app.dispatch(name, params)
        reply = self.query(name, **params)
        self.assertTrue(desktop, name)
        if fields:
            for field in fields:
                self.assertEqual(reply[field], desktop[field], (name, field))
        else:
            self.assertEqual(reply, desktop, name)
        verified(name)
        return reply

    def test_control_identity_health_and_activity(self):
        self.assertEqual(self.query("hello"), dict(name="Get It Taxed", version=__version__, protocol=1))
        verified("hello")
        log = self.query("control.log", limit=3)["entries"]
        self.assertEqual([(e["operation"], e["event"]) for e in log], [
            ("hello", "requested"), ("hello", "completed"), ("control.log", "requested")])
        self.assertEqual(log[0]["request_id"], log[1]["request_id"])
        self.assertNotEqual(log[0]["request_id"], log[2]["request_id"])
        verified("control.log")
        health = self.query("control.health")
        self.assertEqual(health["version"], __version__)
        self.assertEqual(health["active_audits"], len(self.app.active))
        self.assertFalse(health["workspace_busy"] or health["maintenance_pending"] or health["model_busy"])
        self.assertTrue(health["learning_ready"])
        self.assertEqual(health["capabilities"], self.control.call("search", {})["total"])
        verified("control.health")
        # A Control grant alone must not imply a plugin was installed.
        self.assertFalse(self.app.dispatch("assistant.status", {})["connected"])
        self.assertEqual(self.query("assistant.status"), {"connected": False, "exported": False})
        verified("assistant.status")
        state = dict(pages=["audit", "settings"], current_page="settings", current_section="appearance",
                     mode="deterministic", audit_mode="hybrid", scope="global", navigation_locked=False, pace="Fast")
        self.app.dispatch("assistant.desktop", state)
        self.assertEqual(self.query("desktop.status"), state)
        verified("desktop.status")

    def test_local_settings_capacity_and_model_inventory(self):
        self.compare("credentials.status", "backend", "available", "persistent", "locked", "requires_unlock")
        settings = self.compare("settings.get")["settings"]
        self.assertEqual(settings["network_mode"], "offline")
        # Read the managed state without probing the user's Ollama endpoint.
        snapshot = self.compare("models.local.snapshot")
        self.assertFalse(snapshot["managed_running"])
        self.assertNotIn("reachable", snapshot)
        hardware = self.query("hardware.discover")
        self.assertEqual(hardware["platform"]["native_arch"], snapshot["host_architecture"]["native_arch"])
        self.assertIn("available_bytes", hardware["memory"])
        self.assertIn("logical_count", hardware["cpu"])
        verified("hardware.discover")
        advice = self.query("runtime.recommendations")
        bounds = [advice["bounds"][k] for k in ("cpu_workers", "memory_workers")]
        self.assertEqual(advice["recommended_workers"], 1 if None in bounds else max(1, min(bounds)))
        self.assertEqual(advice["current_workers"], settings["max_workers"])
        self.assertEqual(self.app.store.get()["max_workers"], settings["max_workers"])
        verified("runtime.recommendations")

    def test_workspace_scope_personalization_and_advice(self):
        listing = self.query("files.list", root="source")
        self.assertEqual(Path(listing["folder"]), self.source)
        self.assertEqual(listing["items"], [{"name": "fees.json", "directory": False}])
        self.assertIsNone(listing["next_offset"])
        verified("files.list")
        modes = self.compare("audit.modes")
        self.assertEqual({m["id"] for m in modes["modes"]}, {"agentic", "hybrid", "deterministic"})
        scope = dict(mode="deterministic", company="Example", workspace_id="Series")
        capabilities = self.compare("workspace.capabilities", **scope)
        self.assertTrue(any(op["family"] == "aggregate" and op["name"] == "sum"
                            and op["status"] == "usable" for op in capabilities["operations"]))
        self.app.dispatch("workspace.save", {"scope": "global", "values": {"theme": "dark", "font_size": 21}})
        local = self.app.dispatch("workspace.settings", {"scope": "global"})
        appearance = self.query("appearance")
        self.assertEqual(appearance["revision"], local["revision"])
        self.assertEqual(appearance["effective"]["theme"], "dark")
        self.assertEqual(appearance["effective"]["font_size"], 21)
        keys = {option["key"] for option in appearance["options"]}
        self.assertEqual(appearance["effective"], {key: local["effective"][key] for key in keys})
        verified("appearance")
        self.app.dispatch("intelligence.configure", {"config": {"behavior_enabled": True, "behavior_personalization": True}})
        self.app.dispatch("workspace.save", dict(scope, values={"personalize_ui": True, "remember_history": True}))
        report = self.app.dispatch("workspace.run", dict(scope, action="analytics", source=str(self.source / "fees.json"),
                                                         metric="Amount", dimension="Branch"))
        advice = self.compare("workspace.ui.recommend", **scope, token=report["ui_learning"]["token"])
        self.assertFalse(advice["settings_changed"])
        self.assertFalse(advice["financial_authority"])

    def test_learning_memory_reads_match_current_company(self):
        mapping = self.app.dispatch("memory.add_mapping", dict(company="Example", mapping_kind="field",
                                                              logical="Net amount", physical="Amount"))
        status = self.compare("memory.status", "enabled", "auto_learn", "entries", "counts")
        self.assertGreater(status["entries"], 0)
        rows = self.compare("memory.list", company="Example")["entries"]
        self.assertEqual([row["id"] for row in rows], [mapping["id"]])
        record = self.compare("memory.get", id=mapping["id"])
        self.assertEqual(record["id"], mapping["id"])
        self.assertEqual(record["company"], "Example")

    def test_learning_configuration_runtime_and_provisioning(self):
        config = self.compare("intelligence.status", "enabled", "config", "counts", "namespace_counts")["config"]
        self.assertTrue(self.compare("intelligence.validate", config={"enabled": config["enabled"]})["valid"])
        algorithms = self.query("intelligence.algorithms")
        local = self.app.dispatch("intelligence.algorithms", {})
        self.assertTrue(algorithms["algorithms"])
        self.assertEqual([(a["id"], a["domain"], a["backend"]) for a in algorithms["algorithms"]],
                         [(a["id"], a["domain"], a["backend"]) for a in local["algorithms"]])
        verified("intelligence.algorithms")
        self.compare("intelligence.events")
        self.compare("intelligence.models")
        self.compare("intelligence.label_candidates")
        self.compare("intelligence.background.status", "running", "jobs", "active_job", "worker_startup")
        self.app.dispatch("intelligence.configure", {"config": {
            "behavior_enabled": True, "behavior_personalization": True, "background_learning": False}})
        preferences = self.compare("intelligence.behavior.preferences", page="runtime", setting="worker_selection")
        self.assertFalse(preferences["learned"])
        self.assertFalse(preferences["settings_changed"])
        self.assertFalse(self.compare("intelligence.runtime.status")["network_used"])
        provisioning = self.compare("intelligence.provisioning.recommendations", "catalogue_sha256",
                                    "network_used", "downloads_started", "runtime")
        self.assertFalse(provisioning["network_used"] or provisioning["downloads_started"])
        self.assertFalse(self.compare("intelligence.provisioning.status")["busy"])

    def test_alia_local_policy_and_operations(self):
        policy = self.compare("intelligence.alia.policy", "policy", "onboarding_required", "current_privacy_choices")
        self.assertTrue(policy["onboarding_required"])
        runtime = self.compare("intelligence.alia.runtime.status", "application_version", "policy", "catalogue",
                               "foreground_active")
        self.assertEqual(runtime["application_version"], __version__)
        self.assertEqual(runtime["policy"], policy["policy"])
        self.assertIn("state", runtime["runtime"])
        sources = self.compare("intelligence.alia.source.status")
        self.assertEqual(sources["sources"], [])
        operations = self.compare("intelligence.alia.operations.status", "scope", "jobs", "financial_authority")
        self.assertEqual(operations["scope"], sources["scope"])
        self.assertFalse(operations["financial_authority"])

    def test_alia_advisory_views_on_new_profile(self):
        status = self.compare("intelligence.alia.status", "status", "snapshot", "provider_calls")
        snapshot = self.compare("intelligence.alia.snapshot")
        self.assertEqual(status["snapshot"], snapshot)
        self.assertFalse(snapshot["financial_authority"])
        bootstrap = self.compare("intelligence.alia.bootstrap", "scope", "status", "general_priors", "provider_calls")
        self.assertEqual(bootstrap["scope"], snapshot["scope"])
        self.assertEqual(bootstrap["provider_calls"], 0)
        self.assertFalse(self.compare("intelligence.alia.knowledge")["financial_authority"])
        self.assertEqual(self.compare("intelligence.alia.active_learning")["labels_created"], 0)
        self.assertEqual(self.compare("intelligence.alia.experiments")["experiments"], [])
        self.assertFalse(self.compare("intelligence.alia.cache")["index_mutated"])
        self.assertEqual(self.compare("intelligence.alia.source_plan")["refresh"], [])
        resources = self.compare("intelligence.alia.resources", "observation_count", "configuration_changed",
                                 "active_run_changed", "gpu_execution_verified")
        self.assertFalse(resources["configuration_changed"] or resources["active_run_changed"])

    def test_completed_audit_reports_receipts_and_corrections(self):
        run = self.app.dispatch("audit.start", dict(self.paths, execution_mode="deterministic",
                                                   guided_output=True))["run_id"]
        deadline = time.monotonic() + 180
        while run in self.app.active:
            self.assertLess(time.monotonic(), deadline, "The synthetic audit did not finish")
            time.sleep(.05)
        report = self.compare("audit.status", "status", "run_id", "summary", "result_sha256", run_id=run)
        self.assertEqual(report["status"], "verified")
        self.assertEqual(report["summary"]["verified_cells"], 15)
        history = self.query("history.list")
        self.assertEqual([r["run_id"] for r in history["runs"]], [run])
        self.assertEqual(history["runs"][0]["summary"], report["summary"])
        verified("history.list")
        diagnosis = self.query("control.explain", run_id=run)
        self.assertEqual(diagnosis["counts"]["verified_cells"], report["summary"]["verified_cells"])
        self.assertEqual(diagnosis["mode"], "deterministic")
        self.assertNotIn(str(self.root), str(diagnosis))
        verified("control.explain")
        self.assertFalse(self.compare("audit.configuration", run_id=run)["invocation_active"])
        self.assertEqual(self.compare("audit.scopes", run_id=run)["branches"], [])
        options = self.compare("audit.consolidation.options", run_id=run)
        self.assertEqual(options["branches"], ["Central", "East", "West"])
        files = [Path(p) for p in dict.fromkeys([report["result_workbook"], *report["filled_templates"]])]
        inventory = self.query("audit.workbooks", run_id=run)
        self.assertEqual(inventory["total_artifacts"], len(files))
        self.assertEqual([a["bytes"] for a in inventory["artifacts"]], [p.stat().st_size for p in files])
        verified("audit.workbooks")
        for item, path in zip(inventory["artifacts"], files, strict=True):
            expected = path.read_bytes()
            received = bytearray()
            while True:
                block = self.query("audit.read", run_id=run, artifact_id=item["artifact_id"], offset=len(received))
                self.assertEqual(block["offset"], len(received))
                self.assertEqual(block["sha256"], hashlib.sha256(expected).hexdigest())
                received.extend(base64.b64decode(block["base64"], validate=True))
                if block["next_offset"] is None:
                    break
                self.assertEqual(block["next_offset"], len(received))
                self.assertGreater(len(received), block["offset"])
            self.assertEqual(received, expected)
        verified("audit.read")
        branch = report["completed_branches"][0]
        ref = dict(run_id=run, report_path=branch["report"])
        # A self-comparison exercises receipt lookup only. It cannot certify financial accuracy.
        baseline = shutil.copyfile(branch["report"], self.source / "same.xlsx")
        proof = self.app.dispatch("acceptance.compare", dict(ref, baseline_path=str(baseline),
                                  expected_scope=branch["scope"], baseline_confirmed=True))
        receipt = proof["receipt_sha256"]
        self.assertEqual(self.compare("acceptance.history", **ref)["receipts"][0]["receipt_sha256"], receipt)
        self.assertEqual(self.compare("acceptance.review", **ref, receipt_sha256=receipt)["total"], 0)
        review = self.app.dispatch("corrections.submit", dict(ref, category="population",
                                   reason="Check contributing records"))["review"]
        self.assertEqual(self.compare("corrections.list", run_id=run)["reviews"][0]["id"], review["id"])
        self.assertEqual(self.compare("corrections.get", id=review["id"])["review"]["reason"], review["reason"])
