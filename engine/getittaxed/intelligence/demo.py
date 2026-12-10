"""Isolated synthetic acceptance: actual algorithms, learning and model changes."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .service import IntelligenceService


def synthetic_samples(count=64):
    return [{"x": {"signal": float(index % 2), "other": (index % 3) / 10,
                    "score": .8 if index % 2 else .2, "prediction": .9 if index % 2 else .1},
             "y": index % 2, "group": "synthetic-audit-" + str(index // 8),
             "arm": "preferred" if index % 2 else "unhelpful"}
            for index in range(count)]


def algorithm_probe_payload(identifier):
    examples = synthetic_samples(40)
    payload = {"items": [{"id": "example-" + str(index),
                 "text": "matching inventory evidence" if index % 2 else "unrelated travel document",
                 "features": sample["x"]} for index, sample in enumerate(examples)],
               "query": "inventory evidence", "values": [0.] * 40 + [1.] * 40,
               "pairs": [["Example entity", "Example entity"], ["Example entity", "Unrelated"]],
               "transactions": [["x", "y"], ["x", "y"], ["x", "z"], ["y", "z"]],
               "query_features": examples[1]["x"]}
    if identifier == "hungarian":
        payload["matrix"] = [[4, 1, 3], [2, 0, 5], [3, 2, 2]]
    if identifier in {"seasonal_decomposition", "change_point", "cusum", "ewma"}:
        payload["values"] = [float(i % 4) for i in range(24)] + [10. + float(i % 4) for i in range(24)]
    return payload


def run_learning_demo():
    checks, executed, domains = {}, [], set()
    with tempfile.TemporaryDirectory(prefix="GetItTaxed-learning-check-") as directory:
        service = IntelligenceService(directory)
        restarted = imported = None
        try:
            service.configure({"auto_learn": False, "auto_promote": True, "max_algorithms": 1,
                               "max_runtime_ms": 5000, "training_timeout_ms": 10000,
                               "min_training_samples": 8,
                               "algorithm_parameters": {"online_sgd": {"epochs": 1, "learning_rate": .01}}})
            # This proves implementations execute inside the installed private
            # interpreter. It does not claim the synthetic data is a real audit.
            for descriptor in service.registry.catalogue(service.config()):
                if descriptor["backend"] != "builtin":
                    continue
                adapter = service.registry.get(descriptor["id"])
                config = service.registry.parameters(descriptor["id"], service.config())
                state = service.executor.execute(adapter, "fit", synthetic_samples(), config=config,
                                                 timeout_ms=10000) if descriptor["supervised"] else None
                result = service.executor.execute(adapter, "run", algorithm_probe_payload(descriptor["id"]),
                                                   state=state, config=config, timeout_ms=10000)
                if result.get("status") != "ok" or not result.get("scores"):
                    raise AssertionError("Bundled algorithm did not execute: " + descriptor["id"] + " " + str(result))
                executed.append(descriptor["id"])
                domains.add(descriptor["domain"])
            checks["bundled_algorithms_execute"] = bool(executed)
            checks["twelve_domains_execute"] = len(domains) == 12
            retrieval = service.request("retrieval_ranking", {"query": "inventory quantity",
                "items": [{"id": "relevant", "text": "inventory quantity stock evidence"},
                          {"id": "irrelevant", "text": "travel calendar"}]},
                company="Synthetic learning check", evidence_ids=["synthetic:current-evidence"])
            checks["real_orchestrator_ranks_current_evidence"] = retrieval["status"] == "executed" and retrieval["ranking"][0] == "relevant"
            company = "Synthetic learning check"
            for index, sample in enumerate(synthetic_samples()):
                service.record_feedback("memory_ranking", sample["x"], sample["y"], company=company,
                    run_id=sample["group"], evidence_ids=["synthetic:label:" + str(index)],
                    source="approved_preference", feedback_id="synthetic-feedback-" + str(index), auto_train=False)
            first = service.learner.train(company, "memory_ranking", "online_sgd")
            weak = next((m for m in first["models"] if m.get("status") == "active"), None)
            checks["held_out_evaluation_promotes"] = weak is not None
            if weak is None:
                raise AssertionError("The first real learning model did not pass: " + str(first))
            current = {"items": [{"id": "unhelpful", "features": synthetic_samples()[0]["x"]},
                                  {"id": "helpful", "features": synthetic_samples()[1]["x"]}]}
            pinned = service.pin("synthetic-retained-audit", company)
            before = service.request("memory_ranking", current, company=company)
            checks["learned_ranking_is_in_use"] = bool(before["model_versions"]) and before["ranking"][0] == "helpful"
            service.configure({"algorithm_parameters": {"online_sgd": {"epochs": 30, "learning_rate": .08}}})
            second = service.learner.train(company, "memory_ranking", "online_sgd")
            strong = next((m for m in second["models"] if m.get("status") == "active"), None)
            checks["better_challenger_promotes"] = strong is not None and strong["metrics"]["loss"] < weak["metrics"]["loss"]
            if strong is None:
                raise AssertionError("The stronger model did not improve: " + str(second))
            retained = service.request("memory_ranking", current, company=company, snapshot=pinned)
            checks["retained_audit_keeps_model"] = retained["model_versions"].get("online_sgd") == weak["id"]
            service.configure({"algorithm_parameters": {"online_sgd": {"epochs": 1, "learning_rate": .000001}}})
            rejected = service.learner.train(company, "memory_ranking", "online_sgd")
            checks["worse_challenger_rejected"] = any(m.get("status") == "rejected" for m in rejected["models"])
            rollback = service.dispatch("intelligence.rollback", {"company": company, "capability": "memory_ranking"})
            checks["rollback_restores_previous_model"] = rollback["model_id"] == weak["id"]
            original = service.request("memory_ranking", current, company=company)
            service.close()
            restarted = IntelligenceService(directory)
            after = restarted.request("memory_ranking", current, company=company)
            checks["restart_preserves_predictions"] = after["scores"] == original["scores"] and after["model_versions"] == original["model_versions"]
            count = restarted.status(company)["counts"]["feedback"]
            sample = synthetic_samples()[0]
            duplicate = restarted.record_feedback("memory_ranking", sample["x"], sample["y"], company=company,
                run_id=sample["group"], evidence_ids=["synthetic:label:0"], source="approved_preference",
                feedback_id="synthetic-feedback-0", auto_train=False)
            checks["duplicate_outcome_not_relearned"] = duplicate["status"] == "already_recorded" and restarted.status(company)["counts"]["feedback"] == count
            other = restarted.request("memory_ranking", current, company="Another synthetic company")
            checks["company_isolation"] = not other["model_versions"]
            restarted.configure({"organization_id": "another synthetic organization"})
            other = restarted.request("memory_ranking", current, company=company)
            checks["organization_isolation"] = not other["model_versions"]
            restarted.configure({"organization_id": "local", "enabled": False})
            checks["disabled_path_preserves_fallback"] = restarted.request("memory_ranking", current, company=company)["status"] == "disabled"
            restarted.configure({"enabled": True})
            exported = Path(directory) / "synthetic-learning.json"
            restarted.export(company, exported)
            imported = IntelligenceService(Path(directory) / "another-installation")
            imported.import_data(company, exported)
            checks["import_does_not_inherit_trust"] = imported.status(company)["counts"]["active_models"] == 0 and imported.status(company)["counts"]["feedback"] == 0
            restarted.invalidate_evidence(["synthetic:label:0"], company)
            revoked = restarted.request("memory_ranking", current, company=company)
            checks["withdrawn_evidence_revokes_model"] = not revoked["model_versions"]
            if not all(checks.values()):
                raise AssertionError("Learning acceptance checks failed: " + json.dumps(checks, sort_keys=True))
            return {"status": "passed", "checks": checks, "algorithms_executed": executed,
                    "domains": sorted(domains), "synthetic": True, "client_training_changed": False,
                    "summary": "Actual local algorithms, held-out model learning, promotion, rejection, rollback and restart passed in an isolated synthetic workspace."}
        finally:
            service.close()
            if restarted:
                restarted.close()
            if imported:
                imported.close()


if __name__ == "__main__":
    print(json.dumps(run_learning_demo(), indent=2))
