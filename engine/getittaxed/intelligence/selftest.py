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
            return {"ok": True, "selected_algorithms": selected["algorithms"],
                    "trained_algorithm": adapter.spec.id, "private_worker": True,
                    "available_algorithms": service.status()["counts"]["available_algorithms"]}
        finally:
            service.close()
