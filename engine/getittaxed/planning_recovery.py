"""Recover independently identified requirements if final plan assembly fails."""

import copy
import json
from collections import defaultdict

from .contracts import PlanError
from .execution import build_cell_input_policy
from .planning import all_cells, merge_scopes, structural_plan_check, unresolved_targets
from .requirements import (
    reconciled_inventory,
    uncertain_output_cells,
    task_satisfies_requirement,
    validate_requirement_manifest,
    validate_requirement_mapping,
)


def recover_interpretation(planner, template, inventory, directory, reason):
    observed = getattr(planner, "reviewed_inventory", {})
    scope, conflicts = merge_scopes(observed.get("scopes", []))
    scope = getattr(planner, "reviewed_scope", scope)
    path = directory / "requirement-manifest.json"
    inventory_present = path.exists()
    if inventory_present:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        validate_requirement_manifest(manifest, template)
    else:
        manifest = reconciled_inventory(
            template, observed.get("requirements", []), [*observed.get("issues", []), *conflicts]
        )
    inventory_complete = inventory_present and not any(
        issue.get("category") == "inventory_page_unresolved" for issue in manifest["issues"]
    )
    plan = {
        "version": 1,
        "template_sha256": template["sha256"],
        "scope": scope,
        "tasks": [],
        "cells": [],
        "requirement_manifest": manifest,
        "issues": [*manifest["issues"], {"category": "interpretation_unresolved", "reason": reason}],
    }
    requirements = defaultdict(list)
    for req in manifest["requirements"]:
        requirements[req["sheet"], req["target"]].append(req)
    original = all_cells(template)
    unknown = uncertain_output_cells(template, manifest["issues"]) if inventory_complete else set(original)
    claimed = defaultdict(set)
    candidates, cells_by_owner = {}, defaultdict(list)
    # These are accepted, normalized fragments accumulated during this exact
    # invocation (including validated checkpoint replays), never raw proposals.
    for fragment in getattr(planner, "reviewed_fragments", []):
        plan["issues"].extend(i for i in fragment["issues"] if i not in plan["issues"])
        for task in fragment["tasks"]:
            key = task["sheet"], task["target"]
            if key in requirements and all(
                task_satisfies_requirement(task, req) for req in requirements[key]
            ):
                candidates[task["id"]] = task
        for cell in fragment["cells"]:
            owner = cell.get("task_id")
            if owner and cell["kind"] in {"output", "formula", "observation", "unresolved"}:
                key = cell["sheet"], cell["cell"]
                claimed[key].add(owner)
                cells_by_owner[owner].append(cell)
    bad = set()
    for key, owners in claimed.items():
        reserved = key[0] + "!" + key[1]
        if len(owners) > 1 or key in requirements and owners != {reserved}:
            bad.update(owners)
        for owner in owners:
            if original.get(key, {}).get("formula") and (
                owner != reserved or candidates.get(owner, {}).get("kind") != "expression"
            ):
                bad.add(owner)
    retained = {}
    for owner, task in candidates.items():
        if owner in bad:
            continue
        target = (task["sheet"], task["target"])
        if any((c["sheet"], c["cell"]) == target for c in cells_by_owner[owner]):
            retained[target] = owner

    def assemble():
        classes = {}
        tasks = []
        for key, reqs in requirements.items():
            owner = retained.get(key)
            if owner:
                tasks.append(copy.deepcopy(candidates[owner]))
                for cell in cells_by_owner[owner]:
                    classes[cell["sheet"], cell["cell"]] = copy.deepcopy(cell)
            else:
                missing = unresolved_targets(reqs, reason)
                tasks.extend(missing["tasks"])
                classes[key] = missing["cells"][0]
        # Reviewed non-anchor output cells still need stale-value clearing
        # when their task or its overlapping owners could not be retained.
        for key, owners in claimed.items():
            if key not in classes and any(owner in candidates for owner in owners):
                classes[key] = {"sheet": key[0], "cell": key[1], "kind": "unresolved", "reason": reason}
        for key, cell in original.items():
            if key not in classes:
                if key not in unknown:
                    kind = "static" if cell.get("value") not in (None, "") else "blank"
                    classes[key] = {
                        "sheet": key[0],
                        "cell": key[1],
                        "kind": kind,
                        "reason": "Preserved outside independently identified output targets.",
                    }
                else:
                    classes[key] = {
                        "sheet": key[0],
                        "cell": key[1],
                        "kind": "unresolved",
                        "reason": reason,
                        "classification_unknown": True,
                    }
        return {**plan, "tasks": tasks, "cells": list(classes.values())}

    recovered = assemble()
    try:
        validate_requirement_mapping(recovered, manifest, template)
        structural_plan_check(recovered, template, inventory)
        return recovered
    except PlanError:
        pass
    # Numeric literals and bindings are rechecked with all unresolved/owned
    # cells present. Failing one owner cannot erase other reviewed tasks.
    policy = build_cell_input_policy(recovered, template)
    for task in recovered["tasks"]:
        if task["kind"] == "unresolved":
            continue
        try:
            structural_plan_check(
                {**recovered, "tasks": [task], "cells": []},
                template,
                inventory,
                require_coverage=False,
                cell_policy=policy,
            )
        except (PlanError, KeyError, TypeError, ValueError):
            retained.pop((task["sheet"], task["target"]), None)
    recovered = assemble()
    validate_requirement_mapping(recovered, manifest, template)
    structural_plan_check(recovered, template, inventory)
    return recovered
