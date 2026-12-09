"""Synthetic history fixtures, executed through the installed upgrade client.

This module supplies acceptance inputs and reads the real engine's memory APIs.
It does not replace those APIs or establish professional financial acceptance.
"""
import json
from pathlib import Path


def seed_history(data, record):
    from getittaxed.audit_memory import MemoryStore

    data = Path(data)
    if record.get("status") != "verified" or not record.get("reports"):
        raise AssertionError("The published client must first complete its synthetic demonstration")
    run = data / "runs" / record["run_id"]
    plan = json.loads((run / "plan.json").read_text(encoding="utf-8"))
    company = plan["scope"]["company"]
    memory = MemoryStore(data)
    imported = memory.import_history(company=company, template_path=record["template_path"],
                                     source_path=record["source_path"], report_paths=record["reports"],
                                     title="Synthetic published-client history preservation")
    memory.approve(imported["id"])
    return {"company": company, "id": imported["id"], "candidate_ids": imported["candidate_ids"],
            "template_path": record["snapshot_path"], "inventory_path": str(run / "source-inventory.json"),
            "report_paths": record["reports"]}


def _observe(data, fixture, kind):
    from getittaxed.audit_memory import MemoryStore
    from getittaxed.workbooks import digest_file, inspect_template

    memory = MemoryStore(data)
    ids = [fixture["id"], *fixture["candidate_ids"]]
    entries = [memory.get(ident) for ident in ids]
    if not entries or any(entry["trust"] != "user_approved" or entry["state"] != "active" for entry in entries):
        raise AssertionError("The approved historical example changed trust or lifecycle state")
    if entries[0]["payload"].get("independently_verified") is not False:
        raise AssertionError("Approving an example must not invent financial verification")
    artifacts = {}
    for entry in entries:
        for item in entry["provenance"].get("artifacts", []):
            path = memory.artifact_path(item["sha256"])
            if digest_file(path) != item["sha256"] or path.stat().st_size != item["size"]:
                raise AssertionError("A retained historical artifact differs from its original commitment")
            artifacts[item["sha256"]] = item["size"]
    if not artifacts:
        raise AssertionError("Historical learning needs its actual retained example artifacts")
    template = inspect_template(fixture["template_path"])
    inventory = json.loads(Path(fixture["inventory_path"]).read_text(encoding="utf-8"))
    hints = [hint for hint in memory.retrieve(template, inventory, {"company": fixture["company"]})["hints"]
             if hint["id"] in ids]
    if not any(hint["pattern"].get("kind") == kind for hint in hints):
        raise AssertionError("The installed engine did not retrieve the approved historical method")
    if not all(hint["pattern"].get("fresh_binding_required") is True for hint in hints):
        raise AssertionError("Historical method hints must still require current evidence and requirements")
    foreign = memory.retrieve(template, inventory, {"company": fixture["company"] + " / different synthetic company"})
    if any(hint["id"] in ids for hint in foreign["hints"]):
        raise AssertionError("Company-specific learning leaked into another company's context")
    return {"entries": entries, "hints": sorted(hints, key=lambda hint: hint["id"]),
            "artifacts": artifacts, "company_isolation": True, "financial_acceptance_claimed": False}


def observe_history(data, fixture):
    return _observe(data, fixture, "historical_template_pattern")


def seed_report_only(data, previous):
    from getittaxed.audit_memory import MemoryStore

    company = previous["company"] + " / report-only synthetic example"
    memory = MemoryStore(data)
    imported = memory.import_history(company=company, report_paths=previous["report_paths"],
                                     title="Synthetic report-only learning after upgrade")
    memory.approve(imported["id"])
    return {**previous, "company": company, "id": imported["id"], "candidate_ids": imported["candidate_ids"]}


def observe_report_only(data, fixture):
    result = _observe(data, fixture, "historical_report_pattern")
    expected = {"template": "not_provided", "source": "not_provided"}
    for entry in result["entries"]:
        provenance = entry["provenance"]
        if provenance.get("historical_context") != expected or any(
                key in provenance for key in ("template_sha256", "source_sha256", "pattern_sha256", "source_file_count")):
            raise AssertionError("Report-only history acquired unavailable template or source provenance")
        if any(artifact["role"] != "report" for artifact in provenance.get("artifacts", [])):
            raise AssertionError("Report-only history contains a fabricated historical input")
    if any(hint.get("historical_context") != expected for hint in result["hints"]):
        raise AssertionError("Missing historical context was lost from retrieved method hints")
    return result
