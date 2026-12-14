"""Recognize a separate caption beside an independently grounded operation."""
from __future__ import annotations

from collections import defaultdict
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from ..requirements import structural_requirements, task_satisfies_requirement


def nominal_label(text, material):
    """Only noun-final fragments. An imperative or modifier stays unresolved."""
    match = re.fullmatch(r"([a-z]+(?: +[a-z]+){0,2}) +(list|report|record|review|lookup|check)",
                         text.strip(), re.I | re.ASCII)
    if not match or material.search(match[1]):
        return False
    return not re.search(
        r"\b(?:no|not|never|avoid|do|only|except|unless|without|ignore|omit|skip|if|when|please|"
        r"for|each|and|or|with|by|from|in|to|of|all|where|before|after|over|under|above|below|"
        r"top|bottom|last|first|greater|less|must|shall|needs?|required|result|output|"
        r"new|add|make|generate|create|fill|build|get|give|produce|issue|read|print|update|open|"
        r"delete|send|forward|supply|submit|attach|save|sort|filter|export|compare|confirm|audit|"
        r"mandatory|conditional|optional|prohibited|retain|release|reverse|post|edit|notify|complete|"
        r"copy|use|include|exclude|remove|approve|revise|request|validate|compile|find|append)\b",
        match[1], re.I)


def _pair(ref, rows, spans, original, claims, direct, intents):
    tab, anchor = ref["sheet"], ref["cell"]
    row, col = coordinate_to_tuple(anchor)
    occupied = rows[tab, row]
    end = spans.get((tab, row, col))
    if not end or len(occupied) != 2 or set(occupied) != {col, end+1}:
        return None
    other = occupied[end+1]
    if ((tab, row, end+1) not in spans or other.get("formula") or not other.get("style")
            or other["style"] == original[tab, anchor]["style"]):
        return None
    # The independent syntax inventory and the compiler must both authorize
    # this exact, single operation. A mere adjacent value is never sufficient.
    key = tab, other["address"]
    independent = {(item["target"], item["metric"]) for item in direct[key]}
    if len(independent) != 1:
        return None
    (target, metric), = independent
    dest = tab, target
    reqs = claims[dest]
    intent = intents.get(dest, {})
    if (len(reqs) != 1 or reqs[0]["metric"] != metric or len(reqs[0]["refs"]) != 1
            or reqs[0]["refs"][0].get("cell") != other["address"]
            or intent.get("kind") != "aggregate" or intent.get("aggregate") != metric or intent.get("group_by")):
        return None
    candidate = {"sheet": tab, "target": target, "kind": intent["kind"],
                 "requirement_refs": reqs[0]["refs"], "operation": intent}
    if not all(task_satisfies_requirement(candidate, claim) for claim in direct[key]):
        return None
    target_cell = original.get(dest, {})
    if (not target_cell.get("style") or target_cell.get("value") is not None
            or target_cell.get("formula") or coordinate_to_tuple(target)[0] <= row):
        return None
    return {"role": "section_label", "label": ref, "instruction": reqs[0]["refs"][0],
            "target": target, "metric": metric,
            "bands": [f"{anchor}:{get_column_letter(end)}{row}",
                      f"{other['address']}:{get_column_letter(spans[tab, row, end+1])}{row}"]}


def resolve_labels(template, candidates, original, scope, requirements, intents, issues):
    """Classify only after all competing requirements have been considered."""
    rows, spans = defaultdict(dict), {}
    direct, claims = defaultdict(list), defaultdict(list)
    for sheet in template["sheets"]:
        title = sheet["name"]
        for span in sheet.get("merged_ranges", []):
            left, top, right, bottom = range_boundaries(span)
            if top == bottom and left < right:
                spans[title, top, left] = right
        for cell in sheet.get("cells", []):
            if cell.get("value") is not None or cell.get("formula"):
                row, col = coordinate_to_tuple(cell["address"])
                rows[title, row][col] = cell
    for requirement in structural_requirements(template):
        for citation in requirement["refs"]:
            if "cell" in citation:
                direct[citation["sheet"], citation["cell"]].append(requirement)
    for requirement in requirements:
        claims[requirement["sheet"], requirement["target"]].append(requirement)
    for ref, issue in candidates:
        result = _pair(ref, rows, spans, original, claims, direct, intents)
        if result is None:
            issues.append(issue)
        else:
            scope["metadata"].setdefault("report_context", []).append(result)
