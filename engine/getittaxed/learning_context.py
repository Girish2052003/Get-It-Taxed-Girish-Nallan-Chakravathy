"""Pin bounded historical guidance while keeping current audit inputs authoritative."""

import json
from pathlib import Path

from .config import atomic_json
from .run_records import read_run_record
from .contracts import PlanError, canonical, fingerprint


def retained_guidance(store, run_dir, template, inventory, scope, *, phase):
    directory = Path(run_dir)
    review = None
    record_path = directory / "run.json"
    if record_path.is_file():
        record = read_run_record(record_path)
        review = record.get("review_context")
    if store is None and not review:
        return None
    identity = {"template": template["sha256"], "sources": inventory.get("sha256"),
                "scope": scope, "phase": phase}
    if review:
        commitment = json.loads((directory / "input-commitment.json").read_text(encoding="utf-8"))
        if (commitment.get("review_context_sha256") != fingerprint(review)
                or review.get("template_sha256") != template["sha256"]
                or review.get("source_sha256") != inventory.get("sha256")):
            raise PlanError("The proposed report correction does not match this audit's committed inputs.")
        identity["review_context_sha256"] = fingerprint(review)
    path = directory / "memory-context" / (fingerprint(identity) + ".json")
    if path.exists():
        envelope = json.loads(path.read_text(encoding="utf-8"))
        payload = {key: value for key, value in envelope.items() if key != "sha256"}
        if envelope.get("identity") != identity or envelope.get("sha256") != fingerprint(payload):
            raise PlanError("The retained historical guidance failed its run integrity check.")
        return envelope["guidance"]
    guidance = store.retrieve(template, inventory, scope, limit=8, run_id=directory.name) if store else {"enabled": False, "hints": []}
    if review and all(not scope.get(key) or scope[key] == value for key, value in review["scope"].items()):
        proposal = {"id": "report-review:" + review["review_id"], "layer": "corrective", "trust": "pending",
                    "proposed_method": review["guidance"], "scope": review["scope"], "policy": review["policy"],
                    "financial_correctness_claim": False}
        guidance = {**guidance, "enabled": True, "hints": [proposal, *guidance.get("hints", [])]}
        while len(canonical(guidance).encode("utf-8")) > 8192 and len(guidance["hints"]) > 1:
            guidance["hints"].pop()
    if len(canonical(guidance).encode("utf-8")) > 8192:
        raise PlanError("Historical guidance exceeds its bounded planning context.")
    payload = {"identity": identity, "guidance": guidance,
               "policy": "Captured for this audit. Current requirements and current evidence remain authoritative. New memory approvals and invalidations apply to new audits."}
    atomic_json(path, {**payload, "sha256": fingerprint(payload)})
    return guidance
