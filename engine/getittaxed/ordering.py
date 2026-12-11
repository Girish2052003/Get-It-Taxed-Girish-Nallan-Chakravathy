"""Declared output ordering with independent comparator reconstruction."""

from functools import cmp_to_key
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
    return [*rows[:first], *body]


def sorted_matrices(values, types, units, op):
    rows = [[tuple(item) for item in zip(v, t, u)] for v, t, u in zip(values, types, units)]
    ordered = sorted_typed_rows(rows, op)
    return ([[cell[0] for cell in row] for row in ordered],
            [[cell[1] for cell in row] for row in ordered],
            [[cell[2] for cell in row] for row in ordered])
