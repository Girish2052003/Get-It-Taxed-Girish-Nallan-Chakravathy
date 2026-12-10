"""The ML boundary preserves evidence, trust, tenant scope and retained work."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from getittaxed.audit_memory import MemoryStore
from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError, canonical, fingerprint
from getittaxed.intelligence.integration import (memory_features, prompt_advice,
                                                 retained_audit_intelligence)
from getittaxed.sources import index_sources


class RecordingIntelligence:
    def __init__(self):
        self.settings = {"enabled": True, "max_items": 64, "sample_rows_per_table": 16}
        self.requests, self.feedback, self.revocations = [], [], []
        self.trained = False
        self.favorite = None
        self.fail_revocation = False
        self.version = "model-one"
        self.snapshots = {}

    def config(self):
        return dict(self.settings)

    def pin(self, run_id, company=""):
        if run_id in self.snapshots:
            return copy.deepcopy(self.snapshots[run_id])
        return {"config": self.config(), "scope": {"company": company}, "model_ids": [self.version]}

    def request(self, capability, payload, **kwargs):
        self.requests.append((capability, copy.deepcopy(payload), copy.deepcopy(kwargs)))
        items = payload.get("items", [])
        scores = [1.0 if item["id"] == self.favorite else float(i) / max(1, len(items))
                  for i, item in enumerate(items)]
        order = sorted(range(len(items)), key=lambda i: scores[i], reverse=True)
        return {"status": "executed", "decision_id": "decision-" + str(len(self.requests)),
                "algorithms": ["test-contract-adapter"], "results": [], "scores": scores,
                "ranking": [items[i]["id"] for i in order], "duration_ms": 1,
                "model_versions": {"test-contract-adapter": self.version} if self.trained else {},
                "summary": "Contract test response; this spy does not certify a statistical algorithm."}

    def record_feedback(self, capability, features, label, **kwargs):
        key = kwargs.get("feedback_id")
        if not any(item[3].get("feedback_id") == key for item in self.feedback):
            self.feedback.append((capability, copy.deepcopy(features), label, copy.deepcopy(kwargs)))
        return {"status": "recorded"}

    def invalidate_evidence(self, evidence_ids, company=""):
        if self.fail_revocation:
            raise OSError("Injected unavailable learner store")
        self.revocations.append((list(evidence_ids), company))
        return {"status": "revoked"}


class MemoryIntelligenceBoundaryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.intelligence = RecordingIntelligence()
        self.memory = MemoryStore(self.root / "application", intelligence=self.intelligence)
        self.template = {"sha256": "a" * 64, "sheets": []}
        self.inventory = {"sha256": "b" * 64, "tables": [{"columns": ["Current Amount", "Current Quantity"]}]}
        self.scope = {"company": "Example Company"}

    def mapping(self, company="Example Company", logical="Amount", physical="Current Amount"):
        return self.memory.add_mapping(company=company, mapping_kind="field", logical=logical, physical=physical)["id"]

    def retrieve(self):
        return self.memory.retrieve(self.template, self.inventory, self.scope)

    def test_no_trained_model_preserves_old_order_and_only_admitted_candidates_reach_ml(self):
        first = self.mapping()
        second = self.mapping(logical="Quantity", physical="Current Quantity")
        foreign = self.mapping(company="Unrelated Company")
        with self.memory._db(write=True) as db:
            pending = self.memory._insert(db, "semantic", self.scope["company"],
                self.memory.get(first)["payload"], {}, trust="pending")
        self.intelligence.favorite = first
        cold = self.retrieve()
        self.assertNotIn("intelligence_ranking", cold)
        admitted = self.intelligence.requests[-1][1]["items"]
        self.assertEqual({first, second}, {item["id"] for item in admitted})
        self.assertNotIn(foreign, {item["id"] for item in admitted})
        self.assertNotIn(pending, {item["id"] for item in admitted})
        self.intelligence.settings["enabled"] = False
        self.assertEqual(cold, self.retrieve())

    def test_active_trained_model_can_change_order_but_not_scope_or_pattern_content(self):
        first = self.mapping()
        self.mapping(logical="Quantity", physical="Current Quantity")
        before = self.retrieve()
        self.intelligence.favorite = before["hints"][-1]["id"]
        self.intelligence.trained = True
        after = self.retrieve()
        self.assertEqual(self.intelligence.favorite, after["hints"][0]["id"])
        self.assertNotEqual(before["hints"][0]["id"], after["hints"][0]["id"])
        self.assertEqual({h["id"]: h for h in before["hints"]}, {h["id"]: h for h in after["hints"]})
        self.assertEqual("model-one", after["intelligence_ranking"]["model_versions"]["test-contract-adapter"])
        self.assertLessEqual(len(canonical(after).encode("utf-8")), 8192)

    def test_user_feedback_is_explicit_scoped_preference_not_financial_truth(self):
        identity = self.mapping()
        result = self.memory.dispatch("memory.feedback", {"id": identity, "useful": False})
        self.assertFalse(result["financial_correctness_claim"])
        capability, features, label, details = self.intelligence.feedback[-1]
        self.assertEqual(("memory_ranking", 0, "approved_preference"), (capability, label, details["source"]))
        self.assertEqual("Example Company", details["company"])
        self.assertEqual([identity], details["evidence_ids"])
        for forbidden in ("Example Company", "Current Amount"):
            self.assertNotIn(forbidden, canonical(features))
        with self.assertRaises(ValueError):
            self.memory.feedback(identity, "false")
        self.memory.invalidate(identity)
        with self.assertRaises(ValueError):
            self.memory.feedback(identity, True)

    def test_pending_memory_cannot_be_feedback_and_approval_retains_preference_label(self):
        identity = self.mapping()
        with self.memory._db(write=True) as db:
            pending = self.memory._insert(db, "semantic", self.scope["company"], self.memory.get(identity)["payload"], {})
        before = len(self.intelligence.feedback)
        with self.assertRaises(ValueError):
            self.memory.feedback(pending, True)
        self.assertEqual(before, len(self.intelligence.feedback))
        self.memory.approve(pending)
        self.assertEqual("approved_preference", self.intelligence.feedback[-1][3]["source"])
        self.assertFalse(self.intelligence.feedback[-1][3]["metadata"]["financial_correctness_claim"])
        self.assertTrue(self.intelligence.feedback[-1][3]["defer_training"])

    def test_revocation_is_durable_and_failed_drain_prevents_using_stale_models(self):
        identity = self.mapping()
        global_id = self.memory.approve(identity, scope="global")["id"]
        self.intelligence.trained = True
        self.intelligence.fail_revocation = True
        affected = self.memory.invalidate(identity)["invalidated_ids"]
        self.assertEqual({identity, global_id}, set(affected))
        with self.memory._db() as db:
            pending = {row[0] for row in db.execute("SELECT evidence_id FROM memory_intelligence_revocations")}
        self.assertEqual(set(affected), pending)
        requests = len(self.intelligence.requests)
        self.assertEqual([], self.retrieve()["hints"])
        self.assertEqual(requests, len(self.intelligence.requests))
        self.intelligence.fail_revocation = False
        restarted = MemoryStore(self.root / "application", intelligence=self.intelligence)
        self.assertIs(self.intelligence, restarted._learning_service())
        self.assertEqual((set(affected), ""), (set(self.intelligence.revocations[-1][0]), self.intelligence.revocations[-1][1]))
        with restarted._db() as db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM memory_intelligence_revocations").fetchone()[0])

    def test_delete_revokes_derived_learning_and_disable_suppresses_preference_training(self):
        identity = self.mapping()
        self.memory.delete(identity)
        self.assertIn(identity, self.intelligence.revocations[-1][0])
        self.memory.configure(enabled=False)
        before = len(self.intelligence.feedback)
        identity = self.mapping(logical="Quantity", physical="Current Quantity")
        self.memory.feedback(identity, False)
        self.assertEqual(before, len(self.intelligence.feedback))

    def test_verified_feedback_requires_real_independent_publication_receipts(self):
        from engine.tests.test_audit_memory import AuditMemoryTests
        fixture = AuditMemoryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.memory.intelligence = self.intelligence
        directory, record = fixture.make_verified_run()
        fixture.memory.learn_run(directory, record)
        verified = [x for x in self.intelligence.feedback if x[3]["source"] == "verified_outcome"]
        self.assertTrue(verified)
        self.assertTrue(all(item[3]["defer_training"] for item in self.intelligence.feedback))
        self.assertTrue(any(x[0] == "online_prediction" for x in verified))
        self.assertTrue(any(x[0] == "memory_ranking" for x in verified))
        self.assertNotIn("234.56", canonical([x[1] for x in verified]))
        before = len(self.intelligence.feedback)
        fixture.memory.learn_run(directory)
        self.assertEqual(before, len(self.intelligence.feedback))
        (directory / "plan.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            fixture.memory.learn_run(directory)
        self.assertEqual(before, len(self.intelligence.feedback))

    def test_same_company_cannot_cross_organization_or_user_memory_namespace(self):
        self.intelligence.settings.update(organization_id="Organization A", user_id="Reviewer A")
        identity = self.mapping()
        global_id = self.memory.approve(identity, scope="global")["id"]
        for organization, user in (("Organization A", "Reviewer B"), ("Organization B", "Reviewer A")):
            with self.subTest(organization=organization, user=user):
                self.intelligence.settings.update(organization_id=organization, user_id=user)
                self.assertEqual(0, self.memory.status()["entries"])
                self.assertEqual(0, self.memory.list(company=self.scope["company"])["total"])
                self.assertEqual([], self.retrieve()["hints"])
                for operation in (lambda: self.memory.get(identity), lambda: self.memory.get(global_id),
                                  lambda: self.memory.approve(identity), lambda: self.memory.feedback(identity, True),
                                  lambda: self.memory.correct(identity, "other", "Reviewed in another organization"),
                                  lambda: self.memory.invalidate(identity), lambda: self.memory.delete(identity)):
                    with self.assertRaisesRegex(ValueError, "namespace"):
                        operation()
                destination = self.root / (organization.replace(" ", "-") + user.replace(" ", "-") + ".zip")
                self.assertEqual(0, self.memory.export(destination)["entries"])
                with zipfile.ZipFile(destination) as package:
                    manifest = json.loads(package.read("memory.json"))
                self.assertEqual([], manifest["entries"])
                self.assertEqual({}, manifest["parents"])
        self.intelligence.settings.update(organization_id="  ORGANIZATION A  ", user_id="reviewer a")
        self.assertEqual({identity, global_id}, {item["id"] for item in self.memory.list()["entries"]})

    def test_legacy_owner_is_local_and_explicit_import_creates_pending_copies_in_new_namespace(self):
        identity = self.mapping()
        # Version 0.4.1 entries have no additive ownership record.
        with self.memory._db(write=True) as db:
            db.execute("DELETE FROM memory_entry_owners WHERE entry_id=?", (identity,))
        self.assertEqual(identity, self.memory.get(identity)["id"])
        backup = self.root / "legacy-memory.zip"
        self.memory.export(backup)
        self.intelligence.settings.update(organization_id="Another organization", user_id="Reviewer")
        with self.assertRaisesRegex(ValueError, "namespace"):
            self.memory.approve(identity)
        imported = self.memory.import_package(backup)
        new_identity = imported["entry_ids"][0]
        self.assertNotEqual(identity, new_identity)
        self.assertEqual("pending", self.memory.get(new_identity)["trust"])
        self.assertEqual([], self.retrieve()["hints"])
        self.memory.approve(new_identity)
        self.assertEqual([new_identity], [hint["id"] for hint in self.retrieve()["hints"]])
        with self.memory._db() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM memory_entry_owners WHERE entry_id=?", (identity,)).fetchone())
            self.assertEqual(("another organization", "reviewer"), tuple(db.execute(
                "SELECT organization_id,user_id FROM memory_entry_owners WHERE entry_id=?", (new_identity,)).fetchone()))
        self.intelligence.settings.update(organization_id="local", user_id="local")
        self.assertEqual(identity, self.memory.get(identity)["id"])
        with self.assertRaisesRegex(ValueError, "namespace"):
            self.memory.get(new_identity)

    def test_deleted_owner_tombstone_and_revocation_wait_for_its_original_namespace(self):
        self.intelligence.settings.update(organization_id="Organization A", user_id="Reviewer")
        identity = self.mapping()
        self.intelligence.fail_revocation = True
        self.memory.delete(identity)
        self.intelligence.settings["organization_id"] = "Organization B"
        self.intelligence.fail_revocation = False
        self.memory._learning_service()
        self.assertEqual([], self.intelligence.revocations)
        with self.memory._db() as db:
            self.assertEqual(identity, db.execute("SELECT evidence_id FROM memory_intelligence_revocations").fetchone()[0])
            self.assertEqual("organization a", db.execute("SELECT organization_id FROM memory_entry_owners WHERE entry_id=?", (identity,)).fetchone()[0])
        self.intelligence.settings["organization_id"] = "Organization A"
        self.memory._learning_service()
        self.assertEqual([identity], self.intelligence.revocations[-1][0])
        with self.memory._db() as db:
            self.assertEqual(0, db.execute("SELECT COUNT(*) FROM memory_intelligence_revocations").fetchone()[0])
            self.assertIsNone(db.execute("SELECT 1 FROM memory_entry_owners WHERE entry_id=?", (identity,)).fetchone())

    def test_captured_run_namespace_and_model_configuration_survive_current_namespace_change(self):
        self.intelligence.settings.update(organization_id="Organization A", user_id="Reviewer")
        identity = self.mapping()
        run_id = "c" * 32
        directory = self.memory.data_dir / "runs" / run_id
        directory.mkdir(parents=True)
        captured = self.intelligence.config()
        atomic_json(directory / "run.json", {"intelligence_contract": 1, "intelligence_config": captured})
        self.intelligence.snapshots[run_id] = {"config": captured, "scope": {"company": self.scope["company"]}, "model_ids": ["captured-model"]}
        self.intelligence.settings.update(organization_id="Organization B", enabled=False)
        self.assertEqual([], self.retrieve()["hints"])
        retained = self.memory.retrieve(self.template, self.inventory, self.scope, run_id=run_id)
        self.assertEqual([identity], [hint["id"] for hint in retained["hints"]])
        self.assertEqual("Organization A", self.intelligence.requests[-1][2]["snapshot"]["config"]["organization_id"])
        checkpoint = self.memory.record_working(run_id, self.scope, phase="planning")
        self.assertEqual(0, self.memory.list()["total"])
        self.assertEqual("working", self.memory.get(checkpoint["id"], namespace=("organization a", "reviewer"))["layer"])

    def test_unreadable_learning_namespace_abstains_without_breaking_core_memory_reads(self):
        identity = self.mapping()
        database = self.memory.data_dir / "intelligence" / "learning.sqlite3"
        database.parent.mkdir(exist_ok=True)
        database.write_bytes(b"damaged optional learning database")
        reopened = MemoryStore(self.memory.data_dir)
        self.assertFalse(reopened.status()["enabled"])
        self.assertFalse(reopened.status()["namespace_available"])
        self.assertEqual([], reopened.retrieve(self.template, self.inventory, self.scope)["hints"])
        self.assertFalse(reopened.record_working("e" * 32, self.scope, phase="running")["recorded"])
        with self.assertRaisesRegex(ValueError, "namespace"):
            reopened.get(identity)
        with self.assertRaisesRegex(ValueError, "namespace"):
            reopened.add_mapping(company=self.scope["company"], mapping_kind="field", logical="Amount", physical="Current Amount")

    def test_run_with_unavailable_namespace_cannot_inherit_local_history_after_recovery(self):
        self.mapping()
        run_id = "e" * 32
        directory = self.memory.data_dir / "runs" / run_id
        directory.mkdir(parents=True)
        atomic_json(directory / "run.json", {"intelligence_contract": 1, "intelligence_namespace_available": False,
                                             "intelligence_config": {"enabled": False, "organization_id": "local", "user_id": "local"}})
        result = self.memory.retrieve(self.template, self.inventory, self.scope, run_id=run_id)
        self.assertEqual([], result["hints"])
        self.assertEqual("learning_namespace_unavailable", result["reason"])
        self.assertFalse(self.memory.record_working(run_id, self.scope, phase="running")["recorded"])


class CurrentEvidenceIntelligenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / "source"
        source.mkdir()
        (source / "current.csv").write_text("Reference,Units,Net amount\na,1,10.03\nb,2,20.07\nc,80,900.11\n", encoding="utf-8")
        self.inventory = index_sources(source, self.root / "cache")
        self.template = {"sha256": "a" * 64, "sheets": [{"name": "Current audit", "cells": [
            {"address": "A1", "value": "Review net amount and units from current evidence."}]}]}
        self.settings = {"max_workers": 2, "profiles": [{"id": "configured-local", "protocol": "ollama", "model": "my-local-model"}]}
        self.tasks = [{"id": "first", "kind": "aggregate", "depends_on": [], "operation": {"filters": []}},
                      {"id": "second", "kind": "expression", "depends_on": ["first"], "operation": {}}]
        self.scope = {"company": "Current company"}
        self.service = RecordingIntelligence()
        self.run = self.root / "run"
        self.run.mkdir()

    def advise(self):
        return retained_audit_intelligence(self.service, self.run, self.template, self.inventory,
            self.scope, self.settings, phase="execution", tasks=self.tasks)

    def test_real_current_inputs_reach_capabilities_without_source_or_budget_changes(self):
        before = copy.deepcopy((self.inventory, self.template, self.settings, self.tasks))
        advice = self.advise()
        capabilities = {request[0] for request in self.service.requests}
        self.assertTrue({"document_classification", "spreadsheet_structure", "retrieval_ranking", "semantic_similarity",
            "entity_resolution", "anomaly_detection", "pattern_discovery", "temporal_change", "reliability",
            "online_prediction", "repair_ranking", "task_ordering", "workload_prediction", "provider_ranking"} <= capabilities)
        self.assertEqual(before, (self.inventory, self.template, self.settings, self.tasks))
        anomaly = [request for request in self.service.requests if request[0] == "anomaly_detection"]
        observed = [request[1]["values"] for request in anomaly]
        self.assertIn([1.0, 2.0, 80.0], observed)
        self.assertIn([10.03, 20.07, 900.11], observed)
        self.assertFalse(advice["sampling"]["financial_population_changed"])
        self.assertEqual({"first", "second"}, set(advice["task_ordering"]))
        self.assertTrue(all(action["context"]["sequence_order"] == "source_record_order_not_calendar_time"
                            for action in advice["actions"] if action["capability"] == "temporal_change"))
        for action in advice["actions"]:
            if action["capability"] in {"anomaly_detection", "spreadsheet_structure"}:
                self.assertTrue(action["candidate_evidence"])
                self.assertTrue(all("table_id" in item["reference"] and "row" in item["reference"]
                                    for item in action["candidate_evidence"]))
        view = prompt_advice(advice)
        self.assertTrue(view["complete_source_catalogue_still_required"])
        self.assertLessEqual(len(canonical(view).encode("utf-8")), 4200)

    def test_resume_reuses_exact_captured_algorithms_even_after_model_or_config_change(self):
        initial = self.advise()
        self.service.version = "a-newer-model"
        self.service.settings["max_algorithms"] = 1
        count = len(self.service.requests)
        self.assertEqual(initial, self.advise())
        self.assertEqual(count, len(self.service.requests))

    def test_identical_evidence_in_new_audit_gets_distinct_decision_receipts(self):
        self.advise()
        first = {request[2]["request_id"] for request in self.service.requests}
        count = len(self.service.requests)
        self.run = self.root / "another-run"
        self.run.mkdir()
        self.advise()
        second = {request[2]["request_id"] for request in self.service.requests[count:]}
        self.assertTrue(first and second)
        self.assertFalse(first & second)

    def test_spreadsheet_sequences_do_not_join_unrelated_source_tables(self):
        (self.root / "source" / "another.csv").write_text("Item,Count\nz,1\ny,2\n", encoding="utf-8")
        self.inventory = index_sources(self.root / "source", self.root / "second-cache")
        self.advise()
        sequences = [payload["items"] for capability, payload, options in self.service.requests if capability == "spreadsheet_structure"]
        self.assertGreaterEqual(len(sequences), 2)
        for sequence in sequences:
            references = [item["evidence"] for item in sequence]
            self.assertEqual(1, len({item["table_id"] for item in references}))
            self.assertTrue(all(right["row"] == left["row"] + 1 for left, right in zip(references, references[1:])))

    def test_retained_advice_tamper_fails_before_algorithm_execution(self):
        self.advise()
        path = next((self.run / "intelligence-context").glob("*.json"))
        document = json.loads(path.read_text(encoding="utf-8"))
        document["advice"]["task_ordering"] = ["nonexistent"]
        atomic_json(path, document)
        count = len(self.service.requests)
        with self.assertRaises(PlanError):
            self.advise()
        self.assertEqual(count, len(self.service.requests))

    def test_old_audit_and_disabled_new_audit_do_not_gain_new_context(self):
        atomic_json(self.run / "run.json", {"engine_version": "0.4.1"})
        self.assertIsNone(self.advise())
        self.assertEqual([], self.service.requests)
        atomic_json(self.run / "run.json", {"engine_version": "0.5.0", "intelligence_contract": 1})
        self.service.settings["enabled"] = False
        self.assertIsNone(self.advise())
        self.assertEqual([], self.service.requests)


class RealLearningAuditIntegrationTests(unittest.TestCase):
    """Actual process-isolated adapters and independently verified receipts."""

    def fixture(self):
        from engine.tests.test_audit_memory import AuditMemoryTests
        from getittaxed.intelligence import IntelligenceService
        fixture = AuditMemoryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        service = IntelligenceService(fixture.data)
        self.addCleanup(service.executor.close)
        fixture.memory.intelligence = service
        return fixture, service

    def test_verified_audit_executes_real_algorithms_and_teaches_only_its_captured_namespace(self):
        fixture, service = self.fixture()
        service.configure({"organization_id": "Audit organization", "user_id": "Reviewer", "max_algorithms": 2})
        (fixture.source / "rows.csv").write_text(
            "Company,Amount\nSynthetic Cedar Trading,12.34\nSynthetic Cedar Trading,56.78\nSynthetic Cedar Trading,900.00\n",
            encoding="utf-8")
        directory, record = fixture.make_verified_run()
        captured = service.config()
        record.update(intelligence_contract=1, intelligence_config=captured)
        atomic_json(directory / "run.json", record)
        commitment = json.loads((directory / "input-commitment.json").read_text(encoding="utf-8"))
        commitment["intelligence_config_sha256"] = fingerprint(captured)
        atomic_json(directory / "input-commitment.json", commitment)
        validated = fixture.memory._validated_run(directory, record)
        _, _, template, inventory, _, branches, _ = validated
        service.configure({"organization_id": "Other organization", "enabled": True})
        advice = retained_audit_intelligence(service, directory, template, inventory, branches[0][0],
            {"max_workers": 1, "profiles": []}, phase="execution", tasks=branches[0][1])
        executed = {action["capability"]: action for action in advice["actions"] if action["status"] == "executed"}
        self.assertTrue({"retrieval_ranking", "entity_resolution", "anomaly_detection", "pattern_discovery", "temporal_change"} <= set(executed), executed)
        self.assertTrue(all(action["algorithms"] for action in executed.values()))
        self.assertEqual("audit organization", advice["snapshot"]["scope"]["organization_id"])
        self.assertTrue(executed["anomaly_detection"]["candidate_evidence"])
        self.assertFalse(advice["sampling"]["financial_population_changed"])
        learned = fixture.memory.learn_run(directory, record)
        self.assertTrue(learned["learned"])
        self.assertEqual(0, fixture.memory.list()["total"])
        scope = service.store.scope(fixture.company, captured)["key"]
        capabilities = service.store.capabilities_with_feedback(scope)
        self.assertTrue({"memory_ranking", "document_classification", "retrieval_ranking", "online_prediction", "repair_ranking"} <= set(capabilities), capabilities)
        feedback = [item for capability in capabilities for item in service.store.samples(scope, capability)]
        self.assertTrue(feedback)
        self.assertEqual({directory.name}, {item["group"] for item in feedback})
        self.assertTrue(all(item["source"] in {"verified_outcome", "observed_operation"} for item in feedback))
        for item in service.store.samples(scope, "spreadsheet_structure"):
            self.assertTrue(item["metadata"]["sequence_id"])
            self.assertIsInstance(item["metadata"]["sequence_position"], int)
            self.assertTrue(item["metadata"]["query_id"])
        self.assertEqual([], service.store.capabilities_with_feedback(service.store.scope(fixture.company)["key"]))
        before = service.store.counts(scope)["feedback"]
        self.validation_summary = {"executed_capabilities": {name: action["algorithms"] for name, action in executed.items()},
                                   "feedback_capabilities": capabilities, "verified_feedback_rows": before,
                                   "active_models_from_single_audit": service.store.counts(scope)["active_models"],
                                   "source_rows": advice["sampling"]["catalogue_rows"]}
        fixture.memory.learn_run(directory)
        self.assertEqual(before, service.store.counts(scope)["feedback"])
        self.assertEqual(0, service.store.counts(scope)["active_models"], "One verified audit does not establish a validated classifier")
        features = canonical([item["x"] for item in feedback])
        for financial_value in ("234.56", "56.78", "900.00"):
            self.assertNotIn(financial_value, features)
        tampered = copy.deepcopy(record)
        tampered["intelligence_config"]["organization_id"] = "Other organization"
        atomic_json(directory / "run.json", tampered)
        with self.assertRaisesRegex(ValueError, "namespace/configuration commitment"):
            fixture.memory.learn_run(directory)
        self.assertEqual(before, service.store.counts(scope)["feedback"])
        atomic_json(directory / "run.json", record)
        (directory / "plan.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            fixture.memory.learn_run(directory)
        self.assertEqual(before, service.store.counts(scope)["feedback"])

    def test_explicit_preferences_train_evaluate_promote_rerank_and_revoke_real_models(self):
        from getittaxed.workbooks import inspect_template
        fixture, service = self.fixture()
        service.configure({"enabled": False, "min_training_samples": 8, "max_algorithms": 2})
        imported = fixture.import_history()
        fixture.memory.approve(imported["id"])
        template = inspect_template(fixture.template)
        inventory = {"sha256": "a" * 64, "tables": [{"columns": ["Company", "Amount"]}]}
        scope = {"company": fixture.company}
        before = fixture.memory.retrieve(template, inventory, scope)
        self.assertGreaterEqual(len(before["hints"]), 2)
        negative, positive = before["hints"][0]["id"], before["hints"][-1]["id"]
        self.assertNotEqual(memory_features(before["hints"][0]), memory_features(before["hints"][-1]))
        service.configure({"enabled": True})
        feedback = []
        for _ in range(8):
            feedback.append(fixture.memory.feedback(negative, False)["learning"])
            feedback.append(fixture.memory.feedback(positive, True)["learning"])
        training = [value["training"] for value in feedback if value.get("training")]
        self.assertTrue(training, "The ordinary memory feedback bridge must trigger continuous learning")
        key = service.store.scope(fixture.company)["key"]
        active = service.store.champions(key, "memory_ranking")
        self.assertTrue(active, training)
        for model in active:
            self.assertGreater(model["metrics"]["training_groups"], 1)
            self.assertGreater(model["metrics"]["holdout_groups"], 0)
            self.assertLess(model["metrics"]["loss"], model["metrics"]["baseline_loss"])
            self.assertFalse(set(model["training_ids"]) & set(model["holdout_ids"]))
        self.validation_summary = {"preference_feedback_rows": len(feedback), "automatic_training_cycles": len(training),
            "champions": [{"algorithm": model["algorithm_id"], "metrics": model["metrics"]} for model in active]}
        after = fixture.memory.retrieve(template, inventory, scope)
        self.assertEqual(positive, after["hints"][0]["id"])
        self.assertTrue(after["intelligence_ranking"]["model_versions"])
        self.assertEqual({item["id"] for item in before["hints"]}, {item["id"] for item in after["hints"]})
        fixture.memory.invalidate(positive)
        self.assertEqual([], service.store.champions(key, "memory_ranking"))
        self.validation_summary["champions_after_memory_invalidation"] = 0
        rerun = fixture.memory.retrieve(template, inventory, scope)
        self.assertNotIn("intelligence_ranking", rerun)
        self.assertNotIn(positive, {item["id"] for item in rerun["hints"]})


class ApplicationLearningBoundaryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def application(self, *, corrupt=False):
        from getittaxed.service import Application
        data = self.root / "application"
        if corrupt:
            path = data / "intelligence" / "learning.sqlite3"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"damaged optional learning database")
        app = Application(data)
        self.addCleanup(app.shutdown)
        return app

    def completed_audit(self, app):
        from engine.tests.test_service_release import wait_for
        from getittaxed.demo import create_demo
        from openpyxl import load_workbook
        paths = create_demo(self.root / "current-audit")
        plan = json.loads(Path(paths["plan_path"]).read_text(encoding="utf-8"))
        run_id = app.start(paths, authored_requirements=plan["requirement_manifest"])["run_id"]
        record = wait_for(app, run_id)
        self.assertEqual("verified", record["status"], record["issues"])
        self.assertEqual(2, len(record["reports"]))
        totals = set()
        for path in record["reports"]:
            book = load_workbook(path, data_only=True)
            try:
                self.assertEqual(2, book["Summary"]["B1"].value)
                totals.add(str(book["Summary"]["B2"].value))
            finally:
                book.close()
        self.assertEqual({"300.3", "550.55"}, totals)
        return record

    def test_corrupt_optional_ml_database_still_publishes_exact_verified_financial_reports(self):
        app = self.application(corrupt=True)
        self.assertIsNone(app.intelligence)
        record = self.completed_audit(app)
        self.assertFalse(record["intelligence_namespace_available"])
        self.assertFalse(record["intelligence_config"]["enabled"])
        self.assertFalse(record["learning"]["learned"])
        self.assertFalse(app.memory.status()["namespace_available"])

    def test_learning_disabled_keeps_complete_independent_financial_execution(self):
        app = self.application()
        app.dispatch("intelligence.configure", {"config": {"enabled": False}})
        record = self.completed_audit(app)
        self.assertTrue(record["intelligence_namespace_available"])
        self.assertFalse(record["intelligence_config"]["enabled"])
        self.assertEqual(0, app.intelligence.status()["namespace_counts"]["decisions"])
        self.assertEqual(0, app.intelligence.status()["namespace_counts"]["feedback"])
        self.assertTrue(record["learning"]["learned"], "The existing historical-memory workflow remains independently usable")

    def test_learning_update_blocks_mutations_before_touching_retained_audit_or_runtime(self):
        from unittest.mock import patch
        from getittaxed import service
        app = self.application()
        app.intelligence_busy = True
        self.addCleanup(setattr, app, "intelligence_busy", False)
        with patch.object(app, "record", side_effect=AssertionError("Touched a retained audit before the ownership gate")), \
                patch.object(app.local_models, "dispatch", side_effect=AssertionError("Touched the local runtime before the ownership gate")), \
                patch.object(service, "UpdateManager", side_effect=AssertionError("Touched application updates before the ownership gate")):
            for operation in (lambda: app.start({}), lambda: app.resume("f" * 32),
                              lambda: app.reconfigure("f" * 32, {}),
                              lambda: app.dispatch("models.local.configure", {}),
                              lambda: app.dispatch("updates.install", {}),
                              lambda: app.dispatch("updates.rollback", {}),
                              lambda: app.dispatch("memory.add_mapping", {})):
                with self.assertRaises(ValueError):
                    operation()
        self.assertIsInstance(app.dispatch("memory.status", {}), dict)
        self.assertFalse(app.active)


if __name__ == "__main__":
    unittest.main()
