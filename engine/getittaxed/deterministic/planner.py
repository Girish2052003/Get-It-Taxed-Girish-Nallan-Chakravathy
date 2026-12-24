"""Autonomous non-generative planning over shared inventory, memory and evidence."""
from __future__ import annotations

import copy
from itertools import chain
import json
from pathlib import Path
import re
import time

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from ..config import atomic_json
from ..contracts import PlanError, fingerprint, graph_issues, query_output_offsets, validate_plan
from ..execution import build_cell_input_policy, grounding_cells, validate_task_grounding
from ..planning import all_cells, attach_formula_dependencies, structural_plan_check
from ..requirements import task_satisfies_requirement, validate_requirement_manifest, validate_requirement_mapping
from .compiler import COMPILER_CONTRACT, compile_requirement, unresolved
from .template_semantics import discover


def _prepared_table_cells(template, original, grouped, owners, issues):
    """Assign prepared table blanks before binding formulas.

    The operation and every physical heading must agree independently. Styling
    by itself grants no write permission, nor does the rectangle between headers.
    Later rows must repeat the complete blank pattern without interruption.
    """
    tables = [task for task in owners.values() if task["kind"] == "table"]
    if not tables:
        return {}
    blocked = {item.get("sheet") for item in issues}
    sheets = {sheet["name"]: sheet for sheet in template["sheets"]}
    # A note about preserving blanks can qualify a different row or worksheet.
    # Leave existing ownership unchanged when its scope cannot be established.
    preserve = re.compile(r"\b(?:blanks?|empty|spacers?|reserved?|untouched|do not (?:fill|write|populate))\b", re.I)
    if any(preserve.search(text) for sheet in sheets.values()
           for entry in chain(sheet["cells"], sheet.get("instructions", []))
           if isinstance(text := entry.get("text", entry.get("value")), str) and not entry.get("formula")):
        return {}
    # A preceding output in the same column can expand into this first row.
    # Keep only the earliest competing row and whether it has a unique owner.
    earliest = {}
    for task in tables:
        name, target = task["sheet"], task["target"]
        row, start = coordinate_to_tuple(target)
        for offset in query_output_offsets(task["operation"]):
            place = name, start + offset
            if place not in earliest or row < earliest[place][0]:
                earliest[place] = row, task["id"]
            elif row == earliest[place][0]:
                earliest[place] = row, None

    result = {}
    for task in tables:
        name, target = task["sheet"], task["target"]
        sheet = sheets[name]
        requests = grouped[name, target]
        if (None in blocked or name in blocked or len(requests) != 1
                or task["operation"].get("include_headers") is not False
                or sheet.get("instructions") or sheet.get("data_validations")):
            continue
        request = requests[0]
        columns = request.get("output_columns", [])
        if (request["metric"] != "table" or len(columns) < 2
                or not task_satisfies_requirement(task, request)):
            continue
        row, start = coordinate_to_tuple(target)
        if row < 2:
            continue
        positions = [start + offset for offset in query_output_offsets(task["operation"])]
        merged_at = min((top for left, top, right, bottom in map(range_boundaries, sheet.get("merged_ranges", []))
                         if bottom >= row - 1 and left <= positions[-1] and right >= start), default=1048577)
        if merged_at <= row:
            continue
        prepared = {}
        for column, position in zip(columns, positions, strict=True):
            letter = get_column_letter(position)
            heading = f"{letter}{row - 1}"
            label = original.get((name, heading), {})
            citation = {"sheet": name, "cell": heading, "text": label.get("value")}
            if (label.get("formula") or column["refs"] != [citation] or citation not in request["refs"]
                    or column["heading"] != str(citation["text"]).strip()):
                break
            key = name, f"{letter}{row}"
            cell = original.get(key)
            if not cell and position != start:
                continue  # Unstored cells remain subject to normal table write checks.
            if (not cell or not cell.get("style") or cell.get("kind") != "blank"
                    or cell.get("value") is not None or cell.get("formula")
                    or (position != start and key in grouped)
                    or earliest[name, position][1] != task["id"]):
                break
            if position != start:
                prepared[key] = task
        else:
            result.update(prepared)
            if len(prepared) != len(positions) - 1:
                continue
            pattern = {get_column_letter(pos): original[name, f"{get_column_letter(pos)}{row}"]["style"]
                       for pos in positions}
            for next_row in range(row + 1, merged_at):
                repeated = {}
                for letter, style in pattern.items():
                    key = name, f"{letter}{next_row}"
                    cell = original.get(key)
                    if (not cell or key in grouped or cell.get("kind") != "blank"
                            or cell.get("style") != style or cell.get("value") is not None or cell.get("formula")):
                        break
                    repeated[key] = task
                if len(repeated) != len(pattern):
                    break
                result.update(repeated)
    return result


class DeterministicPlanner:
    """No provider gateway exists in this interface or any subordinate module."""
    def __init__(self, run_dir, emit=None, cancel=None, *, memory_store=None, settings=None):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.emit = emit or (lambda event: None)
        self.cancel = cancel
        self.memory_store = memory_store
        self.settings = settings or {}
        self.first_row_headings = False
        self._discovery = None
        self._discovery_source = None
        self.revision = None
        self._guidance = None
        self._advice = None
        self.reviewed_scope = {}
        self.reviewed_fragments = []
        self.started = time.monotonic()

    def _active(self):
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError("Deterministic planning was cancelled; completed checkpoints are retained.")
        limit = self.settings.get("run_timeout_seconds", 7200)
        if time.monotonic() - self.started >= limit:
            raise TimeoutError("Deterministic planning reached the captured run deadline.")

    def inventory_requirements(self, template, *, allow_partial=False, for_execution=False, inventory=None):
        self._active()
        def progress(message, completed, total):
            self._active()
            self.emit({"phase": "deterministic_discovery", "message": message,
                       **({"completed": completed, "total": total} if total is not None else {})})
            self._active()
        discovery = discover(template, inventory=inventory, progress=progress)
        self._discovery = discovery
        self._discovery_source = (inventory or {}).get("sha256")
        self.reviewed_scope = copy.deepcopy(discovery.scope)
        atomic_json(self.run_dir / "requirement-manifest.json", discovery.manifest)
        atomic_json(self.run_dir / "deterministic-inventory.json", {
            "compiler_contract": COMPILER_CONTRACT, "template_sha256": template["sha256"],
            "manifest_sha256": discovery.manifest["sha256"], "scope": discovery.scope,
            "requirements": len(discovery.manifest["requirements"]), "issues": discovery.issues,
            "claims": {"bounded_supported_grammar": True, "generative_calls": 0, "agent_invocations": 0}})
        self.emit({"phase": "deterministic_inventory", "message": "Inventoried current template requirements and retained unresolved wording.",
                   "requirements": len(discovery.manifest["requirements"]), "issues": len(discovery.issues)})
        return discovery.manifest, discovery.scope, discovery.issues

    def _intelligence(self, template, inventory, scope):
        from ..learning_context import retained_guidance
        from ..intelligence.integration import retained_audit_intelligence
        self._guidance = retained_guidance(self.memory_store, self.run_dir, template, inventory, scope, phase="deterministic_planning")
        service = self.memory_store._learning_service() if self.memory_store is not None else None
        # Keep the optional local intelligence complement within an audit-wide
        # foreground allowance. The current source, math and verification gates
        # never depend on an advisory ranking being available.
        remaining = max(0.0, self.settings.get("run_timeout_seconds", 7200) - (time.monotonic() - self.started))
        deadline = time.monotonic() + min(60.0, remaining * 0.1)
        last_event = [0.0]
        def progress(message):
            self._active()
            now = time.monotonic()
            if now - last_event[0] >= 0.5:
                self.emit({"phase": "deterministic_intelligence", "message": message})
                last_event[0] = now
        self._advice = retained_audit_intelligence(service, self.run_dir, template, inventory, scope,
                                                 self.settings, phase="deterministic_planning",
                                                 foreground_deadline=deadline, progress=progress)
        self.emit({"phase": "deterministic_intelligence", "message": "Pinned shared intelligence candidates and approved methods for current-source validation.",
                   "memory_available": bool(self._guidance), "intelligence_available": bool(self._advice)})

    def compile_task(self, requirement, template, inventory, scope, *, guidance=None):
        self._active()
        intent = (self._discovery.intents.get((requirement["sheet"], requirement["target"]))
                  if self._discovery is not None and self._discovery.manifest["template_sha256"] == template["sha256"] else None)
        return compile_requirement(requirement, template, inventory, scope, intent=intent,
                                   first_row_headings=self.first_row_headings,
                                   guidance=self._guidance if guidance is None else guidance,
                                   advice=self._advice, cancel=self.cancel)

    def _checkpoint_task(self, requirement, template, inventory, scope):
        identity = {"compiler_contract": COMPILER_CONTRACT, "template_sha256": template["sha256"],
                    "source_sha256": inventory.get("sha256"), "requirement": requirement, "scope": scope,
                    "guidance_sha256": fingerprint(self._guidance), "advice_sha256": fingerprint(self._advice)}
        if self.first_row_headings:
            identity["first_row_headings"] = True
        path = self.run_dir / "deterministic-planning" / (fingerprint([requirement["sheet"], requirement["target"], getattr(self, "active_manifest_sha256", None)]) + ".json")
        if path.exists():
            if self.revision is not None:
                raise PlanError("An unexpected task checkpoint appeared during revision planning.")
            retained = json.loads(path.read_text(encoding="utf-8"))
            body = {key: value for key, value in retained.items() if key != "sha256"}
            if retained.get("sha256") != fingerprint(body) or retained.get("identity") != identity:
                raise PlanError("The retained deterministic compilation differs from the current committed contract or inputs.")
            return retained["task"]
        task = self.revision.restore(requirement["sheet"] + "!" + requirement["target"]) if self.revision else None
        if task is None:
            task = self.compile_task(requirement, template, inventory, scope)
        body = {"identity": identity, "task": task, "attempts": 1,
                "policy": "Current immutable inputs. Replays do not create a new logical attempt or consult newer learned state."}
        atomic_json(path, {**body, "sha256": fingerprint(body)})
        return task

    def build(self, template, inventory, *, manifest=None, scope=None):
        """Compile an entire ordinary version-1 plan.

        Hybrid may supply an independently reviewed requirement manifest and
        scope. Those originals remain authoritative; this method never replaces
        them with a second inventory or makes a provider call.
        """
        self._active()
        if manifest is None:
            manifest, discovered_scope, issues = self.inventory_requirements(
                template, allow_partial=True, for_execution=True, inventory=inventory)
            if scope is None:
                scope = discovered_scope
        else:
            validate_requirement_manifest(manifest, template)
            issues = manifest["issues"]
            scope = copy.deepcopy(scope or {})
            # A hybrid review can add requirements. Retain the local parse
            # only for unchanged requirements in this exact input and scope.
            previous = self._discovery
            if (previous is not None and previous.scope == scope and self._discovery_source
                    and self._discovery_source == inventory.get("sha256")
                    and previous.manifest["template_sha256"] == template["sha256"]):
                old = {(r["sheet"], r["target"]): r for r in previous.manifest["requirements"]}
                retained = {key: previous.intents[key] for r in manifest["requirements"]
                            if (key := (r["sheet"], r["target"])) in previous.intents and old.get(key) == r}
                self._discovery = copy.copy(previous)
                self._discovery.intents = retained
            else:
                self._discovery = None
            atomic_json(self.run_dir / "requirement-manifest.json", manifest)
        scope = copy.deepcopy(scope or {})
        self.active_manifest_sha256 = manifest["sha256"]
        self.reviewed_scope = copy.deepcopy(scope)
        self.emit({"phase": "deterministic_intelligence", "message": "Preparing current local learning and evidence candidates."})
        self._active()
        self._intelligence(template, inventory, scope)
        self._active()
        plan = {"version": 1, "template_sha256": template["sha256"], "scope": scope,
                "tasks": [], "cells": [], "issues": copy.deepcopy(issues), "requirement_manifest": copy.deepcopy(manifest),
                "deterministic": {"compiler_contract": COMPILER_CONTRACT, "model_calls": 0, "agent_invocations": 0,
                                  "guidance_sha256": fingerprint(self._guidance), "advice_sha256": fingerprint(self._advice)}}
        original = all_cells(template)
        grouped = {}
        for requirement in manifest["requirements"]:
            grouped.setdefault((requirement["sheet"], requirement["target"]), []).append(requirement)
        if self.revision:
            self.revision.prepare(self, template, inventory, scope, grouped, original, issues)
        uncertain_scope = any(issue.get("category") == "scope_ambiguous" for issue in issues)
        last_progress = 0.0
        for index, (key, requirements) in enumerate(grouped.items(), 1):
            self._active()
            if original.get(key, {}).get("formula"):
                continue
            req = requirements[0]
            if len({item["metric"] for item in requirements}) > 1:
                task = unresolved(req, "contradictory", "The current output has conflicting metric declarations.")
                for item in requirements[1:]:
                    task["requirement_refs"].extend(ref for ref in item["refs"] if ref not in task["requirement_refs"])
            elif uncertain_scope:
                task = unresolved(req, "scope_ambiguous", "Conflicting or incomplete scope declarations prevent a scoped financial result.")
            else:
                task = self._checkpoint_task(req, template, inventory, scope)
            plan["tasks"].append(task)
            now = time.monotonic()
            if index == 1 or index == len(grouped) or now - last_progress >= 0.5:
                self.emit({"phase": "deterministic_compile", "message": "Compiled a current requirement or retained its explicit unresolved reason.",
                           "completed": index, "total": len(grouped), "task_id": task["id"], "status": task["kind"]})
                last_progress = now
        owners = {(task["sheet"], task["target"]): task for task in plan["tasks"]}
        prepared = _prepared_table_cells(template, original, grouped, owners, issues)
        owners.update(prepared)
        unknown = {(issue.get("sheet"), issue.get("cell")) for issue in issues if issue.get("sheet") and issue.get("cell")}
        for key in dict.fromkeys([*original, *owners]):
            cell, owner = original.get(key, {}), owners.get(key)
            if owner:
                classification = "unresolved" if owner["kind"] == "unresolved" else "observation" if owner["kind"] == "observation" else "output"
                plan["cells"].append({"sheet": key[0], "cell": key[1], "kind": classification, "task_id": owner["id"],
                                      "reason": ("First table row directly below its cited output heading."
                                                 if key in prepared else "Current requirement has an accountable deterministic task.")})
                if key in prepared and coordinate_to_tuple(key[1])[0] > coordinate_to_tuple(owner["target"])[0]:
                    plan["cells"][-1].update(prepared_table_tail=True,
                                            reason="Repeated blank row beneath the cited output headings.")
            else:
                classification = "unresolved" if key in unknown else "static" if cell.get("value") not in (None, "") else "blank"
                plan["cells"].append({"sheet": key[0], "cell": key[1], "kind": classification,
                                      "reason": "Current material wording remains unresolved." if key in unknown else "Preserve the current non-output cell and its original formatting."})
                # A non-output instruction can require investigation while its
                # text remains part of the master. The final gate still clears
                # every required target and every owned but unresolved result.
                if (key in unknown and not cell.get("formula") and cell.get("data_type") in {"s", "inlineStr", "str"}
                        and isinstance(cell.get("value"), str) and any(ch.isalpha() for ch in cell["value"])):
                    plan["cells"][-1]["classification_unknown"] = True
        self._active()
        self.emit({"phase": "deterministic_compile", "message": "Binding current Excel formula dependencies."})
        attach_formula_dependencies(plan, template, revision=self.revision)
        self._active()
        if self.revision:
            self.revision.retain(plan["tasks"])
        task_by_cell = {(task["sheet"], task["target"]): task for task in plan["tasks"]}
        for req in manifest["requirements"]:
            if not original.get((req["sheet"], req["target"]), {}).get("formula"):
                continue
            task = task_by_cell[req["sheet"], req["target"]]
            task["requirement_refs"].extend(ref for ref in req["refs"] if ref not in task["requirement_refs"])
            if req["metric"] not in {"expression", "output"} or req.get("predicates"):
                task.update(kind="unresolved", depends_on=[], operation={"type": "unresolved", "category": "contradictory",
                            "reason": "A requested source operation conflicts with the preserved formula at this output."})
        self.repair_dependencies(plan, template, inventory)
        policy = build_cell_input_policy(plan, template)
        grounded = grounding_cells(template)
        from .keyed_rows import KeyedRowEvidence, cites_row
        keyed_evidence = KeyedRowEvidence(grounded, inventory) if any(cites_row(task) for task in plan["tasks"]) else None
        for index, task in enumerate(plan["tasks"], 1):
            self._active()
            if index == 1 or index % 128 == 0 or index == len(plan["tasks"]):
                self.emit({"phase": "deterministic_validation", "message": "Validating task grounding against the current evidence.",
                           "completed": index, "total": len(plan["tasks"])})
            if task["kind"] == "unresolved":
                continue
            try:
                validate_task_grounding(task, {"template_snapshot": template, "inventory": inventory, "scope": scope},
                                        template_cells=grounded, cell_policy=policy, keyed_evidence=keyed_evidence)
            except ValueError as exc:
                task.update(kind="unresolved", depends_on=[], operation={"type": "unresolved", "category": getattr(exc, "category", "ungrounded_requirement"), "reason": str(exc)})
        owner_by_id = {task["id"]: task for task in plan["tasks"]}
        for cell in plan["cells"]:
            if cell.get("task_id") and owner_by_id[cell["task_id"]]["kind"] == "unresolved":
                cell["kind"] = "unresolved"
        self._active()
        self.emit({"phase": "deterministic_validation", "message": "Checking complete requirement coverage and plan structure."})
        validate_requirement_mapping(plan, manifest, template)
        structural_plan_check(plan, template, inventory)
        self._active()
        plan["deterministic"].update(compiled=sum(task["kind"] != "unresolved" for task in plan["tasks"]),
                                     unresolved=sum(task["kind"] == "unresolved" for task in plan["tasks"]))
        atomic_json(self.run_dir / "deterministic-compilation.json", {
            "template_sha256": template["sha256"], "source_sha256": inventory.get("sha256"),
            "manifest_sha256": manifest["sha256"], "plan_sha256": fingerprint(plan),
            **plan["deterministic"]})
        if self.revision:
            self.revision.publish(plan)
        self.reviewed_fragments = [{"tasks": copy.deepcopy(plan["tasks"]), "cells": copy.deepcopy(plan["cells"]), "issues": copy.deepcopy(plan["issues"])}]
        return plan

    def build_from_inventory(self, template, inventory, manifest, scope, issues=None):
        if issues is not None and issues != manifest.get("issues"):
            raise PlanError("Reviewed inventory issues must remain bound to their requirement manifest.")
        return self.build(template, inventory, manifest=manifest, scope=scope)

    def repair_dependencies(self, plan, template, inventory):
        """Rebind exact static operands, then retain missing edges and cycles."""
        originals = all_cells(template)
        owners = {task["id"]: task for task in plan["tasks"]}
        classified = {(item["sheet"], item["cell"]): item for item in plan["cells"]}
        for task in plan["tasks"]:
            if task["kind"] != "expression" or task["operation"].get("excel_formula"):
                continue
            operation = task["operation"]
            for variable, binding in list(operation.get("variables", {}).items()):
                if not isinstance(binding, dict) or binding["task"] in owners:
                    continue
                key = (binding["sheet"], binding["cell"])
                original = originals.get(key, {})
                if classified.get(key, {}).get("kind") != "static" or original.get("formula"):
                    continue
                value = original.get("value")
                if type(value) not in (str, int):
                    continue
                operation.setdefault("constants", {})[variable] = value
                operation.setdefault("constant_refs", []).append({"name": variable, "sheet": key[0], "cell": key[1], "value": value})
                del operation["variables"][variable]
                task["depends_on"] = [ident for ident in task["depends_on"] if ident != binding["task"]]
        defects = graph_issues(plan["tasks"])
        for task in plan["tasks"]:
            if task["id"] in defects:
                category, reason = defects[task["id"]]
                task.update(kind="unresolved", depends_on=[], operation={"type": "unresolved", "category": category, "reason": reason})
                plan["issues"].append({"category": category, "reason": reason, "task_id": task["id"]})
        validate_plan(plan)
