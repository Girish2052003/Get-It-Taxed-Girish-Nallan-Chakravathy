"""Verify explicit pre-join grain against actual cited source populations."""
import re

from .contracts import PlanError
from .deterministic.language import normalized, source_group_declaration, split_outside
from .relation_schema import relation_specs, source_labels


def cites_source_summary(task):
    return any(re.search(r"(?:^|[;\n])\s*summarize\s+source\b", ref.get("text", ""), re.I)
               for ref in task.get("requirement_refs", []))


def verify_source_summaries(task, cells, inventory=None):
    """Reconstruct the required stage shape from original workbook clauses.

    The arithmetic verifier independently recomputes all stage populations.
    This gate additionally prevents dropping the requested source reduction
    or substituting a different grain/measure while retaining its citation.
    """
    from .deterministic.template_semantics import directed_caption
    expected = {}
    for ref in task.get("requirement_refs", []):
        text = ref.get("text", "")
        if not re.search(r"(?:^|[;\n])\s*summarize\s+source\b", text, re.I):
            continue
        location = ref.get("instruction_id") or str(ref.get("cell", "")).upper()
        original = cells.get((ref.get("sheet"), location), {})
        actual = original.get("formula") or original.get("value")
        if text in original.get("instruction_texts", []):
            actual = text
        if actual is None or str(actual) != text:
            raise PlanError("A source summary citation differs from its current workbook.")
        _, body = directed_caption(text)
        for clause in split_outside(body):
            declaration = source_group_declaration(clause)
            if declaration:
                source, spec = declaration
                key = normalized(source)
                if key in expected and expected[key] != spec:
                    raise PlanError("Conflicting current source summary declarations.")
                expected[key] = spec
    if not expected:
        raise PlanError("A cited source summary has no complete executable declaration.")
    root = task["operation"].get("relation")
    if not any(n.get("type") == "join" for n in relation_specs(root)):
        raise PlanError("The required source summary must precede an explicit join.")
    tables = {t["id"]: t for t in (inventory or {}).get("tables", [])}
    def labels(table_id):
        table = tables.get(table_id)
        if not table:
            return set()
        return {normalized(value) for kind in ("native_name", "sheet", "header", "preamble")
                for value in source_labels(table, kind) if isinstance(value, str)}
    matches = set()
    def walk(node, protected=frozenset()):
        if not isinstance(node, dict):
            return
        kind = node.get("type")
        if kind == "group":
            children = list(relation_specs(node.get("input")))
            ids = [child["table_id"] for child in children if child.get("type") == "source"]
            if ids and all(child.get("type") in {"source", "union", "project"} for child in children):
                for title, spec in expected.items():
                    if (node.get("group_by") == spec["group_by"] and node.get("measures") == spec["measures"]
                            and set(node) == {"type", "input", "group_by", "measures"}
                            and (inventory is None or all(title in labels(i) for i in ids))):
                        matches.add(title)
                        protected = protected | {title}
        if kind == "source" and inventory is not None:
            required = labels(node["table_id"]) & set(expected)
            if not required <= protected:
                raise PlanError("A declared source population bypasses its pre-join summary.")
        elif kind in {"group", "project"}:
            walk(node.get("input"), protected)
        elif kind == "join":
            walk(node.get("left"), protected)
            walk(node.get("right"), protected)
        elif kind == "union":
            for child in node.get("inputs", []):
                walk(child, protected)
    walk(root)
    if matches != set(expected):
        raise PlanError("The pre-join source summary differs from its declared grain or measures.")
