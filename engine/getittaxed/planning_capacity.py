"""Lossless capacity recovery inside a single inventory checkpoint.

An explicit capacity stop or interrupted transfer can split a page. Sections have no attempt
counters of their own. A semantic rejection still charges the original pass.
"""
from __future__ import annotations

from .contracts import fingerprint
from .planning_context import entry_count, expand_sheet_entry, inventory_window, wire_size
from .providers import ModelOutputCapacityExceeded, ModelResponseIncomplete


MAX_SPLITS = 3
SECTION = ("Inventory only this section. record_window is a zero-based, end-exclusive subset of "
           "the original page. Read the original document for surrounding evidence when needed.")


def _selected_profile(settings, role):
    selected = settings.get("roles", {}).get(role)
    return next((p for p in settings.get("profiles", []) if p.get("id") == selected), {})


def profile_signature(settings, role):
    """Fingerprint generation changes without consulting the credential store."""
    profile = _selected_profile(settings, role)
    return fingerprint([role, {key: profile.get(key) for key in (
        "protocol", "base_url", "model", "max_output_tokens", "reasoning_effort",
        "thinking_budget", "token_limit_parameter", "extra_body", "capabilities")}])


def same_capacity_profile(settings, role, state):
    if "capacity_profile" in state:
        return state["capacity_profile"] == profile_signature(settings, role)
    # Older checkpoints saved only the protocol and generation allowance.
    # Priced runs also included a framing reservation in their displayed limit.
    profile = _selected_profile(settings, role)
    if not profile:
        return True
    details = state["waiting_details"]
    limit = profile.get("max_output_tokens", 8192)
    previous = details.get("max_output_tokens")
    return (details.get("protocol") == profile.get("protocol") and
            (previous == limit or bool(settings.get("max_run_cost_usd")) and previous == limit + 512))


def _window(data, start, stop):
    pages, offset = [], 0
    for page in data["workbook"]:
        end = offset + entry_count(page)
        if start < end and stop > offset:
            pages.append(inventory_window(page, max(start - offset, 0), min(stop, end) - offset))
        offset = end
    return {**data, "workbook": pages, "section_instructions": SECTION}


def _boundary(pages):
    """Prefer whole document pages. Never send a layout-only half as a retry."""
    positions, boundaries = [], []
    offset = 0
    for page in pages:
        for raw in page["entries"]:
            for entry in expand_sheet_entry(raw):
                if "ref_id" in entry:
                    positions.append(offset)
                offset += 1
        boundaries.append(offset)
    if len(positions) < 2:
        return None
    middle = positions[len(positions) // 2]
    choices = [n for n in boundaries if positions[0] < n <= positions[-1]]
    return min(choices, key=lambda n: abs(n - middle), default=middle)


class InventoryCapacityPause(ModelOutputCapacityExceeded):
    """A retained limit cannot be retried safely under the same routing."""

    def __init__(self, details, reason):
        role = "verifier" if details.get("role") == "verifier" else "planner"
        message = (
            f"The {role} reached its output or context limit at a setting of "
            f"{details['max_output_tokens']} output tokens. {reason} "
            f"Choose a {role} model with more capacity or adjust its supported output or reasoning "
            "settings, then use Apply models and resume. Resume alone will not resend this request. "
            "Completed sections and spent requests are retained."
        )
        ModelResponseIncomplete.__init__(self, details, message=message)


class InventorySections:
    """Rebuild the exact original partition and check it before any dispatch."""

    def __init__(self, identity, state, data):
        from .planning import PlanningContractIncompatible

        self.identity, self.state, self.data = identity, state, data
        self.parts = state.get("inventory_sections", [])
        self.start, self.current = 0, data
        if "inventory_sections" not in state:
            return
        if (not isinstance(self.parts, list) or not 2 <= len(self.parts) <= MAX_SPLITS + 1
                or not all(isinstance(part, dict) for part in self.parts)):
            raise PlanningContractIncompatible(identity, state["fingerprint"], None)
        total = sum(entry_count(page) for page in data["workbook"])
        start, pending = 0, False
        for part in self.parts:
            stop = part.get("stop")
            if type(stop) is not int or not start < stop <= total:
                raise PlanningContractIncompatible(identity, part.get("fingerprint"), None)
            section = _window(data, start, stop)
            digest = fingerprint([state["fingerprint"], start, stop, section])
            if digest != part.get("fingerprint") or ("value" in part and
                    (pending or part.get("receipt") != fingerprint([digest, part["value"]]))):
                raise PlanningContractIncompatible(identity, part.get("fingerprint"), digest)
            if not pending and "value" not in part:
                self.start, self.current = start, section
                pending = True
            start = stop
        if start != total or pending == bool(state.get("accepted")):
            raise PlanningContractIncompatible(identity, state["fingerprint"], None)
        if state.get("accepted"):
            digest = fingerprint([state["value"], [part["receipt"] for part in self.parts]])
            if digest != state.get("combined_receipt"):
                raise PlanningContractIncompatible(identity, state.get("combined_receipt"), digest)

    def remaining(self):
        return sum("value" not in part for part in self.parts) if self.parts else 1

    def split(self, check_capacity):
        """Return the reason to pause, or partition only the unfinished section."""
        if self.state.get("proposal") is not None:
            return "Its checked proposal is waiting for independent review."
        if self.state.get("capacity_stage", "proposal") != "proposal":
            return "This decision needs the complete workbook."
        if any(self.state.get(role + "_retrieval", {}).get("read") for role in ("planner", "verifier")):
            return "An evidence lookup is already in progress."
        if len(self.parts) >= MAX_SPLITS + 1:
            return "The inventory has already been divided three times."
        pages = self.current["workbook"]
        boundary = _boundary(pages)
        if boundary is None:
            return "This section cannot be divided into smaller independent requests."
        mid = self.start + boundary
        stop = self.start + sum(entry_count(page) for page in pages)
        children = []
        for a, b in ((self.start, mid), (mid, stop)):
            section = _window(self.data, a, b)
            if wire_size(section["workbook"]) >= wire_size(pages):
                return "This evidence cannot be divided into smaller requests."
            children.append({"stop": b, "fingerprint": fingerprint([self.state["fingerprint"], a, b, section])})
        index = len(self.parts) - self.remaining() if self.parts else 0
        parts = self.parts[:index] + children + self.parts[index + 1:]
        # A split creates additional mandatory reviews. Never commit an
        # unaffordable partition, including on top of a reviewed prefix.
        check_capacity(proposed={self.identity: {**self.state, "inventory_sections": parts}})
        self.state["inventory_sections"] = self.parts = parts
        return None

    def finish(self, proposal, evidence, checker):
        """Seal one independently checked section, or validate the complete set."""
        from .planning import merge_scopes, normalize_scope, ScopeDeclarationsAmbiguous

        part = self.parts[len(self.parts) - self.remaining()]
        combined = None
        if self.remaining() == 1:
            values = [p["value"] for p in self.parts[:-1]] + [proposal]
            scope, conflicts = merge_scopes(normalize_scope(p["scope"], evidence) for p in values)
            if conflicts:
                raise ScopeDeclarationsAmbiguous(conflicts)
            combined = {"scope": scope, "requirements": [r for p in values for r in p["requirements"]],
                        "issues": [i for p in values for i in p["issues"]]}
            if checker:
                checker(combined)
        part.update(value=proposal, receipt=fingerprint([part["fingerprint"], proposal]))
        if combined is not None:
            self.state["combined_receipt"] = fingerprint([combined, [p["receipt"] for p in self.parts]])
        return combined
