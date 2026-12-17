"""Paired Control.call workflows on a real private engine and disposable files.

All data is synthetic. The test owner answers local reviews. No test creates
a real pairing or authorizes a remote provider or an OS startup registration.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import socket
import tempfile
import time
import unittest
import uuid
import zipfile

from openpyxl import Workbook, load_workbook

from engine.tests.test_consolidation import inputs
from getittaxed import __version__
from getittaxed.control_catalog import OPERATIONS
from getittaxed.control_service import Control, ToolError
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


def checksum(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ControlWorkflows(unittest.TestCase):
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
        self.reviews = []
        self.control = Control(self.app, dict(self.paths, confirmed=True, full_control=True, share_results=True,
                                             autonomous=True), lambda: True,
                               lambda op, p: self.reviews.append(op.name) or True)

    def call(self, operation, **params):
        tool = "query" if OPERATIONS[operation].effect_for(params) == "read" else "execute"
        reply = self.control.call(tool, {"operation": operation, "parameters": params})
        if "json_text" not in reply:
            return reply
        parts = [reply["json_text"]]
        while reply["next_offset"] is not None:
            reply = self.control.call("fragment", {"receipt": reply["receipt"], "offset": reply["next_offset"]})
            parts.append(reply["json_text"])
        return json.loads("".join(parts))

    def wait(self, run_id, status="verified"):
        deadline = time.monotonic() + 180
        while run_id in self.app.active:
            self.assertLess(time.monotonic(), deadline, "The synthetic audit did not finish")
            time.sleep(.05)
        result = self.call("run.details", run_id=run_id)
        self.assertEqual(result["status"], status, result["issues"])
        self.assertEqual(result["run_id"], run_id)
        self.assertFalse(result["invocation_active"])
        return result

    def test_device_settings_and_private_diagnostics(self):
        self.assertEqual(self.call("hello")["version"], __version__)
        self.assertIn("available", self.call("credentials.status"))
        self.assertIn("cpu", self.call("hardware.discover"))
        self.assertIn("memory", self.call("hardware.discover"))
        self.assertEqual(self.call("settings.get")["settings"]["network_mode"], "offline")
        saved = self.call("settings.save", settings={"max_workers": 2, "worker_selection": "manual"})
        self.assertEqual(saved["settings"]["max_workers"], self.app.store.get()["max_workers"])
        self.assertEqual(self.app.store.get()["max_workers"], 2)
        verified("settings.save")
        # Reserve a non-listening loopback port. An absent model server must
        # not cause a selection or a change to the user's routing.
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            endpoint = f"http://127.0.0.1:{port.getsockname()[1]}"
            self.call("models.local.configure", endpoint=endpoint, startup_timeout_seconds=45)
            local = self.call("models.local.snapshot")
            self.assertEqual(local["startup_timeout_seconds"], 45)
            self.assertEqual(local["endpoint"], endpoint)
            verified("models.local.configure")
            settings = self.app.store.get()
            advice = self.call("models.local.recommendations")
            self.assertEqual(advice["endpoint"], endpoint)
            self.assertEqual(advice["candidates"], [])
            self.assertIsNone(advice["recommended_model"])
            self.assertFalse(advice["complete"])
            self.assertEqual(self.app.store.get(), settings)
            verified("models.local.recommendations")
        self.assertFalse(self.call("intelligence.runtime.status")["network_used"])
        self.assertFalse(self.call("intelligence.provisioning.recommendations")["downloads_started"])
        self.assertFalse(self.call("intelligence.provisioning.status")["busy"])
        target = self.output / "support.zip"
        self.call("diagnostics.export", output_path=str(target))
        with zipfile.ZipFile(target) as package:
            self.assertEqual(package.namelist(), ["diagnostics.json"])
            body = json.loads(package.read("diagnostics.json"))
        self.assertEqual(body["engine_version"], __version__)
        self.assertNotIn(str(self.root), str(body))
        verified("diagnostics.export")

    def test_report_review_export_consolidation_and_history(self):
        run = self.call("audit.start", **self.paths, execution_mode="deterministic", guided_output=True)["run_id"]
        report = self.wait(run)
        self.assertEqual(len(report["reports"]), 3)
        self.assertTrue(all(Path(path).is_file() for path in report["reports"]))
        verified("audit.start")
        verified("run.details")
        self.assertFalse(self.call("audit.configuration", run_id=run)["invocation_active"])
        self.assertEqual(self.call("audit.scopes", run_id=run)["branches"], [])
        self.assertEqual(self.call("audit.review", run_id=run)["scope_count"], 3)
        part = report["completed_branches"][0]
        ref = dict(run_id=run, report_path=part["report"])
        self.assertEqual(self.call("audit.review", **ref)["scope"]["branch"], part["scope"]["branch"])
        verified("audit.review")
        exported = self.output / "review.csv"
        proof = self.call("audit.export", **ref, output_path=str(exported), confirmed=True)
        self.assertTrue(proof["verified"])
        self.assertEqual(proof["sha256"], checksum(exported))
        verified("audit.export")
        options = self.call("audit.consolidation.options", run_id=run)
        self.assertEqual(options["branches"], ["Central", "East", "West"])
        merged = self.output / "consolidated.xlsx"
        proof = self.call("audit.consolidate", run_id=run, output_path=str(merged), confirmed=True,
                          options_sha256=options["options_sha256"],
                          measures=[dict(id="Amount", unit="INR", sheet="Movement", cell="G1")])
        self.assertEqual(Decimal(proof["totals"][0]["consolidated"]), Decimal("280.02"))
        self.assertEqual(proof["sha256"], checksum(merged))
        verified("audit.consolidate")
        # A controlled equality check exercises the receipt, not an external audit opinion.
        baseline = self.output / "expected.xlsx"
        shutil.copyfile(part["report"], baseline)
        comparison = self.call("acceptance.compare", **ref, baseline_path=str(baseline),
                               expected_scope=part["scope"], baseline_confirmed=True)
        self.assertTrue(comparison["accepted"])
        self.assertEqual(comparison["actual_sha256"], checksum(baseline))
        receipt = comparison["receipt_sha256"]
        self.assertEqual(self.call("acceptance.history", **ref)["receipts"][0]["receipt_sha256"], receipt)
        verified("acceptance.compare")
        self.assertEqual(self.call("acceptance.review", **ref, receipt_sha256=receipt)["total"], 0)
        review = self.call("corrections.submit", **ref, category="population",
                           reason="Check all contributing rows")["review"]
        self.assertEqual(self.call("corrections.list", run_id=run)["reviews"][0]["id"], review["id"])
        verified("corrections.submit")
        self.call("corrections.reject", id=review["id"])
        self.assertEqual(self.call("corrections.get", id=review["id"])["review"]["status"], "rejected")
        verified("corrections.reject")
        self.assertEqual(checksum(part["report"]), checksum(baseline))
        self.call("history.delete", run_id=run, confirmed=True)
        self.assertEqual(self.call("history.list")["runs"], [])
        self.assertEqual(checksum(part["report"]), checksum(baseline))
        verified("history.delete")

    def test_desktop_example_resume_and_clear(self):
        run = self.call("demo.start")["run_id"]
        self.call("audit.cancel", run_id=run)
        first = self.wait(run, "cancelled")
        self.assertTrue(first["demonstration"])
        verified("demo.start")
        verified("audit.cancel")
        self.call("audit.resume", run_id=run)
        again = self.wait(run)
        self.assertGreater(again["summary"]["verified_cells"], 0)
        self.assertEqual(len(again["reports"]), 2)
        self.assertTrue(all(Path(p).is_file() for p in again["reports"]))
        verified("audit.resume")
        self.call("history.clear", run_ids=[run], confirmed=True)
        self.assertEqual(self.call("history.list")["runs"], [])
        self.assertTrue(all(Path(p).is_file() for p in again["reports"]))
        verified("history.clear")

    def test_memory_lifecycle_and_ranked_feedback_transfer(self):
        self.call("memory.configure", enabled=True, auto_learn=False)
        self.assertFalse(self.call("memory.status")["auto_learn"])
        verified("memory.configure")
        book = Workbook()
        book.active["A1"] = "Review units"
        book.active["B2"] = 12
        book.active["C2"] = "=B2*3"
        previous = self.source / "prior.xlsx"
        book.save(previous)
        book.close()
        prior = self.call("memory.import_history", company="Example", report_paths=[str(previous)])
        self.assertEqual(self.call("memory.get", id=prior["id"])["trust"], "pending")
        verified("memory.import_history")
        self.call("memory.approve", id=prior["id"])
        self.assertEqual(self.call("memory.get", id=prior["id"])["trust"], "user_approved")
        verified("memory.approve")
        mapping = self.call("memory.add_mapping", company="Example", mapping_kind="field",
                            logical="Net amount", physical="Amount")["id"]
        self.assertIn(mapping, [m["id"] for m in self.call("memory.list", company="Example")["entries"]])
        verified("memory.add_mapping")
        self.assertFalse(self.call("memory.feedback", id=mapping, useful=True)["financial_correctness_claim"])
        correction = self.call("memory.correct", id=mapping, category="source_population",
                               note="Check source coverage before applying the field mapping.")["id"]
        self.assertEqual(self.call("memory.get", id=mapping)["state"], "invalidated")
        verified("memory.correct")
        self.call("memory.invalidate", id=correction)
        self.assertEqual(self.call("memory.get", id=correction)["state"], "invalidated")
        verified("memory.invalidate")
        for method in ("memory.backup", "memory.export"):
            archive = self.output / (method + ".zip")
            receipt = self.call(method, output_path=str(archive))
            self.assertEqual(receipt["sha256"], checksum(archive))
            with zipfile.ZipFile(archive) as package:
                manifest = json.loads(package.read("memory.json"))
            votes = [e for e in manifest["history"] if e["action"] == "ranking_feedback"]
            self.assertEqual(votes[0]["details"], {"useful": True, "financial_correctness_claim": False})
            verified(method)
        verified("memory.feedback")
        self.call("memory.delete", id=prior["id"])
        self.assertNotIn(prior["id"], [m["id"] for m in self.call("memory.list", company="Example")["entries"]])
        verified("memory.delete")
        restored = self.call("memory.import", package_path=str(archive))
        self.assertGreater(restored["imported"], 0)
        self.assertTrue(all(self.call("memory.get", id=k)["trust"] == "pending" for k in restored["entry_ids"]))
        verified("memory.import")
        # An edited preference must never become a financial correctness receipt.
        altered = self.output / "changed.zip"
        votes[0]["details"]["financial_correctness_claim"] = True
        with zipfile.ZipFile(archive) as src, zipfile.ZipFile(altered, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, json.dumps(manifest) if name == "memory.json" else src.read(name))
        with self.assertRaises(ToolError):
            self.call("memory.import", package_path=str(altered))

    def test_workspace_analytics_forecast_ui_and_account_scoped_profile(self):
        path = self.source / "series.csv"
        path.write_text("Date,Product,Amount\n" + "".join(
            f"{2020 + i // 12:04}-{i % 12 + 1:02}-01,A,{i+1}\n" for i in range(48)), encoding="utf-8")
        scope = dict(mode="deterministic", company="Example", workspace_id="Series")
        self.assertIn("operations", self.call("workspace.capabilities", **scope))
        self.call("intelligence.configure", config={"behavior_enabled": True, "behavior_personalization": True})
        self.assertTrue(self.call("intelligence.status")["config"]["behavior_enabled"])
        verified("intelligence.configure")
        before = self.call("workspace.settings", **scope)
        size = 21 if before["effective"]["font_size"] != 21 else 20
        self.call("workspace.save", **scope, values={"personalize_ui": True, "remember_history": True, "font_size": size})
        target = self.output / "settings.json"
        current = self.call("workspace.settings", **scope, export_path=str(target))
        self.assertEqual(current["effective"]["font_size"], size)
        self.assertTrue(json.loads(target.read_text(encoding="utf-8")))
        verified("workspace.save")
        verified("workspace.settings")
        profile = self.call("audit.profile", execution_mode=scope["mode"], company=scope["company"],
                            workspace_id=scope["workspace_id"])
        self.assertEqual(profile["revision"], current["revision"])
        verified("audit.profile")
        export = self.output / "analysis.xlsx"
        args = dict(scope, source=str(path), metric="Amount")
        report = self.call("workspace.run", **args, action="analytics", dimension="Product", export_path=str(export))
        self.assertTrue(report["analytics"]["verified"])
        self.assertEqual(Decimal(report["analytics"]["total"]), sum(range(1, 49)))
        saved = load_workbook(export, read_only=True, data_only=True)
        try:
            self.assertTrue(any(str(value) == "1176" for sheet in saved for row in sheet.values for value in row))
        finally:
            saved.close()
        verified("workspace.run")
        token = report["ui_learning"]["token"]
        self.assertFalse(self.call("workspace.ui.recommend", **scope, token=token)["settings_changed"])
        choice = self.call("workspace.ui.feedback", **scope, token=token, component="table")
        self.assertEqual(choice["recorded"], 1)
        erased = self.call("workspace.ui.forget", **scope)
        self.assertEqual(erased["feedback_removed"], choice["feedback_count"])
        self.assertGreater(erased["feedback_removed"], 0)
        verified("workspace.ui.feedback")
        verified("workspace.ui.forget")
        forecast = self.call("workspace.run", **args, action="forecast", frequency="monthly",
                             horizon=6, model="trend")["forecast"]
        self.assertEqual(len(forecast["predictions"]), 6)
        scenario = self.call("workspace.scenario.preview", **scope,
                             receipt_sha256=forecast["receipt_sha256"], scenario_pct="-20")
        self.assertTrue(scenario["verified_arithmetic"])
        for row, item in zip(scenario["rows"], forecast["predictions"], strict=True):
            self.assertEqual(row["date"], item["date"])
            self.assertEqual(Fraction(row["value"]), Fraction(item["value"]) * Fraction(4, 5))
        verified("workspace.run")
        verified("workspace.scenario.preview")
        self.call("workspace.reset", **scope, key="font_size")
        self.assertEqual(self.call("workspace.settings", **scope)["effective"]["font_size"],
                         before["effective"]["font_size"])
        verified("workspace.reset")

    def test_reviewed_master_and_external_snapshot_preserve_original_workbooks(self):
        master = self.source / "Master.xlsx"
        book = Workbook()
        book.active["A1"] = "Write sum of Units in B5"
        book.active["B3"] = "=SUM('[Other.xlsx]Data tab'!$A$1:A2)*2"
        book.save(master)
        book.close()
        other = self.source / "Other.xlsx"
        book = Workbook()
        book.active.title = "Data tab"
        book.active["A1"], book.active["A2"] = 25.75, -7
        book.save(other)
        book.close()
        originals = [checksum(master), checksum(other)]
        listings = self.call("workspace.discover", directory=str(self.source))["templates"]
        self.assertIn(master.name, [m["name"] for m in listings])
        verified("workspace.discover")
        text = "Write count of rows in B5"
        changed = self.output / "Clarified.xlsx"
        params = dict(template_path=str(master), sheet="Sheet", cell="A1", instruction=text)
        draft = self.call("workspace.clarify", **params)
        self.assertFalse(changed.exists())
        self.call("workspace.clarify", **params, confirmed=True, review_sha256=draft["review_sha256"],
                  export_path=str(changed))
        revised = load_workbook(changed)
        try:
            self.assertEqual(revised.active["A1"].value, text)
        finally:
            revised.close()
        verified("workspace.clarify")
        target = self.output / "Snapshot.xlsx"
        args = dict(template_path=str(changed), source=str(other), export_path=str(target))
        preview = self.call("workspace.bind_snapshot", **args)
        self.assertFalse(target.exists())
        self.call("workspace.bind_snapshot", **args, confirmed=True, review_sha256=preview["review_sha256"])
        bound = load_workbook(target)
        try:
            self.assertEqual(bound.worksheets[1]["A1"].value, 25.75)
            self.assertEqual(bound.worksheets[1]["A2"].value, -7)
            self.assertNotIn("Other.xlsx", bound.active["B3"].value)
        finally:
            bound.close()
        self.assertEqual([checksum(master), checksum(other)], originals)
        verified("workspace.bind_snapshot")

    def test_alia_desktop_only_policy_and_source_authorization(self):
        alia = "intelligence.alia."
        choices = {"login_startup": False, "persistent_runtime": False, "autonomous_provisioning": False,
                   "prepare_selected_sources": True}
        self.call(alia + "onboard", consent=True, choices=choices)
        policy = self.call(alia + "policy")
        self.assertFalse(policy["onboarding_required"])
        self.assertTrue(policy["policy"]["prepare_selected_sources"])
        verified(alia + "onboard")
        self.call(alia + "configure", choices={"experiment_interval_seconds": 1200})
        status = self.call(alia + "runtime.status")
        self.assertEqual(status["policy"]["experiment_interval_seconds"], 1200)
        verified(alia + "configure")
        self.assertEqual(self.call(alia + "runtime.start")["state"], "desktop_only")
        self.assertTrue(self.app.alia.local.status()["running"])
        self.assertFalse(self.app.alia.policy.get()["persistent_runtime"])
        verified(alia + "runtime.start")
        run = self.call("audit.start", **self.paths, execution_mode="deterministic")["run_id"]
        self.wait(run)
        scope = dict(company="Marine Co", branch="East")
        auth = self.call(alia + "source.authorize", **scope, run_id=run, consent=True)
        records = self.call(alia + "source.status", **scope)["sources"]
        self.assertTrue(any(x["id"] == auth["source_id"] and x["run_id"] == run for x in records))
        verified(alia + "source.authorize")
        from getittaxed.intelligence.alia.operational_runtime import OperationalRuntime
        operations = OperationalRuntime(self.app.intelligence)
        company = self.app.intelligence.store.scope(**scope)
        job = operations._enqueue(company, "compaction", uuid.uuid4().hex, {})
        cancelled = self.call(alia + "operations.cancel", **scope, job_id=job)
        self.assertTrue(cancelled["changed"])
        queue = self.call(alia + "operations.status", **scope)["jobs"]
        self.assertTrue(any(x["id"] == job and x["state"] == "cancelled" for x in queue))
        verified(alia + "operations.cancel")
        self.assertIn("epoch", self.call(alia + "snapshot", **scope))
        self.assertEqual(self.call(alia + "bootstrap", **scope)["provider_calls"], 0)
        self.assertIn("nodes", self.call(alia + "knowledge", **scope))
        self.assertEqual(self.call(alia + "active_learning", **scope)["labels_created"], 0)
        self.assertFalse(self.call(alia + "cache", **scope)["index_mutated"])
        self.assertIn("refresh", self.call(alia + "source_plan", **scope))
        self.assertFalse(self.call(alia + "resources", **scope)["configuration_changed"])
        self.call(alia + "source.revoke", **scope, source_id=auth["source_id"])
        records = self.call(alia + "source.status", **scope)["sources"]
        revoked, = [x for x in records if x["id"] == auth["source_id"]]
        self.assertFalse(revoked["active_permission"])
        self.assertEqual(revoked["state"], "revoked")
        verified(alia + "source.revoke")
        self.assertFalse(self.call(alia + "runtime.stop")["policy"]["persistent_runtime"])
        stopped = self.call(alia + "runtime.status")
        self.assertEqual(stopped["runtime"]["state"], "desktop_only")
        self.assertFalse(stopped["startup"]["registered"])
        self.assertFalse(self.app.alia.policy.get()["persistent_runtime"])
        verified(alia + "runtime.stop")

    def test_behavior_preference_feedback_and_learning_portability(self):
        company = "Synthetic navigation"
        def learn(method, **params):
            return self.call("intelligence." + method, company=company, **params)

        def navigation(i):
            return dict(version=1, session_id=uuid.uuid4().hex, event_id=uuid.uuid4().hex, kind="navigation",
                        page="history" if i % 2 == 0 else "runtime", previous_page="audit" if i % 2 == 0 else "providers")

        self.call("intelligence.configure", config=dict(behavior_enabled=True, behavior_personalization=True,
                  background_learning=False, min_training_samples=8, max_algorithms=1, training_timeout_ms=30000))
        self.assertEqual(learn("behavior", event=navigation(0))["recorded"], 1)
        self.assertEqual(learn("behavior.record", event=navigation(1))["recorded"], 1)
        batch = learn("behavior.record_batch", events=[navigation(i) for i in range(10)])
        self.assertEqual(batch["recorded"], 10)
        store = self.app.intelligence.store
        scope = store.scope(company)["key"]
        self.assertEqual(len(store.events(scope, kind="behavior")), 12)
        for name in ("behavior", "behavior.record", "behavior.record_batch"):
            verified("intelligence." + name)
        actions = [{"id": "navigate_providers"}, {"id": "navigate_history"}]
        advice = learn("behavior.recommendations", page="audit", actions=actions)
        self.assertEqual(advice["actions_performed"], 0)
        behavioral = store.event(scope, advice["decision_id"] + ":actions")
        self.assertTrue(behavioral["behavioral"])
        self.assertEqual(behavioral["ranking"], advice["ranking"])
        self.assertCountEqual(advice["ranking"], [item["id"] for item in actions])
        verified("intelligence.behavior.recommendations")
        self.assertFalse(learn("behavior.preferences", page="runtime", setting="worker_selection")["settings_changed"])
        second = learn("recommendations", actions=actions)
        decision = second["decision_id"]
        saved = store.event(scope, decision + ":actions")
        self.assertNotEqual(decision, advice["decision_id"])
        self.assertFalse(saved["behavioral"])
        self.assertEqual(saved["ranking"], second["ranking"])
        self.assertCountEqual(saved["ranking"], [item["id"] for item in actions])
        verified("intelligence.recommendations")
        self.assertEqual(learn("preference", decision_id=decision, action_id="navigate_history")["status"], "recorded")
        votes = {r["x"]["arm"]: r["y"] for r in store.samples(scope, "personalization")
                 if r["source"] == "approved_preference" and "ui-choice:" + decision in r["evidence_ids"]}
        self.assertEqual(votes, {"navigate_history": 1, "navigate_providers": 0})
        verified("intelligence.preference")
        response = learn("feedback", decision_id=decision, score=1)
        self.assertEqual(response["status"], "recorded")
        rating, = store.samples_by_ids(scope, [response["feedback_id"]])
        self.assertEqual(rating["y"], 1)
        self.assertEqual(rating["evidence_ids"], ["decision:" + decision])
        self.assertFalse(rating["metadata"]["financial_correctness_claim"])
        verified("intelligence.feedback")
        self.assertIn("ranking", learn("label_candidates"))
        self.assertTrue(learn("events")["events"])
        model = learn("train", capability="workflow_prediction", algorithm_id="markov_workflow")
        self.assertEqual(model["status"], "completed")
        advice = learn("alia.recommendations", page="audit", actions=actions)
        self.assertTrue(advice["learned"])
        self.assertEqual(advice["ranking"][0], "navigate_history")
        self.assertEqual(advice["actions_performed"], 0)
        verified("intelligence.alia.recommendations")
        path = self.output / "learning.json"
        snapshot = learn("export", path=str(path))
        document = json.loads(path.read_text(encoding="utf-8"))
        body = json.dumps(document["payload"], sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.assertEqual(hashlib.sha256(body).hexdigest(), snapshot["sha256"])
        verified("intelligence.export")
        receipt = learn("import", path=str(path))
        self.assertGreater(receipt["imported"], 0)
        self.assertEqual(receipt["models_activated"], 0)
        self.assertEqual(receipt["imported"], len(document["payload"]["feedback"]))
        with store.db() as db:
            pending, trusted = db.execute(
                "SELECT COUNT(*), SUM(valid) FROM feedback WHERE scope=? AND source='imported_pending'",
                (scope,)).fetchone()
        self.assertEqual((pending, trusted), (receipt["imported"], 0))
        verified("intelligence.import")
        compacted = learn("compact")
        self.assertEqual(compacted["status"], "compacted")
        self.assertTrue(compacted["anti_replay_receipts_retained"])
        with store.db() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(learn("import", path=str(path))["imported"], 0)
        verified("intelligence.compact")
        self.assertGreater(learn("behavior.forget")["feedback_removed"], 0)
        self.assertEqual(store.events(scope, kind="behavior"), [])
        verified("intelligence.behavior.forget")
        learn("forget")
        self.assertEqual(learn("models")["models"], [])
        verified("intelligence.forget")

    def test_local_fit_transfer_promotion_rollback_and_independent_search(self):
        self.call("intelligence.configure", config=dict(background_learning=False, auto_promote=False,
                  min_training_samples=8, max_algorithms=1, training_timeout_ms=30000, max_training_samples=256))
        capability = "document_classification"
        algorithm = "few_shot_prototypes"
        company = "Examples"

        # Featurized, synthetic independent groups stand in for reviewed observations.
        def supply(name, begin, end):
            for group in range(begin, end):
                for i in range(8):
                    self.app.intelligence.record_feedback(
                        capability, {"signal": i % 2, "noise": group % 3 / 20}, i % 2,
                        company=name, run_id=f"synthetic-{group}", evidence_ids=[f"synthetic:{group}"],
                        feedback_id=f"example-{group}-{i}", source="verified_outcome", auto_train=False,
                        metadata={"branch": "", "execution_mode": "deterministic"})

        def active():
            return [m["id"] for m in self.call("intelligence.models", company=company)["models"]
                    if m["status"] == "active"]

        supply(company, 0, 6)
        trained = self.call("intelligence.train", company=company, capability=capability, algorithm_id=algorithm)
        first = trained["models"][0]["id"]
        evaluation = self.call("intelligence.evaluate", company=company, model_id=first)
        self.assertTrue(evaluation["metrics"]["accepted"])
        store = self.app.intelligence.store
        scope = store.scope(company)["key"]
        basis = store.model(scope, first)
        self.assertEqual(evaluation["metrics"], basis["metrics"])
        self.assertTrue(basis["holdout_ids"])
        self.assertFalse(set(basis["holdout_ids"]).intersection(basis["training_ids"]))
        verified("intelligence.evaluate")
        self.assertEqual(active(), [])
        verified("intelligence.train")
        self.call("intelligence.promote", company=company, model_id=first)
        self.assertEqual(active(), [first])
        verified("intelligence.promote")
        supply(company, 6, 14)
        transfer = self.call("intelligence.alia.transfer", company=company, capability=capability, basis_model_id=first)
        self.assertEqual(transfer["status"], "completed")
        second = transfer["models"][0]["id"]
        target = store.model(scope, second)
        self.assertTrue(target["state"]["feature_transfer"])
        self.assertFalse(set(basis["training_ids"] + basis["holdout_ids"]).intersection(target["holdout_ids"]))
        verified("intelligence.alia.transfer")
        self.call("intelligence.promote", company=company, model_id=second)
        self.assertEqual(active(), [second])
        verified("intelligence.promote")
        undo = self.call("intelligence.rollback", company=company, capability=capability, model_id=first)
        self.assertTrue(undo["changed"])
        self.assertEqual(active(), [first])
        verified("intelligence.rollback")
        other = "Separate experiment"
        supply(other, 0, 10)
        job = store.enqueue_training(other, capability)
        self.assertTrue(job["queued"])
        self.call("intelligence.background.cancel", company=other, job_id=job["job_id"])
        queue = self.call("intelligence.background.status", company=other)["jobs"]
        self.assertTrue(any(j["id"] == job["job_id"] and j["state"] == "cancelled" for j in queue))
        verified("intelligence.background.cancel")
        search = self.call("intelligence.alia.optimize", company=other, capability=capability, algorithm_ids=[algorithm])
        self.assertEqual(search["status"], "completed")
        self.assertTrue(self.call("intelligence.alia.experiments", company=other)["experiments"])
        verified("intelligence.alia.optimize")
        self.assertEqual(active(), [first])

    def test_simulated_loopback_agents_reconfigure_and_model_acceptance(self):
        """Use a simulated loopback provider for both planning and review."""
        from engine.tests.test_service_release import planner_server, model_settings
        from getittaxed.demo import create_demo

        files = create_demo(self.root / "example")
        plan = json.loads(Path(files.pop("plan_path")).read_text(encoding="utf-8"))
        with planner_server(plan) as (port, state):
            config = model_settings(port, max_workers=2)
            self.call("settings.save", settings=config)
            state["blocked"] = True
            run = self.call("audit.start", **files, execution_mode="agentic")["run_id"]
            try:
                self.assertTrue(state["entered"].wait(60))
                self.call("audit.cancel", run_id=run)
            finally:
                state["release"].set()
            self.wait(run, "cancelled")
            verified("audit.cancel")
            profile = dict(config["profiles"][0], model="other")
            self.call("audit.reconfigure", run_id=run, settings={"profiles": [profile]})
            report = self.wait(run)
            self.assertEqual(report["execution_mode"], "agentic")
            self.assertTrue(report["configuration_revisions"])
            verified("audit.reconfigure")
            sample = self.call("models.acceptance.start")
            accepted = self.wait(sample["run_id"])
            self.assertEqual(len(accepted["reports"]), 2)
            self.assertEqual(accepted["summary"]["verified_cells"], 20)
            verified("models.acceptance.start")

    def test_correction_investigation_uses_separate_verified_run(self):
        run = self.call("audit.start", **self.paths, execution_mode="deterministic")["run_id"]
        self.call("audit.cancel", run_id=run)
        self.wait(run, "cancelled")
        # A retained deterministic run can revise routing without ever
        # consulting a provider or upgrading its execution authority.
        profile = dict(id="offline", name="Not selected", protocol="openai_chat", model="unused",
                       base_url="http://127.0.0.1:10031/v1", max_output_tokens=8192,
                       capabilities={"structured_output": False, "reasoning_efforts": []})
        self.call("audit.reconfigure", run_id=run, settings={"profiles": [profile]})
        report = self.wait(run)
        self.assertEqual(report["execution_mode"], "deterministic")
        self.assertTrue(report["configuration_revisions"])
        self.assertEqual(self.app.store.get()["profiles"][0]["id"], profile["id"])
        verified("audit.reconfigure")
        old = report["reports"][0]
        before = checksum(old)
        review = self.call("corrections.submit", run_id=run, report_path=old, category="population",
                           reason="Check all contributing rows")["review"]
        investigation = self.call("corrections.investigate", id=review["id"])
        followup = self.wait(investigation["run_id"])
        self.assertNotEqual(run, followup["run_id"])
        self.assertNotIn(old, followup["reports"])
        verified("corrections.investigate")
        self.call("corrections.approve", id=review["id"], confirmed=True)
        saved = self.call("corrections.get", id=review["id"])["review"]
        self.assertEqual(saved["status"], "approved")
        self.assertTrue(saved["method_entry_ids"])
        self.assertEqual(checksum(old), before)
        verified("corrections.approve")

    def test_simulated_provider_is_not_contacted_for_local_hybrid_case(self):
        from scripts.universal_acceptance import challenge, configure, local_provider, run_case

        case = challenge(self.root / "design", 2048, "modes")
        with local_provider(case) as (port, observed):
            configure(self.call, port)
            outcome = run_case(self.call, case, self.output / "hybrid", "hybrid")
            self.assertEqual(outcome["status"], "verified")
            self.assertEqual(observed["requests"], 0)
            verified("audit.start")

    def test_scoped_stop_preserves_other_branches(self):
        from getittaxed import audit_scopes

        self.call("settings.save", settings={"max_workers": 1, "worker_selection": "manual"})
        run = self.call("audit.start", **self.paths, execution_mode="deterministic")["run_id"]
        directory = self.app._run_path(run)
        deadline = time.monotonic() + 120
        # Publishing the scopes file and updating the run state are two
        # separate writes. Wait for the invocation the controller can see.
        while True:
            if (directory / "active-scopes.json").exists():
                view = self.call("audit.scopes", run_id=run)
                if view["invocation"]:
                    break
            self.assertIn(run, self.app.active)
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        self.assertEqual(len(view["branches"]), 3)
        invocation = view["invocation"]
        self.call("audit.cancel_scope", run_id=run, invocation=invocation, index=2)
        self.assertEqual(audit_scopes.read(directory, invocation, 2), (True, set()))
        result = self.wait(run, "partial")
        self.assertTrue(any(i["category"] == "cancelled" for i in result["issues"]))
        self.assertGreater(result["summary"]["verified_cells"], 0)
        verified("audit.cancel_scope")

    def test_workspace_cancel_does_not_publish(self):
        source = self.source / "ledger.csv"
        source.write_text("Product,Amount\n" + "A,10\n" * 1000, encoding="utf-8")
        target = self.output / "aborted.xlsx"
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.call, "workspace.run", mode="deterministic", company="Example",
                                 source=str(source), action="analytics", dimension="Product",
                                 metric="Amount", export_path=str(target))
            deadline = time.monotonic() + 30
            while self.app.workspace_cancel is None and not result.done():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.005)
            self.assertTrue(self.call("workspace.cancel")["cancelled"])
            with self.assertRaises(ToolError):
                result.result(30)
        self.assertFalse(target.exists())
        self.assertIsNone(self.app.workspace_cancel)
        verified("workspace.cancel")

    def test_learning_demo_does_not_train_private_models(self):
        before = self.call("intelligence.models", company="Example")
        demo = self.call("intelligence.demo")
        self.assertEqual(demo["status"], "passed")
        self.assertTrue(demo["synthetic"])
        self.assertTrue(demo["algorithms_executed"])
        self.assertGreaterEqual(len(demo["domains"]), 12)
        self.assertTrue(all(demo["checks"].values()))
        self.assertEqual(self.call("intelligence.models", company="Example"), before)
        verified("intelligence.demo")

    def test_local_asset_fingerprint_and_no_unlicensed_evaluation(self):
        model = self.source / "model"
        model.mkdir()
        (model / "config.json").write_text("{}", encoding="utf-8")
        (model / "model.safetensors").write_bytes(b"synthetic fingerprint-only weights")
        algorithm = "sentence_transformer"
        receipt = self.call("intelligence.provisioning.asset", path=str(model), algorithm_id=algorithm, consent=True)
        self.app.ml_provisioner.thread.join(30)
        job = self.call("intelligence.provisioning.status")["job"]
        self.assertEqual(job["id"], receipt["job_id"])
        self.assertEqual(job["state"], "completed")
        asset = self.app.intelligence.config()["local_assets"][algorithm]
        self.assertEqual(asset["sha256"], job["result"]["sha256"])
        self.assertNotIn("provenance", asset)
        verified("intelligence.provisioning.asset")
        # No model weights or licence are included. Qualification must be refused.
        self.assertEqual(self.call("intelligence.alia.asset.evaluate", algorithm_id=algorithm)["status"],
                         "missing_provenance")

    def test_ocr_review_and_confirm_with_local_tools(self):
        from engine.tests.test_source_ocr import _pdf
        from getittaxed import source_ocr

        scan = self.source / "scan.pdf"
        scan.write_bytes(_pdf())
        if not source_ocr.capabilities()["pdf"]:
            with self.assertRaises(ToolError):
                self.call("workspace.ocr.inspect", source=str(scan))
            return
        dest = self.output / "reviewed.jsonl"
        preview = self.call("workspace.ocr.inspect", source=str(scan))
        self.assertEqual(preview["pages"], 2)
        self.assertEqual(preview["source_sha256"], checksum(scan))
        self.assertFalse(dest.exists())
        verified("workspace.ocr.inspect")
        corrections = {word["id"]: "12345" for word in preview["words"] if word["text"] != "12345"}
        receipt = self.call("workspace.ocr.confirm", source=str(scan), export_path=str(dest),
                            review_sha256=preview["review_sha256"], corrections=corrections, confirmed=True)
        self.assertEqual(receipt["export_sha256"], checksum(dest))
        rows = [json.loads(row) for row in dest.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({row["page"] for row in rows}, {1, 2})
        self.assertTrue(all(row["confirmed"] and row["text"] == "12345" for row in rows))
        verified("workspace.ocr.confirm")

    def test_catalogue_bound_offline_library_import_and_removal(self):
        from engine.tests.test_ml_library_packs import archive
        from getittaxed.intelligence.library_packs import runtime_identity

        path = self.source / "sample.gitml"
        identity = archive(path, {"synthetic_probe.py": b"VALUE=42\n"})
        # The desktop owner controls the trusted catalogue. No URLs are fetched.
        entry = dict(runtime_identity(), id="synthetic", title="Example test archive",
                     url="https://example.com/sample.gitml", sha256=identity,
                     bytes=path.stat().st_size, algorithms=["lightgbm"])
        prefix = "intelligence.provisioning."
        self.app.dispatch(prefix + "configure", {"sources": [entry]})
        for action, args in (("import", dict(path=str(path), sha256=identity)), ("remove", dict(pack_id=identity))):
            receipt = self.call(prefix + action, consent=True, **args)
            self.app.ml_provisioner.thread.join(30)
            status = self.call(prefix + "status")
            self.assertEqual(status["job"]["id"], receipt["job_id"])
            self.assertEqual(status["job"]["state"], "completed")
            installed = [p["id"] for p in status["packs"]]
            self.assertEqual(installed, [identity] if action == "import" else [])
            self.assertEqual(checksum(path), identity)
            verified(prefix + action)
