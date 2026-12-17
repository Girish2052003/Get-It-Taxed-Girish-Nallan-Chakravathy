"""Spawn-safe task workers for bounded operation repair and deterministic verification."""

import copy
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from . import execution, expressions
from .config import CredentialStore, atomic_json
from .contracts import KINDS, PlanError, canonical, fingerprint, query_output_offsets
from .planning import (
    PLAN_LANGUAGE,
    REVIEW_SCHEMA,
    SECURITY,
    all_cells,
    structural_plan_check,
)
from .providers import ModelBudgetExhausted, ModelResponseIncomplete, ProviderError, ProviderGateway, ProviderUnavailable
from .repair_context import RepairDocuments, _fits_inline, paged_request, value_digest
from .shared_budget import SharedBudget
from .source_population_compatibility import SourcePopulationIncompatible, require_compatible_source_population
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
    "relation",
    "population_exclusions",
    "filters",
    "where",
    "order_by",
    "scope_fields",
    "date_format",
    "include_headers",
    "group_by",
    "deduplicate",
    "deduplicate_by",
    "having",
    "rounding",
    "constants",
    "constant_refs",
    "column_offsets",
}
_KEYS = {
    "aggregate": _QUERY | {"aggregate", "field", "heading", "measures", "unit"},
    "lookup": _QUERY | {"field", "value_type", "unit"},
    "table": _QUERY | {"columns", "partial_output_contract"},
    "expression": {
        "expression",
        "excel_formula",
        "variables",
        "rounding",
        "constants",
        "constant_refs",
        "unit",
    },
    "observation": {"text", "variables", "constants", "constant_refs"},
    "unresolved": {"category", "reason"},
}


def _config(context):
    settings = context.get("settings", {})
    from .modes import mode_of
    if mode_of(settings) == "deterministic":
        # Saved provider preferences remain available outside this audit, but
        # never select an agent repair path inside a deterministic run.
        return {**settings, "roles": {}}
    return settings


def _require(condition, reason):
    if not condition:
        raise PlanError(reason)


class _AttemptBudget:
    """Charge the durable limit immediately before every actual gateway request."""

    def __init__(self, context, task):
        settings = _config(context)
        self.shared = SharedBudget.for_run(Path(context["run_dir"]) / "model-budget.sqlite", settings)
        self.remaining = context.get("max_tool_calls", settings.get("max_tool_calls", 100))
        self.charged = 0
        self.key = fingerprint(
            [context["scope"], task["sheet"].casefold(), task["target"].upper(), context["attempt_number"]]
        )

    def reserve(self, prompt, output_tokens):
        if self.charged >= self.remaining:
            raise ProviderError("This attempt's tool budget is exhausted.")
        cost = self.shared.reserve(prompt, output_tokens, attempt_key=self.key, attempt_limit=self.remaining)
        self.charged += 1
        return cost

    def snapshot(self):
        return self.shared.snapshot()

    def record_response(self, metadata):
        self.shared.record_response(metadata)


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
        isinstance(operation, dict) and len(canonical(operation).encode("utf-8")) <= 65536,
        "Repair operation is malformed or too large.",
    )
    kind = operation.get("type")
    _require(
        isinstance(kind, str) and kind in KINDS and (kind == original["kind"] or original["kind"] == "unresolved"),
        "Repair changes the declared operation kind.",
    )
    _require(
        set(operation) <= (_KEYS[kind] | {"type"}),
        "Repair contains an unsupported operation property.",
    )
    from .requirements import operation_output_columns
    if original["kind"] != "unresolved":
        before = operation_output_columns(original["kind"], original["operation"])
        after = operation_output_columns(kind, operation)
        _require(before == after, "Repair changes required output columns, grouping roles, headings or measures.")
        _require(query_output_offsets(original["operation"]) == query_output_offsets(operation),
                 "Repair changes required output column positions.")
    available = {**context.get("available_upstream", {}), **context.get("upstream", {})}
    selected = {v["task"] if isinstance(v, dict) else v for v in operation.get("variables", {}).values()}
    _require(
        selected <= set(original["depends_on"]) | set(available),
        "Repair may bind only declared dependencies or already verified results.",
    )
    effective = {
        **original,
        "kind": kind,
        "operation": operation,
        "depends_on": sorted(set(original["depends_on"]) | selected),
    }
    stored = all_cells(template).get((original["sheet"], original["target"].upper()), {})
    formula = stored.get("formula")
    _require(
        not formula or (kind == "expression" and operation.get("excel_formula") == formula),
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
    structural_plan_check(
        plan,
        template,
        context["inventory"],
        require_coverage=False,
        cell_policy=execution.load_cell_input_policy(context),
    )
    if context.get("publication_policy"):
        from .publication import checked_json
        from .requirements import validate_requirement_mapping

        committed = checked_json(context["publication_policy"])["plan"]
        candidate_cells = [
            (
                {**c, "kind": "output"}
                if c.get("task_id") == original["id"] and c["kind"] == "unresolved" and kind != "unresolved"
                else c
            )
            for c in committed["cells"]
        ]
        validate_requirement_mapping(
            {
                **committed,
                "cells": candidate_cells,
                "tasks": [effective if t["id"] == original["id"] else t for t in committed["tasks"]],
            },
            committed["requirement_manifest"],
            template,
        )
    if kind in ("aggregate", "table", "lookup"):
        from .relations import query_scope_inputs, validate_query_schema

        fields = set(validate_query_schema(operation, context["inventory"]))
        _require(set(operation.get("group_by", [])) <= fields, "Unknown grouping column.")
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
        for item in query_scope_inputs(operation, context["inventory"]):
            _require(
                required <= set(item["scope_fields"]) | set(item.get("scope_values", {})),
                "Repair omits an active audit scope mapping.",
            )
    return effective


def _receipt(original, effective, context, template, mode):
    attempt = context["attempt_number"]
    roles = _config(context).get("roles", {})
    if mode == "deterministic_recompiled":
        roles = {}
    upstream = {**context.get("available_upstream", {}), **context.get("upstream", {})}
    return {
        "attempt": attempt,
        "phase": _PHASE[attempt],
        "mode": mode,
        "original_sha256": fingerprint(original),
        "effective_sha256": fingerprint(effective),
        "scope_sha256": fingerprint(context["scope"]),
        "dependency_sha256": {ident: value_digest(upstream[ident]) for ident in effective.get("depends_on", [])},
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
        if context.get("retained_verification"):
            raise FileNotFoundError("The retained repair approval database is unavailable.")
        return False
    location = str(path) if record else path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(location, uri=not record, timeout=30)) as db, db:
        if record:
            db.execute("CREATE TABLE IF NOT EXISTS approved(digest TEXT PRIMARY KEY)")
            db.execute("INSERT OR IGNORE INTO approved VALUES(?)", (fingerprint(receipt),))
            return True
        return db.execute("SELECT 1 FROM approved WHERE digest=?", (fingerprint(receipt),)).fetchone() is not None


def _session(task, context, template, documents):
    roles = _config(context).get("roles", {})
    original_profiles = _config(context).get("profiles", [])
    profiles = copy.deepcopy(original_profiles)
    for profile in profiles:
        # A user-adjusted output cap changes request capacity, not the current
        # evidence, model identity or a proposal already checked against it.
        # Other routing/reasoning changes still require their existing review.
        profile.pop("max_output_tokens", None)
    identity_parts = [
            task,
            context["scope"],
            template["sha256"],
            context["inventory"]["sha256"],
            roles,
            profiles,
            context.get("publication_policy"),
            context.get("historical_learning"),
        ]
    if context.get("adaptive_intelligence"):
        # Old audits retain their original identity. New advice is captured by
        # the service and becomes part of the current repair's fixed inputs.
        identity_parts.append(context["adaptive_intelligence"])
    identity = fingerprint(identity_parts)
    path = Path(context["run_dir"]) / "repair-checkpoints" / (identity + ".json")
    attempt = context["attempt_number"]
    previous_path = path
    if not previous_path.is_file():
        # Older checkpoints included the full profile. An unchanged old
        # profile can be read and migrated without discarding its progress.
        legacy_parts = [*identity_parts]
        legacy_parts[5] = original_profiles
        previous_path = path.with_name(fingerprint(legacy_parts) + ".json")
    saved = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.is_file() else {}
    interrupted = (context.get("previous_failure") or {}).get("category") in {
        "repair_provider_unavailable",
        "interrupted",
        "cancelled",
        "timeout",
    }
    if saved.get("attempt") != attempt and not interrupted:
        saved = {}
    if saved.get("stage") == "failed":
        saved = {}
    pins = dict(saved.get("bound_upstream", {}))
    for role in ("repair", "verifier"):
        pins.update(saved.get(role, {}).get("upstream_inputs", {}))
    if any(
        ident not in documents.upstream or value_digest(documents.upstream[ident]) != digest
        for ident, digest in pins.items()
    ):
        saved = {}
    saved["attempt"] = attempt
    return saved, lambda: atomic_json(path, saved)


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
    try:
        require_compatible_source_population(context.get("inventory", {}))
    except SourcePopulationIncompatible as exc:
        return {**_fail(str(exc), 0, exc.category), "evidence": {"population_compatibility": exc.details}}
    attempt = context.get("attempt_number", 1)
    if attempt == 1:
        return execution.execute_task(task, context)
    if attempt not in _PHASE:
        return _fail("Attempt is outside the configured repair range.")
    roles = _config(context).get("roles", {})
    from .modes import mode_of
    no_local_replacement = False
    if context.get("settings", {}).get("execution_mode_contract") == 1 and mode_of(context["settings"]) in {"deterministic", "hybrid"}:
        try:
            from .deterministic.recovery import recover_operation
            template = inspect_template(context["template_path"])
            inspection = {}
            operation = recover_operation(task, context, template, inspection=inspection)
            no_local_replacement = (inspection.get("recompiled_without_binding") is True
                                    and operation is None and mode_of(context["settings"]) == "deterministic"
                                    and template["sha256"] == context.get("template_sha256"))
            if operation is not None:
                effective = _check_effective(task, operation, context, template)
                result = execution.execute_task(effective, context)
                result.update(effective_task=effective,
                              repair_receipt=_receipt(task, effective, context, template, "deterministic_recompiled"))
                if result.get("status") == "computed" or not roles.get("repair"):
                    return result
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            return _fail(f"Deterministic recovery: {exc}", category="repair_failed")
    if not roles.get("repair"):
        result = execution.execute_task(task, context)
        result["effective_task"] = task
        result["repair_receipt"] = {
            "attempt": attempt,
            "phase": _PHASE[attempt],
            "mode": "deterministic_reinspection",
        }
        if result.get("status") not in {"computed", "partial"}:
            result["reason"] = f"Deterministic reinspection: {result.get('reason') or 'Unresolved'}"[:1200]
            # Only a compiler-declared gap with no new operation after a real
            # recompile is stable. A failed calculation, I/O or timeout can change.
            if (no_local_replacement and task.get("kind") == "unresolved" and not task.get("depends_on")
                    and task.get("deterministic", {}).get("status") == "unresolved"
                    and result.get("category") in {"ambiguous", "missing", "unsupported"}
                    and result["category"] == task["operation"].get("category")
                    and (context.get("previous_failure") or {}).get("category") == result["category"]):
                from .deterministic.compiler import COMPILER_CONTRACT
                result["evidence"]["unchanged_local_rule"] = COMPILER_CONTRACT
        return result
    budget = None
    state, save = {}, None
    try:
        _require(
            roles.get("verifier") and context.get("data_dir"),
            "Model repair requires a configured verifier and credential store.",
        )
        _require(task.get("requirement_refs"), "Repair requires cited template instructions.")
        budget = _AttemptBudget(context, task)
        gateway = ProviderGateway(
            {**_config(context), **context.get("network_policy", {})},
            CredentialStore(Path(context["data_dir"]) / "credentials.dpapi"),
            budget=budget,
        )
        template = inspect_template(context["template_path"])
        documents = RepairDocuments(task, context)
        state, save = _session(task, context, template, documents)
        minimum = 0 if state.get("approval") else 1 if state.get("proposal") else 2
        _require(
            context.get("max_tool_calls", _config(context).get("max_tool_calls", 100)) >= minimum,
            "Repair and semantic review require two available tool calls for a new proposal.",
        )
        prompt = {**documents.input, "attempt": attempt, "phase": _PHASE[attempt]}
        learning = context.get("historical_learning")
        if learning and learning.get("enabled") and learning.get("hints"):
            prompt["historical_learning"] = learning
        from .intelligence.integration import prompt_advice
        adaptive = prompt_advice(context.get("adaptive_intelligence"))
        if adaptive:
            prompt["adaptive_intelligence"] = adaptive
        instruction = (
            "Return only one proposed replacement declarative operation. Keep every cited requirement, the "
            "output target, existing formulas and exact scope. Variable bindings may use another listed already verified task; never bind an unverified result. Keep the executable "
            "operation type unless the original task was unresolved. Use only identified source fields. "
            "If the repair lacks evidence, keep the result unresolved. " + _STRATEGY[attempt]
        )
        from .intelligence.integration import agent_contract_enabled, investigate
        intelligence_query = None
        deterministic_query = None
        if agent_contract_enabled(context["run_dir"]):
            def intelligence_query(request):
                from .intelligence import IntelligenceService
                learner = IntelligenceService(context["data_dir"])
                try:
                    return investigate(learner, context["run_dir"], template, context["inventory"],
                        context["scope"], request, phase="repair_investigation", task_id=task["id"])
                finally:
                    learner.close()
        if context.get("settings", {}).get("execution_mode_contract") == 1 and context.get("publication_policy"):
            from .publication import checked_json
            from .modes.tools import compiler_tool
            committed = checked_json(context["publication_policy"])["plan"]
            manifest = committed.get("requirement_manifest")
            if manifest:
                allowed_ids = [item["id"] for item in manifest["requirements"]
                               if (item["sheet"], item["target"]) == (task["sheet"], task["target"])]
                deterministic_query = compiler_tool(template, context["inventory"], context["scope"], manifest,
                    allowed_ids=allowed_ids, guidance=context.get("historical_learning"))
        proposal = state.get("proposal")
        if proposal is None:
            proposal = paged_request(
                gateway,
                "repair",
                SECURITY + PLAN_LANGUAGE + instruction,
                prompt,
                _SCHEMA,
                documents,
                state.setdefault("repair", {}),
                save,
                "repair_operation", intelligence=intelligence_query, deterministic=deterministic_query,
            )
        _require(
            isinstance(proposal, dict) and set(proposal) == {"operation"}, "Repair must contain only an operation."
        )
        effective = _check_effective(task, proposal["operation"], context, template)
        pins = {ident: value_digest(documents.upstream[ident]) for ident in effective["depends_on"]}
        state.update(proposal=proposal, bound_upstream=pins, stage="review")
        save()
        receipt = _receipt(task, effective, context, template, "model_reviewed")
        approval = state.get("approval")
        reused = False
        if isinstance(approval, dict) and approval.get("attempt") in _PHASE:
            old_ctx = {**context, "attempt_number": approval["attempt"]}
            reused = approval == _receipt(task, effective, old_ctx, template, "model_reviewed") and _approval(
                context, approval
            )
        if not reused:
            operation = effective["operation"]
            review_prompt = {**prompt, "proposed_operation": operation}
            if not _fits_inline(operation):
                doc = "repair:proposed-operation"
                documents.values[doc] = operation
                documents.required.append(doc)
                review_prompt["proposed_operation"] = {"document": doc, "first_page": 1}
            review = paged_request(
                gateway,
                "verifier",
                SECURITY + "Independently check the replacement against the cited original "
                "requirement and original scope. Reject changed thresholds, invented values, invalid field equivalences, duplicate handling changes, "
                "unchecked literals and ambiguous mappings. Require a defensible link between every change and the source schema.",
                review_prompt,
                REVIEW_SCHEMA,
                documents,
                state.setdefault("verifier", {}),
                save,
                "review_repair", intelligence=intelligence_query, deterministic=deterministic_query,
            )
            _require(
                review.get("accepted") is True and review.get("issues") == [],
                "Independent semantic review rejected the repair.",
            )
        _approval(context, receipt, record=True)
        state.update(approval=receipt, stage="approved")
        save()
        upstream = {**context.get("available_upstream", {}), **context.get("upstream", {})}
        repaired_context = {**context, "upstream": {dep: upstream[dep] for dep in effective["depends_on"]}}
        result = execution.execute_task(effective, repaired_context)
        result.update(effective_task=effective, repair_receipt=receipt)
        if result.get("status") not in {"computed", "partial"}:
            result["reason"] = f"Reviewed {_PHASE[attempt]} operation: {result.get('reason') or 'Unresolved'}"[
                :1200
            ]
        result["tool_calls"] = budget.charged + result.get("tool_calls", 0)
        return result
    except (ModelBudgetExhausted, ModelResponseIncomplete) as exc:
        if save is not None:
            save()
        # A refused reservation or explicitly capacity-limited response has no
        # complete proposal. Keep every charged request and proposal/review
        # cursor while retaining this incomplete logical repair attempt.
        return {**_fail(f"{_PHASE[attempt]}: {exc}", budget.charged if budget else 0,
                        exc.category), "status": "waiting"}
    except ProviderUnavailable as exc:
        if save is not None:
            save()
        return _fail(f"{_PHASE[attempt]}: {exc}", budget.charged if budget else 0, "repair_provider_unavailable")
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
        sqlite3.Error,
    ) as exc:
        if save is not None:
            state["stage"] = "failed"
            save()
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
        if receipt.get("mode") == "deterministic_recompiled":
            from .modes import mode_of
            _require(context.get("settings", {}).get("execution_mode_contract") == 1
                     and mode_of(context["settings"]) in {"deterministic", "hybrid"},
                     "This retained run does not authorize deterministic recompilation.")
            from .deterministic.recovery import recover_operation
            template = inspect_template(context["template_path"])
            operation = recover_operation(task, context, template)
            _require(operation is not None, "No matching reproducible requirement compilation.")
            rebuilt = _check_effective(task, operation, context, template)
            _require(effective == rebuilt and receipt == _receipt(task, rebuilt, context, template, "deterministic_recompiled"),
                     "Deterministic recovery differs from the original requirement or captured inputs.")
            check = "current_requirement_recompiled_and_verified"
        elif _config(context).get("roles", {}).get("repair"):
            template = inspect_template(context["template_path"])
            rebuilt = _check_effective(task, effective["operation"], context, template)
            _require(effective == rebuilt, "Immutable task fields changed during repair.")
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
        upstream = {**context.get("available_upstream", {}), **context.get("upstream", {})}
        repaired_context = {**context, "upstream": {dep: upstream[dep] for dep in effective["depends_on"]}}
        verified = execution.verify_task(effective, result, repaired_context)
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
            **({"verification_incomplete": True} if context.get("retained_verification")
               and isinstance(exc, (OSError, sqlite3.Error)) else {}),
        }
