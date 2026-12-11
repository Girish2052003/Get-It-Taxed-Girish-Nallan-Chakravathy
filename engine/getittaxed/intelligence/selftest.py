"""Small installed-runtime probe; full lifecycle acceptance runs in the UI gate."""
from __future__ import annotations

import tempfile


def self_test():
    from .service import IntelligenceService
    with tempfile.TemporaryDirectory(prefix="GetItTaxed-learning-selftest-") as directory:
        service = IntelligenceService(directory)
        try:
            service.configure({"max_algorithms": 1, "max_runtime_ms": 5000})
            selected = service.request("retrieval_ranking", {"query": "quantity evidence", "items": [
                {"id": "relevant", "text": "quantity evidence"}, {"id": "unrelated", "text": "travel directions"}]})
            assert selected["status"] == "executed" and selected["ranking"][0] == "relevant", selected
            adapter = service.registry.get("online_sgd")
            examples = [{"x": {"signal": i % 2}, "y": i % 2, "group": str(i // 4)} for i in range(32)]
            state = service.executor.execute(adapter, "fit", examples, config={"epochs": 40}, timeout_ms=5000)
            output = service.executor.execute(adapter, "run", {"items": [
                {"id": "low", "features": {"signal": 0}}, {"id": "high", "features": {"signal": 1}}]}, state=state, timeout_ms=5000)
            assert output["scores"][1] > output["scores"][0], output
            profile = service.registry.get("matrix_profile")
            profiled = service.executor.execute(profile, "run", {"values": [0., 1., 0., -1.] * 12}, timeout_ms=5000)
            assert profiled["status"] == "ok" and max(profiled["scores"]) < 1e-8, profiled
            workflow = service.registry.get("markov_workflow")
            transitions = [{"x": {"previous_action": "navigate_audit", "page": "audit"},
                            "y": "navigate_history", "group": str(index)} for index in range(8)]
            workflow_state = service.executor.execute(workflow, "fit", transitions, timeout_ms=5000)
            following = service.executor.execute(workflow, "run", {"items": [{"features": transitions[0]["x"]}]},
                                                 state=workflow_state, timeout_ms=5000)
            assert following["labels"] == ["navigate_history"], following
            from ..modes.controller import execution_boundary
            shared_modes = {}
            for mode in ("deterministic", "hybrid", "agentic"):
                with execution_boundary(mode):
                    result = service.request("retrieval_ranking", {"query": "quantity evidence", "items": [
                        {"id": "relevant", "text": "quantity evidence"}, {"id": "unrelated", "text": "travel directions"}]})
                assert result["status"] == "executed" and result["ranking"][0] == "relevant", result
                shared_modes[mode] = {"status": result["status"], "algorithms": result["algorithms"]}
            return {"ok": True, "selected_algorithms": selected["algorithms"],
                    "trained_algorithm": adapter.spec.id, "private_worker": True,
                    "advanced_methods_exercised": [profile.spec.id, workflow.spec.id],
                    "shared_mode_intelligence": shared_modes,
                    "available_algorithms": service.status()["counts"]["available_algorithms"]}
        finally:
            service.close()
