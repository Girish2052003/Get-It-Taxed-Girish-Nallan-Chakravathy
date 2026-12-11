"""Finite deterministic compilation tools available to the existing agents."""

import copy
from ..contracts import PlanError, canonical, fingerprint
from ..requirements import validate_requirement_manifest

DETERMINISTIC_TOOL_SCHEMA = {
    "type": "object", "properties": {
        "deterministic": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["compile"]},
            "requirement_id": {"type": "string"}},
            "required": ["action", "requirement_id"], "additionalProperties": False},
        "notes": {"type": "string"}},
    "required": ["deterministic"], "additionalProperties": False,
}
DETERMINISTIC_TOOL_LANGUAGE = (
    ' You may request the trusted local requirement compiler with '
    '{"deterministic":{"action":"compile","requirement_id":"an assigned inventoried ID"},"notes":"working notes"}. '
    'It returns a declarative candidate or a clear unsupported reason, never a verified financial answer. '
    'Review its current citations and source bindings before proposing it; normal independent verification still applies. '
    'Additional query contracts: where:{all:[nodes]}|{any:[nodes]}|{not:node}, with ordinary typed filter leaves; '
    'order_by:[{field:projected_heading,direction:asc|desc,value_type:exact|text|decimal|date}]; '
    'calendar bounds allow days instead of months, never both. All literals and populations need current evidence.'
)


def compiler_tool(template, inventory, scope, manifest, *, allowed_ids=None, guidance=None):
    validate_requirement_manifest(manifest, template)
    allowed = set(allowed_ids) if allowed_ids is not None else {item["id"] for item in manifest["requirements"]}
    requirements = {item["id"]: copy.deepcopy(item) for item in manifest["requirements"] if item["id"] in allowed}
    def invoke(request):
        from ..providers import _validate_shape
        from ..deterministic.compiler import compile_requirement
        _validate_shape({"deterministic": request}, DETERMINISTIC_TOOL_SCHEMA)
        ident = request["requirement_id"]
        if ident not in requirements:
            raise PlanError("The deterministic tool can compile only the currently assigned requirements.")
        task = compile_requirement(requirements[ident], template, inventory, scope, guidance=guidance)
        result = {"version": 1, "status": "unresolved" if task["kind"] == "unresolved" else "candidate",
                  "requirement_id": ident, "task": task, "template_sha256": template["sha256"],
                  "source_sha256": inventory["sha256"], "financial_authority": False,
                  "provider_calls": 0, "candidate_sha256": fingerprint(task)}
        if len(canonical(result).encode("utf-8")) > 8192:
            return {"version": 1, "status": "context_limit", "requirement_id": ident,
                    "reason": "This complete candidate exceeds the bounded tool-response budget; use the existing paged source investigation.",
                    "financial_authority": False, "provider_calls": 0}
        return result
    return invoke
