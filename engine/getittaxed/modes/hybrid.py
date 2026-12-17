"""Requirement-scoped assistance over the shared deterministic audit plan.

Every proposal still goes through the existing independent semantic reviewer,
typed operation checks, scheduler, numerical verifier and publication policy.
Provider failure leaves unrelated deterministic work runnable.
"""

import copy
from pathlib import Path

from ..config import ConfigurationError, atomic_json
from ..contracts import PlanError, fingerprint
from ..planning import (TemplatePlanner, PLAN_LANGUAGE, SHEET_SCHEMA, PlanningContractIncompatible,
    RequirementInventoryIncomplete, ScopeDeclarationsAmbiguous, attach_formula_dependencies,
    merge_scopes, structural_plan_check, validate_requirement_mapping)
from ..providers import ModelResponseIncomplete, ProviderError, ProviderUnavailable
from ..requirements import reconciled_inventory, validate_requirement_manifest


def _checked_scope(scope, proposed_scope, issues):
    merged_scope, conflicts = merge_scopes([scope, proposed_scope])
    # Combining two different explicit lists as though they were pages of the
    # same list could broaden the user's existing selection.
    for key in ("branches", "aliases", "companies"):
        if scope.get(key) and proposed_scope.get(key) and scope[key] != proposed_scope[key]:
            conflicts.append({"category": "scope_ambiguous", "reason":
                              f"The local and reviewed {key} selections differ."})
    if merged_scope.get("company") and merged_scope.get("companies"):
        conflicts.append({"category": "scope_ambiguous", "reason":
                          "A single company conflicts with a list of companies."})
    conflicts.extend(i for i in issues if i.get("category") == "scope_ambiguous")
    if conflicts:
        raise ScopeDeclarationsAmbiguous(conflicts)
    return scope if merged_scope == merge_scopes([scope])[0] else merged_scope


def _combine_reviews(template, local, scope, result):
    """AI can add discoveries. Silence about a local requirement cannot erase it."""
    reviewed, proposed_scope, issues = result
    validate_requirement_manifest(reviewed, template)
    if issues != reviewed["issues"]:
        raise PlanError("The reviewed issues differ from the saved requirement inventory.")
    merged_scope = _checked_scope(scope, proposed_scope, [*local["issues"], *issues])
    incomplete = [i for i in issues if i.get("category") in
                  {"inventory_page_unresolved", "requirement_inventory_incomplete"}]
    if incomplete:
        if merged_scope != scope:
            raise ScopeDeclarationsAmbiguous([{"category": "scope_ambiguous", "reason":
                "The unfinished AI review found scope information outside the local interpretation."}])
        raise RequirementInventoryIncomplete(incomplete)
    # A new reading must actually cite the disputed instruction. Keeping an
    # ignored issue prevents a partly understood workbook appearing complete.
    original = {req["id"]: req for req in local["requirements"]}
    citations = {(ref["sheet"], ref.get("cell") or ref.get("instruction_id"))
                 for req in reviewed["requirements"] if original.get(req["id"]) != req
                 for ref in req["refs"]}
    retained = list(issues)
    for issue in local["issues"]:
        location = issue.get("sheet"), issue.get("cell") or issue.get("instruction_id")
        if (issue.get("category") not in {"ambiguous", "unsupported"} or not location[1]
                or location not in citations) and issue not in retained:
            retained.append(issue)
    requirements = [*local["requirements"], *reviewed["requirements"]]
    combined = reconciled_inventory(template, requirements, retained)
    return combined, merged_scope, combined["issues"]


def _partial_projection(task):
    operation = task.get("operation", {})
    return (task.get("kind") == "table" and operation.get("partial_output_contract") == 1
            and any("unresolved" in column for column in operation.get("columns", [])))


def _preserves_bound_relation(original, proposed):
    """Allow extra exact source bindings without changing the proved row basis."""
    if not isinstance(original, dict) or not isinstance(proposed, dict):
        return original == proposed
    if original.get("type") == "source" and proposed.get("type") == "source":
        old_fields, new_fields = original.get("fields", {}), proposed.get("fields", {})
        return (all(new_fields.get(key) == value for key, value in old_fields.items())
                and {key: value for key, value in original.items() if key != "fields"}
                == {key: value for key, value in proposed.items() if key != "fields"})
    return original == proposed


def _preserves_partial_contract(original, proposed):
    old, new = original["operation"], proposed.get("operation", {})
    if proposed.get("kind") != "table" or new.get("type") != "table":
        return False
    if len(old.get("columns", [])) != len(new.get("columns", [])):
        return False
    for before, after in zip(old["columns"], new["columns"]):
        if before["heading"] != after.get("heading") or "unresolved" not in before and before != after:
            return False
    ignored = {"columns", "relation"}
    return ({key: value for key, value in old.items() if key not in ignored}
            == {key: value for key, value in new.items() if key not in ignored}
            and _preserves_bound_relation(old.get("relation"), new.get("relation")))


class HybridPlanner:
    def __init__(self, run_dir, emit=None, cancel=None, *, gateway=None, memory_store=None, settings=None):
        from ..deterministic import DeterministicPlanner
        self.run_dir = Path(run_dir)
        self.emit = emit or (lambda value: None)
        self.cancel = cancel
        self.gateway = gateway
        self.settings = settings or getattr(gateway, "settings", {})
        self.memory_store = memory_store
        self.deterministic = DeterministicPlanner(self.run_dir, self.emit, cancel,
                                                  memory_store=memory_store, settings=self.settings)
        self.agent = None
        self.decisions = []
        self._prepared_inputs = None

    def _available(self):
        roles = self.settings.get("roles", {})
        profiles = {profile.get("id") for profile in self.settings.get("profiles", [])}
        return (self.gateway is not None and self.settings.get("hybrid_assistance", True)
                and all(roles.get(role) in profiles for role in ("planner", "verifier")))

    def _agent(self, template, inventory):
        if self.agent is None:
            self.agent = TemplatePlanner(self.gateway, self.run_dir, self.emit, self.cancel,
                                          memory_store=self.memory_store)
        # PlanningDocuments includes every worksheet and source family. Build
        # it once per invocation rather than once per unresolved output.
        if (self._prepared_inputs is None or self._prepared_inputs[0] is not template
                or self._prepared_inputs[1] is not inventory):
            self.agent._prepare(template, inventory)
            self._prepared_inputs = template, inventory
        return self.agent

    def _decision(self, phase, status, reason, *, requirements=()):
        value = {"phase": phase, "status": status, "reason": str(reason)[:2000],
                 "requirement_ids": sorted(requirements)}
        self.decisions.append(value)
        atomic_json(self.run_dir / "hybrid-decisions.json", {"version": 1, "decisions": self.decisions})
        self.emit({"message": reason, "execution_mode": "hybrid", "escalation": value})

    def inventory_requirements(self, template, *, allow_partial=False, for_execution=False):
        manifest, scope, issues = self.deterministic.inventory_requirements(
            template, allow_partial=allow_partial, for_execution=for_execution)
        if not issues or not self._available():
            return manifest, scope, issues
        try:
            result = self._agent(template, {}).inventory_requirements(
                template, allow_partial=allow_partial, for_execution=for_execution)
            result = _combine_reviews(template, manifest, scope, result)
            atomic_json(self.run_dir / "requirement-manifest.json", result[0])
        except (ScopeDeclarationsAmbiguous, RequirementInventoryIncomplete, PlanningContractIncompatible):
            raise
        except (ProviderError, ConfigurationError, PlanError) as error:
            self._decision("inventory", "deferred", "AI could not finish reviewing the unclear inventory: " + str(error))
            atomic_json(self.run_dir / "requirement-manifest.json", manifest)
            return manifest, scope, issues
        self._decision("inventory", "reviewed", "AI independently reviewed the unclear template inventory.")
        return result

    def build(self, template, inventory):
        self._prepared_inputs = None
        plan = self.deterministic.build(template, inventory)
        manifest = plan["requirement_manifest"]
        deferred = False
        local_only = False
        # Inventory ambiguity is a separate capability request. It must not be
        # mistaken for evidence that an unrecognized cell can be ignored.
        if manifest.get("issues") and self._available():
            try:
                agent = self._agent(template, inventory)
                result = agent.inventory_requirements(template, allow_partial=True, for_execution=True)
                reviewed, scope, issues = _combine_reviews(template, manifest, plan["scope"], result)
                if reviewed != manifest or scope != plan["scope"]:
                    plan = self.deterministic.build_from_inventory(template, inventory, reviewed, scope, issues)
                    manifest = plan["requirement_manifest"]
                else:
                    atomic_json(self.run_dir / "requirement-manifest.json", manifest)
            except (ScopeDeclarationsAmbiguous, PlanningContractIncompatible):
                raise
            except (ProviderError, ConfigurationError, PlanError) as error:
                # No supplemental declaration is admissible from an unfinished
                # inventory. Keep the original local manifest and its issues.
                # Never override a conflict detected on an already reviewed page.
                observed = getattr(self.agent, "reviewed_inventory", {})
                proposed, conflicts = merge_scopes(observed.get("scopes", []))
                if _checked_scope(plan["scope"], proposed, conflicts) != plan["scope"]:
                    raise ScopeDeclarationsAmbiguous([{"category": "scope_ambiguous", "reason":
                        "The unfinished AI review found scope information outside the local interpretation."}]) from error
                local_only = True
                self._decision("inventory", "deferred", "Unclear template instructions still need review: " + str(error))
                atomic_json(self.run_dir / "requirement-manifest.json", manifest)
            else:
                self._decision("inventory", "reviewed", "Reviewed template requirements were returned to local compilation.")
        unresolved = {(task["sheet"], task["target"]) for task in plan["tasks"]
                      if task["kind"] == "unresolved" or _partial_projection(task)}
        if not unresolved:
            self._decision("planning", "deterministic", "All inventoried requirements compiled locally; no agent planning was needed.")
        scoped = not any(issue.get("category") == "scope_ambiguous" for issue in plan["issues"])
        assigned_by_target = {}
        for requirement in manifest["requirements"]:
            key = requirement["sheet"], requirement["target"]
            if key in unresolved:
                assigned_by_target.setdefault(key, []).append(requirement)
        skipped = []
        for target, assigned in assigned_by_target.items():
            if self.cancel is not None and self.cancel.is_set():
                break
            ids = [requirement["id"] for requirement in assigned]
            identity = "hybrid:requirement:" + fingerprint([target, ids])
            # Recheck prior approvals without spending another request. A
            # provider outage must not cause another timeout for every cell.
            if (local_only or not self._available() or not scoped
                    or deferred and not (self.agent and self.agent.state.get(identity, {}).get("accepted"))):
                skipped.extend(ids)
                continue
            agent = self._agent(template, inventory)
            from .tools import compiler_tool
            agent.deterministic_query = compiler_tool(template, inventory, plan["scope"], manifest, allowed_ids=ids)
            agent.reviewed_scope = copy.deepcopy(plan["scope"])
            agent.documents.add("audit-scope", ({"key": key, "value": value} for key, value in plan["scope"].items()))
            service = self.memory_store._learning_service() if self.memory_store is not None else None
            if service is not None:
                from ..intelligence.integration import agent_contract_enabled, investigate
                if agent_contract_enabled(self.run_dir):
                    agent.intelligence_query = lambda request: investigate(service, self.run_dir, template,
                        inventory, plan["scope"], request, phase="hybrid_investigation", task_id=target[0] + "!" + target[1])
            data = {"phase": "plan", "scope": plan["scope"], "requirements": agent._target_group(assigned),
                    "worksheets": [{"name": target[0], "document": "sheet:" + target[0]}],
                    "sources": agent.documents.sources(),
                    "mode_policy": "Assist only the assigned incomplete requirements. Preserve all other compiled work. "
                        "For a partial table preserve the current row basis, selection, known columns and geometry; "
                        "only unresolved final columns may receive new evidence bindings.",
                    "deterministic_candidates": [copy.deepcopy(task) for task in plan["tasks"]
                                                 if (task["sheet"], task["target"]) == target]}
            def checked(proposal):
                candidate = agent._prepare_partial(proposal, plan, assigned, template, inventory)
                owners = {task["id"] for task in candidate["tasks"]}
                retained = [task for task in plan["tasks"]
                            if (task["sheet"], task["target"]) == target and _partial_projection(task)]
                for original in retained:
                    matches = [task for task in candidate["tasks"] if (task["sheet"], task["target"]) == target]
                    if len(matches) != 1 or not _preserves_partial_contract(original, matches[0]):
                        raise PlanError("Hybrid assistance must preserve the partial table's bound population and known output contracts.")
                replaceable = {task["id"] for task in retained}
                accepted = {(cell["sheet"], cell["cell"]) for cell in plan["cells"]
                            if cell.get("kind") in {"output", "formula", "observation"} and cell.get("task_id") not in replaceable}
                for cell in candidate["cells"]:
                    key = cell["sheet"], cell["cell"]
                    if key in accepted:
                        raise PlanError("Hybrid assistance cannot replace already compiled financial work.")
                    if cell.get("kind") in {"output", "formula", "observation", "unresolved"} and cell.get("task_id") not in owners:
                        raise PlanError("Hybrid assistance claimed an unrelated output owner.")
                return candidate
            try:
                proposal = agent._checked_request(identity, PLAN_LANGUAGE, data, SHEET_SCHEMA, checked)
                partial = checked(proposal)
            except (ScopeDeclarationsAmbiguous, RequirementInventoryIncomplete, PlanningContractIncompatible):
                raise
            except (ProviderError, ConfigurationError, PlanError) as error:
                if isinstance(error, ProviderUnavailable) and not isinstance(error, ModelResponseIncomplete):
                    deferred = True
                self._decision("requirement", "deferred", "This requirement remains unresolved: " + str(error), requirements=ids)
                continue
            old_ids = {task["id"] for task in plan["tasks"] if (task["sheet"], task["target"]) == target}
            plan["tasks"] = [task for task in plan["tasks"] if task["id"] not in old_ids] + partial["tasks"]
            by_cell = {(cell["sheet"], cell["cell"]): cell for cell in plan["cells"] if cell.get("task_id") not in old_ids}
            for cell in partial["cells"]:
                if cell.get("task_id") in {task["id"] for task in partial["tasks"]}:
                    by_cell[cell["sheet"], cell["cell"]] = cell
            plan["cells"] = list(by_cell.values())
            plan["issues"] = [issue for issue in plan["issues"]
                              if (issue.get("sheet"), issue.get("cell")) != target or issue.get("category") not in
                              {"interpretation_unresolved", "unsupported", "unsupported_operation", "ambiguous", "missing"}]
            plan["issues"].extend(partial["issues"])
            self._decision("requirement", "reviewed", "AI proposed this requirement and an independent reviewer accepted its meaning; financial checks run next.", requirements=ids)
        if skipped:
            reason = ("AI assistance is unavailable; completed local work is retained." if scoped
                      else "Resolve the conflicting audit scope before requesting financial assistance.")
            self._decision("requirement", "deferred", reason, requirements=skipped)
        attach_formula_dependencies(plan, template)
        self.deterministic.repair_dependencies(plan, template, inventory)
        validate_requirement_mapping(plan, manifest, template)
        structural_plan_check(plan, template, inventory)
        plan["execution_mode"] = "hybrid"
        plan["execution_decisions"] = copy.deepcopy(self.decisions)
        return plan

    def repair_dependencies(self, plan, template, inventory):
        return self.deterministic.repair_dependencies(plan, template, inventory)
