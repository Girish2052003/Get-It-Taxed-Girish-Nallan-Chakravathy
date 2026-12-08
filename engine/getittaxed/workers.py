"""Spawn-safe task workers for bounded operation repair and deterministic verification."""

import sqlite3
from contextlib import closing
from pathlib import Path

from . import execution, expressions
from .config import CredentialStore
from .contracts import KINDS, PlanError, canonical, fingerprint
from .planning import (
    PLAN_LANGUAGE,
    REVIEW_SCHEMA,
    SECURITY,
    all_cells,
    structural_plan_check,
)
from .providers import ProviderError, ProviderGateway
from .shared_budget import SharedBudget
from .workbooks import inspect_template

_PHASE = {2: "reinspect", 3: "alternative_retrieval", 4: "independent_reconstruction"}
_STRATEGY = {
    2: "Reinspect the original mapping and failure against the current source schemas.",
    3: "Consider other catalogued evidence paths and fields matching the same requirement.",
    4: "Independently reconstruct the operation from the original requirement and schema.",
}
_SCHEMA = {
    "type": "object",
    "required": ["operation"],
    "properties": {"operation": {"type": "object"}},
    "additionalProperties": False,
}
_QUERY = {
    "table_id",
    "filters",
    "scope_fields",
    "date_format",
    "include_headers",
    "group_by",
    "deduplicate",
    "rounding",
    "constants",
    "constant_refs",
}
_KEYS = {
    "aggregate": _QUERY | {"aggregate", "field", "heading"},
    "lookup": _QUERY | {"field", "value_type"},
    "table": _QUERY | {"columns"},
    "expression": {
        "expression",
        "excel_formula",
        "variables",
        "rounding",
        "constants",
        "constant_refs",
    },
    "observation": {"text", "variables", "constants", "constant_refs"},
    "unresolved": {"category", "reason"},
}


def _config(context):
    return context.get("settings", {})


def _require(condition, reason):
    if not condition:
        raise PlanError(reason)


class _AttemptBudget:
    """Charge the durable limit immediately before every actual gateway request."""

    def __init__(self, context):
        settings = _config(context)
        self.shared = SharedBudget(
            Path(context["run_dir"]) / "model-budget.sqlite",
            settings.get("max_tool_calls", 100),
            settings.get("max_tokens_per_run", 1000000),
        )
        self.remaining = context.get(
            "max_tool_calls", settings.get("max_tool_calls", 100)
        )
        self.charged = 0

    def reserve(self, prompt, output_tokens):
        if self.charged >= self.remaining:
            raise ProviderError("This attempt's tool budget is exhausted.")
        cost = self.shared.reserve(prompt, output_tokens)
        self.charged += 1
        return cost

    def snapshot(self):
        return self.shared.snapshot()


def _fields_in(expression):
    # Reuse the evaluation grammar to inspect even the unexecuted arm of an IF.
    parser = expressions._Parser(expression)
    pending = [parser.parse()]
    _require(parser.items[parser.index][0] == "end", "Invalid projection expression.")
    result = set()
    while pending:
        node = pending.pop()
        if node[0] == "variable":
            result.add(node[1])
        elif node[0] in ("unary", "binary"):
            pending.extend(node[2:])
        elif node[0] == "call":
            pending.extend(node[2])
    return result


def _check_effective(original, operation, context, template):
    _require(
        isinstance(operation, dict)
        and len(canonical(operation).encode("utf-8")) <= 65536,
        "Repair operation is malformed or too large.",
    )
    kind = operation.get("type")
    _require(
        isinstance(kind, str)
        and kind in KINDS
        and (kind == original["kind"] or original["kind"] == "unresolved"),
        "Repair changes the declared operation kind.",
    )
    _require(
        set(operation) <= (_KEYS[kind] | {"type"}),
        "Repair contains an unsupported operation property.",
    )
    effective = {**original, "kind": kind, "operation": operation}
    stored = all_cells(template).get(
        (original["sheet"], original["target"].upper()), {}
    )
    formula = stored.get("formula")
    _require(
        not formula
        or (kind == "expression" and operation.get("excel_formula") == formula),
        "Repair would replace a stored workbook formula.",
    )
    _require(
        "excel_formula" not in operation or operation["excel_formula"] == formula,
        "Repair formula differs from the stored workbook.",
    )
    snapshot_hash = context.get("template_sha256", template["sha256"])
    plan = {
        "version": 1,
        "template_sha256": snapshot_hash,
        "scope": context["scope"],
        "cells": [],
        "tasks": [effective],
        "issues": [],
    }
    structural_plan_check(plan, template, context["inventory"], require_coverage=False,
                          cell_policy=execution.load_cell_input_policy(context))
    if kind in ("aggregate", "table", "lookup"):
        table = next(
            t
            for t in context["inventory"]["tables"]
            if t["id"] == operation["table_id"]
        )
        fields = set(table["columns"])
        _require(
            set(operation.get("group_by", [])) <= fields, "Unknown grouping column."
        )
        for projection in operation.get("columns", []):
            if projection.get("expression"):
                _require(
                    _fields_in(projection["expression"]) <= fields | set(operation.get("constants", {})),
                    "Unknown field in a projection.",
                )
        scope = context["scope"]
        required = {d for d in ("company", "branch") if scope.get(d)}
        if scope.get("period_start") or scope.get("period_end"):
            required.add("date")
        _require(
            required <= set(operation.get("scope_fields", {})),
            "Repair omits an active audit scope mapping.",
        )
    return effective


def _receipt(original, effective, context, template, mode):
    attempt = context["attempt_number"]
    roles = _config(context).get("roles", {})
    return {
        "attempt": attempt,
        "phase": _PHASE[attempt],
        "mode": mode,
        "original_sha256": fingerprint(original),
        "effective_sha256": fingerprint(effective),
        "scope_sha256": fingerprint(context["scope"]),
        "template_sha256": template["sha256"],
        "inventory_sha256": context["inventory"]["sha256"],
        "repair_profile": str(roles.get("repair") or "")[:160],
        "verifier_profile": str(roles.get("verifier") or "")[:160],
    }


def _approval(context, receipt, *, record=False):
    # Only the trusted worker writes approval after an actual verifier response.
    # This database stores digests, so free-form model responses and prompts stay out.
    path = Path(context["run_dir"]) / "repair-reviews.sqlite"
    if not record and not path.is_file():
        return False
    with closing(sqlite3.connect(str(path), timeout=30)) as db, db:
        if record:
            db.execute("CREATE TABLE IF NOT EXISTS approved(digest TEXT PRIMARY KEY)")
            db.execute(
                "INSERT OR IGNORE INTO approved VALUES(?)", (fingerprint(receipt),)
            )
            return True
        return (
            db.execute(
                "SELECT 1 FROM approved WHERE digest=?", (fingerprint(receipt),)
            ).fetchone()
            is not None
        )


def _prompt(task, context):
    return {
        "attempt": context["attempt_number"],
        "phase": _PHASE[context["attempt_number"]],
        "requirement_refs": task["requirement_refs"],
        "target": [task["sheet"], task["target"]],
        "original_operation": task["operation"],
        "dependencies": task["depends_on"],
        "scope": context["scope"],
        "previous_failure": context.get("previous_failure"),
        "tables": [
            {k: t.get(k) for k in ("id", "path", "sheet", "columns", "row_count")}
            for t in context["inventory"]["tables"]
        ],
    }


def _fail(reason, calls=0, category="repair_failed"):
    return {
        "status": "unresolved",
        "value": None,
        "writes": [],
        "evidence": {},
        "category": category,
        "reason": str(reason)[:1200],
        "tool_calls": calls,
    }


def execute_task(task, context):
    attempt = context.get("attempt_number", 1)
    if attempt == 1:
        return execution.execute_task(task, context)
    if attempt not in _PHASE:
        return _fail("Attempt is outside the configured repair range.")
    roles = _config(context).get("roles", {})
    if not roles.get("repair"):
        result = execution.execute_task(task, context)
        result["effective_task"] = task
        result["repair_receipt"] = {
            "attempt": attempt,
            "phase": _PHASE[attempt],
            "mode": "deterministic_reinspection",
        }
        if result.get("status") != "computed":
            result["reason"] = (
                f"Deterministic reinspection: {result.get('reason') or 'Unresolved'}"[
                    :1200
                ]
            )
        return result
    budget = None
    try:
        _require(
            roles.get("verifier") and context.get("data_dir"),
            "Model repair requires a configured verifier and credential store.",
        )
        _require(
            context.get("max_tool_calls", _config(context).get("max_tool_calls", 100))
            >= 2,
            "Repair and semantic review require two available tool calls.",
        )
        _require(
            task.get("requirement_refs"), "Repair requires cited template instructions."
        )
        budget = _AttemptBudget(context)
        gateway = ProviderGateway(
            {**_config(context), **context.get("network_policy", {})},
            CredentialStore(Path(context["data_dir"]) / "credentials.dpapi"),
            budget=budget,
        )
        template = inspect_template(context["template_path"])
        prompt = _prompt(task, context)
        instruction = (
            "Return only one proposed replacement declarative operation. Keep every cited requirement, the "
            "output target, original dependencies, existing formulas and exact scope. Keep the executable "
            "operation type unless the original task was unresolved. Use only identified source fields. "
            "If the repair lacks evidence, keep the result unresolved. "
            + _STRATEGY[attempt]
        )
        proposal = gateway.request_json(
            "repair",
            SECURITY + PLAN_LANGUAGE + instruction,
            prompt,
            _SCHEMA,
            name="repair_operation",
        )
        _require(
            isinstance(proposal, dict) and set(proposal) == {"operation"},
            "Repair must contain only an operation.",
        )
        effective = _check_effective(task, proposal["operation"], context, template)
        review = gateway.request_json(
            "verifier",
            SECURITY + "Independently check the replacement against the cited original "
            "requirement and original scope. Reject changed thresholds, invented values, invalid "
            "field equivalences, duplicate handling changes, unchecked literals and ambiguous mappings. "
            "Require a defensible link between every change and the source schema.",
            {**prompt, "proposed_operation": effective["operation"]},
            REVIEW_SCHEMA,
            name="review_repair",
        )
        _require(
            review.get("accepted") is True and review.get("issues") == [],
            "Independent semantic review rejected the repair.",
        )
        receipt = _receipt(task, effective, context, template, "model_reviewed")
        _approval(context, receipt, record=True)
        result = execution.execute_task(effective, context)
        result.update(effective_task=effective, repair_receipt=receipt)
        if result.get("status") != "computed":
            result["reason"] = (
                f"Reviewed {_PHASE[attempt]} operation: {result.get('reason') or 'Unresolved'}"[
                    :1200
                ]
            )
        result["tool_calls"] = budget.charged + result.get("tool_calls", 0)
        return result
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        sqlite3.Error,
    ) as exc:
        return _fail(f"{_PHASE[attempt]}: {exc}", budget.charged if budget else 0)


def verify_task(task, result, context):
    attempt = context.get("attempt_number", 1)
    if attempt == 1:
        if "effective_task" in result or "repair_receipt" in result:
            return {
                "passed": False,
                "checks": [],
                "reason": "Unexpected repair metadata on initial attempt.",
            }
        return execution.verify_task(task, result, context)
    try:
        _require(attempt in _PHASE, "Attempt outside the repair range.")
        effective = result["effective_task"]
        receipt = result["repair_receipt"]
        if _config(context).get("roles", {}).get("repair"):
            template = inspect_template(context["template_path"])
            rebuilt = _check_effective(task, effective["operation"], context, template)
            _require(
                effective == rebuilt, "Immutable task fields changed during repair."
            )
            expected = _receipt(task, effective, context, template, "model_reviewed")
            _require(
                receipt == expected and _approval(context, expected),
                "No matching durable semantic approval.",
            )
            check = "approved_operation_and_original_scope"
        else:
            expected = {
                "attempt": attempt,
                "phase": _PHASE[attempt],
                "mode": "deterministic_reinspection",
            }
            _require(
                effective == task and receipt == expected,
                "Unreviewed operation change.",
            )
            check = "unchanged_operation_reinspected"
        verified = execution.verify_task(effective, result, context)
        verified.setdefault("checks", []).append({"name": check, "passed": True})
        return verified
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        sqlite3.Error,
    ) as exc:
        return {
            "passed": False,
            "checks": [{"name": "repair_identity_and_review", "passed": False}],
            "reason": str(exc)[:1200],
        }
