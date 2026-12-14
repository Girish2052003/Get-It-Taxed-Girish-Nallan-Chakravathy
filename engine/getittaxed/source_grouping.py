"""Verify declared source-local grain, selection and join topology from workbook citations."""
from collections import Counter
import re

from .contracts import PlanError, canonical
from .deterministic.language import normalized, parse_instruction, source_group_declaration, split_outside
from .relation_schema import relation_specs, source_labels


def cites_source_summary(task):
    return any(re.search(r"(?:^|[;\n])\s*summarize\s+source\b", ref.get("text", ""), re.I)
               for ref in task.get("requirement_refs", []))


_MODIFIER = re.compile(r"^(?:(?:where|filter)\s+for\s+|(?:deduplicate|remove duplicates)\s+for\s+|"
                       r"(?:(?:inner|left|right|full|semi|anti)\s+)?join\s+|unit of\s+|"
                       r".+?\s+(?:unit\s*:?|is(?: stored as)?(?: a)?|:)\s+(?:fraction|percent(?:age)?[ _-]points?)$)", re.I)


def _selection(node):
    return {key: node[key] for key in ("filters", "where", "deduplicate_by", "deduplicate")
            if node.get(key)}


def verify_source_summaries(task, cells, inventory=None, *, template=None, scope=None):
    """Check the cited grain and mandatory input selection, not just arithmetic.

    Production and the independent checker still rebuild each complete
    population. This gate prevents an altered plan from dropping a cutoff,
    inserting hidden exclusions or changing a join while citing the same rule.
    """
    from .deterministic.template_semantics import directed_caption, discover
    from .deterministic.compiler import _bound_filter_cells
    expected, modifiers = {}, []
    refs = task.get("requirement_refs", [])
    for ref in refs:
        text = ref.get("text", "")
        if not re.search(r"\bsummarize\s+source\b|\b(?:where|filter|deduplicate|remove duplicates)\s+for\b|\bjoin\b|\bfraction\b|\bpercentage points?\b",
                         text, re.I):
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
            elif _MODIFIER.match(clause) and clause not in modifiers:
                modifiers.append(clause)
    if not expected:
        raise PlanError("A cited source summary has no complete executable declaration.")
    if scope is None:
        scope = discover(template).scope if template is not None else {}
    parsed = parse_instruction("; ".join(["Count rows", *modifiers]), scope=scope)
    if template is not None:
        resolved = _bound_filter_cells(parsed, {"sheet": task["sheet"], "refs": refs}, template)
        if any(ref not in refs for ref in resolved["refs"]):
            raise PlanError("A source summary cutoff lacks its exact current workbook-cell citation.")
    else:
        from .deterministic.compiler import _selection_leaves
        if any("value_cell" in leaf for selection in parsed["source_selections"].values()
               for leaf in _selection_leaves(selection)):
            raise PlanError("Referenced source summary thresholds require the current workbook snapshot.")
    selections = {}
    for population, selection in parsed["source_selections"].items():
        name = normalized(population)
        if name in selections:
            raise PlanError("Multiple source selection declarations address the same input.")
        selections[name] = _selection(selection)

    root = task["operation"].get("relation")
    tables = {t["id"]: t for t in (inventory or {}).get("tables", [])}

    def labels(table_id):
        table = tables.get(table_id)
        if not table:
            return set()
        return {normalized(value) for kind in ("native_name", "sheet", "header", "preamble")
                for value in source_labels(table, kind) if isinstance(value, str)}

    def table_ids(node):
        return [child["table_id"] for child in relation_specs(node) if child.get("type") == "source"]

    # The finite compiler's ordinary joins are left-deep. The declared
    # sequence, key types, cardinalities and join modes must all survive.
    actual_joins = []
    def joins(node):
        if not isinstance(node, dict):
            return
        kind = node.get("type")
        if kind == "join":
            joins(node.get("left"))
            joins(node.get("right"))
            actual_joins.append(node)
        elif kind in {"group", "project"}:
            joins(node.get("input"))
        elif kind == "union":
            for child in node.get("inputs", []):
                joins(child)
    joins(root)
    if not parsed["joins"] or len(actual_joins) != len(parsed["joins"]):
        raise PlanError("The required source summaries must precede every declared join.")
    for ordinal, (actual, declared) in enumerate(zip(actual_joins, parsed["joins"]), 1):
        keys = actual.get("on", [])
        wanted = declared["on"]
        if (actual.get("how") != declared["how"] or actual.get("cardinality") != declared["cardinality"]
                or len(keys) != len(wanted) or actual.get("as_of") or declared.get("as_of")):
            raise PlanError("A pre-join reconciliation changed its declared join mode or cardinality.")
        for given, required in zip(keys, wanted):
            if (given.get("left") != required["left"] or given.get("type") != required["type"]
                    or given.get("right") not in {required["right"], f"join{ordinal}." + required["right"]}):
                raise PlanError("A pre-join reconciliation changed its declared join keys.")
        if inventory is not None and not all(normalized(declared["source"]) in labels(i) for i in table_ids(actual["right"])):
            raise PlanError("A pre-join reconciliation joined a different physical source population.")

    matches = Counter()
    def check_input(node, title, ids):
        local = []
        for child in relation_specs(node):
            if child.get("type") != "project":
                continue
            if any(set(col) - {"heading", "field"} or col.get("heading") != col.get("field")
                   for col in child.get("columns", [])):
                raise PlanError("An undeclared transformation precedes the source summary.")
            rule = _selection(child)
            if rule:
                local.append(rule)
        wanted = [rule for name, rule in selections.items()
                  if rule and (name == title or inventory is not None and all(name in labels(i) for i in ids))]
        if sorted(map(canonical, local)) != sorted(map(canonical, wanted)):
            raise PlanError("The pre-join source cutoff or duplicate policy differs from its declared input selection.")

    def walk(node, protected=frozenset()):
        if not isinstance(node, dict):
            return
        kind = node.get("type")
        if kind == "group":
            children = list(relation_specs(node.get("input")))
            ids = table_ids(node.get("input"))
            if ids and all(child.get("type") in {"source", "union", "project"} for child in children):
                for title, spec in expected.items():
                    if (node.get("group_by") == spec["group_by"] and node.get("measures") == spec["measures"]
                            and set(node) == {"type", "input", "group_by", "measures"}
                            and (inventory is None or all(title in labels(i) for i in ids))):
                        check_input(node["input"], title, ids)
                        matches[title] += 1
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
    if matches != Counter({title: 1 for title in expected}):
        raise PlanError("The pre-join source summary differs from its declared grain or measures.")
