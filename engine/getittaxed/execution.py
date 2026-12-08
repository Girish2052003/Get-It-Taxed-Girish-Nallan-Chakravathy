"""Deterministic, scoped evidence operations and independently reconstructed receipts."""

import datetime as dt
import operator
import re
import string
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils.cell import get_column_letter

from . import expressions
from .contracts import canonical
from .sources import iter_records
from .workbooks import address, bounds, coordinates, digest_file, inspect_template


class EvidenceError(ValueError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def need(ok, category, message):
    if not ok:
        raise EvidenceError(category, message)


def number(value):
    need(type(value) in (str, int, Decimal), "missing", "Expected a decimal value")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise EvidenceError("ambiguous", f"Non-decimal value {value!r}") from exc
    need(
        result.is_finite()
        and len(result.as_tuple().digits) <= 1000
        and abs(result.as_tuple().exponent) <= 1000,
        "unsupported",
        "Nonfinite or oversized decimal",
    )
    return result


def decimal_string(num):
    return format(num.copy_abs() if num.is_zero() else num, "f")


def date_value(value, fmt=None):
    try:
        if fmt:
            return dt.datetime.strptime(value, fmt).date()
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return dt.datetime.fromisoformat(value).date()
    except (TypeError, ValueError) as exc:
        raise EvidenceError(
            "ambiguous", f"Unrecognized evidence date {value!r}"
        ) from exc


def require_value(row, field):
    issue = row.get("evidence", {}).get("unavailable_fields", {}).get(field)
    if issue:
        raise EvidenceError(
            issue["category"],
            f"Source {field!r} in {issue['cell']} is unavailable ({issue['detail']})",
        )
    val = row["values"].get(field)
    need(
        val is not None and val != "",
        "missing",
        f"Missing {field!r} in source row {row['row']}",
    )
    need(
        isinstance(val, (str, int, bool, Decimal)),
        "unsupported",
        f"Non-scalar field {field!r} in source row {row['row']}",
    )
    return val


def table_for(op, context):
    table = next(
        (t for t in context["inventory"]["tables"] if t["id"] == op.get("table_id")),
        None,
    )
    need(table is not None, "missing", "Selected source table is unavailable")
    need(
        table["metadata"].get("record_type") == "table",
        "unsupported",
        "Text extraction cannot establish a structured data population",
    )
    fields = (
        list(op.get("scope_fields", {}).values())
        + [f["field"] for f in op.get("filters", [])]
        + list(op.get("group_by", []))
    )
    if op.get("field"):
        fields.append(op["field"])
    for spec in op.get("columns", []):
        if spec.get("field"):
            fields.append(spec["field"])
    for field in fields:
        need(
            field in table["columns"],
            "missing",
            f"Source field {field!r} does not exist",
        )
    return table


def predicates(op, scope):
    bindings = op.get("scope_fields", {})
    clauses = []
    branch = scope.get("branch")
    branches = scope.get("branches") or []
    if branch is None and branches:
        need(
            len(branches) == 1,
            "ambiguous",
            "A single branch is required for each report",
        )
        branch = branches[0]
    meta = scope.get("metadata") or {}
    aliases = scope.get("branch_aliases") or (meta.get("branch_aliases") or {}).get(
        branch, []
    )
    for dim, items in [
        ("company", [scope.get("company"), *(scope.get("aliases") or [])]),
        ("branch", [branch, *aliases]),
    ]:
        if not items[0]:
            continue
        need(
            dim in bindings,
            "ambiguous",
            f"No evidence column binds the active {dim} scope",
        )
        clauses.append(
            (
                dim,
                bindings[dim],
                "in",
                [str(v).strip().casefold() for v in items if v is not None],
                "fold",
            )
        )
    for key, opname in [("period_start", "ge"), ("period_end", "le")]:
        if scope.get(key):
            need(
                "date" in bindings,
                "ambiguous",
                "No evidence column binds the audit period",
            )
            clauses.append(
                (key, bindings["date"], opname, date_value(scope[key]), "date")
            )
    for i, f in enumerate(op.get("filters", [])):
        opn = f["op"]
        expected = f["value"]
        mode = f.get(
            "value_type", "decimal" if opn in {"gt", "ge", "lt", "le"} else "exact"
        )
        need(
            mode in {"exact", "text", "decimal", "number", "date"},
            "unsupported",
            f"Unsupported predicate type {mode}",
        )
        if opn == "in":
            need(
                isinstance(expected, list),
                "ambiguous",
                "Membership filter requires a list",
            )
            exp = [coerce(v, mode) for v in expected]
        else:
            exp = coerce(expected, mode)
        clauses.append((f"filter_{i}", f["field"], opn, exp, mode))
    return clauses


def coerce(val, mode, fmt=None):
    if mode == "fold":
        return str(val).strip().casefold()
    if mode in ("decimal", "number"):
        return number(val)
    if mode == "date":
        return date_value(val, fmt)
    if mode == "text":
        return str(val)
    return val


OPS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "gt": operator.gt,
    "ge": operator.ge,
    "lt": operator.lt,
    "le": operator.le,
    "in": lambda val, expected: val in expected,
    "contains": lambda val, expected: expected in val,
}


def choose(rows, clauses, op):
    selected, excluded, seen = [], defaultdict(list), set()
    for row in rows:
        for label, field, comparison, expected, mode in clauses:
            val = coerce(require_value(row, field), mode, op.get("date_format"))
            if not OPS[comparison](val, expected):
                excluded[label].append(row["row"])
                break
        else:
            if op.get("deduplicate"):
                key = canonical(row["values"])
                if key in seen:
                    excluded["duplicate"].append(row["row"])
                    continue
                seen.add(key)
            selected.append(row)
    return selected, dict(excluded)


def reconstruct_selection(rows, clauses, op):
    # Column-by-column population reconciliation, separate from row-wise execution.
    candidates = list(rows)
    excluded = {}
    for label, field, comparison, expected, mode in clauses:
        remaining = []
        removed = []
        for record in candidates:
            actual = coerce(require_value(record, field), mode, op.get("date_format"))
            if comparison == "in":
                accepted = any(actual == item for item in expected)
            elif comparison == "contains":
                accepted = actual.find(expected) >= 0
            elif comparison == "eq":
                accepted = actual == expected
            elif comparison == "ne":
                accepted = actual != expected
            else:
                relation = (actual > expected) - (actual < expected)
                accepted = (
                    relation
                    in {"gt": [1], "ge": [0, 1], "lt": [-1], "le": [-1, 0]}[comparison]
                )
            if accepted:
                remaining.append(record)
            else:
                removed.append(record["row"])
        if removed:
            excluded[label] = removed
        candidates = remaining
    if op.get("deduplicate"):
        first = {}
        dup = []
        for record in candidates:
            key = canonical(record["values"])
            if key in first:
                dup.append(record["row"])
            else:
                first[key] = record
        candidates = list(first.values())
        if dup:
            excluded["duplicate"] = dup
    return candidates, excluded


def finalize(value, rounding):
    """Integer rational rounding to decimal; never use ambient Decimal context."""
    if rounding is not None:
        places = rounding["places"]
        mode = rounding["mode"]
        need(
            type(places) is int
            and abs(places) <= 100
            and mode in {"half_up", "half_even", "down"},
            "unsupported",
            "Invalid rounding policy",
        )
        n = abs(value.numerator) * 10 ** max(places, 0)
        d = value.denominator * 10 ** max(-places, 0)
        q, r = divmod(n, d)
        if mode != "down" and (
            2 * r > d or (2 * r == d and (mode == "half_up" or q % 2))
        ):
            q += 1
        sign = "-" if value < 0 and q else ""
        if places < 0:
            return sign + str(q * 10 ** (-places))
        digits = str(q).zfill(places + 1)
        return sign + (digits[:-places] + "." + digits[-places:] if places else digits)
    denominator = value.denominator
    a = b = 0
    while denominator % 2 == 0:
        a += 1
        denominator //= 2
    while denominator % 5 == 0:
        b += 1
        denominator //= 5
    need(
        denominator == 1,
        "ambiguous",
        "A repeating decimal requires an explicit rounding policy",
    )
    return (
        finalize(value, {"places": max(a, b), "mode": "down"})
        if max(a, b) <= 100
        else _exact_long(value, max(a, b))
    )


def _exact_long(value, places):
    n = abs(value.numerator) * 10**places // value.denominator
    s = str(n).zfill(places + 1)
    return ("-" if value < 0 else "") + s[:-places] + "." + s[-places:]


def aggregate(rows, op):
    which = op["aggregate"]
    if which == "count":
        return str(len(rows))
    need(rows, "missing", "No matching source records")
    vals = [Fraction(number(require_value(r, op["field"]))) for r in rows]
    if which == "sum":
        val = sum(vals)
    elif which == "average":
        val = sum(vals) / len(vals)
    elif which == "min":
        val = min(vals)
    elif which == "max":
        val = max(vals)
    else:
        raise EvidenceError("unsupported", f"Unsupported aggregate {which}")
    return finalize(val, op.get("rounding"))


def require_observed_scope(table, excluded, clauses):
    active = {label for label, *_ in clauses if not label.startswith("filter_")}
    if active and table["row_count"] == sum(
        len(excluded.get(label, [])) for label in active
    ):
        raise EvidenceError(
            "missing",
            "No source records establish this company, branch, and period population",
        )


def independently_total(rows, op):
    which = op["aggregate"]
    if which == "count":
        return str(len(rows))
    need(rows, "missing", "No records available for arithmetic reconstruction")
    vals = [number(require_value(r, op["field"])) for r in rows]
    # Align source coefficients using integer decimal scales, avoiding production Fraction reduction.
    scale = max([0] + [-v.as_tuple().exponent for v in vals])
    values = []
    for val in vals:
        sign, digits, exp = val.as_tuple()
        coefficient = int("".join(map(str, digits))) * (-1 if sign else 1)
        values.append(coefficient * 10 ** (scale + exp))
    if which in ("sum", "average"):
        coefficient = sum(reversed(values))
    elif which == "min":
        coefficient = sorted(values)[0]
    elif which == "max":
        coefficient = sorted(values)[-1]
    else:
        raise EvidenceError("unsupported", "Unknown reduction")
    denominator = 10**scale * (len(values) if which == "average" else 1)
    return decimal_string(
        expressions.evaluate_independent(
            "n / d",
            {"n": str(coefficient), "d": str(denominator)},
            rounding=op.get("rounding"),
        )
    )


def resolved_variables(task, context):
    variables = {}
    op = task["operation"]
    constants = op.get("constants", {})
    if constants:
        refs = op.get("constant_refs", [])
        snapshot = inspect_template(context["template_path"])
        cells = {
            (s["name"], c["address"]): c for s in snapshot["sheets"] for c in s["cells"]
        }
        need(
            len(refs) == len(constants) and {r["name"] for r in refs} == set(constants),
            "contradictory",
            "Each constant needs one template reference",
        )
        for ref in refs:
            static = cells.get((ref["sheet"], ref["cell"].upper()), {})
            name = ref["name"]
            need(
                static.get("formula") is None
                and static.get("data_type") == "n"
                and static.get("value") == ref["value"] == constants[name],
                "contradictory",
                f"Constant {name} differs from template",
            )
            variables[name] = constants[name]
    for name, selector in op.get("variables", {}).items():
        need(
            name not in variables,
            "ambiguous",
            "Conflicting constant and result variable",
        )
        dep = selector.get("task") if isinstance(selector, dict) else selector
        need(
            dep in task.get("depends_on", []) and dep in context.get("upstream", {}),
            "dependency_blocked",
            f"Unverified input {dep!r}",
        )
        result = context["upstream"][dep]
        if result.get("status") == "verified" and isinstance(
            result.get("result"), dict
        ):
            result = result["result"]
        need(
            result.get("status") in ("computed", "verified")
            and result.get("value") is not None,
            "dependency_blocked",
            f"Unverified input {dep!r}",
        )
        if isinstance(selector, dict):
            found = [
                w
                for w in result["writes"]
                if w["sheet"] == selector["sheet"]
                and w["cell"].upper() == selector["cell"].upper()
            ]
            need(
                len(found) == 1,
                "missing",
                "Dependency does not contain precisely one selected output cell",
            )
            write = found[0]
            variables[name] = (
                write["cached_value"] if write["kind"] == "formula" else write["value"]
            )
        else:
            variables[name] = result["value"]
    return variables


def observation(text, variables):
    output = []
    for literal, key, spec, conversion in string.Formatter().parse(text):
        need(
            not re.search(r"\d", literal),
            "unsupported",
            "Numerical observation content must come from verified substitutions",
        )
        output.append(literal)
        if key is not None:
            need(
                key in variables and not spec and not conversion,
                "ambiguous",
                "Unbound or unsupported observation substitution",
            )
            output.append(str(variables[key]))
    need(variables, "missing", "Observation requires verified evidence")
    return "".join(output)


def scalar(value, task, value_type=None):
    if isinstance(value, Decimal):
        value = decimal_string(value)
        value_type = "decimal"
    write = {
        "sheet": task["sheet"],
        "cell": task["target"].upper(),
        "value": value,
        "kind": "value",
    }
    if value_type:
        write["value_type"] = value_type
    return value, [write]


def formula_result(task, context, evaluate):
    """Evaluate the stored formula from its real references, binding verified writes or static cells."""
    op = task["operation"]
    raw = op["excel_formula"]
    snapshot = inspect_template(context["template_path"])
    cells = {
        (s["name"].casefold(), c["address"]): c
        for s in snapshot["sheets"]
        for c in s["cells"]
    }
    target = (task["sheet"].casefold(), task["target"].upper())
    cell = cells.get(target, {})
    need(
        cell.get("formula") == raw,
        "contradictory",
        "Requested formula differs from template",
    )
    need(
        not cell.get("formula_attributes"),
        "unsupported",
        "Shared, array, and special formula semantics require separate support",
    )
    verified = {}
    for dep in task.get("depends_on", []):
        receipt = context.get("upstream", {}).get(dep, {})
        if receipt.get("status") == "verified" and "result" in receipt:
            receipt = receipt["result"]
        need(
            receipt.get("status") in ("computed", "verified"),
            "dependency_blocked",
            f"Unverified formula dependency {dep}",
        )
        for w in receipt["writes"]:
            pos = (w["sheet"].casefold(), w["cell"].upper())
            need(
                pos not in verified,
                "ambiguous",
                "Multiple dependencies write the same formula input",
            )
            need(
                w["kind"] != "formula" or "cached_value" in w,
                "missing",
                "Formula dependency has no verified value",
            )
            verified[pos] = (
                w.get("cached_value", w["value"]),
                dep,
                w.get("value_type"),
            )
    bindings = {}
    lineage_rows = []
    pieces = []
    stack = []
    tokens = [t for t in Tokenizer(raw).items if t.type != "WSPACE"]
    for index, tok in enumerate(tokens):
        if tok.type == "FUNC" and tok.subtype == "OPEN":
            stack.append(tok.value[:-1].upper())
        elif tok.type == "FUNC" and tok.subtype == "CLOSE":
            stack.pop()
        if tok.type != "OPERAND" or tok.subtype != "RANGE":
            pieces.append(tok.value)
            continue
        qualifier, sep, area = tok.value.rpartition("!")
        sheet = qualifier.strip("'").replace("''", "'") if sep else task["sheet"]
        area = area.replace("$", "").upper()
        r1, c1, r2, c2 = bounds(area)
        if ":" in area:
            need(
                stack and stack[-1] in ("SUM", "MIN", "MAX"),
                "unsupported",
                "Range outside a supported aggregate function",
            )
            need(
                (r2 - r1 + 1) * (c2 - c1 + 1) <= 1000,
                "unsupported",
                "Range exceeds supported expression size",
            )
            # Expanding a range in arithmetic, e.g. SUM(A1:A2*2), changes Excel semantics.
            # Permit only standalone range arguments.
            need(
                index > 0
                and index + 1 < len(tokens)
                and tokens[index - 1].value.endswith(("(", ","))
                and tokens[index + 1].value in (",", ")"),
                "unsupported",
                "Range is not a standalone argument",
            )
        names = []
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                where = address(r, c)
                key = (sheet.casefold(), where)
                if key in verified:
                    val, dep, typ = verified[key]
                    need(
                        typ in ("decimal", "number", "boolean")
                        or isinstance(val, bool),
                        "unsupported",
                        "Formula input lacks numeric/Boolean type",
                    )
                else:
                    static = cells.get(key, {})
                    need(
                        static.get("value") is not None and not static.get("formula"),
                        "dependency_blocked",
                        f"Missing verified formula input {sheet}!{where}",
                    )
                    need(
                        static.get("data_type") in ("n", "b"),
                        "unsupported",
                        "Formula input requires numeric/Boolean type",
                    )
                    val = static["value"]
                    dep = None
                name = f"cell_{len(bindings)}"
                names.append(name)
                bindings[name] = val
                lineage_rows.append(
                    {"sheet": sheet, "cell": where, "value": val, "upstream": dep}
                )
        pieces.append(",".join(names))
    # The translated expression is mechanically derived from the workbook on both passes.
    val = evaluate("=" + "".join(pieces), bindings, rounding=op.get("rounding"))
    result = decimal_string(val) if isinstance(val, Decimal) else val
    typ = (
        "decimal"
        if isinstance(val, Decimal)
        else "boolean"
        if isinstance(val, bool)
        else "text"
    )
    writes = [
        {
            "sheet": task["sheet"],
            "cell": target[1],
            "kind": "formula",
            "value": raw,
            "cached_value": result,
            "value_type": typ,
        }
    ]
    return (
        result,
        writes,
        {
            "formula": raw,
            "references": lineage_rows,
            "scope": context.get("scope", {}),
            "template_sha256": snapshot["sha256"],
        },
    )


def grid(task, rows, types):
    r, c = coordinates(task["target"].upper())
    writes = []
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            write = {
                "sheet": task["sheet"],
                "cell": address(r + i, c + j),
                "value": value,
                "kind": "value",
            }
            if types[i][j]:
                write["value_type"] = types[i][j]
            writes.append(write)
    return rows, writes


def table_output(task, op, rows, evaluator):
    cols = op["columns"]
    need(cols, "ambiguous", "Output table has no columns")
    heads = [col["heading"] for col in cols]
    matrix = []
    types = []
    if op.get("include_headers", True):
        matrix.append(heads)
        types.append([None] * len(cols))
    for row in rows:
        vals = []
        kinds = []
        for col in cols:
            need(
                bool(col.get("field")) != bool(col.get("expression")),
                "ambiguous",
                "Projection needs exactly one field or expression",
            )
            value = (
                require_value(row, col["field"])
                if col.get("field")
                else evaluator(
                    col["expression"], row["values"], rounding=op.get("rounding")
                )
            )
            kind = col.get("value_type")
            if isinstance(value, Decimal) or kind in ("decimal", "number"):
                value = decimal_string(number(value))
                kind = "decimal"
            vals.append(value)
            kinds.append(kind)
        matrix.append(vals)
        types.append(kinds)
    return grid(task, matrix, types)


def query_output(task, op, rows, total, evaluator):
    which = task["kind"]
    if (
        not rows
        and which == "aggregate"
        and op.get("aggregate") == "count"
        and not op.get("group_by")
    ):
        return scalar("0", task, "decimal")
    if which == "table" and not op.get("group_by"):
        return table_output(task, op, rows, evaluator)
    need(rows, "missing", "No matching source records")
    if op.get("group_by"):
        need(
            which == "aggregate",
            "unsupported",
            "Grouping requires an aggregate operation",
        )
        keys = op["group_by"]
        groups = defaultdict(list)
        for r in rows:
            groups[tuple(require_value(r, k) for k in keys)].append(r)
        mat = []
        types = []
        if op.get("include_headers", True):
            mat.append([*keys, op.get("heading", op["aggregate"])])
            types.append([None] * (len(keys) + 1))
        for key, items in groups.items():
            mat.append([*key, total(items, op)])
            types.append([None] * len(keys) + ["decimal"])
        return grid(task, mat, types)
    if which == "aggregate":
        return scalar(total(rows, op), task, "decimal")
    if which == "lookup":
        need(
            len(rows) == 1, "ambiguous", "Lookup must resolve to exactly one source row"
        )
        val = require_value(rows[0], op["field"])
        kind = op.get("value_type")
        if kind in ("number", "decimal"):
            val = decimal_string(number(val))
        return scalar(val, task, kind)
    raise EvidenceError("unsupported", f"Unsupported query type {which}")


def rebuild_query_writes(task, op, selected):
    """Reconstruct destination geometry, projections and reductions independently of the writer."""
    kind = task["kind"]
    groups = op.get("group_by", [])
    if kind == "lookup":
        need(
            len(selected) == 1, "ambiguous", "Lookup population must contain one record"
        )
        kind_hint = op.get("value_type")
        v = require_value(selected[0], op["field"])
        if kind_hint in ("number", "decimal"):
            v = decimal_string(number(v))
        typed_rows = [[(v, kind_hint)]]
    elif kind == "aggregate" and not groups:
        typed_rows = [[(independently_total(selected, op), "decimal")]]
    elif kind == "aggregate":
        unique = {}
        for rec in selected:
            key = tuple(require_value(rec, name) for name in groups)
            unique.setdefault(key, []).append(rec)
        need(unique, "missing", "No records available for grouping")
        typed_rows = []
        if op.get("include_headers", True):
            typed_rows.append(
                [(h, None) for h in [*groups, op.get("heading", op["aggregate"])]]
            )
        typed_rows.extend(
            [*[(k, None) for k in key], (independently_total(records, op), "decimal")]
            for key, records in unique.items()
        )
    elif kind == "table":
        specs = op["columns"]
        need(specs and not groups, "unsupported", "Unrecognized table projection")
        typed_rows = (
            [[(c["heading"], None) for c in specs]]
            if op.get("include_headers", True)
            else []
        )
        for rec in selected:
            record = []
            for col in specs:
                dtype = col.get("value_type")
                if "expression" in col:
                    need(
                        not col.get("field"), "ambiguous", "Multiple column definitions"
                    )
                    value = expressions.evaluate_independent(
                        col["expression"], rec["values"], rounding=op.get("rounding")
                    )
                else:
                    value = require_value(rec, col["field"])
                if isinstance(value, Decimal) or dtype in ("number", "decimal"):
                    value = decimal_string(number(value))
                    dtype = "decimal"
                record.append((value, dtype))
            typed_rows.append(record)
    else:
        raise EvidenceError("unsupported", f"Unexpected verification operation {kind}")
    r, c = coordinates(task["target"].upper())
    writes = []
    for i, rec in enumerate(typed_rows, r):
        for j, (value, kind_hint) in enumerate(rec, c):
            need(
                i <= 1048576 and j <= 16384,
                "unsupported",
                "Verified output exceeds worksheet grid",
            )
            write = {
                "sheet": task["sheet"],
                "cell": f"{get_column_letter(j)}{i}",
                "value": value,
                "kind": "value",
            }
            if kind_hint:
                write["value_type"] = kind_hint
            writes.append(write)
    return (
        [[v for v, _ in row] for row in typed_rows]
        if kind == "table" or groups
        else typed_rows[0][0][0]
    ), writes


def lineage(table, rows, excluded, op, scope):
    return {
        "table_id": table["id"],
        "path": table["path"],
        "sheet": table["sheet"],
        "sha256": table["sha256"],
        "column_positions": table["metadata"].get("column_positions", {}),
        "header_row": table["metadata"].get("header_row"),
        "selected_rows": [r["row"] for r in rows],
        "excluded_rows": excluded,
        "selected_count": len(rows),
        "matching_records": len(rows),
        "source_count": table["row_count"],
        "scope": scope,
        "operation": op,
    }


def execute_task(task, context):
    try:
        op = task["operation"]
        kind = task["kind"]
        scope = context.get("scope", {})
        if kind == "unresolved":
            raise EvidenceError(
                op.get("category", "missing"),
                op.get("reason", "Required evidence unavailable"),
            )
        if kind == "expression" and "excel_formula" in op:
            value, writes, evidence = formula_result(
                task, context, expressions.evaluate
            )
        elif kind in ("expression", "observation"):
            variables = resolved_variables(task, context)
            value = (
                observation(op["text"], variables)
                if kind == "observation"
                else expressions.evaluate(
                    op["expression"], variables, rounding=op.get("rounding")
                )
            )
            value, writes = scalar(value, task)
            evidence = {
                "operation": op,
                "variables": variables,
                "upstream": op.get("variables", {}),
                "scope": scope,
            }
        else:
            need(
                kind in ("aggregate", "lookup", "table"),
                "unsupported",
                f"Unsupported operation {kind}",
            )
            table = table_for(op, context)
            clauses = predicates(op, scope)
            rows, excluded = choose(
                iter_records(context["inventory"], table["id"]), clauses, op
            )
            require_observed_scope(table, excluded, clauses)
            value, writes = query_output(
                task, op, rows, aggregate, expressions.evaluate
            )
            evidence = lineage(table, rows, excluded, op, scope)
        return {
            "status": "computed",
            "value": value,
            "writes": writes,
            "evidence": evidence,
            **(
                {"outcome": "no_matching_records"}
                if kind == "table" and evidence["matching_records"] == 0
                else {}
            ),
        }
    except Exception as exc:
        return {
            "status": "unresolved",
            "category": getattr(
                exc,
                "category",
                "unsupported"
                if isinstance(exc, (ValueError, TypeError, KeyError, ArithmeticError))
                else "processing_failure",
            ),
            "reason": str(exc),
            "value": None,
            "writes": [],
            "evidence": {},
        }


def verify_task(task, result, context):
    checks = []

    def check(name, passed):
        checks.append({"name": name, "passed": bool(passed)})
        if not passed:
            raise EvidenceError("verification_failed", f"{name} failed")

    try:
        check("computed", result.get("status") == "computed")
        op = task["operation"]
        scope = context.get("scope", {})
        if task["kind"] == "expression" and "excel_formula" in op:
            expected, writes, evidence = formula_result(
                task, context, expressions.evaluate_independent
            )
            check("formula_lineage", result["evidence"] == evidence)
        elif task["kind"] in ("expression", "observation"):
            variables = resolved_variables(task, context)
            if task["kind"] == "expression":
                calculated = expressions.evaluate_independent(
                    op["expression"], variables, rounding=op.get("rounding")
                )
            else:
                observation(op["text"], variables)
                calculated = op["text"].format_map(variables)
            expected, writes = scalar(calculated, task)
            evidence = {
                "operation": op,
                "variables": variables,
                "upstream": op.get("variables", {}),
                "scope": scope,
            }
            check("verified_dependency_lineage", result["evidence"] == evidence)
        else:
            table = table_for(op, context)
            source = next(
                f for f in context["inventory"]["files"] if f["path"] == table["path"]
            )
            check(
                "source_snapshot_hash",
                digest_file(source["snapshot_path"])
                == source["sha256"]
                == table["sha256"],
            )
            check(
                "index_hash", digest_file(table["data_path"]) == table["index_sha256"]
            )
            clauses = predicates(op, scope)
            rows, excluded = reconstruct_selection(
                iter_records(context["inventory"], table["id"]),
                clauses,
                op,
            )
            check(
                "population_reconciliation",
                len(rows) + sum(map(len, excluded.values())) == table["row_count"],
            )
            check(
                "scope_and_lineage",
                result["evidence"] == lineage(table, rows, excluded, op, scope),
            )
            require_observed_scope(table, excluded, clauses)
            if task["kind"] == "table":
                check(
                    "matching_records_outcome",
                    result.get("outcome")
                    == ("no_matching_records" if not rows else None),
                )
            expected, writes = rebuild_query_writes(task, op, rows)
        actual = result.get("writes", [])
        check("output_count", len(actual) == len(writes))

        def same_write(x, y):
            # Numeric receipts can differ in trailing scale when no scale was requested.
            if (
                y["kind"] == "value"
                and y.get("value_type") in ("decimal", "number")
                and not op.get("rounding")
            ):
                return (
                    type(x["value"]) is str
                    and number(x["value"]) == number(y["value"])
                    and {k: v for k, v in x.items() if k != "value"}
                    == {k: v for k, v in y.items() if k != "value"}
                )
            return canonical(x) == canonical(y)

        check("output_cells", all(same_write(x, y) for x, y in zip(actual, writes)))
        # The public task value must agree with the verified write(s), including spelling.
        if isinstance(expected, list):
            width = len(expected[0]) if expected else 1
            check(
                "table_value",
                result["value"]
                == [
                    [w["value"] for w in actual[i : i + width]]
                    for i in range(0, len(actual), width)
                ],
            )
        else:
            check(
                "scalar_value",
                result["value"] == actual[0].get("cached_value", actual[0]["value"]),
            )
        return {
            "passed": True,
            "checks": checks,
            "reason": "Evidence and output reconstructed",
        }
    except Exception as exc:
        return {"passed": False, "checks": checks, "reason": str(exc)}
