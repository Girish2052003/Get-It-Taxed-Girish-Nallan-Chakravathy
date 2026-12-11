"""Finite aggregation and projection stages with independently rebuilt receipts.

Source rows remain physical provenance. A stage changes their logical values;
it never manufactures source records, hides a missing operand or executes code.
"""

from collections import defaultdict
from decimal import Decimal
from itertools import groupby

from . import execution as ev, expressions, percentages
from .contracts import canonical
from .relation_schema import demand


def _wire(value, kind="exact"):
    if value is None:
        return None
    if kind == "decimal" or isinstance(value, Decimal):
        text = ev.decimal_string(ev.number(value))
        return text.rstrip("0").rstrip(".") if "." in text else text
    if kind == "date":
        return ev.date_value(value).isoformat()
    if kind == "text":
        return str(value)
    return value


def _records(rows):
    # Joins have compound provenance without a scalar source row number.
    # Selection and failures retain the entire ordered physical identity list.
    return [{**row, "row": row["refs"]} for row in rows]


def _group_selection(rows, spec, scope, independent):
    records = _records(rows)
    clauses = ev.predicates(spec, {}, independent=independent, bound_scope=scope)
    selector = ev.reconstruct_selection if independent else ev.choose
    selected, excluded = selector(records, clauses, spec)
    demand(len(selected) + sum(map(len, excluded.values())) == len(records),
           "input_integrity", "Group selection does not reconcile its whole input population")
    positions = {id(record): position for position, record in enumerate(records)}
    return [(positions[id(record)], record) for record in selected], excluded


def _measure(records, measure, rounding, independent):
    if measure["aggregate"] != "single":
        reduce = ev.independently_total if independent else ev.aggregate
        return reduce(records, {**measure, "rounding": rounding})
    values = [_wire(ev.require_value(row, measure["field"]), measure.get("value_type", "exact"))
              for row in records]
    keys = [canonical(value) for value in values]
    if independent:
        ordered = sorted(keys)
        consistent = all(a == b for a, b in zip(ordered, ordered[1:]))
    else:
        consistent = len(set(keys)) == 1
    demand(bool(values) and consistent, "contradictory",
           "A single-value reduction has conflicting observed values")
    return values[0]


def _consistent_field_unit(records, field):
    units = {row.get("units", {}).get(field) for row in records}
    demand(len(units) <= 1, "contradictory", "Grouped operands have conflicting or partly unknown percentage units")
    return next(iter(units), None)


def _group_record(records, values, spec):
    refs = [ref for row in records for ref in row["refs"]]
    units = {}
    for field in spec["group_by"]:
        unit = _consistent_field_unit(records, field)
        if unit is not None:
            units[field] = unit
    for measure in spec["measures"]:
        if "field" in measure:
            unit = _consistent_field_unit(records, measure["field"])
            if unit is not None:
                ev.number(values[measure["heading"]])
                units[measure["heading"]] = unit
    return {"row": refs, "refs": refs, "values": values,
            "units": units, "evidence": {"unavailable_fields": {}}}


def _group_receipt(spec, rows, selected, excluded, groups, output):
    return {"type": "group", "group_by": spec["group_by"], "measures": spec["measures"],
            "rounding": spec.get("rounding"), "input_count": len(rows),
            "selected_count": len(selected), "input_rows": [row["refs"] for row in rows],
            "selected_positions": [position for position, _ in selected],
            "excluded_rows": excluded, "groups": groups,
            "output_rows": [row["refs"] for row in output], "output_count": len(output),
            "units": [row.get("units", {}) for row in output]}


def group_rows(rows, spec, scope, limit):
    selected, excluded = _group_selection(rows, spec, scope, False)
    partitions = defaultdict(list)
    for position, row in selected:
        key = [ev.require_value(row, field) for field in spec["group_by"]]
        partitions[canonical(key)].append((position, row, key))
        demand(len(partitions) <= limit, "resource_limit", "Grouped result exceeds the configured row limit")
    output, groups = [], []
    for members in partitions.values():
        key = members[0][2]
        records = [row for _, row, _ in members]
        values = {**dict(zip(spec["group_by"], key)),
                  **{m["heading"]: _measure(records, m, spec.get("rounding"), False)
                     for m in spec["measures"]}}
        output.append(_group_record(records, values, spec))
        groups.append({"key": key, "input_positions": [pos for pos, _, _ in members], "values": values})
    return output, _group_receipt(spec, rows, selected, excluded, groups, output)


def reconstruct_groups(rows, spec, scope, limit):
    """Sort exact key tokens, rebuild partitions, then restore first-source order."""
    selected, excluded = _group_selection(rows, spec, scope, True)
    indexed = []
    for position, record in selected:
        values = tuple(ev.require_value(record, field) for field in spec["group_by"])
        indexed.append((canonical(list(values)), position, record, values))
    indexed.sort(key=lambda member: (member[0], member[1]))
    partitions = []
    for _, members in groupby(indexed, key=lambda member: member[0]):
        partition = list(members)
        partitions.append(partition)
        demand(len(partitions) <= limit, "resource_limit", "Verified group population exceeds the row limit")
    partitions.sort(key=lambda partition: partition[0][1])
    output, groups = [], []
    for members in partitions:
        key = list(members[0][3])
        records = [member[2] for member in members]
        values = dict(zip(spec["group_by"], key))
        for measure in spec["measures"]:
            values[measure["heading"]] = _measure(records, measure, spec.get("rounding"), True)
        output.append(_group_record(records, values, spec))
        groups.append({"key": key, "input_positions": [m[1] for m in members], "values": values})
    return output, _group_receipt(spec, rows, selected, excluded, groups, output)


def _project_value(row, column, constants, rounding, independent):
    if "field" in column:
        value = ev.projected_field(row, column)
    else:
        info = expressions.inspect_expression(column["expression"])
        # A nullable outer join value or an unavailable formula is not a numeric
        # default. Every referenced source operand must be observed before math.
        values = {name: ev.require_value(row, name) for name in info["variables"] if name not in constants}
        evaluator = expressions.evaluate_independent if independent else expressions.evaluate
        value = evaluator(column["expression"], {**values, **constants}, rounding=rounding)
        if isinstance(value, Decimal) and "value_type" not in column:
            return ev.decimal_string(value)
    return _wire(value, column.get("value_type", "exact"))


def _project_record(original, values, columns):
    nulls = [col["heading"] for col in columns
             if "field" in col and col["field"] in original.get("outer_nulls", [])]
    units = {}
    for col in columns:
        inferred = (original.get("units", {}).get(col["field"]) if "field" in col else
                    percentages.infer_expression_unit(col["expression"], original.get("units", {})))
        unit = percentages.checked_unit(col.get("unit"), inferred)
        if unit is not None:
            if values[col["heading"]] is not None:
                ev.number(values[col["heading"]])
            units[col["heading"]] = unit
    return {"row": original["refs"], "refs": original["refs"], "values": values, "units": units,
            "outer_nulls": nulls, "evidence": {"unavailable_fields": {}}}


def _project_receipt(spec, rows, output, selected=None, excluded=None):
    receipt = {"type": "project", "columns": spec["columns"], "rounding": spec.get("rounding"),
            "input_count": len(rows), "input_rows": [row["refs"] for row in rows],
            "output_count": len(output), "output_rows": [row["refs"] for row in output],
            "values": [row["values"] for row in output], "units": [row.get("units", {}) for row in output]}
    if any(key in spec for key in ("filters", "where", "deduplicate", "deduplicate_by")):
        receipt.update(selected_positions=[position for position, _ in selected], excluded_rows=excluded)
    return receipt


def project_rows(rows, spec, constants, limit, *, scope=None):
    demand(len(rows) <= limit, "resource_limit", "Projected result exceeds the configured row limit")
    output = []
    selected, excluded = _group_selection(rows, spec, scope or {}, False)
    for _, row in selected:
        values = {col["heading"]: _project_value(row, col, constants, spec.get("rounding"), False)
                  for col in spec["columns"]}
        output.append(_project_record(row, values, spec["columns"]))
    return output, _project_receipt(spec, rows, output, selected, excluded)


def reconstruct_projection(rows, spec, constants, limit, *, scope=None):
    """Rebuild each output column using the independent arithmetic evaluator."""
    demand(len(rows) <= limit, "resource_limit", "Verified projection exceeds the configured row limit")
    selected, excluded = _group_selection(rows, spec, scope or {}, True)
    records = [row for _, row in selected]
    columns = {}
    for col in spec["columns"]:
        columns[col["heading"]] = [_project_value(row, col, constants, spec.get("rounding"), True)
                                   for row in records]
    output = []
    for position, row in enumerate(records):
        values = {heading: column[position] for heading, column in columns.items()}
        output.append(_project_record(row, values, spec["columns"]))
    return output, _project_receipt(spec, rows, output, selected, excluded)
