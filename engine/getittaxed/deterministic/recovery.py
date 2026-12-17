"""Bounded non-agentic recovery of current, fully cited operation bindings."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path

from ..contracts import PlanError, fingerprint
from ..requirements import validate_requirement_manifest
from ..workbooks import inspect_template
from .compiler import compile_requirement


def recover_operation(task, context, template=None, *, inspection=None):
    """Return a newly validated operation or None, never a financial answer.

    The caller owns the persisted logical repair budget and must call its normal
    `_check_effective`, executor and independent verifier. This function cannot
    request providers, create an agent, grow a budget or replace published work.
    Only attempts two through four may invoke it. Newly approved memory is not
    consulted during recovery of an already pinned run.
    """
    attempt = context.get("attempt_number", 1)
    if type(attempt) is not int or not 2 <= attempt <= 4:
        raise PlanError("Deterministic recovery requires an existing persisted repair attempt between two and four.")
    template = template or inspect_template(context["template_path"])
    inventory = context.get("inventory")
    if not isinstance(inventory, dict):
        raise PlanError("Deterministic recovery requires the captured current source inventory.")
    directory = Path(context["run_dir"]) if context.get("run_dir") else None
    # A standalone, newly authored manifest cannot authorize changing an
    # already running task. Bind to the actual committed execution plan first.
    if directory is None or not all((directory / name).is_file() for name in ("plan.json", "input-commitment.json")):
        return None
    raw_plan = (directory / "plan.json").read_bytes()
    commitment = json.loads((directory / "input-commitment.json").read_text(encoding="utf-8"))
    if commitment.get("plan_sha256") != hashlib.sha256(raw_plan).hexdigest():
        raise PlanError("The captured plan failed its input integrity commitment during deterministic recovery.")
    captured_plan = json.loads(raw_plan)
    candidates = [item for item in captured_plan.get("tasks", []) if item.get("id") == task.get("id")]
    if candidates != [task]:
        raise PlanError("The recovery task differs from the original captured execution task.")
    manifest = captured_plan.get("requirement_manifest")
    if not isinstance(manifest, dict):
        return None
    validate_requirement_manifest(manifest, template)
    path = directory / "requirement-manifest.json"
    if path.is_file() and json.loads(path.read_text(encoding="utf-8")) != manifest:
        raise PlanError("The recovery requirement inventory differs from the captured plan manifest.")
    matching = [item for item in manifest["requirements"] if (item["sheet"], item["target"]) == (task["sheet"], task["target"])]
    if len(matching) != 1:
        return None
    requirement = matching[0]
    scope = context.get("scope", {})
    declared = captured_plan.get("scope", {})
    if (any(declared.get(key) not in (None, scope.get(key)) for key in ("company", "branch", "period_start", "period_end"))
            or declared.get("branches") and scope.get("branch") not in declared["branches"]
            or declared.get("companies") and scope.get("company") not in {company.get("company") for company in declared["companies"]}):
        raise PlanError("The recovery scope differs from the captured company, branch or period.")
    guidance = None
    if directory is not None:
        for path in sorted((directory / "memory-context").glob("*.json")):
            retained = json.loads(path.read_text(encoding="utf-8"))
            body = {key: value for key, value in retained.items() if key != "sha256"}
            if retained.get("sha256") != fingerprint(body):
                raise PlanError("Pinned memory failed its integrity check during deterministic recovery.")
            identity = retained.get("identity", {})
            if (identity.get("template") == template["sha256"] and identity.get("sources") == inventory.get("sha256")
                    and identity.get("phase") == "deterministic_planning"):
                captured = identity.get("scope", {})
                if any(captured.get(key) not in (None, scope.get(key)) for key in ("company", "branch", "period_start", "period_end")):
                    continue
                if captured.get("branches") and scope.get("branch") not in captured["branches"]:
                    continue
                if captured.get("companies") and scope.get("company") not in {company.get("company") for company in captured["companies"]}:
                    continue
                if guidance is not None and guidance != retained["guidance"]:
                    raise PlanError("Multiple different pinned method contexts apply to this recovery.")
                guidance = retained["guidance"]
    candidate = compile_requirement(requirement, template, inventory, scope, guidance=guidance)
    if inspection is not None and candidate["kind"] == "unresolved":
        inspection["recompiled_without_binding"] = True
    if candidate["kind"] == "unresolved" or candidate["depends_on"] != task.get("depends_on", []):
        return None
    if candidate["operation"] == task.get("operation"):
        return None
    return candidate["operation"]
