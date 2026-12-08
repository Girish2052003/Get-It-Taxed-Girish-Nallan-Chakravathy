"""Pin bounded historical guidance while keeping current audit inputs authoritative."""

import json
from pathlib import Path

from .config import atomic_json
from .contracts import PlanError, canonical, fingerprint


def retained_guidance(store, run_dir, template, inventory, scope, *, phase):
    if store is None:
        return None
    directory = Path(run_dir)
    identity = {"template": template["sha256"], "sources": inventory.get("sha256"),
                "scope": scope, "phase": phase}
    path = directory / "memory-context" / (fingerprint(identity) + ".json")
    if path.exists():
        envelope = json.loads(path.read_text(encoding="utf-8"))
        payload = {key: value for key, value in envelope.items() if key != "sha256"}
        if envelope.get("identity") != identity or envelope.get("sha256") != fingerprint(payload):
            raise PlanError("The retained historical guidance failed its run integrity check.")
        return envelope["guidance"]
    guidance = store.retrieve(template, inventory, scope, limit=8, run_id=directory.name)
    if len(canonical(guidance).encode("utf-8")) > 8192:
        raise PlanError("Historical guidance exceeds its bounded planning context.")
    payload = {"identity": identity, "guidance": guidance,
               "policy": "Captured for this audit. Current requirements and current evidence remain authoritative. New memory approvals and invalidations apply to new audits."}
    atomic_json(path, {**payload, "sha256": fingerprint(payload)})
    return guidance
