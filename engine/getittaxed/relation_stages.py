"""Finite aggregation and projection stages with independently rebuilt receipts.

Source rows remain physical provenance. A stage changes their logical values;
it never manufactures source records, hides a missing operand or executes code.
"""

from collections import defaultdict
from decimal import Decimal
from itertools import groupby

from . import execution as ev, expressions, percentages
from .contracts import canonical
from .relation_schema import demand, measure_fields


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
    if "expression" in measure:
        from .audit_conversion import expression_guard
        for row in records:
            expression_guard(row, measure["expression"])
        evaluator = expressions.evaluate_independent if independent else expressions.evaluate
        fields = measure_fields(measure)
        # A group rounding policy applies to the aggregate once. Per-row
        # rounding must be an explicit ROUND inside the current expression.
        values = [evaluator(measure["expression"], {field: ev.number(ev.require_value(row, field)) for field in fields})
                  for row in records]
        operands = [{**row, "values": {"expression_operand": value}} for row, value in zip(records, values)]
        reduce = ev.independently_total if independent else ev.aggregate
        return reduce(operands, {"aggregate": measure["aggregate"], "field": "expression_operand", "rounding": rounding})
    if measure["aggregate"] != "single":
        reduce = ev.independently_total if independent else ev.aggregate
        return reduce(records, {**measure, "rounding": rounding})
    values = [_wire(ev.require_value(row, measure["field"]), measure.get("value_type", "exact"))
              for row in records]
    keys = ([canonical(" ".join(value.casefold().split())) for value in values]
            if measure.get("comparison") == "case_whitespace" else [canonical(value) for value in values])
    if independent:
        if measure.get("comparison") == "case_whitespace":
            # Reconstruct whitespace runs independently from split/join.
            import re
            keys = [canonical(re.sub(r"\s+", " ", value.casefold()).strip()) for value in values]
        ordered = sorted(keys)
        consistent = all(a == b for a, b in zip(ordered, ordered[1:]))
    else:
        consistent = len(set(keys)) == 1
    demand(bool(values) and consistent, "contradictory",
           "A single-value reduction has conflicting observed values")
    return values[0]


def _available_measure(records, measure, spec, independent):
    """Withhold only a final measure, never the keys or admitted row population."""
    if spec.get("partial_measure_contract") != 1:
        return _measure(records, measure, spec.get("rounding"), independent), None
    fields, aggregate = measure_fields(measure), measure["aggregate"]
    try:
        for field in sorted(fields):
            _consistent_field_unit(records, field)
            for record in records:
                inherited = record.get("evidence", {}).get("unavailable_fields", {}).get(field, {})
                if inherited.get("partial_measure_contract"):
                    ev.require_value(record, field)
                value = (ev.observed_nullable(record, field) if aggregate in {"count_nonblank", "count_distinct"}
                         else ev.require_value(record, field))
                if aggregate not in {"count_nonblank", "count_distinct", "single"}:
                    ev.number(value)
                elif aggregate == "single":
                    _wire(value, measure.get("value_type", "exact"))
    except (ev.EvidenceError, ValueError) as error:
        category = getattr(error, "category", None)
        if getattr(error, "inherited_partial_measure", False) or category not in {"missing", "ambiguous", "unsupported", "contradictory"}:
            raise
        return None, {"category": category, "cell": "grouped measure " + measure["heading"], "detail": str(error),
                      "partial_measure_contract": 1, "required_fields": sorted(fields)}
    try:
        return _measure(records, measure, spec.get("rounding"), independent), None
    except ValueError as error:
        # A conflicting observed single value is an unavailable consensus. An
        # arithmetic or rounding failure is still a whole-task failure.
        if aggregate != "single" or getattr(error, "category", None) != "contradictory":
            raise
        return None, {"category": "contradictory", "cell": "grouped measure " + measure["heading"],
                      "detail": str(error), "partial_measure_contract": 1, "required_fields": sorted(fields)}


def _consistent_field_unit(records, field):
    units = {row.get("units", {}).get(field) for row in records}
    demand(len(units) <= 1, "contradictory", "Grouped operands have conflicting or partly unknown percentage units")
    return next(iter(units), None)


def _group_record(records, values, spec, unavailable=None):
    refs = [ref for row in records for ref in row["refs"]]
    units = {}
    for field in spec["group_by"]:
        unit = _consistent_field_unit(records, field)
        if unit is not None:
            units[field] = unit
    for measure in spec["measures"]:
        if (measure_fields(measure) and measure["aggregate"] not in {"count_nonblank", "count_distinct"}
                and measure["heading"] not in (unavailable or {})):
            if "expression" in measure:
                candidates = {percentages.infer_expression_unit(measure["expression"], row.get("units", {})) for row in records}
                demand(len(candidates) <= 1, "contradictory", "Grouped expression operands have inconsistent current units")
                unit = next(iter(candidates), None)
            else:
                unit = _consistent_field_unit(records, measure["field"])
            if unit is not None:
                ev.number(values[measure["heading"]])
                units[measure["heading"]] = unit
    from .audit_conversion import reduction_basis
    converted = {field: basis for field in spec["group_by"] if (basis := reduction_basis(records, field)) is not None}
    for measure in spec["measures"]:
        if ("field" in measure and measure["aggregate"] not in {"count_nonblank", "count_distinct"}
                and measure["heading"] not in (unavailable or {})):
            basis = reduction_basis(records, measure["field"])
            if basis is not None:
                converted[measure["heading"]] = basis
    return {"row": refs, "refs": refs, "values": values, "currency_basis": ev.currency_basis(records),
            **({"conversion_basis": converted} if converted else {}),
            "units": units, "evidence": {"unavailable_fields": unavailable or {}}}


def _group_receipt(spec, rows, selected, excluded, groups, output):
    return {"type": "group", "group_by": spec["group_by"], "measures": spec["measures"],
            "rounding": spec.get("rounding"), "input_count": len(rows),
            "selected_count": len(selected), "input_rows": [row["refs"] for row in rows],
            "selected_positions": [position for position, _ in selected],
            "excluded_rows": excluded, "groups": groups,
            "output_rows": [row["refs"] for row in output], "output_count": len(output),
            "units": [row.get("units", {}) for row in output],
            **({"conversion_basis": [row.get("conversion_basis", {}) for row in output]}
               if any(row.get("conversion_basis") for row in output) else {}),
            **({"partial_measure_contract": 1, "unavailable_measures": [row["evidence"]["unavailable_fields"] for row in output]}
               if spec.get("partial_measure_contract") == 1 else {})}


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
        values, unavailable = dict(zip(spec["group_by"], key)), {}
        for measure in spec["measures"]:
            value, error = _available_measure(records, measure, spec, False)
            values[measure["heading"]] = value
            if error:
                unavailable[measure["heading"]] = error
        output.append(_group_record(records, values, spec, unavailable))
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
        values, unavailable = dict(zip(spec["group_by"], key)), {}
        for measure in spec["measures"]:
            value, error = _available_measure(records, measure, spec, True)
            values[measure["heading"]] = value
            if error:
                unavailable[measure["heading"]] = error
        output.append(_group_record(records, values, spec, unavailable))
        groups.append({"key": key, "input_positions": [m[1] for m in members], "values": values})
    return output, _group_receipt(spec, rows, selected, excluded, groups, output)


def _project_value(row, column, constants, rounding, independent, preserve_fields=False):
    if "field" in column:
        inherited = row.get("evidence", {}).get("unavailable_fields", {}).get(column["field"], {})
        if inherited.get("partial_measure_contract"):
            return None
        if preserve_fields:
            value = ev.observed_nullable(row, column["field"])
            if value is None or value == "":
                return value
        else:
            value = ev.projected_field(row, column)
    else:
        from .audit_conversion import expression_guard
        expression_guard(row, column["expression"])
        info = expressions.inspect_expression(column["expression"])
        # A nullable outer join value or an unavailable formula is not a numeric
        # default. Every referenced source operand must be observed before math.
        values = {name: ev.require_value(row, name) for name in info["variables"] if name not in constants}
        evaluator = expressions.evaluate_independent if independent else expressions.evaluate
        value = evaluator(column["expression"], {**values, **constants}, rounding=rounding)
        if isinstance(value, Decimal) and "value_type" not in column:
            return ev.decimal_string(value)
    return _wire(value, column.get("value_type", "exact"))


def _available_projection(row, column, constants, spec, independent):
    preserve = spec.get("field_availability_contract") == 1 and "field" in column
    try:
        return _project_value(row, column, constants, spec.get("rounding"), independent, preserve), None
    except ev.EvidenceError as error:
        if not preserve or error.category not in {"missing", "ambiguous", "unsupported", "contradictory"}:
            raise
        inherited = row.get("evidence", {}).get("unavailable_fields", {}).get(column["field"])
        return None, inherited or {"category": error.category, "cell": "source field " + column["field"],
                                   "detail": str(error), "field_availability_contract": 1,
                                   "required_fields": [column["field"]]}


def _project_record(original, values, columns, unavailable=None):
    nulls = [col["heading"] for col in columns
             if "field" in col and col["field"] in original.get("outer_nulls", [])]
    units = {}
    for col in columns:
        inferred = (original.get("units", {}).get(col["field"]) if "field" in col else
                    percentages.infer_expression_unit(col["expression"], original.get("units", {})))
        unit = percentages.checked_unit(col.get("unit"), inferred)
        if unit is not None:
            if values[col["heading"]] is not None and values[col["heading"]] != "":
                ev.number(values[col["heading"]])
            units[col["heading"]] = unit
    carried = {column["heading"]: original["evidence"]["unavailable_fields"][column["field"]]
                   for column in columns if column.get("field") in original.get("evidence", {}).get("unavailable_fields", {})
                   and original["evidence"]["unavailable_fields"][column["field"]].get("partial_measure_contract")}
    from .audit_conversion import projection_basis
    converted = {col["heading"]: basis for col in columns
                 if col["heading"] not in (unavailable or {}) and values[col["heading"]] not in (None, "")
                 and (basis := projection_basis(original, col)) is not None}
    return {"row": original["refs"], "refs": original["refs"], "values": values, "units": units,
            **({"conversion_basis": converted} if converted else {}),
            "currency_basis": ev.observed_currencies(original), "outer_nulls": nulls, "evidence": {"unavailable_fields": {**carried, **(unavailable or {})}}}


def _project_receipt(spec, rows, output, selected=None, excluded=None):
    receipt = {"type": "project", "columns": spec["columns"], "rounding": spec.get("rounding"),
            "input_count": len(rows), "input_rows": [row["refs"] for row in rows],
            "output_count": len(output), "output_rows": [row["refs"] for row in output],
            "values": [row["values"] for row in output], "units": [row.get("units", {}) for row in output]}
    if any(row.get("conversion_basis") for row in output):
        receipt["conversion_basis"] = [row.get("conversion_basis", {}) for row in output]
    if any(row["evidence"]["unavailable_fields"] for row in output):
        receipt["unavailable_measures"] = [row["evidence"]["unavailable_fields"] for row in output]
    if any(key in spec for key in ("filters", "where", "deduplicate", "deduplicate_by")):
        receipt.update(selected_positions=[position for position, _ in selected], excluded_rows=excluded)
    return receipt


def project_rows(rows, spec, constants, limit, *, scope=None):
    demand(len(rows) <= limit, "resource_limit", "Projected result exceeds the configured row limit")
    output = []
    selected, excluded = _group_selection(rows, spec, scope or {}, False)
    for _, row in selected:
        values, unavailable = {}, {}
        for col in spec["columns"]:
            value, error = _available_projection(row, col, constants, spec, False)
            values[col["heading"]] = value
            if error:
                unavailable[col["heading"]] = error
        output.append(_project_record(row, values, spec["columns"], unavailable))
    return output, _project_receipt(spec, rows, output, selected, excluded)


def reconstruct_projection(rows, spec, constants, limit, *, scope=None):
    """Rebuild each output column using the independent arithmetic evaluator."""
    demand(len(rows) <= limit, "resource_limit", "Verified projection exceeds the configured row limit")
    selected, excluded = _group_selection(rows, spec, scope or {}, True)
    records = [row for _, row in selected]
    columns = {}
    for col in spec["columns"]:
        columns[col["heading"]] = [_available_projection(row, col, constants, spec, True)
                                   for row in records]
    output = []
    for position, row in enumerate(records):
        values = {heading: column[position][0] for heading, column in columns.items()}
        unavailable = {heading: column[position][1] for heading, column in columns.items() if column[position][1]}
        output.append(_project_record(row, values, spec["columns"], unavailable))
    return output, _project_receipt(spec, rows, output, selected, excluded)
