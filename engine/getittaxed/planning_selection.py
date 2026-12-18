"""Select lossless evidence pages using actual selected-provider token counts.

This preflight covers every initial inventory and blind-inventory request. A
future proposal, retrieval note or repair is not known at this point; this is a
measured starting layout, never a proof that every future prompt will fit.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .config import atomic_json, effective_token_limit, planning_page_bytes
from .contracts import PlanError, fingerprint
from .planning_context import compact_inventory_enabled
from .providers import ProviderUnavailable
from .updates import sha256_file
from .token_counting import InputTokenCounter, TokenCountUnavailable


def _initial_inventory_envelopes(template, page_bytes, *, compact_inventory=False, dense_inventory=False):
    from .planning import (BLIND_INVENTORY_LANGUAGE, INVENTORY_LANGUAGE, READ_LANGUAGE,
                           SECURITY, _inventory_wire_schema, inventory_inputs)
    from .planning_context import PlanningDocuments
    documents = PlanningDocuments(template, {}, page_bytes, compact_inventory=compact_inventory,
                                  dense_inventory=dense_inventory)
    schema = _inventory_wire_schema(documents)
    for number, original in enumerate(inventory_inputs(documents), 1):
        for role in ("planner", "verifier"):
            data, system = original, INVENTORY_LANGUAGE
            if role == "verifier":
                data = {**original, "inventory_origin": "blind_verifier"}
                system += BLIND_INVENTORY_LANGUAGE
            payload = {"input": data, "previous_failure": None, "attempt": 1}
            yield role, number, SECURITY + system + READ_LANGUAGE, payload, schema


def initial_inventory_requests(gateway, template, page_bytes, *, dense_inventory=False):
    compact = compact_inventory_enabled(gateway.settings)
    for role, number, system, payload, schema in _initial_inventory_envelopes(
            template, page_bytes, compact_inventory=compact, dense_inventory=dense_inventory):
        yield role, number, gateway.prepare_json_request(role, system, payload, schema)


def _initial_generation_contract(template, page_bytes, *, cancel=None, compact_inventory=False, dense_inventory=False):
    """Commit exact initial evidence envelopes separately from model routing.

    Retained layouts can outlive a process before its first planning checkpoint.
    Bind the original pages, prompts and generated schema without making a model
    call or treating a profile switch as a different financial interpretation.
    The saved request hashes/capacity evidence still describe the measured
    profiles; this commitment does not measure a newly selected model.
    """
    from .planning import _cancelled
    digest = hashlib.sha256(b"initial-inventory-generation-v1\n")
    for role, number, system, payload, schema in _initial_inventory_envelopes(
            template, page_bytes, compact_inventory=compact_inventory, dense_inventory=dense_inventory):
        _cancelled(cancel)
        digest.update(fingerprint([role, number, system, payload, schema]).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _page_sizes(selected, automatic):
    """The pre-index check and actual model measurement must use the same search space."""
    while True:
        yield selected
        if not automatic or selected == 2048:
            return
        selected = max(2048, selected // 2)


def _fresh_floor(settings, template, page_bytes, *, dense, cancel):
    """Lower bound for an untouched inventory, independent of the source catalog."""
    from .planning import TemplatePlanner, _cancelled, _inventory_passes, inventory_inputs
    from .planning_context import PlanningDocuments

    documents = PlanningDocuments(template, {}, page_bytes, compact_inventory=compact_inventory_enabled(settings),
                                  dense_inventory=dense)
    calls = tokens = 0
    for i, batch in enumerate(inventory_inputs(documents), 1):
        _cancelled(cancel)
        for _, language, data, role, reviewer in _inventory_passes(i, batch):
            calls += 1 + int(bool(reviewer))
            tokens += TemplatePlanner._inventory_reservation_floor(
                settings, role, reviewer, language, data, 1, int(bool(reviewer)), False)
    # A single batch can use guided review with a different prompt.
    return calls, tokens if calls > 3 else 0


def _initial_layout(settings, template, page_bytes, cancel):
    """Prefer the original layout unless a new automatic run is over budget.

    Both candidates retain the selected byte ceiling, every literal record,
    separate review and blind pass, and the original maximum reply sizes.
    """
    baseline = _fresh_floor(settings, template, page_bytes, dense=False, cancel=cancel)
    if (settings.get("planning_page_selection") == "automatic" and baseline[0] > 3 and
            (baseline[0] > settings.get("max_tool_calls", 100) or baseline[1] > effective_token_limit(settings))):
        try:
            alternative = _fresh_floor(settings, template, page_bytes, dense=True, cancel=cancel)
        except PlanError:
            # The optional alternative must never replace a usable original
            # with a request the native envelope cannot represent.
            return False, baseline
        if alternative != baseline and all(a <= b for a, b in zip(alternative, baseline)):
            return True, alternative
    return False, baseline


def preflight_inventory_budget(settings, template, directory, *, cancel=None):
    """Avoid indexing an entire source tree when every possible layout fails.

    No credential read, provider request or reservation. Only a *fresh* run
    may use these empty-ledger bounds. The normal committed inventory check
    below selection still governs every actual dispatch, including resumes.
    """
    from .planning import PlanningBudgetInsufficient, _cancelled
    if any((directory / name).exists() for name in (
            "model-budget.sqlite", "planning-checkpoints.json", "planning-page-selection.json", "plan.json")):
        return
    selected = planning_page_bytes(settings)
    calls, tokens = settings.get("max_tool_calls", 100), effective_token_limit(settings)
    candidates = []
    for size in _page_sizes(selected, settings.get("planning_page_selection") == "automatic"):
        _cancelled(cancel)
        try:
            dense, (required, reserved) = _initial_layout(settings, template, size, cancel)
        except PlanError:
            # An unknown projection cannot justify a resource denial. Leave
            # validation to the ordinary request builder and measured layout.
            return
        if required <= calls and reserved <= tokens:
            return
        candidates.append({"page_bytes": size, "dense_inventory": dense,
                           "minimum_inventory_requests": required, "minimum_inventory_reserved_tokens": reserved})
    # Independent minima deliberately understate mixed constraints. Never
    # reject on a number that is not a lower bound for *every* candidate.
    minimum = min(item["minimum_inventory_requests"] for item in candidates)
    floor = min(item["minimum_inventory_reserved_tokens"] for item in candidates)
    if minimum <= calls and floor <= tokens:
        return
    details = {"minimum_inventory_requests": minimum, "remaining_model_requests": calls,
               "configured_max_model_requests": calls, "used_model_requests": 0,
               "planning_page_bytes": selected, "before_source_capture": True}
    if floor:
        details.update(minimum_inventory_reserved_tokens=floor, remaining_reserved_tokens=tokens)
    atomic_json(directory / "inventory-capacity.json", {
        "version": 1, "template_sha256": template["sha256"], **details, "candidate_layouts": candidates,
        "estimate": "lower_bound_for_remaining_inventory_only",
        "later_planning_retrieval_and_repairs_included": False})
    raise PlanningBudgetInsufficient(details)


def recommend_planning_pages(gateway, template, *, cancel=None, emit=None):
    from .planning import _cancelled
    selected = planning_page_bytes(gateway.settings)
    result = {"schema": 1, "status": "manual", "selected_page_bytes": selected,
              "requested_page_bytes": selected, "coverage": "initial_inventory_and_blind_inventory",
              "future_proposals_and_repairs_counted": False, "checked_requests": []}
    if gateway.settings.get("planning_page_selection", "manual") != "automatic":
        return result
    emit = emit or (lambda value: None)
    result["compact_inventory"] = True
    counters = {}
    previous_profile = None
    for role in ("planner", "verifier"):
        _cancelled(cancel)
        profile = gateway.role_profile(role)
        # Identical connections need just one capability lookup. Still measure
        # both different request bodies and charge both counts independently.
        counters[role] = (counters["planner"] if role == "verifier" and profile == previous_profile
                          else InputTokenCounter(gateway, profile))
        previous_profile = profile
    result["capacity_evidence"] = {role: counter.evidence for role, counter in counters.items()}
    if any(counter.input_capacity is None for counter in counters.values()):
        if _initial_layout(gateway.settings, template, selected, cancel)[0]:
            result["dense_inventory"] = True
        return {**result, "status": "unknown", "reason": "A selected model has no declared input/context limit. The saved evidence-page setting is retained."}
    if any(counter.input_capacity <= 0 for counter in counters.values()):
        raise ProviderUnavailable("The selected model's context cannot reserve its configured maximum output. Adjust that profile before planning.")
    trials = []
    for selected in _page_sizes(result["requested_page_bytes"], True):
        _cancelled(cancel)
        emit({"message": "Measuring evidence requests against the selected models' context limits."})
        checked, too_large = [], False
        dense, _ = _initial_layout(gateway.settings, template, selected, cancel)
        result["dense_inventory"] = dense
        for role, number, request in initial_inventory_requests(gateway, template, selected, dense_inventory=dense):
            _cancelled(cancel)
            counter = counters[role]
            try:
                count = counter.count(request)
            except TokenCountUnavailable as error:
                if trials:
                    raise ProviderUnavailable("The saved evidence layout already exceeded a selected model's context, and measurement of smaller pages became unavailable. Retry the endpoint or choose a new audit's model/page settings; no oversized layout was accepted.") from error
                return {**result, "status": "unknown", "reason": str(error), "trials": trials}
            record = {"role": role, "page": number, "request_sha256": fingerprint(request["body"]),
                      **count, "input_capacity": counter.input_capacity}
            checked.append(record)
            if count["input_tokens"] > counter.input_capacity:
                too_large = True
                break
        trials.append({"page_bytes": selected, "checked_requests": len(checked), "fits": not too_large,
                       "limiting_request": checked[-1] if too_large else None})
        if not too_large:
            return {**result, "status": "measured", "selected_page_bytes": selected,
                    "generation_contract_sha256": _initial_generation_contract(
                        template, selected, cancel=cancel, compact_inventory=True, dense_inventory=dense),
                    "checked_requests": checked, "trials": trials,
                    "reason": "Every initial inventory request fits the provider-reported input allowance. Later proposals and repairs remain subject to model limits."}
        if selected == 2048:
            raise ProviderUnavailable("Even the smallest supported evidence page exceeds a selected model's context allowance. Select a model with more context or adjust its output budget; no instructions were discarded.")


def retained_planning_selection(gateway, template, directory, commitment, *, cancel=None, emit=None):
    """Keep the chosen layout stable across resume/model changes and verify it."""
    directory = Path(directory)
    path = directory / "planning-page-selection.json"
    saved_hash = commitment.get("planning_selection_sha256")
    if saved_hash:
        if not path.is_file() or sha256_file(path) != saved_hash:
            raise PlanError("The retained planning-page selection failed its input integrity commitment.")
        result = json.loads(path.read_text(encoding="utf-8"))
        planning_page_bytes({"planning_page_bytes": result.get("selected_page_bytes")})
        if result.get("template_sha256") != template["sha256"]:
            raise PlanError("The retained planning-page selection failed its template integrity commitment.")
        if result.get("status") == "measured" or result.get("dense_inventory") is True:
            current = _initial_generation_contract(template, result["selected_page_bytes"], cancel=cancel,
                                                   compact_inventory=result.get("compact_inventory") is True,
                                                   dense_inventory=result.get("dense_inventory") is True)
            if result.get("generation_contract_sha256") != current:
                # Do not silently bless old measured hashes, overwrite the
                # captured layout, or spend new calls before the first task
                # checkpoint can protect this crash/restart boundary.
                from .planning import PlanningContractIncompatible
                raise PlanningContractIncompatible("planning-page-selection",
                                                   result.get("generation_contract_sha256"), current)
        return result
    if (directory / "planning-checkpoints.json").exists() or commitment.get("plan_sha256"):
        return {"schema": 1, "status": "legacy_layout", "selected_page_bytes": planning_page_bytes(gateway.settings),
                "reason": "Existing planning identities retain their captured evidence-page setting."}
    if gateway.settings.get("planning_page_selection", "manual") != "automatic":
        return recommend_planning_pages(gateway, template)
    result = recommend_planning_pages(gateway, template, cancel=cancel, emit=emit)
    if result.get("dense_inventory") and result["status"] == "unknown":
        result["generation_contract_sha256"] = _initial_generation_contract(
            template, result["selected_page_bytes"], cancel=cancel, compact_inventory=True, dense_inventory=True)
    result["template_sha256"] = template["sha256"]
    result["inventory_file_sha256"] = commitment.get("inventory_file_sha256")
    atomic_json(path, result)
    commitment["planning_selection_sha256"] = sha256_file(path)
    atomic_json(directory / "input-commitment.json", commitment)
    return result
