"""Declared output ordering with independent comparator reconstruction."""

from functools import cmp_to_key
import re
from .contracts import require, named


def headings(op):
    if op.get("type") == "table":
        return [column["heading"] for column in op.get("columns", [])]
    if op.get("group_by"):
        return [*op["group_by"], *([m["heading"] for m in op["measures"]] if "measures" in op
                                  else [op.get("heading", op.get("aggregate"))])]
    return []


def validate_order(op):
    order = op.get("order_by", [])
    names = headings(op)
    require(isinstance(order, list) and len(order) <= 64, "Output ordering requires a bounded list")
    if "ranking" in op:
        rule = op["ranking"]
        require(isinstance(rule, dict) and set(rule) == {"count", "include_ties"}
                and type(rule["count"]) is int and rule["count"] > 0
                and type(rule["include_ties"]) is bool and len(order) == 1
                and isinstance(order[0], dict) and order[0].get("value_type") == "decimal",
                "A ranked table needs a positive row count, tie policy and one numeric ordering key")
    if not order:
        return []
    require(names and len(names) == len(set(names)), "Ordered output needs unambiguous projected headings")
    used = set()
    for spec in order:
        require(isinstance(spec, dict) and set(spec) <= {"field", "direction", "value_type"}
                and named(spec.get("field")) and spec["field"] in names
                and spec.get("direction", "asc") in {"asc", "desc"}
                and spec.get("value_type", "exact") in {"exact", "text", "decimal", "date"},
                "Order only declared output headings using an explicit supported type")
        require(spec["field"] not in used, "An output ordering key cannot be repeated")
        used.add(spec["field"])
    return order


def verify_ranking(op, texts):
    """Reconstruct any requested numeric rank cut directly from cited text."""
    desired = set()
    for text in texts:
        for clause in re.split(r"[;\n]", text):
            match = re.fullmatch(
                r"\s*(top|bottom)\s+([1-9][0-9]*)\s+by\s+(.+?)\s+(including|excluding)\s+ties"
                r"(?:\s+(?:(?:starting|beginning)\s+)?(?:in|into|at)\s+(?:cell\s+)?"
                r"(?:(?:'[^']+'|[\w .-]+)!)?\$?[a-z]{1,3}\$?[1-9][0-9]{0,6})?\s*\.?\s*", clause, re.I)
            if match:
                desired.add((match[1].casefold(), int(match[2]), match[3].strip("[] ").casefold(), match[4].casefold()))
    if "ranking" not in op:
        return not desired
    order, = validate_order(op)
    rule = op["ranking"]
    return desired == {("top" if order.get("direction") == "desc" else "bottom", rule["count"],
                        order["field"].casefold(), "including" if rule["include_ties"] else "excluding")}


def sorted_typed_rows(rows, op, *, independent=False):
    """Keep headings and units attached; ties retain the original evidence order."""
    from .execution import coerce, need
    order = validate_order(op)
    if not order or not rows:
        return rows
    first = int(op.get("include_headers", True))
    body = list(rows[first:])
    positions = {name: index for index, name in enumerate(headings(op))}
    def key(row, spec):
        value = row[positions[spec["field"]]][0]
        need(value is not None, "missing", "Output ordering has an unavailable key value")
        return coerce(value, spec.get("value_type", "exact"), op.get("date_format"))
    if independent:
        def compare(left, right):
            for spec in order:
                a, b = key(left, spec), key(right, spec)
                if a == b:
                    continue
                result = -1 if a < b else 1
                return result if spec.get("direction", "asc") == "asc" else -result
            return 0
        body = sorted(body, key=cmp_to_key(compare))
    else:
        for spec in reversed(order):
            body.sort(key=lambda row, spec=spec: key(row, spec), reverse=spec.get("direction", "asc") == "desc")
    if rule := op.get("ranking"):
        size = rule["count"]
        if len(body) > size:
            if rule["include_ties"]:
                cutoff = key(body[size-1], order[0])
                if independent:
                    # Check all keys against the boundary, independently of
                    # where the producer stopped scanning equal neighbours.
                    size = sum(key(row, order[0]) >= cutoff for row in body) if order[0].get("direction") == "desc" else sum(
                        key(row, order[0]) <= cutoff for row in body)
                else:
                    while size < len(body) and key(body[size], order[0]) == cutoff:
                        size += 1
            body = body[:size]
    return [*rows[:first], *body]


def sorted_matrices(values, types, units, op):
    rows = [[tuple(item) for item in zip(v, t, u)] for v, t, u in zip(values, types, units)]
    ordered = sorted_typed_rows(rows, op)
    return ([[cell[0] for cell in row] for row in ordered],
            [[cell[1] for cell in row] for row in ordered],
            [[cell[2] for cell in row] for row in ordered])
