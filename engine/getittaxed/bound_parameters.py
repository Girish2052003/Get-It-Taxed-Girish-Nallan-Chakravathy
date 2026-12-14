"""Re-establish each referenced threshold and its selection stage from the workbook.

A numeric citation is not a pool of interchangeable allowed constants. The
original field, comparator, Boolean structure, scope and exact referenced cell
must survive the proposed executable plan.
"""
from collections import Counter
import copy
from decimal import Decimal
import re

from .contracts import PlanError, canonical
from .relation_schema import relation_specs, source_labels

_REFERENCE = re.compile(r"(?:\b(?:named cell|defined name|named range|value in cell|value at|cell)\s+)", re.I)


def cites_reference(task):
    return any(_REFERENCE.search(ref.get("text", "")) for ref in task.get("requirement_refs", []))


def _has_reference(node):
    if isinstance(node, dict):
        return "value_cell" in node or any(_has_reference(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_reference(v) for v in node)
    return False


def _signature(node):
    if node is None:
        return None
    if isinstance(node, list):
        return tuple(_signature(v) for v in node)
    if "field" not in node:
        return tuple((key, _signature(value)) for key, value in sorted(node.items()))
    mode = node.get("value_type", "decimal" if node.get("op") in {"gt", "ge", "lt", "le"} else "exact")
    # Compiler lowers explicitly declared percentage-point comparisons to
    # raw decimal comparisons. Percent literals remain typed percentages.
    if mode in {"number", "percent_points"}:
        mode = "decimal"
    def value(v):
        if mode == "decimal" and v is not None:
            return Decimal(str(v))
        if mode == "percentage" and v is not None:
            from .percentages import percentage_literal
            return percentage_literal(v)
        return canonical(v)
    raw = node.get("value")
    return (node["field"], node.get("op"), mode,
            tuple(value(v) for v in raw) if node.get("op") == "in" else value(raw),
            node.get("value_field"), canonical(node.get("field_offset")))


def _selection(holder, filters="filters", tree="where"):
    return Counter(_signature(item) for item in holder.get(filters, [])), _signature(holder.get(tree))


def _rename(node, mapping):
    if isinstance(node, list):
        return [_rename(item, mapping) for item in node]
    if not isinstance(node, dict):
        return node
    if "field" in node:
        result = dict(node)
        for key in ("field", "value_field"):
            if key in result:
                result[key] = mapping.get(result[key], result[key])
        return result
    return {key: _rename(value, mapping) for key, value in node.items()}


def _source_candidate(node, population, inventory):
    if node.get("type") != "project":
        return False
    children = list(relation_specs(node.get("input")))
    leaves = [n for n in children if n.get("type") == "source"]
    if not leaves or any(n.get("type") not in {"source", "union", "project"} for n in children):
        return False
    if inventory is None:
        return True
    from .deterministic.language import normalized
    tables = {t["id"]: t for t in inventory.get("tables", [])}
    for leaf in leaves:
        table = tables.get(leaf["table_id"])
        if table is None or not any(normalized(label) == normalized(population)
                                   for kind in ("native_name", "sheet", "header", "preamble")
                                   for label in source_labels(table, kind) if isinstance(label, str)):
            return False
    return True


def verify_bound_parameters(task, template, inventory, scope, policy):
    from .deterministic.compiler import _bound_filter_cells, _selection_leaves, _schema_fields, _plain_operand
    from .deterministic.template_semantics import discover
    from .execution import static_input_allowed
    from .deterministic.language import field_key, expression
    from .contracts import fingerprint

    if template is None:
        raise PlanError("A referenced numeric threshold needs its complete current workbook snapshot.")
    discovery = discover(template)
    intent = copy.deepcopy(discovery.intents.get((task["sheet"], task["target"]), {}))
    if not intent or "error" in intent:
        # Other kinds of textual references are handled by their own
        # contracts; never accept an explicitly claimed parameter metadata
        # when the actual instruction cannot establish it.
        if task.get("deterministic", {}).get("filter_parameters"):
            raise PlanError("The cited threshold is absent from the current instruction.")
        return
    original = copy.deepcopy(intent)
    if not _has_reference([original.get("filters"), original.get("where"), original.get("having"),
                           original.get("having_where"), original.get("source_selections")]):
        return
    refs = task.get("requirement_refs", [])
    resolved = _bound_filter_cells(intent, {"sheet": task["sheet"], "refs": refs}, template)
    if any(ref not in refs for ref in resolved["refs"]):
        raise PlanError("The parameter is not cited at its exact current workbook cell.")
    for item in intent.get("filter_parameters", []):
        if not static_input_allowed(item["sheet"], item["cell"], policy):
            raise PlanError("A referenced threshold is a required output, not an authorized static input.")
    op = task["operation"]
    nodes = list(relation_specs(op.get("relation")))
    # Compound filter fields are lowered by the compiler to named projection
    # columns. Reconstruct the name from the actual current expression and
    # require the matching calculation, not merely a matching generated name.
    schema = _schema_fields(inventory or {"tables": []}, intent, None)
    if inventory is None:
        # Final publication has the frozen plan but not the source catalogue.
        schema = set(schema) | {name for node in nodes if node.get("type") == "source"
                                for name in node.get("fields", {})}
    definitions = set(intent.get("definitions", {}))
    for leaf in _selection_leaves(intent):
        field = leaf["field"]
        if field in definitions or field_key(field) in {field_key(name) for name in schema} or _plain_operand(field, schema):
            continue
        computed = expression(field, schema | definitions)
        label = "selection_" + fingerprint(computed)[:12]
        # A matching projection elsewhere in the plan is insufficient if
        # another stage overwrites its output or discards original operands.
        producers = [column for node in nodes if node.get("type") == "project"
                     for column in node.get("columns", [])
                     if column.get("heading") == label and "expression" in column]
        if (len(producers) != 1 or producers[0].get("expression") != computed
                or producers[0].get("value_type") != "decimal"
                or any(label in node.get("fields", {}) for node in nodes if node.get("type") == "source")
                or any(column.get("field") != label for node in nodes if node.get("type") == "project"
                       for column in node.get("columns", [])
                       if column.get("heading") == label and "expression" not in column)):
            raise PlanError("A referenced compound threshold differs from its original calculated operand.")
        leaf["field"] = label

    def verify_slot(before, after, actual, filters="filters", tree="where", actual_filters=None, actual_tree=None):
        if not _has_reference([before.get(filters), before.get(tree)]):
            return
        if _selection(after, filters, tree) != _selection(actual, actual_filters or filters, actual_tree or tree):
            raise PlanError("The current referenced threshold, comparator or Boolean selection differs from the executable plan.")

    if original.get("group_by") and op.get("type") == "table":
        if _has_reference([original.get("filters"), original.get("where")]):
            groups = [n for n in nodes if n.get("type") == "group" and n.get("group_by") == original["group_by"]]
            if len(groups) != 1:
                raise PlanError("The original referenced row threshold has no unique grouped input stage.")
            verify_slot(original, intent, groups[0])
        verify_slot(original, intent, op, "having", "having_where", "filters", "where")
    else:
        verify_slot(original, intent, op)
        verify_slot(original, intent, op, "having", "having_where")

    for population, before in original.get("source_selections", {}).items():
        if not _has_reference(before):
            continue
        after = intent["source_selections"][population]
        candidates = [n for n in nodes if _source_candidate(n, population, inventory)]
        accepted = []
        for candidate in candidates:
            # A right-side join collision may rename a logical source
            # column; the compiler's explicit joinN prefix is retained.
            fields = {col["heading"] for col in candidate.get("columns", [])}
            expected_fields = {leaf["field"] for leaf in _selection_leaves(after)}
            mapping = {}
            for field in expected_fields:
                if field not in fields:
                    matches = [f for f in fields if re.fullmatch(r"join[1-9][0-9]*\." + re.escape(field), f)]
                    if len(matches) == 1:
                        mapping[field] = matches[0]
            adjusted = {key: _rename(value, mapping) for key, value in after.items()}
            if _selection(adjusted) == _selection(candidate):
                accepted.append(candidate)
        if len(accepted) != 1:
            raise PlanError("The referenced source-local threshold is absent, changed or applied to a different source stage.")

    return {item["value"] for item in intent.get("filter_parameters", []) if item.get("value_type") == "date"}
