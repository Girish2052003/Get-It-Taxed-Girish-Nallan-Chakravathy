"""Bounded Boolean selection contracts; leaves use the existing typed filter."""

from .contracts import require, named


def valid_filter_leaf(node):
    if not isinstance(node, dict) or set(node) - {"field", "op", "value", "value_field", "value_type", "field_offset"} or not named(node.get("field")):
        return False
    if node.get("op") in {"is_blank", "is_not_blank"}:
        return set(node) == {"field", "op"}
    if "field_offset" in node:
        offset = node["field_offset"]
        if (node.get("value_type") != "date" or "value_field" in node
                or node.get("op") not in {"eq", "ne", "gt", "ge", "lt", "le"}
                or not isinstance(offset, dict) or set(offset) not in ({"months", "month_end"}, {"days"})):
            return False
        key = "months" if "months" in offset else "days"
        value = offset[key]
        if type(value) is not int or not 0 <= value <= (120000 if key == "months" else 3650000):
            return False
        if key == "months" and offset["month_end"] not in {"clamp", "preserve"}:
            return False
    if "value_field" in node:
        return ("value" not in node and named(node["value_field"])
                and node.get("op") in {"eq", "ne", "gt", "ge", "lt", "le"}
                and node.get("value_type") in {"exact", "text", "decimal", "date"})
    return (node.get("op") in {"eq", "ne", "gt", "ge", "lt", "le", "in", "contains"}
            and "value" in node
            and node.get("value_type", "exact") in {"exact", "text", "decimal", "number", "date", "percentage"})


def filter_fields(leaf):
    """Both operands are current source fields, never an ungrounded constant."""
    return {leaf["field"], *([leaf["value_field"]] if "value_field" in leaf else [])}


def filter_leaves(tree):
    count = 0
    def walk(node, depth):
        nonlocal count
        count += 1
        require(count <= 512 and depth <= 32, "Boolean selection exceeds its bounded node or depth budget")
        require(isinstance(node, dict), "A Boolean selection must contain objects")
        gates = set(node) & {"all", "any", "not"}
        if gates:
            require(len(gates) == 1 and len(node) == 1, "A Boolean node must contain exactly one gate")
            gate = next(iter(gates))
            children = [node[gate]] if gate == "not" else node[gate]
            require(isinstance(children, list) and 1 <= len(children) <= 128,
                    "Boolean all/any gates require a nonempty bounded list")
            for child in children:
                yield from walk(child, depth + 1)
        else:
            require(valid_filter_leaf(node), "Invalid Boolean selection leaf")
            yield node
    yield from walk(tree, 0)


def entails(tree, test):
    """Whether every admitted record must satisfy an independently required leaf.

    Finding a matching threshold somewhere under OR is insufficient. We only
    establish simple structural entailment and otherwise decline the mapping.
    """
    list(filter_leaves(tree))
    def visit(node):
        if "all" in node:
            return any(visit(child) for child in node["all"])
        if "any" in node:
            return all(visit(child) for child in node["any"])
        if "not" in node:
            return False
        return test(node)
    return visit(tree)
