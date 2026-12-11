"""Versioned, JSON-only contracts for the complementary learning system."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class AlgorithmSpec:
    id: str
    domain: str
    capabilities: tuple[str, ...]
    input_kind: str = "items"
    supervised: bool = False
    online: bool = False
    min_samples: int = 0
    backend: str = "builtin"
    complexity: float = 1.0
    description: str = ""
    target_kind: str = "classification"
    implementation_version: int = 1
    purpose: str = "prediction"
    parameter_space: dict[str, tuple] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        value = asdict(self)
        value["capabilities"] = list(self.capabilities)
        return value


class Algorithm:
    """Trusted adapters implement these methods; model state is plain JSON.

    ``fit`` receives examples ``{x: feature mapping, y: label, group: run ID}``.
    ``run`` receives current evidence, usually ``items`` containing id, text and
    features, with an optional query, values, matrix, pairs or transactions.
    Scores align with input items, with an explicit score_kind and direction.
    A score is never a verified financial value or a probability by implication.
    """

    spec: AlgorithmSpec

    def availability(self, config: dict | None = None) -> dict:
        return {"available": True, "reason": "Bundled local implementation"}

    def fit(self, samples: list[dict], *, config: dict | None = None,
            previous: dict | None = None) -> dict:
        raise NotImplementedError("This adapter does not train a model")

    def run(self, payload: dict, *, state: dict | None = None,
            config: dict | None = None) -> dict:
        raise NotImplementedError("An executable adapter must implement run")


CAPABILITIES = {
    "document_classification": "document",
    "spreadsheet_structure": "spreadsheet",
    "semantic_similarity": "semantic",
    "retrieval_ranking": "retrieval",
    "memory_ranking": "retrieval",
    "entity_resolution": "relationships",
    "anomaly_detection": "analytics",
    "pattern_discovery": "patterns",
    "temporal_change": "temporal",
    "online_prediction": "continual",
    "reliability": "reliability",
    "personalization": "personalization",
    "workload_prediction": "optimization",
    "repair_ranking": "continual",
    "provider_ranking": "optimization",
    "task_ordering": "optimization",
    "workflow_prediction": "personalization",
    "strategy_selection": "optimization",
}
