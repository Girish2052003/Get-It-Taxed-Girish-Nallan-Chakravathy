"""Executable checks for bounded coverage, attribution and agent requests."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.config import atomic_json
from getittaxed.contracts import PlanError
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.integration import _current_evidence, investigate
from getittaxed.intelligence.orchestrator import Orchestrator
from getittaxed.intelligence.registry import AlgorithmRegistry
from getittaxed.intelligence.source_index import SourceIndex, spread_indices, reservoir
from getittaxed.intelligence.store import LearningStore
from getittaxed.sources import index_sources


class InlineExecutor:
    def close(self):
        pass

    def execute(self, adapter, operation, payload, *, state=None, config=None, **kwargs):
        return adapter.run(payload, state=state, config=config)


class EvidenceRanker(Algorithm):
    def __init__(self, identity, reverse=False):
        self.reverse = reverse
        self.spec = AlgorithmSpec(identity, "retrieval", ("retrieval_ranking",),
                                  parameter_space={"direction": (-1, 1)})

    def run(self, payload, *, state=None, config=None):
        sign = config.get("direction", 1) * (-1 if self.reverse else 1)
        return {"scores": [sign * item["features"]["relevance"] for item in payload["items"]], "higher_is_better": True}


class SourceCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.store = LearningStore(self.root / "private")
        self.scope = self.store.scope("Synthetic firm")["key"]

    def sample(self, inventory, maximum=8, per_table=4, budget=64):
        return _current_evidence(inventory, maximum, per_table, 512, store=self.store, scope=self.scope,
                                 config={"source_scan_rows": budget, "source_index_timeout_ms": 10000,
                                         "source_index_max_items": 128})

    def test_strata_rotation_visits_every_position_without_front_bias(self):
        covered = set()
        for epoch in range(20):
            positions = spread_indices(97, 5, epoch)
            self.assertEqual(5, len(set(positions)))
            self.assertGreaterEqual(positions[-1], 77)
            covered.update(positions)
        self.assertEqual(set(range(97)), covered)
        sample, seen = reservoir(iter(range(10000)), 8, 41)
        self.assertEqual((8, 10000), (len(sample), seen))
        self.assertTrue(any(value > 128 for value in sample))

    def test_late_tables_and_rows_visible_with_bounded_memory_and_durable_progress(self):
        for index in range(16):
            (self.source / f"source-{index:02}.csv").write_text(
                "Record,Value\n" + "".join(f"entry-{row},{row}\n" for row in range(200)), encoding="utf-8")
        inventory = index_sources(self.source, self.root / "cache")
        before = copy.deepcopy(inventory)
        first = self.sample(inventory, maximum=4, per_table=4, budget=20)
        self.assertLessEqual(len(first["rows"]), 4)
        self.assertLessEqual(first["sampling"]["rows_examined"], 20)
        self.assertFalse(first["sampling"]["complete"])
        initial_tables = {item["id"] for item in first["tables"]}
        self.assertIn(inventory["tables"][12]["id"], initial_tables)
        # An extraction-contract upgrade changes reservoir seeds. Measure
        # actual late-row coverage across the bounded observation sequence.
        observed = [row["row"] for row in first["rows"]]
        previous = first["sampling"]["cumulative_sequential_rows"]
        for _ in range(8):
            later = self.sample(inventory, maximum=4, per_table=4, budget=20)
            self.assertLessEqual(len(later["rows"]), 4)
            self.assertLessEqual(later["sampling"]["rows_examined"], 20)
            self.assertGreaterEqual(later["sampling"]["cumulative_sequential_rows"], previous)
            previous = later["sampling"]["cumulative_sequential_rows"]
            observed.extend(row["row"] for row in later["rows"])
        self.assertGreater(later["sampling"]["cumulative_sequential_rows"], first["sampling"]["cumulative_sequential_rows"])
        self.assertEqual(16, later["sampling"]["metadata_tables_covered"])
        self.assertGreater(max(observed), 32)
        # Epoch eight is an even epoch: its quota-one reserved probe must
        # itself reach a late row, regardless of the changed catalogue hash.
        self.assertGreater(max(row["row"] for row in later["rows"]), 32)
        reopened = LearningStore(self.root / "private")
        self.assertEqual(self.scope, reopened.scope("Synthetic firm")["key"])
        self.store = reopened
        restarted = self.sample(inventory, maximum=4, per_table=4, budget=20)
        self.assertEqual(later["sampling"]["epoch"] + 1, restarted["sampling"]["epoch"])
        self.assertEqual(before, inventory)

    def test_index_hash_invalidation_scope_isolation_and_retention(self):
        (self.source / "records.csv").write_text("OldMarker,Value\na,1\nb,2\n", encoding="utf-8")
        first = index_sources(self.source, self.root / "cache")
        self.sample(first)
        index = SourceIndex(self.store)
        self.assertTrue(index.search(first, "OldMarker", scope=self.scope))
        self.assertFalse(index.search(first, "OldMarker", scope=self.store.scope("Different firm")["key"]))
        (self.source / "records.csv").write_text("NewMarker,Value\na,3\nb,4\n", encoding="utf-8")
        changed = index_sources(self.source, self.root / "cache")
        self.assertFalse(index.search(changed, "OldMarker", scope=self.scope))
        self.sample(changed)
        self.assertTrue(index.search(changed, "NewMarker", scope=self.scope))
        self.assertFalse(index.search(changed, "OldMarker", scope=self.scope))
        with self.store.db() as db:
            self.assertLessEqual(db.execute("SELECT count(*) FROM source_items WHERE scope=?", (self.scope,)).fetchone()[0], 128)


class StrategyAttributionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = LearningStore(Path(self.temporary.name))
        self.registry = AlgorithmRegistry([EvidenceRanker("useful_ranker"), EvidenceRanker("opposite_ranker", True)])
        self.orchestrator = Orchestrator(self.store, self.registry, InlineExecutor())
        self.store.configure({"exploration": 0., "latency_weight": 0., "max_algorithms": 2})
        self.payload = {"query": "current evidence", "items": [
            {"id": "irrelevant", "features": {"relevance": 0}, "evidence": {"table_id": "unused-table"}},
            {"id": "relevant", "features": {"relevance": 1}, "evidence": {"table_id": "used-table"}}]}

    def test_only_actual_aligned_use_receives_distinct_credit_and_receipt_is_idempotent(self):
        decision = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-a")
        receipt = self.orchestrator.attribute_outcome(decision["decision_id"], company="client", run_id="run-a", task_id="task",
            used_candidate_ids=["relevant"], excluded_candidate_ids=["irrelevant"], evidence_ids=["verified-output"])
        self.assertEqual("recorded", receipt["status"])
        self.assertEqual({"useful_ranker": 1., "opposite_ranker": 0.}, receipt["algorithm_rewards"])
        self.assertFalse(receipt["causal_improvement_claim"])
        self.assertEqual("verified_pairwise_order", receipt["source"])
        repeat = self.orchestrator.attribute_outcome(decision["decision_id"], company="client", run_id="run-a", task_id="task",
            used_candidate_ids=["relevant"], excluded_candidate_ids=["irrelevant"], evidence_ids=["verified-output"])
        self.assertEqual("already_recorded", repeat["status"])
        scope = self.store.scope("client")["key"]
        self.assertEqual([1.], self.store.performance(scope, "retrieval_ranking")["useful_ranker"]["rewards"])
        self.assertEqual("unattributed", self.orchestrator.attribute_outcome(decision["decision_id"], company="client",
            run_id="run-a", task_id="unrelated", used_candidate_ids=[], evidence_ids=["verified-output"])["status"])
        for company, run, candidates in [("foreign", "run-a", ["relevant"]), ("client", "wrong-run", ["relevant"]),
                                           ("client", "run-a", ["made-up"])]:
            with self.assertRaises(ValueError):
                self.orchestrator.attribute_outcome(decision["decision_id"], company=company, run_id=run, task_id="task",
                    used_candidate_ids=candidates, evidence_ids=["verified-output"])

    def test_measured_strategy_selection_changes_combination_and_executes_parameters(self):
        first = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-a")
        scope = self.store.scope("client")["key"]
        event = self.store.event(scope, first["decision_id"])
        self.orchestrator.strategies.observe(scope, "retrieval_ranking", event, 0., algorithm_rewards={}, receipt="explicit-1",
            source="explicit_user_usefulness", evidence_ids=[first["decision_id"]])
        second = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-b")
        self.assertNotEqual(first["strategy"]["id"], second["strategy"]["id"])
        self.assertEqual("contextual_measured_strategy", second["strategy"]["selection"])
        for direction in (-1, 1):
            self.store.configure({"selection_mode": "single", "disabled_algorithms": ["opposite_ranker"],
                                  "algorithm_parameters": {"useful_ranker": {"direction": direction}}})
            result = self.orchestrator.request("retrieval_ranking", self.payload, company="parameters")
            self.assertEqual([0, direction], result["results"][0]["output"]["scores"])
            self.assertEqual({"direction": direction}, result["strategy"]["steps"][0]["parameters"])

    def test_every_registered_retrieval_tuning_value_executes_real_adapter(self):
        from getittaxed.intelligence.algorithms.retrieval import Retrieval
        payload = {"query": "stock quantity", "items": [{"id": "a", "text": "stock quantity"}, {"id": "b", "text": "travel expense"}]}
        for name in ("bm25", "minhash", "lsh", "latent_semantic", "rrf"):
            adapter = Retrieval(name)
            for parameter, values in adapter.spec.parameter_space.items():
                for value in values:
                    with self.subTest(adapter=name, parameter=parameter, value=value):
                        result = adapter.run(payload, config={parameter: value})
                        self.assertEqual(2, len(result["scores"]))

    def test_behavioral_strategy_reward_cannot_teach_financial_capabilities(self):
        result = self.orchestrator.request("retrieval_ranking", self.payload, company="client")
        scope = self.store.scope("client")["key"]
        event = self.store.event(scope, result["decision_id"])
        for capability in ("retrieval_ranking", "personalization"):
            with self.subTest(capability=capability), self.assertRaises(ValueError):
                self.orchestrator.strategies.observe(scope, capability, event, 1., algorithm_rewards={},
                    receipt="ordinary-click", source="observed_action_choice", evidence_ids=[event["id"]])

    def test_strategy_compaction_cannot_double_credit_an_old_verified_task(self):
        self.store.configure({"max_events": 100})
        decision = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-a")
        scope = self.store.scope("client")["key"]
        for index in range(102):
            receipt = self.orchestrator.attribute_outcome(decision["decision_id"], company="client", run_id="run-a",
                task_id="task-" + str(index), used_candidate_ids=["relevant"], excluded_candidate_ids=["irrelevant"], evidence_ids=["verified-output"])
            self.assertEqual("recorded", receipt["status"])
        with self.store.db() as db:
            self.assertEqual(100, db.execute("SELECT count(*) FROM strategy_observations WHERE scope=?", (scope,)).fetchone()[0])
            self.assertEqual(102, db.execute("SELECT count(*) FROM strategy_receipts WHERE scope=?", (scope,)).fetchone()[0])
        before = self.store.performance(scope, "retrieval_ranking")
        result = self.orchestrator.attribute_outcome(decision["decision_id"], company="client", run_id="run-a",
            task_id="task-0", used_candidate_ids=["relevant"], excluded_candidate_ids=["irrelevant"], evidence_ids=["verified-output"])
        self.assertEqual("already_recorded", result["status"])
        self.assertEqual(before, self.store.performance(scope, "retrieval_ranking"))
        event = self.store.event(scope, decision["decision_id"])
        with self.assertRaisesRegex(ValueError, "cannot change"):
            self.orchestrator.strategies.observe(scope, "retrieval_ranking", event, .5,
                algorithm_rewards={"useful_ranker": .5}, source="verified_pairwise_order", evidence_ids=["verified-output"],
                receipt=["verified-task", "run-a", "task-0", ["relevant"], ["irrelevant"]])

    def test_request_retry_cannot_rebind_inputs_or_stochastic_results_to_old_receipt(self):
        self.store.configure({"selection_mode": "single", "disabled_algorithms": ["opposite_ranker"]})
        first = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-a", request_id="agent-query")
        scope = self.store.scope("client")["key"]
        before = self.store.performance(scope, "retrieval_ranking")
        changed = copy.deepcopy(self.payload)
        changed["items"][1]["id"] = "rotated-later-row"
        with self.assertRaisesRegex(ValueError, "cannot change"):
            self.orchestrator.request("retrieval_ranking", changed, company="client", run_id="run-a", request_id="agent-query")
        self.assertEqual(before, self.store.performance(scope, "retrieval_ranking"))
        self.registry.get("useful_ranker").reverse = True
        second = self.orchestrator.request("retrieval_ranking", self.payload, company="client", run_id="run-a", request_id="agent-query")
        self.assertNotEqual(first["ranking"], second["ranking"])
        self.assertNotEqual(first["decision_id"], second["decision_id"])
        for result in (first, second):
            event = self.store.event(scope, result["decision_id"])
            self.assertEqual(result["ranking"], event["ranking"])
            self.assertEqual("agent-query", event["logical_request_id"])
            self.assertEqual(result["ranking"], event["algorithm_rankings"]["useful_ranker"]["ranking"])


class AgentInvestigationTests(unittest.TestCase):
    def test_planner_agent_query_preserves_required_original_page_delivery(self):
        from getittaxed.planning import TemplatePlanner
        class Documents:
            docs, limit = {"requirement:current": [1]}, 2048
            def read(self, document, page):
                return {"document": document, "page": page, "pages": 1, "entries": [{"current": True}]}
        class Gateway:
            def __init__(self):
                self.calls = []
            def request_json(self, role, instruction, body, schema):
                self.calls.append(body)
                if len(self.calls) == 1:
                    return {"intelligence": {"capability": "retrieval_ranking", "query": "current wording"}, "notes": "Check source"}
                return {"answer": "reviewed"}
        with tempfile.TemporaryDirectory() as temporary:
            gateway, state = Gateway(), {}
            planner = TemplatePlanner(gateway, temporary)
            planner.documents = Documents()
            planner.intelligence_query = lambda request: {"status": "executed", "advisory_only": True}
            result = planner._ask("planner", "Use evidence", {"input": {"requirements": [{"document": "requirement:current"}]}},
                {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}, state)
            self.assertEqual("reviewed", result["answer"])
            self.assertEqual(2, len(gateway.calls))
            self.assertIn("retrieved", gateway.calls[0])
            self.assertIn("requested_intelligence", gateway.calls[1])
            self.assertEqual([("requirement:current", 1)], state["planner_retrieval"]["delivered"])

    def test_current_pause_suppresses_indexing_and_verified_feedback_for_pinned_audit(self):
        from getittaxed.intelligence import IntelligenceService
        from getittaxed.intelligence.integration import retained_audit_intelligence, record_verified_audit_feedback
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / "runs" / ("a" * 32)
            run.mkdir(parents=True)
            service = IntelligenceService(root, executor=InlineExecutor())
            try:
                atomic_json(run / "run.json", {"agent_intelligence_contract": 1, "intelligence_contract": 1,
                                                "intelligence_config": service.config()})
                service.configure({"enabled": False})
                with patch.object(SourceIndex, "sample", side_effect=AssertionError("Paused learning must not index")):
                    self.assertIsNone(retained_audit_intelligence(service, run, {}, {}, {}, {}))
                    self.assertEqual("disabled", investigate(service, run, {}, {}, {},
                        {"capability": "retrieval_ranking", "query": "current"})["status"])
                    self.assertEqual("paused_by_current_privacy_setting", record_verified_audit_feedback(service, object(), [])["reason"])
            finally:
                service.close()

    def test_repair_agent_can_request_local_advice_without_skipping_required_pages(self):
        from getittaxed.repair_context import paged_request
        class Documents:
            required, upstream_ids, limit = ["required"], {}, 2048
            def read(self, document, page):
                return {"document": document, "page": page, "pages": 1, "entries": [{"current": True}]}
        class Gateway:
            def __init__(self):
                self.calls = []
            def request_json(self, role, instruction, body, schema, **kwargs):
                self.calls.append(body)
                if len(self.calls) == 1:
                    return {"intelligence": {"capability": "retrieval_ranking", "query": "current wording"}, "notes": "Review source"}
                return {"accepted": True}
        gateway, queries, saves, cursor = Gateway(), [], [], {}
        def advice(query):
            queries.append(query)
            return {"status": "executed", "advisory_only": True, "candidate_evidence": [{"id": "current"}]}
        result = paged_request(gateway, "verifier", "Check", {},
            {"type": "object", "properties": {"accepted": {"type": "boolean"}}, "required": ["accepted"]},
            Documents(), cursor, lambda: saves.append(True), "test", intelligence=advice)
        self.assertTrue(result["accepted"])
        self.assertEqual(1, len(queries))
        self.assertEqual(2, len(gateway.calls))
        self.assertIn("retrieved_documents", gateway.calls[0])
        self.assertIn("requested_intelligence", gateway.calls[1])
        self.assertFalse(cursor["required_next"])

    def test_actual_on_demand_receipt_reuses_exact_result_and_rejects_tamper(self):
        from getittaxed.intelligence import IntelligenceService
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "SOURCE"
            source.mkdir()
            (source / "current.csv").write_text("Stock,Quantity\na,2\nb,3\n", encoding="utf-8")
            inventory = index_sources(source, root / "cache")
            run = root / "runs" / ("a" * 32)
            run.mkdir(parents=True)
            service = IntelligenceService(root, executor=InlineExecutor())
            try:
                config = service.config()
                atomic_json(run / "run.json", {"agent_intelligence_contract": 1, "intelligence_contract": 1,
                                                "intelligence_config": config})
                query = {"capability": "retrieval_ranking", "query": "stock quantity"}
                template = {"sha256": "b" * 64, "sheets": []}
                first = investigate(service, run, template, inventory, {"company": "client"}, query)
                self.assertEqual("executed", first["status"], first)
                self.assertTrue(first["candidate_evidence"])
                self.assertTrue(first["complete_source_catalogue_still_required"])
                self.assertEqual(first, investigate(service, run, template, inventory, {"company": "client"}, query))
                path = next((run / "intelligence-investigations").glob("*.json"))
                envelope = json.loads(path.read_text())
                envelope["result"]["status"] = "tampered"
                atomic_json(path, envelope)
                with self.assertRaises(PlanError):
                    investigate(service, run, template, inventory, {"company": "client"}, query)
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
