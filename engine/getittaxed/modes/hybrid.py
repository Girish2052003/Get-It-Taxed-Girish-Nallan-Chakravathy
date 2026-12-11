"""Requirement-scoped assistance over the shared deterministic audit plan.

Every proposal still goes through the existing independent semantic reviewer,
typed operation checks, scheduler, numerical verifier and publication policy.
Provider failure leaves unrelated deterministic work runnable.
"""

import copy
from pathlib import Path

from ..config import ConfigurationError, atomic_json
from ..contracts import PlanError, fingerprint
from ..planning import (TemplatePlanner, PLAN_LANGUAGE, SHEET_SCHEMA,
    attach_formula_dependencies, structural_plan_check, validate_requirement_mapping)
from ..providers import ProviderError, ProviderUnavailable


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

    def _available(self):
        roles = self.settings.get("roles", {})
        profiles = {profile.get("id") for profile in self.settings.get("profiles", [])}
        return (self.gateway is not None and self.settings.get("hybrid_assistance", True)
                and all(roles.get(role) in profiles for role in ("planner", "verifier")))

    def _agent(self, template, inventory):
        if self.agent is None:
            self.agent = TemplatePlanner(self.gateway, self.run_dir, self.emit, self.cancel,
                                          memory_store=self.memory_store)
        self.agent._prepare(template, inventory)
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
        except (ProviderError, ConfigurationError, PlanError) as error:
            self._decision("inventory", "deferred", "AI could not finish reviewing the unclear inventory: " + str(error))
            atomic_json(self.run_dir / "requirement-manifest.json", manifest)
            return manifest, scope, issues
        self._decision("inventory", "reviewed", "AI independently reviewed the unclear template inventory.")
        return result

    def build(self, template, inventory):
        plan = self.deterministic.build(template, inventory)
        manifest = plan["requirement_manifest"]
        # Inventory ambiguity is a separate capability request. It must not be
        # mistaken for evidence that an unrecognized cell can be ignored.
        if manifest.get("issues") and self._available():
            try:
                agent = self._agent(template, inventory)
                reviewed, scope, issues = agent.inventory_requirements(template, allow_partial=True, for_execution=True)
                plan = self.deterministic.build_from_inventory(template, inventory, reviewed, scope, issues)
                manifest = plan["requirement_manifest"]
            except (ProviderError, ConfigurationError, PlanError) as error:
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
        for target, assigned in assigned_by_target.items():
            if self.cancel is not None and self.cancel.is_set():
                break
            ids = [requirement["id"] for requirement in assigned]
            if not self._available() or not scoped:
                reason = ("AI assistance is unavailable; completed local work is retained." if scoped
                          else "Resolve the conflicting audit scope before requesting financial assistance.")
                self._decision("requirement", "deferred", reason, requirements=ids)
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
            identity = "hybrid:requirement:" + fingerprint([target, ids])
            try:
                proposal = agent._checked_request(identity, PLAN_LANGUAGE, data, SHEET_SCHEMA, checked)
                partial = checked(proposal)
            except (ProviderError, ConfigurationError, PlanError) as error:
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
        attach_formula_dependencies(plan, template)
        self.deterministic.repair_dependencies(plan, template, inventory)
        validate_requirement_mapping(plan, manifest, template)
        structural_plan_check(plan, template, inventory)
        plan["execution_mode"] = "hybrid"
        plan["execution_decisions"] = copy.deepcopy(self.decisions)
        return plan

    def repair_dependencies(self, plan, template, inventory):
        return self.deterministic.repair_dependencies(plan, template, inventory)
