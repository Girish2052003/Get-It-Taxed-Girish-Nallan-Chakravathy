"""Deterministic, scoped evidence operations and independently reconstructed receipts."""

import calendar
import datetime as dt
import json
import operator
import re
import sqlite3
import string
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils.cell import get_column_letter

from . import expressions, percentages
from .contracts import (PlanError, canonical, fingerprint, query_is_tabular, query_output_offsets, query_output_width,
                        validate_partial_table, valid_partial_result)
from .calendar_math import parse_period, resolve_date_bound
from .sources import iter_records
from .source_population_compatibility import SourcePopulationIncompatible, require_compatible_source_population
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
    if isinstance(value, str) and value.strip().startswith("("):
        from .numeric_literals import parse_number_literal
        try:
            parsed = parse_number_literal(value)
        except ValueError as exc:
            raise EvidenceError("unsupported", str(exc)) from exc
        need(parsed is not None, "ambiguous", "Expected an unsigned accounting amount inside parentheses.")
        value = parsed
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
        error = EvidenceError(
            issue["category"],
            f"Source {field!r} in {issue['cell']} is unavailable ({issue['detail']})",
        )
        if issue.get("partial_measure_contract"):
            error.inherited_partial_measure = True
        raise error
    val = row["values"].get(field)
    need(
        val is not None and val != "",
        "missing",
        f"Missing {field!r} in source row {row.get('row', row.get('refs'))}",
    )
    need(
        isinstance(val, (str, int, bool, Decimal)),
        "unsupported",
        f"Non-scalar field {field!r} in source row {row.get('row', row.get('refs'))}",
    )
    return val


def observed_nullable(row, field):
    """An observed blank is different from an unavailable formula or operand."""
    if row.get("evidence", {}).get("unavailable_fields", {}).get(field):
        require_value(row, field)
    need(field in row["values"], "missing", f"Source field {field!r} is unavailable")
    need(field not in row.get("outer_nulls", []), "missing", "An unmatched join operand is not an observed blank")
    value = row["values"][field]
    if value is not None and value != "":
        require_value(row, field)
    return value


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
        + [name for f in op.get("filters", []) for name in (f["field"], *([f["value_field"]] if "value_field" in f else []))]
        + list(op.get("group_by", []))
    )
    if "where" in op:
        from .predicate_tree import filter_fields, filter_leaves
        fields.extend(name for f in filter_leaves(op["where"]) for name in filter_fields(f))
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


def predicates(op, scope, *, independent=False, bound_scope=None):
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
        if opn in {"is_blank", "is_not_blank"}:
            need(set(f) == {"field", "op"}, "unsupported", "A blank predicate has no literal or coercion")
            clauses.append((f"filter_{i}", f["field"], opn, None, None))
            continue
        mode = f.get(
            "value_type", "decimal" if opn in {"gt", "ge", "lt", "le"} else "exact"
        )
        need(
            mode in {"exact", "text", "decimal", "number", "date", "percentage"},
            "unsupported",
            f"Unsupported predicate type {mode}",
        )
        if "value_field" in f:
            from .predicate_tree import valid_filter_leaf
            need(valid_filter_leaf(f), "unsupported", "Invalid typed field comparison")
            clauses.append((f"filter_{i}", f["field"], opn, {"value_field": f["value_field"]}, mode))
            continue
        expected = f["value"]
        if opn == "in":
            need(
                isinstance(expected, list),
                "ambiguous",
                "Membership filter requires a list",
            )
            exp = [percentages.percentage_literal(v) if mode == "percentage" else
                   coerce(resolve_date_bound(v, scope if bound_scope is None else bound_scope, independent=independent)
                          if mode == "date" else v, mode) for v in expected]
        else:
            if mode == "date":
                expected = resolve_date_bound(expected, scope if bound_scope is None else bound_scope, independent=independent)
            exp = percentages.percentage_literal(expected) if mode == "percentage" else coerce(expected, mode)
        if "field_offset" in f:
            from .predicate_tree import valid_filter_leaf
            need(valid_filter_leaf(f), "unsupported", "Invalid bounded calendar field offset")
            exp = {"field_offset": f["field_offset"], "value": exp}
        clauses.append((f"filter_{i}", f["field"], opn, exp, mode))
    if "where" in op:
        from .predicate_tree import filter_leaves
        list(filter_leaves(op["where"]))
        def compile_node(node):
            for gate in ("all", "any", "not"):
                if gate in node:
                    children = [node[gate]] if gate == "not" else node[gate]
                    return {gate: [compile_node(child) for child in children]}
            leaf = predicates({"filters": [node]}, {}, independent=independent,
                              bound_scope=scope if bound_scope is None else bound_scope)[0]
            return {"leaf": leaf}
        clauses.append(("where", None, "tree", compile_node(op["where"]), None))
    return clauses


def _predicate_tree_matches(tree, row, op, *, independent=False):
    def leaf_value(clause):
        label, field, comparison, expected, mode = clause
        if comparison in {"is_blank", "is_not_blank"}:
            value = observed_nullable(row, field)
            blank = value is None or value == ""
            return blank if comparison == "is_blank" else not blank
        try:
            actual = (percentages.percentage_operand(require_value(row, field), row.get("units", {}).get(field))
                      if mode == "percentage" else coerce(require_value(row, field), mode, op.get("date_format")))
        except EvidenceError as exc:
            exc.source_location = {"row": row["row"], "field": field, "predicate": "where"}
            raise
        actual = _predicate_actual(actual, expected, independent=independent)
        expected = _predicate_expected(row, field, expected, mode, op)
        if not independent:
            return OPS[comparison](actual, expected)
        if comparison == "in":
            return any(expected_item == actual for expected_item in expected)
        if comparison == "contains":
            return actual.find(expected) != -1
        if comparison == "eq":
            return expected == actual
        if comparison == "ne":
            return not expected == actual
        return {"gt": lambda: expected < actual, "ge": lambda: expected <= actual,
                "lt": lambda: expected > actual, "le": lambda: expected >= actual}[comparison]()
    if independent:
        # Postorder truth reconstruction is separate from row-wise recursive
        # evaluation. Evaluate every declared operand, including under OR.
        stack, truth = [(tree, False)], {}
        while stack:
            node, visited = stack.pop()
            if "leaf" in node:
                truth[id(node)] = leaf_value(node["leaf"])
                continue
            gate, children = next(iter(node.items()))
            if not visited:
                stack.append((node, True))
                stack.extend((child, False) for child in reversed(children))
            else:
                count = sum(int(truth[id(child)]) for child in children)
                truth[id(node)] = count == len(children) if gate == "all" else count > 0 if gate == "any" else count == 0
        return truth[id(tree)]
    def evaluate_node(node):
        if "leaf" in node:
            return leaf_value(node["leaf"])
        gate, children = next(iter(node.items()))
        values = [evaluate_node(child) for child in children]
        return all(values) if gate == "all" else any(values) if gate == "any" else not values[0]
    return evaluate_node(tree)


def _predicate_expected(row, left_field, expected, mode, operation):
    if isinstance(expected, dict) and set(expected) == {"value", "field_offset"}:
        return expected["value"]
    if not isinstance(expected, dict) or set(expected) != {"value_field"}:
        return expected
    field = expected["value_field"]
    if mode == "decimal":
        units = row.get("units", {})
        need(units.get(left_field) == units.get(field), "ambiguous",
             "A field comparison cannot combine incompatible or partly declared numeric units")
    try:
        return coerce(require_value(row, field), mode, operation.get("date_format"))
    except EvidenceError as exc:
        exc.source_location = {"row": row["row"], "field": field, "predicate": "comparison_operand"}
        raise


def _predicate_actual(actual, expected, *, independent=False):
    if not isinstance(expected, dict) or set(expected) != {"value", "field_offset"}:
        return actual
    try:
        offset = dict(expected["field_offset"])
        if offset.pop("month_end", None) == "preserve":
            if independent:
                # The verifier checks the next observed calendar day rather
                # than reusing the execution path's month-length calculation.
                last = actual == dt.date.max or dt.date.fromordinal(actual.toordinal() + 1).month != actual.month
            else:
                last = actual.day == calendar.monthrange(actual.year, actual.month)[1]
            offset["end_of_month"] = last
        result = resolve_date_bound({"base": "period_start", **offset},
                                    {"period_start": actual.isoformat()}, independent=independent)
        return date_value(result)
    except (ValueError, TypeError, OverflowError) as error:
        raise EvidenceError("ambiguous", "The current calendar field cannot be shifted by its declared duration: " + str(error)) from error


def coerce(val, mode, fmt=None):
    if mode == "fold":
        identity = str(val).strip().casefold()
        need(bool(identity), "missing", "A company or branch scope identity contains only whitespace")
        return identity
    if mode in ("decimal", "number"):
        return number(val)
    if mode == "percentage":
        return percentages.percentage_operand(val)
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


_CITED_NUMBER = re.compile(
    # A sentence-ending period is punctuation, while a following dotted word
    # or number remains part of an identifier (for example 1.2.3 or 0.05.csv).
    r"(?<![\w.])([+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?)(?!\w|\.[\w.])"
)


def _template_cells(context=None, template_cells=None):
    if template_cells is not None:
        return template_cells
    need(
        context and context.get("template_path"),
        "ungrounded_requirement",
        "Numeric literals require the actual template snapshot and cited instructions",
    )
    snapshot = inspect_template(context["template_path"])
    return grounding_cells(snapshot)


def grounding_cells(template):
    cells = {(s["name"], c["address"]): c for s in template["sheets"] for c in s["cells"]}
    for sheet in template["sheets"]:
        for instruction in sheet.get("instructions", []):
            if not instruction.get("text"):
                continue
            ident = fingerprint({k:v for k,v in instruction.items() if k != "instruction_id"})
            keys = [(sheet["name"], ident)]
            if instruction.get("cell"):
                keys.append((sheet["name"], instruction["cell"].upper()))
            for key in keys:
                previous = cells.get(key, {})
                cells[key] = {**previous, "instruction_texts": [*previous.get("instruction_texts", []), instruction["text"]]}
    return cells


def _input_key(sheet, cell):
    return str(sheet).casefold() + "!" + str(cell).upper()


def _observed_listing(operation):
    report = operation.get("sales_return_report")
    return ("invoice_margin" in operation or "observed_scheme_listing" in operation or "observed_comparison" in operation
            or isinstance(report, dict) and report.get("grain") == "customer")


def build_cell_input_policy(plan, template):
    """Keep explicit preserved inputs, verified empty cells and output bands.

    Required and unresolved outputs never enter the preserved-input lists.
    The application stores this policy once and workers receive a path
    plus hash, avoiding a large copied classification ledger for every task.
    """
    originals = {(s["name"], c["address"]): c for s in template["sheets"] for c in s["cells"]}
    targets = {_input_key(t["sheet"], t["target"]) for t in plan["tasks"]}
    targets.update(_input_key(c['sheet'], c['cell']) for c in plan['cells']
                   if c['kind'] in {'output', 'observation', 'formula', 'unresolved'})
    static, verified_blanks = [], []
    for cell in plan["cells"]:
        source = originals.get((cell["sheet"], cell["cell"]), {})
        key = _input_key(cell["sheet"], cell["cell"])
        if (cell["kind"] == "static" and not source.get("formula")
                and source.get("value") is not None and key not in targets):
            static.append(key)
        elif (cell['kind'] == 'blank' and source and not source.get('formula')
              and source.get('value') is None and key not in targets):
            verified_blanks.append(key)
    bands = []
    for task in plan["tasks"]:
        if query_is_tabular(task["operation"]):
            row, col = coordinates(task["target"])
            offsets = query_output_offsets(task["operation"])
            bands.append({"sheet": task["sheet"].casefold(), "row": row, "column": col,
                          "width": query_output_width(task["operation"]), "task_id": task["id"],
                          **({"column_offsets": offsets} if offsets != list(range(len(offsets))) else {})})
    dependent = {name for t in plan["tasks"] for name in t.get("depends_on", [])}
    presentation = [t["id"] for t in plan["tasks"] if t["id"] not in dependent
                    and (_observed_listing(t["operation"]) or "sales_return_report" in t["operation"])]
    return {"version": 1, "template_sha256": template["sha256"], "static_cells": sorted(set(static)),
            **({"presentation_tables": presentation} if presentation else {}),
            "verified_blank_cells": sorted(set(verified_blanks)),
            "table_bands": bands, "written_cells": []}


def load_cell_input_policy(context=None, explicit=None):
    policy = explicit if explicit is not None else (context or {}).get("cell_input_policy")
    if policy is None:
        return None
    if "path" in policy:
        need(digest_file(policy["path"]) == policy.get("sha256"), "input_integrity", "The committed cell input policy changed")
        policy = json.loads(Path(policy["path"]).read_text(encoding="utf-8"))
    need(policy.get("version") == 1 and isinstance(policy.get("static_cells"), list)
         and isinstance(policy.get("table_bands"), list), "input_integrity", "Invalid committed cell input policy")
    return policy


def static_input_allowed(sheet, cell, policy):
    if policy is None:
        # Low-level callers without a compiled audit plan cannot supply purpose
        # information. The application always supplies its committed policy.
        return True
    key = _input_key(sheet, cell)
    if (key not in policy["static_cells"] and key not in policy.get('verified_blank_cells', [])) or key in policy.get("written_cells", []):
        return False
    row, col = coordinates(cell)
    return not any(b["sheet"] == str(sheet).casefold() and row >= b["row"]
                   and (col - b["column"] in b["column_offsets"] if "column_offsets" in b
                        else b["column"] <= col < b["column"] + b["width"])
                   for b in policy["table_bands"])


def _numeric_template_reference(source):
    """Separate fixed instruction prose from a numeric output placeholder."""
    if source.get("formula") or source.get("data_type") in {"n", "b"}:
        return True
    value = source.get("value")
    if not isinstance(value, str):
        return isinstance(value, (int, float, Decimal, bool))
    value = "".join(char for char in value.strip() if unicodedata.category(char) != "Sc").strip()
    value = value.rstrip("%‰").strip()
    if value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    return bool(_CITED_NUMBER.fullmatch(value))


def _validated_constants(op, cells, policy=None):
    constants = op.get("constants", {})
    refs = op.get("constant_refs", [])
    need(isinstance(constants, dict) and isinstance(refs, list), "ambiguous", "Invalid constant bindings")
    need(
        len(refs) == len(constants)
        and all(isinstance(r, dict) and "name" in r for r in refs)
        and {r["name"] for r in refs} == set(constants),
        "ungrounded_requirement",
        "Each named constant needs one actual template reference",
    )
    for ref in refs:
        need(static_input_allowed(ref.get("sheet"), str(ref.get("cell", "")).upper(), policy),
             "dependency_blocked", f"Constant {ref['name']} refers to a required, unresolved, or potentially written output; bind its verified task result instead")
        static = cells.get((ref.get("sheet"), str(ref.get("cell", "")).upper()), {})
        name = ref["name"]
        need(
            static.get("formula") is None
            and static.get("data_type") == "n"
            and static.get("value") is not None
            and number(static["value"]) == number(ref.get("value")) == number(constants[name]),
            "ungrounded_requirement",
            f"Constant {name} differs from its actual numeric template cell",
        )
    return constants


def _authorized_text_consensus(measure, cited):
    clauses = [part.strip() for text in cited for part in re.split(r"[;\n.]", text) if part.strip()]
    names = {measure["field"].casefold(), measure["heading"].casefold()}
    positive = False
    for clause in clauses:
        if (re.search(r"\b(?:not|never|without|don't|mustn't)\b", clause)
                and re.search(r"\b(?:case|whitespace|normalization|normalize|ignore)\b", clause)):
            return False
        for name in names:
            field = r"\[?" + re.escape(name) + r"\]?"
            if re.search(r"(?<!\w)" + field + r"\s+(?:references?\s+)?(?:must\s+)?agree\s+exactly\b", clause):
                return False
            directive = r"(?:normalize|ignore) case and whitespace for " + field
            agreement = field + r"\s+(?:references?\s+)?(?:must\s+)?agree after case and whitespace normalization"
            destination = r"(?:\s+(?:starting|beginning) at\s+\$?[a-z]{1,3}\$?[1-9][0-9]{0,6})?"
            if re.fullmatch(r"(?:" + directive + "|" + agreement + ")" + destination, clause):
                positive = True
    return positive


def _citation_numbers(text):
    """Distinguish compact function arguments from grouped amounts in prose.

    Only complete, explicitly declared calculations use expression syntax.
    In particular, IF([X],1,000) names the arguments 1 and 0, not 1000.
    Inspect the original citation, never a proposed operation or a substring
    of prose. The expression parser retains signs and skips field names.
    """
    from .numeric_literals import numeric_occurrences

    def prose(value):
        return [v for _, _, v in numeric_occurrences(value)]

    adjacent = r"[0-9],[+-]?\.?[0-9]"
    if "(" not in text or not re.search(adjacent, text):
        return prose(text)
    from .deterministic.language import RuleError, _definition, split_outside
    from .deterministic.template_semantics import DESTINATION

    try:
        clauses = split_outside(text)
    except RuleError:
        return prose(text)
    values, masked, cursor = [], list(text), 0
    for clause in clauses:
        start = text.index(clause, cursor)
        cursor = start + len(clause)
        assignment = _definition(clause)
        scalar = re.fullmatch(r"(?:value|expression)\s*:\s*(.+)", clause, re.I)
        rhs = assignment[3] if assignment else scalar[1] if scalar else ""
        if "(" in rhs and re.search(adjacent, rhs):
            try:
                literals = expressions.inspect_expression(DESTINATION.sub("", rhs), generated=True)
            except expressions.ExpressionError:
                pass
            else:
                if literals["functions"]:
                    values.extend(number(v) for v in literals["numbers"])
                    # Preserve surrounding punctuation. Treating every split
                    # clause as a whole cell could change (9) from a grouped
                    # positive term into a negative accounting amount.
                    masked[start:cursor] = "#" * len(clause)
    return values + prose("".join(masked))


def validate_task_grounding(task, context=None, *, template_cells=None, cell_policy=None, keyed_evidence=None):
    """Reject generated amounts/thresholds lacking actual template provenance.

    A requirement citation is checked against the snapshot before its literal values
    can be used. Existing Excel formulas supply their own user-authored constants;
    generated arithmetic may use only cited numbers or checked named constants.
    Mere arithmetic agreement is never evidence of the origin of a number.
    """
    op, kind = task["operation"], task["kind"]
    policy = load_cell_input_policy(context, cell_policy)
    if kind == "unresolved":
        return
    # Several checks on a single task need the same original citations. Keep
    # their view local to this invocation. Verification and retries load anew.
    def current_cells():
        nonlocal template_cells
        if template_cells is None:
            template_cells = _template_cells(context)
        return template_cells

    from .deterministic.heading_equations import cites_equations, verify_equations
    from .deterministic.keyed_rows import cites_row, verify_row
    try:
        if cites_row(task):
            verify_row(task, current_cells(), policy, (context or {}).get("inventory"), evidence=keyed_evidence)
        if cites_equations(task):
            verify_equations(task, current_cells(), policy, (context or {}).get("inventory"))
        from .deterministic.filtered_grids import check_grid_context, verify_filtered_grid
        if check_grid_context(task, policy, template_cells is not None or (context or {}).get("template_path")):
            verify_filtered_grid(task, current_cells(), policy, (context or {}).get("inventory"))
    except ValueError as exc:
        raise EvidenceError("ungrounded_requirement", str(exc)) from exc

    from .bound_parameters import cites_reference, verify_bound_parameters
    verified_bound_days = set()
    if kind in {"aggregate", "table", "lookup"} and cites_reference(task):
        current = context or {}
        snapshot = current.get("template_snapshot")
        if snapshot is None and current.get("template_path"):
            snapshot = inspect_template(current["template_path"])
        if snapshot is not None or task.get("deterministic", {}).get("filter_parameters"):
            try:
                verified_bound_days.update(verify_bound_parameters(task, snapshot, current.get("inventory"), current.get("scope"), policy) or ())
            except ValueError as exc:
                raise EvidenceError("ungrounded_requirement", str(exc)) from exc
    from .source_grouping import cites_source_summary, verify_source_summaries
    if cites_source_summary(task):
        try:
            current = context or {}
            snapshot = current.get("template_snapshot")
            if snapshot is None and current.get("template_path"):
                snapshot = inspect_template(current["template_path"])
            verify_source_summaries(task, current_cells(), current.get("inventory"),
                                    template=snapshot, scope=current.get("scope"))
        except PlanError as exc:
            raise EvidenceError("ungrounded_requirement", str(exc)) from exc
    from .sales_return_reports import check_grounding as check_returns, cites_report
    if "sales_return_report" in op or kind == "table" and cites_report(task):
        check_returns(task, current_cells(), context)
    from .comparison_reports import check_grounding as check_comparison, cites_report as cites_comparison
    if "observed_comparison" in op or kind == "table" and cites_comparison(task):
        check_comparison(task, current_cells(), context)
    if "observed_scheme_listing" in op or kind == "table" and any(
        re.match(r"\s*sales? (?:quantity|qty\.?)\s+(?:having )?(?:more than|above|at least|>=|>)",
                 ref.get("text", ""), re.I) for ref in task.get("requirement_refs", [])
    ):
        from .scheme_reports import check_grounding
        check_grounding(task, current_cells(), context)
    if "invoice_margin" in op or kind == "table" and any(
        re.match(r"\s*[*•]?\s*(?:gross loss|loss percentage)\s+(?:more than|above|at least|>=|>)",
                 ref.get("text", ""), re.I) for ref in task.get("requirement_refs", [])
    ):
        from .invoice_reports import check_grounding
        check_grounding(task, current_cells(), context)
    if kind == "expression" and "excel_formula" in op:
        cells = current_cells()
        stored = cells.get((task["sheet"], task["target"].upper()), {})
        need(stored.get("formula") == op["excel_formula"], "contradictory", "Requested formula differs from template")
        return
    literal_values, used, traced_strings = [], set(), []
    percentage_values, percentage_function = [], False
    from .relation_schema import relation_specs

    stages = list(relation_specs(op.get("relation")))
    # Enforce the exact posting operands and polarity from original citations,
    # even if a proposed plan removed the operation entirely.
    posting_expressions = ([op["expression"]] if kind == "expression" and op.get("expression") else [])
    posting_expressions.extend(column["expression"] for holder in [op, *stages]
                               for column in [*holder.get("columns", []), *holder.get("measures", [])]
                               if column.get("expression"))
    from .audit_conversion import cites_conversion, verify_contract as verify_conversion
    if (any(cites_conversion(text) for text in posting_expressions)
            or any(cites_conversion(ref.get("text", "")) for ref in task.get("requirement_refs", []))):
        try:
            verify_conversion(task, current_cells())
        except ValueError as exc:
            raise EvidenceError("ungrounded_requirement", str(exc)) from exc
    if (any("POSTING_AMOUNT" in text.upper() for text in posting_expressions)
            or any("POSTING_AMOUNT" in ref.get("text", "").upper() for ref in task.get("requirement_refs", []))):
        from .audit_posting import cited_bindings
        actual = set().union(*(expressions.posting_bindings(text) for text in posting_expressions
                               if "POSTING_AMOUNT" in text.upper()))
        expected, originals = set(), current_cells()
        for ref in task.get("requirement_refs", []):
            if "POSTING_AMOUNT" not in ref.get("text", "").upper():
                continue
            location = ref.get("instruction_id") or str(ref.get("cell", "")).upper()
            original = originals.get((ref.get("sheet"), location), {})
            text = original.get("formula") or original.get("value")
            if ref["text"] in original.get("instruction_texts", []):
                text = ref["text"]
            need(text is not None and str(text) == ref["text"], "ungrounded_requirement",
                 "Posting amount citation differs from the original template")
            bindings = cited_bindings(ref["text"])
            need(bindings, "ungrounded_requirement", "Use an explicit posting amount with bracketed source fields and one polarity")
            expected.update(bindings)
        need(actual and actual == expected, "ungrounded_requirement",
             "Posting amount fields or debit/credit polarity differ from the current instruction")
    unavailable_columns = [column for column in op.get("columns", []) if "unresolved" in column]
    intentional_unknowns = [column for column in op.get("columns", [])
        if op.get("partial_output_contract") == 1 and column.get("expression")
        and "NA" in expressions.inspect_expression(column["expression"])["functions"]]
    normalized_consensus = [measure for stage in stages for measure in stage.get("measures", [])
                            if measure.get("comparison") == "case_whitespace"]
    has_ranking = "ranking" in op or any(re.search(r"\b(?:top|bottom)\s+\d+\s+by\b", ref.get("text", ""), re.I)
                                          for ref in task.get("requirement_refs", []))
    if unavailable_columns or intentional_unknowns or normalized_consensus or has_ranking:
        cells = current_cells()
        cited = []
        for ref in task.get("requirement_refs", []):
            location = ref.get("instruction_id") or str(ref.get("cell", "")).upper()
            original = cells.get((ref.get("sheet"), location), {})
            text = original.get("formula") or original.get("value")
            if ref.get("text") in original.get("instruction_texts", []):
                text = ref["text"]
            need(text is not None and str(text) == ref.get("text"), "ungrounded_requirement",
                 "An unresolved output citation differs from the original template")
            cited.append(" ".join(str(text).casefold().split()))
        if has_ranking:
            from .ordering import verify_ranking
            need(verify_ranking(op, [ref["text"] for ref in task.get("requirement_refs", [])]), "ungrounded_requirement",
                 "A ranked output must preserve the exact requested direction, numeric field, cutoff and tie policy.")
        for column in unavailable_columns:
            requested = " ".join(column["unresolved"]["requested_expression"].casefold().split())
            need(any(requested in text for text in cited), "ungrounded_requirement",
                 "An unresolved output must retain its originally cited requested field or expression")
        for column in intentional_unknowns:
            requested = " ".join(column["expression"].casefold().split())
            need(any(requested in text for text in cited), "ungrounded_requirement",
                 "A final NA() availability rule must retain the exact expression from the original template")
        for measure in normalized_consensus:
            need(_authorized_text_consensus(measure, cited),
                 "ungrounded_requirement", "Text consensus normalization needs the current field and an explicit case/whitespace comparison instruction")
    if kind == "expression":
        info = expressions.inspect_expression(op["expression"], generated=True)
        percentage_function = "PERCENT_POINTS" in info["functions"]
        used.update(info["variables"])
        if set(info.get("functions", ())) - {"ABS", "ROUND", "IF", "SUM", "MIN", "MAX"}:
            traced_strings.extend(info["strings"])
        literal_values.extend(info["numbers"])
        for text in info["strings"]:
            literal_values.extend(m.group(1).replace(",", "") for m in _CITED_NUMBER.finditer(text))
        declared = set(op.get("variables", {})) | set(op.get("constants", {}))
        need(used == declared, "ungrounded_requirement", "Expression bindings must all be used and every input must be bound")
        need(used or literal_values, "ungrounded_requirement", "An expression needs a traced input or cited numeric literal")
    elif kind == "observation":
        used = {name for _, name, _, _ in string.Formatter().parse(op["text"]) if name is not None}
        need(
            used == (set(op.get("variables", {})) | set(op.get("constants", {}))),
            "ungrounded_requirement", "Observation bindings must all be used",
        )
    elif kind in ("table", "aggregate", "lookup"):
        projected = [*(op.get("columns", []) if kind == "table" else []),
                     *(column for stage in stages if stage.get("type") == "project"
                       for column in stage.get("columns", [])),
                     *(measure for stage in stages if stage.get("type") == "group"
                       for measure in stage.get("measures", []) if "expression" in measure)]
        for column in projected:
            if column.get("expression"):
                info = expressions.inspect_expression(column["expression"], generated=True)
                percentage_function |= "PERCENT_POINTS" in info["functions"]
                used.update(info["variables"])
                if set(info.get("functions", ())) - {"ABS", "ROUND", "IF", "SUM", "MIN", "MAX"}:
                    traced_strings.extend(info["strings"])
                literal_values.extend(info["numbers"])
                for text in info["strings"]:
                    literal_values.extend(m.group(1).replace(",", "") for m in _CITED_NUMBER.finditer(text))
        need(set(op.get("constants", {})) <= used, "ungrounded_requirement", "Every projection constant must be used")
    # Exact/text identity filters may contain numeric-looking identifiers. Only
    # predicates explicitly interpreted numerically are financial literals here.
    offsets, day_offsets, fixed_dates, field_comparisons, calendar_fields = [], [], [], [], []
    selections = [(op, clause) for clause in [*op.get("filters", []), *op.get("having", [])]]
    if "where" in op:
        from .predicate_tree import filter_leaves
        selections.extend((op, clause) for clause in filter_leaves(op["where"]))
    selections.extend(({}, clause) for stage in stages if stage.get("type") in {"group", "project"}
                      for clause in stage.get("filters", []))
    from .predicate_tree import filter_leaves
    selections.extend(({}, clause) for stage in stages if "where" in stage
                      for clause in filter_leaves(stage["where"]))
    for owner, clause in selections:
        if clause["op"] in {"is_blank", "is_not_blank"}:
            continue
        if "value_field" in clause:
            field_comparisons.append(clause)
            continue
        if "field_offset" in clause:
            calendar_fields.append(clause)
            offsets.extend([clause["field_offset"]["months"]] if "months" in clause["field_offset"] else [])
            day_offsets.extend([clause["field_offset"]["days"]] if "days" in clause["field_offset"] else [])
        numeric_default = clause["op"] in {"gt", "ge", "lt", "le"} or clause.get("field") in {"$aggregate", *(m["heading"] for m in owner.get("measures", []))}
        mode = clause.get("value_type", "decimal" if numeric_default else "exact")
        if mode == "date":
            bounds = clause["value"] if clause["op"] == "in" else [clause["value"]]
            fixed_dates.extend(v for v in bounds if isinstance(v, str))
            offsets.extend(v["months"] for v in bounds if isinstance(v, dict) and v.get("months", 0) != 0)
            day_offsets.extend(v["days"] for v in bounds if isinstance(v, dict) and v.get("days", 0) != 0)
        if mode in {"decimal", "number"}:
            value = clause["value"]
            literal_values.extend(value if clause["op"] == "in" else [value])
        if mode == "percentage":
            values = clause["value"] if clause["op"] == "in" else [clause["value"]]
            percentage_values.extend(percentages.percentage_literal(value) for value in values)
    if not literal_values and not offsets and not day_offsets and not fixed_dates and not traced_strings and not percentage_values and not percentage_function and not field_comparisons and not op.get("constants") and not op.get("constant_refs"):
        return
    cells = current_cells()
    constants = _validated_constants(op, cells, policy)
    permitted = {number(value) for value in constants.values()}
    cited_text = []
    from .numeric_literals import numeric_occurrences
    for ref in task.get("requirement_refs", []):
        location = ref.get("instruction_id") or str(ref.get("cell", "")).upper()
        source = cells.get((ref.get("sheet"), location), {})
        actual = source.get("formula") if source.get("formula") else source.get("value")
        annotation = ref.get("text") in source.get("instruction_texts", [])
        if annotation:
            actual = ref["text"]
        need(actual is not None and str(actual) == ref.get("text"), "ungrounded_requirement", "A numeric requirement citation differs from the actual template")
        cited_text.append(str(actual))
        cited_numbers = _citation_numbers(str(actual))
        if cited_numbers and not annotation and _numeric_template_reference(source):
            need(static_input_allowed(ref.get("sheet"), str(ref.get("cell", "")).upper(), policy),
                 "dependency_blocked", "A required, unresolved, or potentially written cell cannot supply a fixed numeric literal; bind its verified task result instead")
        permitted.update(cited_numbers)
    if field_comparisons:
        from .requirements import checked_predicates
        try:
            checked_predicates(field_comparisons, task.get("requirement_refs", []))
        except PlanError as exc:
            raise EvidenceError("ungrounded_requirement", str(exc)) from exc
    if calendar_fields:
        from .requirements import check_calendar_field_predicate
        try:
            for predicate in calendar_fields:
                check_calendar_field_predicate(predicate, task.get("requirement_refs", []))
        except PlanError as exc:
            raise EvidenceError("ungrounded_requirement", str(exc)) from exc
    if percentage_function:
        need(any(percentages.has_percentage_word(text) for text in cited_text), "ungrounded_requirement",
             "Percentage-point calculation needs actual percentage wording in the cited template")
    if percentage_values:
        permitted_percentages = set().union(*(percentages.cited_percentage_values(text) for text in cited_text))
        need(all(value in permitted_percentages for value in percentage_values), "ungrounded_requirement",
             "A percentage threshold differs from all cited template percentage values")
    if fixed_dates:
        periods = [parse_period(text) for text in cited_text]
        cited_days = {p[k] for p in periods if p["status"] == "resolved" for k in ("start","end")} | verified_bound_days
        for bound in fixed_dates:
            need(bound in cited_days or any(re.search(r"(?<![0-9])" + re.escape(bound) + r"(?![0-9])", text) for text in cited_text),
                 "ungrounded_requirement", "Fixed calendar date differs from all cited template dates")
    for text in traced_strings:
        need(any(text in citation for citation in cited_text), "ungrounded_requirement",
             "A generated function text literal has no matching text in the cited template")
    if offsets:
        durations = set()
        for text in cited_text:
            for _, end, value in numeric_occurrences(text):
                match = re.match(r"[\s-]+(months?|years?)\b", text[end:], re.I)
                if match and value == value.to_integral_value():
                    durations.add(abs(int(value)) * (12 if match[1].casefold().startswith("year") else 1))
        need(all(type(offset) is int and abs(offset) in durations for offset in offsets),
             "ungrounded_requirement", "Calendar month offset has no matching duration in cited template instructions")
    if day_offsets:
        durations = set()
        for text in cited_text:
            for _, end, value in numeric_occurrences(text):
                match = re.match(r"[\s-]+(days?|weeks?)\b", text[end:], re.I)
                if match and value == value.to_integral_value():
                    durations.add(abs(int(value)) * (7 if match[1].casefold().startswith("week") else 1))
        need(all(type(offset) is int and abs(offset) in durations for offset in day_offsets),
             "ungrounded_requirement", "Calendar day offset has no matching duration in cited template instructions")
    for literal in literal_values:
        need(number(literal) in permitted, "ungrounded_requirement", f"Numeric literal {literal!r} has no matching value in cited template instructions or constant references")


def choose(rows, clauses, op):
    selected, excluded, seen = [], defaultdict(list), set()
    for row in rows:
        for label, field, comparison, expected, mode in clauses:
            if comparison == "tree":
                if not _predicate_tree_matches(expected, row, op):
                    excluded[label].append(row["row"])
                    break
                continue
            if comparison in {"is_blank", "is_not_blank"}:
                val = observed_nullable(row, field)
                accepted = (val is None or val == "")
                if comparison == "is_not_blank":
                    accepted = not accepted
                if not accepted:
                    excluded[label].append(row["row"])
                    break
                continue
            try:
                val = (percentages.percentage_operand(require_value(row, field), row.get("units", {}).get(field))
                       if mode == "percentage" else coerce(require_value(row, field), mode, op.get("date_format")))
            except EvidenceError as exc:
                exc.source_location = {"row": row["row"], "field": field, "predicate": label}
                raise
            compare_value = _predicate_expected(row, field, expected, mode, op)
            val = _predicate_actual(val, expected)
            if not OPS[comparison](val, compare_value):
                excluded[label].append(row["row"])
                break
        else:
            if op.get("deduplicate") or op.get("deduplicate_by"):
                fields = op.get("deduplicate_by")
                if not fields:
                    # Null cached formula results are unknown, not observed equal
                    # values. Ordinary physically blank cells remain comparable.
                    for field in row.get("evidence", {}).get("unavailable_fields", {}):
                        if field in row["values"]:
                            require_value(row, field)
                values = [require_value(row, f) for f in fields] if fields else row["values"]
                units = ([row.get("units", {}).get(f) for f in fields] if fields else row.get("units", {}))
                key = canonical([values, units, observed_currencies(row)])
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
        if comparison == "tree":
            for record in candidates:
                if _predicate_tree_matches(expected, record, op, independent=True):
                    remaining.append(record)
                else:
                    removed.append(record["row"])
            if removed:
                excluded[label] = removed
            candidates = remaining
            continue
        for record in candidates:
            if comparison in {"is_blank", "is_not_blank"}:
                value = observed_nullable(record, field)
                nonblank = value is not None and value != ""
                accepted = nonblank if comparison == "is_not_blank" else not nonblank
                (remaining if accepted else removed).append(record if accepted else record["row"])
                continue
            actual = (percentages.percentage_operand(require_value(record, field), record.get("units", {}).get(field))
                      if mode == "percentage" else coerce(require_value(record, field), mode, op.get("date_format")))
            compare_value = _predicate_expected(record, field, expected, mode, op)
            actual = _predicate_actual(actual, expected, independent=True)
            if comparison == "in":
                accepted = any(actual == item for item in compare_value)
            elif comparison == "contains":
                accepted = actual.find(compare_value) >= 0
            elif comparison == "eq":
                accepted = actual == compare_value
            elif comparison == "ne":
                accepted = actual != compare_value
            else:
                relation = (actual > compare_value) - (actual < compare_value)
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
    if op.get("deduplicate") or op.get("deduplicate_by"):
        first = {}
        dup = []
        for record in candidates:
            fields = op.get("deduplicate_by", [])
            if not fields:
                unavailable = record.get("evidence", {}).get("unavailable_fields", {})
                for field in record["values"]:
                    if field in unavailable:
                        require_value(record, field)
            values = [require_value(record, f) for f in fields] if fields else record["values"]
            units = ([record.get("units", {}).get(f) for f in fields] if fields else record.get("units", {}))
            key = canonical([values, units, observed_currencies(record)])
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


def currency_columns(fields):
    """Match explicit declarations only. Column order and field aliases are immaterial."""
    return tuple(name for name in fields if
                 re.sub(r"[ _-]+", " ", str(name).strip().casefold()) in {"currency", "currency code"})


def observed_currencies(row, fields=None):
    if "currency_basis" in row:
        return row["currency_basis"]
    values = row["values"]
    keys = currency_columns(values) if fields is None else fields
    return tuple(sorted({(str(values[key]).strip().casefold() if isinstance(values.get(key), str) else "")
                         for key in keys}))


def currency_basis(records, *, joined=False):
    """Keep the original financial basis even after a projection drops the code field.

    A row without a currency declaration in a separately joined lookup is
    neutral. An unlabelled member of a union or reduction is unknown whenever
    another member explicitly establishes a currency.
    """
    codes = set()
    absent = False
    for row in records:
        observed = observed_currencies(row)
        absent |= not observed
        codes.update(observed)
    if codes and absent and not joined:
        codes.add("")
    return tuple(sorted(codes))


def _require_currency_basis(records, field=None):
    from .audit_conversion import reduction_basis
    if field is not None and reduction_basis(records, field) is not None:
        # Only the specifically converted field has the verified target
        # basis. Other raw amounts continue to use original currency checks.
        return
    codes = currency_basis(records)
    need(not codes or (len(codes) == 1 and codes[0]), "ambiguous",
         "Mixed or missing currency declarations. Filter or group by one currency before combining "
         "values. No exchange rate has been inferred.")


def aggregate(rows, op):
    which = op["aggregate"]
    if which == "count":
        return str(len(rows))
    if which in {"count_nonblank", "count_distinct"}:
        values = [(observed_nullable(row, op["field"]), row.get("units", {}).get(op["field"])) for row in rows]
        present = [canonical([value, unit]) for value, unit in values if value is not None and value != ""]
        return str(len(set(present)) if which == "count_distinct" else len(present))
    need(rows, "missing", "No matching source records")
    _require_currency_basis(rows, op.get("field"))
    vals = [Fraction(number(require_value(r, op["field"]))) for r in rows]
    if which == "sum":
        val = sum(vals)
    elif which == "average":
        val = sum(vals) / len(vals)
    elif which == "median":
        from statistics import median
        val = median(vals)
    elif which == "min":
        val = min(vals)
    elif which == "max":
        val = max(vals)
    else:
        raise EvidenceError("unsupported", f"Unsupported aggregate {which}")
    return finalize(val, op.get("rounding"))


def require_observed_scope(table, excluded, clauses):
    active = {label for label, *_ in clauses if label in {"company", "branch", "period_start", "period_end"}}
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
    if which in {"count_nonblank", "count_distinct"}:
        count, tokens = 0, []
        for record in reversed(rows):
            value = observed_nullable(record, op["field"])
            if value is None or value == "":
                continue
            count += 1
            tokens.append(canonical([value, record.get("units", {}).get(op["field"])]))
        if which == "count_distinct":
            ordered = sorted(tokens)
            count = sum(index == 0 or token != ordered[index - 1] for index, token in enumerate(ordered))
        return str(count)
    need(rows, "missing", "No records available for arithmetic reconstruction")
    _require_currency_basis(rows, op.get("field"))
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
    elif which == "median":
        # Two middle integer coefficients, identical for odd populations.
        ordered = sorted(values, reverse=True)
        coefficient = ordered[(len(values) - 1) // 2] + ordered[len(values) // 2]
    elif which == "min":
        coefficient = sorted(values)[0]
    elif which == "max":
        coefficient = sorted(values)[-1]
    else:
        raise EvidenceError("unsupported", "Unknown reduction")
    denominator = 10**scale * (len(values) if which == "average" else 2 if which == "median" else 1)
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
        variables.update(_validated_constants(op, _template_cells(context), load_cell_input_policy(context)))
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


def scalar(value, task, value_type=None, unit=None):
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
    if unit is not None:
        need(value_type in ("decimal", "number") and value is not None, "ambiguous",
             "Percentage units require an observed numeric output")
        write["unit"] = percentages.checked_unit(unit)
    return value, [write]


def expression_output_unit(task, context):
    op = task["operation"]
    inputs = {}
    for name, selector in op.get("variables", {}).items():
        dependency = selector.get("task") if isinstance(selector, dict) else selector
        receipt = context["upstream"][dependency]
        receipt = receipt.get("result", receipt)
        writes = receipt.get("writes", [])
        if isinstance(selector, dict):
            writes = [write for write in writes if write["sheet"] == selector["sheet"]
                      and write["cell"].upper() == selector["cell"].upper()]
        if len(writes) == 1:
            inputs[name] = writes[0].get("unit")
    return percentages.checked_unit(op.get("unit"), percentages.infer_expression_unit(op["expression"], inputs))


def projection_output_unit(row, column):
    if column.get("expression") and row.get("conversion_basis"):
        from .audit_conversion import expression_guard
        expression_guard(row, column["expression"])
    inferred = (row.get("units", {}).get(column["field"]) if column.get("field") else
                percentages.infer_expression_unit(column["expression"], row.get("units", {})))
    return percentages.checked_unit(column.get("unit"), inferred)


def reduction_output_unit(rows, operation):
    if operation.get("aggregate") in {"count", "count_nonblank", "count_distinct"}:
        need(operation.get("unit") is None, "ambiguous", "A transaction count does not itself produce a percentage")
        return None
    field = operation.get("field")
    observed = {row.get("units", {}).get(field) for row in rows}
    need(len(observed) <= 1, "contradictory", "Reduced operands have conflicting or partly unknown percentage units")
    return percentages.checked_unit(operation.get("unit"), next(iter(observed), None))


def grouped_key_cells(rows, names, values):
    result = []
    for name, value in zip(names, values):
        unit = reduction_output_unit(rows, {"field": name})
        result.append((decimal_string(number(value)) if unit is not None else value,
                       "decimal" if unit is not None else None, unit))
    return result


def formula_result(task, context, evaluate):
    """Evaluate the stored formula from its real references, binding verified writes or static cells."""
    op = task["operation"]
    policy = load_cell_input_policy(context)
    from . import formula_arrays as arrays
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
        not cell.get("formula_attributes") or arrays.declared(cell) or
        (cell.get('formula_attributes', {}).get('t') == 'shared' and cell.get('formula_effective')),
        "unsupported",
        "Array or unrecognized special formula semantics require separate support",
    )
    verified, spills = {}, {}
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
            val = w.get("cached_value", w["value"])
            typ = w.get("value_type")
            if w["kind"] == "value":
                # Bind the actual workbook storage type, including ISO strings
                # or identifier fields with nonnumeric logical type hints.
                if isinstance(val, bool):
                    typ = "boolean"
                elif typ in ("decimal", "number") or isinstance(val, (Decimal, int)):
                    typ = "number"
                elif isinstance(val, str):
                    typ = "text"
            verified[pos] = (val, dep, typ)
            if w.get("spill_anchor") == pos[1] and w["kind"] == "formula" and not w.get("array_reduction"):
                spills[pos] = w["spill_range"]
    from .formula_functions import Area, RANGE_FUNCTIONS, Scalar

    bindings = {}
    lineage_rows = []
    pieces = []
    stack = []
    definitions = []
    effective = cell.get('formula_effective', raw)
    tokens = Tokenizer(arrays.normalize(effective)).items
    for index, tok in enumerate(tokens):
        if tok.type == "WSPACE":
            # Whitespace between operands can mean reference intersection in Excel.
            pieces.append(" ")
            continue
        if tok.type == "FUNC" and tok.subtype == "OPEN":
            stack.append(arrays.function_name(tok.value[:-1]))
            if stack[-1] == "ANCHORARRAY":
                need(index+2 < len(tokens) and tokens[index+1].subtype == "RANGE" and
                     tokens[index+2].subtype == "CLOSE", "unsupported", "Spill references need a single anchor.")
        elif tok.type == "FUNC" and tok.subtype == "CLOSE":
            stack.pop()
        if tok.type != "OPERAND" or tok.subtype != "RANGE":
            pieces.append(tok.value)
            continue
        from .workbooks import resolve_formula_reference
        reference = resolve_formula_reference(snapshot, tok.value, task['sheet'], task['target'])
        for definition in reference.get('definitions', []):
            if definition not in definitions:
                definitions.append(definition)
        if 'constant' in reference:
            name = f'cell_{len(bindings)}'
            bindings[name] = Scalar(reference['data_type'], reference['constant'])
            pieces.append(name)
            continue
        sheet, area = reference['sheet'], reference['range']
        if stack and stack[-1] == "ANCHORARRAY":
            anchor_key = (sheet.casefold(), area)
            need(tokens[index-1].subtype == 'OPEN' and index+1 < len(tokens)
                 and tokens[index+1].subtype == 'CLOSE' and anchor_key in spills,
                 "dependency_blocked", "#REF! Spill needs a verified anchor.")
            extent = spills[anchor_key]
            need(all(verified.get((anchor_key[0], pos), (None, None))[1] == verified[anchor_key][1]
                     for pos in arrays.positions(area, extent)), "dependency_blocked", "Incomplete upstream spill.")
            area = extent
        r1, c1, r2, c2 = bounds(area)
        if ":" in area:
            need(stack and stack[-1] in RANGE_FUNCTIONS, "unsupported",
                 "Range outside a supported range function")
        need(len(lineage_rows) + (r2-r1+1)*(c2-c1+1) <= 100000, "unsupported",
             "Formula references exceed the supported cell budget")
        rows = []
        for r in range(r1, r2+1):
            row = []
            for c in range(c1, c2+1):
                where = address(r, c)
                key = (sheet.casefold(), where)
                if key in verified:
                    val, dep, typ = verified[key]
                    # A published null is an explicit verified empty cell. An
                    # absent/unresolved dependency is rejected before this point.
                    if val is None:
                        typ = 'blank'
                else:
                    need(static_input_allowed(sheet, where, policy), "dependency_blocked",
                         f"Formula input {sheet}!{where} is not an explicitly preserved static input and has no verified output value")
                    static = cells.get(key, {})
                    need(static and not static.get("formula"), "dependency_blocked",
                         f"Missing verified formula input {sheet}!{where}")
                    val, typ, dep = static["value"], static.get("data_type"), None
                    if val is None:
                        need(policy is not None and _input_key(sheet, where) in policy.get('verified_blank_cells', []),
                             'dependency_blocked', f'Empty input {sheet}!{where} is not independently classified as a preserved blank')
                        typ = 'blank'
                row.append(Scalar(typ, val))
                lineage_rows.append({"sheet": sheet, "cell": where, "value": val, "upstream": dep, "type": typ})
            rows.append(tuple(row))
        name = f"cell_{len(bindings)}"
        bindings[name] = Area(tuple(rows)) if ":" in area else rows[0][0]
        pieces.append(name)
    reduction = arrays.single_reduction(cell)
    val = evaluate("=" + "".join(pieces), bindings, rounding=op.get("rounding"),
                   date_system=snapshot["metadata"]["date_system"], array_context=reduction)
    spill = None
    if reduction:
        need(not isinstance(val, Area), "unsupported", "A one-cell array reduction must yield a scalar.")
        val = Area(((val,),))
    if isinstance(val, Area):
        matrix = val.rows
        from .workbooks import coordinates
        r, c = coordinates(target[1])
        nr, nc = len(matrix), len(matrix[0])
        extent = (cell["formula_attributes"]["ref"] if reduction
                  else target[1] + ":" + address(r + nr - 1, c + nc - 1))
        sheet = next(s for s in snapshot["sheets"] if s["name"] == task["sheet"])
        current, stale = arrays.geometry(sheet, snapshot["metadata"]["tables"], target[1], extent)
        spill = {"range": extent, "rows": nr, "columns": nc, "cleared": stale}
        val = matrix[0][0]
    else:
        need(not arrays.declared(cell), "unsupported", "Declared array formula returned a scalar.")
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
    if spill:
        meta = {"sheet": task["sheet"], "spill_anchor": target[1], "spill_range": extent}
        writes[0].update(meta)
        if reduction:
            # Publication must preserve the OOXML array reservation. A
            # closed scalar reduction does not introduce a spill reference.
            writes[0]["array_reduction"] = True
        for i, pos in enumerate(current[1:], 1):
            item = matrix[i // nc][i % nc]
            writes.append({**meta, "cell": pos, "kind": "value",
                           "value": decimal_string(item) if isinstance(item, Decimal) else item,
                           "value_type": "decimal" if isinstance(item, Decimal) else "boolean" if isinstance(item, bool) else "text"})
        for pos in stale:
            writes.append({**meta, "cell": pos, "kind": "value", "value": None, "spill_clear": True})
    return (
        result,
        writes,
        {
            "formula": raw,
            **({"spill": spill} if spill else {}),
            **({'effective_formula': effective} if effective != raw else {}),
            **({'defined_names': definitions} if definitions else {}),
            "references": lineage_rows,
            "scope": context.get("scope", {}),
            "template_sha256": snapshot["sha256"],
        },
    )


def grid(task, rows, types, units=None, *, operation):
    r, c = coordinates(task["target"].upper())
    offsets = query_output_offsets(operation)
    writes = []
    for i, row in enumerate(rows):
        need(len(row) == len(offsets), "ambiguous", "Output row differs from its declared physical columns")
        for j, value in enumerate(row):
            column = c + offsets[j]
            need(r + i <= 1048576 and column <= 16384, "unsupported", "Output exceeds worksheet grid")
            if operation.get("partial_output_contract") == 1 and _unknown_projection_value(value):
                continue
            write = {
                "sheet": task["sheet"],
                "cell": address(r + i, column),
                "value": value,
                "kind": "value",
            }
            if types[i][j]:
                write["value_type"] = types[i][j]
            if units is not None and units[i][j] is not None:
                need(types[i][j] in ("decimal", "number") and value is not None, "ambiguous",
                     "Percentage units require an observed numeric output")
                write["unit"] = percentages.checked_unit(units[i][j])
            writes.append(write)
    return rows, writes


def projected_field(row, column):
    field = column["field"]
    if column.get("nullable") is True and field in row.get("outer_nulls", []):
        return None
    return require_value(row, field)


def _unknown_projection_value(value):
    return isinstance(value, dict) and set(value) == {"unresolved"} and isinstance(value["unresolved"], dict)


class _ProjectionBindings(dict):
    """Preserve lazy expression branches while checking every consumed operand."""
    def __init__(self, row, constants):
        super().__init__({**row["values"], **constants})
        self.row, self.constants = row, constants

    def __getitem__(self, name):
        return self.constants[name] if name in self.constants else require_value(self.row, name)


def _unavailable_projection(row, column, operation, error=None):
    if "unresolved" in column:
        declaration = dict(column["unresolved"])
    else:
        requested = column.get("field") or column["expression"]
        fields = ([column["field"]] if column.get("field") else
                  sorted(set(expressions.inspect_expression(column["expression"])["variables"]) - set(operation.get("constants", {}))))
        declaration = {"category": error.category, "reason": str(error),
                       "requested_expression": requested, "required_fields": fields}
    return {"unresolved": {**declaration, "row_identity": row.get("row", row.get("refs")),
        "lineage_sha256": fingerprint({key: row.get(key) for key in ("row", "refs", "evidence")})}}


def _partial_projection_error(operation, error):
    if operation.get("partial_output_contract") == 1:
        if isinstance(error, EvidenceError) and error.category in {"missing", "unsupported", "ambiguous", "contradictory"}:
            return error
        if isinstance(error, expressions.ExpressionError) and str(error) in {"Division by zero", "#DIV/0!: Division by zero"}:
            return EvidenceError("contradictory", "The final requested expression is undefined because its denominator is zero.")
        if isinstance(error, expressions.ExpressionError) and str(error) == "#N/A: Explicit NA worksheet result":
            return EvidenceError("missing", "The final requested expression explicitly marks this value as unavailable (NA()).")
    raise error


def partial_output_cells(task, operation, matrix):
    """Bind explicit unknowns to the final ordered physical output geometry."""
    if operation.get("partial_output_contract") != 1 or not isinstance(matrix, list):
        return []
    top, left = coordinates(task["target"].upper())
    offsets = query_output_offsets(operation)
    result = []
    for row_index, row in enumerate(matrix):
        for column_index, value in enumerate(row):
            if _unknown_projection_value(value):
                result.append({"sheet": task["sheet"], "cell": address(top + row_index, left + offsets[column_index]),
                    "row_index": row_index, "column_index": column_index,
                    "heading": operation["columns"][column_index]["heading"], **value["unresolved"]})
    return result


def _partial_evidence(evidence, operation, value, unknown):
    return {**evidence, "partial_projection": {"contract": 1, "population_and_selection_proven": True,
        "output_records": len(value) - int(operation.get("include_headers", True)), "unresolved_cells": unknown}}


def _partial_source_population(operation, context):
    if operation.get("partial_output_contract") != 1:
        return
    inventory = context.get("inventory", {})
    need(isinstance(inventory.get("files"), list) and not inventory.get("errors")
         and all(file.get("status") in {"indexed", "text_only", "archive", "ok", "cached", "non_source"} for file in inventory["files"]),
         "processing_failure", "Partial table publication requires a completely admitted source inventory; no output subset can establish an unobserved population")


def _known_order_keys(matrix, operation):
    if operation.get("partial_output_contract") != 1:
        return
    positions = {column["heading"]: i for i, column in enumerate(operation["columns"])}
    for order in operation.get("order_by", []):
        for row in matrix[int(operation.get("include_headers", True)):]:
            need(not _unknown_projection_value(row[positions[order["field"]]]), "missing",
                 "Output ordering has an unresolved key; the complete table order cannot be proved")


def _return_percentages(task, context, matrix, writes, evidence, *, verify):
    """Preserve the rounded result in the unit required by a terminal return schedule."""
    from .number_formats import SnapshotNumberFormats, analyze_number_format, check_write_format

    op = task["operation"]
    if not op.get("sales_return_report") or not any(w.get("unit") == "percent_points" for w in writes):
        return
    policy = load_cell_input_policy(context) or {}
    if task["id"] not in policy.get("presentation_tables", []):
        return
    template = inspect_template(context["template_path"])
    need(template["sha256"] == policy.get("template_sha256"), "input_integrity", "Changed return report template")
    page = next(s for s in template["sheets"] if s["name"] == task["sheet"])
    if page.get("data_validations"):
        return
    formats = SnapshotNumberFormats(page, template["metadata"]["number_formats"])
    top, left = coordinates(task["target"])
    offsets = query_output_offsets(op)
    if (op["sales_return_report"].get("exact_amount_text") is True
            and not any(c.get("formula") for s in template["sheets"] for c in s["cells"])):
        from .workbooks import precision_issues
        amount_columns = {left + offset for column, offset in zip(op["columns"], offsets)
                          if column.get("field") in {"sales", "returns"}}
        amounts = [w for w in writes if coordinates(w["cell"])[1] in amount_columns
                   and w.get("value_type") == "decimal" and not w.get("unit")]
        issues = precision_issues(amounts)
        if issues:
            _observed_decimal_text(task, amounts, evidence, issues, page, formats)
            if "exact_decimal_text" in evidence:
                evidence["exact_decimal_text"]["notice"] = (
                    "Sales and return totals exceeding Excel's 15 significant digits are exact display text. "
                    "Selection and percentages use the full decimal values. Do not sum the displayed columns.")
    proofs = []
    for w in writes:
        if w["kind"] != "value" or w.get("value_type") != "decimal" or w.get("unit") != "percent_points":
            continue
        loc = w["cell"]
        if formats.cells.get(loc, {}).get("kind", "blank") != "blank":
            continue
        fields = formats.fields(loc)
        if fields.get("number_format_status") != "resolved":
            continue
        pattern = fields["number_format"]
        display = analyze_number_format(pattern, w["value"])
        if display["status"] != "resolved" or display["conditional"] or not display["percentage_scaling"]:
            continue
        row, col = coordinates(loc)
        i, j = row - top, offsets.index(col - left)
        raw = w["value"]
        need(matrix[i][j] == raw and op["columns"][j].get("unit") == "percent_points",
             "input_integrity", "The projection does not establish percentage points")
        points = number(raw)
        if verify:
            # Independent string placement, preserving the original declared scale.
            whole, _, digits = decimal_string(points.copy_abs()).partition(".")
            whole = whole.zfill(3)
            fraction = ("-" if points < 0 else "") + str(int(whole[:-2])) + "." + whole[-2:] + digits
        else:
            sign, digits, exponent = points.as_tuple()
            fraction = decimal_string(Decimal((sign, digits, exponent - 2)))
        need(Fraction(number(fraction)) * 100 == Fraction(points),
             "input_integrity", "Fraction storage would alter the independently calculated return percentage")
        converted = {**w, "unit": "fraction", "value": fraction}
        issue, observed = check_write_format(converted, fields, overrides=formats.overrides)
        if issue or not observed or not observed.get("format_analysis", {}).get("percentage_scaling"):
            continue
        w.update(converted)
        matrix[i][j] = fraction
        proofs.append({"cell": loc, "percentage_points": raw, "fraction": fraction, "number_format": pattern})
    if proofs:
        evidence["return_percentage_storage"] = proofs


def _observed_decimals(task, context, rows, matrix, writes, evidence, *, verify):
    from .number_formats import SnapshotNumberFormats
    from .observed_precision import project_observed
    from .workbooks import precision_issues
    issues = precision_issues(writes)
    if not issues:
        return
    policy = load_cell_input_policy(context) or {}
    if task["id"] not in policy.get("presentation_tables", []):
        return
    template = inspect_template(context["template_path"])
    need(template["sha256"] == policy.get("template_sha256"), "input_integrity", "Changed observed report template")
    page = next(s for s in template["sheets"] if s["name"] == task["sheet"])
    if page.get("data_validations"):
        return
    formats = SnapshotNumberFormats(page, template["metadata"]["number_formats"])
    if not any(c.get("formula") for s in template["sheets"] for c in s["cells"]):
        _observed_decimal_text(task, writes, evidence, issues, page, formats)
    project_observed(task, context, rows, matrix, writes, evidence, formats, verify=verify)


def _observed_decimal_text(task, writes, evidence, issues, page, formats):
    """Preserve long observed decimals only in standalone, General-format listings."""
    from .number_formats import check_write_format
    cells = {c["address"]: c for c in page["cells"]}
    by_address = {w["cell"]: w for w in writes}
    notices = []
    for issue in issues:
        write = by_address[issue["cell"]]
        original = cells.get(write["cell"], {})
        unit = write.get("unit")
        if unit:
            row, col = coordinates(write["cell"])
            start, _ = coordinates(task["target"])
            heading = cells.get(address(start - 1, col), {}).get("value")
            if (unit != "percent_points" or not _observed_listing(task["operation"]) or row < start
                    or not isinstance(heading, str) or "%" not in heading):
                continue
        fields = formats.fields(write["cell"])
        if (write["kind"] != "value" or original.get("value") is not None
                or fields.get("number_format") not in {"General", "@"}
                or check_write_format(write, fields, overrides=formats.overrides)[0]
                or issue["precision_code"] != "significant_digits"):
            continue
        write["value_type"] = "text"
        if unit:
            write["observed_unit"] = write.pop("unit")
        notices.append({"cell": write["cell"], "observed_decimal": write["value"], "published_type": "text",
                        **({"observed_unit": unit} if unit else {})})
    if notices:
        evidence["exact_decimal_text"] = {"cells": notices, "notice":
            "Source decimals exceeding Excel's 15 significant digits are preserved as exact text. "
            "Reported percentages under % headings remain in percentage points without rescaling. "
            "These cells are for display and must not be used as numeric operands."}


def _withhold_unrepresentable_amounts(task, rows, matrix, writes, evidence):
    """Keep independently proved report fields when Excel cannot store a numeric value."""
    from .workbooks import precision_issues
    op = task["operation"]
    if (not op.get("observed_scheme_listing") and "sales_return_report" not in op
            and "observed_comparison" not in op) or op.get("partial_output_contract") != 1:
        return
    issues = precision_issues(writes)
    if not issues:
        return
    top, left = coordinates(task["target"])
    offsets = query_output_offsets(op)
    for issue in issues:
        row, col = coordinates(issue["cell"])
        i, j = row-top, offsets.index(col-left)
        error = EvidenceError("unsupported", issue["reason"] + " The original decimal remains in the evidence.")
        matrix[i][j] = _unavailable_projection(rows[i], op["columns"][j], op, error)
    unavailable = {issue["cell"] for issue in issues}
    writes[:] = [write for write in writes if write["cell"] not in unavailable]
    evidence["unrepresentable_decimals"] = issues


def table_output(task, op, rows, evaluator):
    cols = op["columns"]
    need(cols, "ambiguous", "Output table has no columns")
    heads = [col["heading"] for col in cols]
    matrix = []
    types = []
    units = []
    if op.get("include_headers", True):
        matrix.append(heads)
        types.append([None] * len(cols))
        units.append([None] * len(cols))
    for row in rows:
        vals = []
        kinds = []
        quantities = []
        for col in cols:
            if "unresolved" in col:
                vals.append(_unavailable_projection(row, col, op))
                kinds.append(None)
                quantities.append(None)
                continue
            need(
                bool(col.get("field")) != bool(col.get("expression")),
                "ambiguous",
                "Projection needs exactly one field or expression",
            )
            try:
                value = ((require_value(row, col["field"]) if op.get("partial_output_contract") == 1 else projected_field(row, col))
                    if col.get("field") else evaluator(col["expression"],
                        _ProjectionBindings(row, op.get("constants", {})) if op.get("partial_output_contract") == 1
                        else {**row["values"], **op.get("constants", {})}, rounding=op.get("rounding")))
            except (EvidenceError, expressions.ExpressionError) as exc:
                vals.append(_unavailable_projection(row, col, op, _partial_projection_error(op, exc)))
                kinds.append(None)
                quantities.append(None)
                continue
            kind = col.get("value_type")
            unit = projection_output_unit(row, col)
            if value is None:
                kind = None
                unit = None
            elif isinstance(value, Decimal) or kind in ("decimal", "number") or unit is not None:
                value = decimal_string(number(value))
                kind = "decimal"
            vals.append(value)
            kinds.append(kind)
            quantities.append(unit)
        matrix.append(vals)
        types.append(kinds)
        units.append(quantities)
    from .ordering import sorted_matrices
    _known_order_keys(matrix, op)
    matrix, types, units = sorted_matrices(matrix, types, units, op)
    return grid(task, matrix, types, units, operation=op)


def group_filter_clauses(op, scope, independent=False):
    numeric = {"$aggregate", *(m["heading"] for m in op.get("measures", []))}
    filters = [{**clause, **({"value_type": "decimal"} if clause["field"] in numeric and "value_type" not in clause else {})}
               for clause in op.get("having", [])]
    return predicates({"filters": filters}, {}, independent=independent, bound_scope=scope)


def query_output(task, op, rows, total, evaluator, *, group_evidence=None, scope=None):
    which = task["kind"]
    if (
        not rows
        and which == "aggregate"
        and op.get("aggregate") in {"count", "count_nonblank", "count_distinct"}
        and not op.get("group_by")
    ):
        return scalar("0", task, "decimal", reduction_output_unit(rows, op))
    if which == "table" and not op.get("group_by"):
        return table_output(task, op, rows, evaluator)
    if op.get("group_by"):
        need(
            which == "aggregate",
            "unsupported",
            "Grouping requires an aggregate operation",
        )
        keys = op["group_by"]
        groups = {}
        for r in rows:
            identity = [require_value(r, k) for k in keys]
            groups.setdefault(canonical(identity), (identity, []))[1].append(r)
        mat = []
        types = []
        units = []
        if op.get("include_headers", True):
            headings = [m["heading"] for m in op["measures"]] if "measures" in op else [op.get("heading", op["aggregate"])]
            mat.append([*keys, *headings])
            types.append([None] * len(mat[0]))
            units.append([None] * len(mat[0]))
        clauses = group_filter_clauses(op, scope)
        for key, items in groups.values():
            key_cells = grouped_key_cells(items, keys, key)
            totals = ({m["heading"]:total(items, {**m, "rounding":op.get("rounding")}) for m in op["measures"]}
                      if "measures" in op else {"$aggregate":total(items, op)})
            quantity_units = ({m["heading"]: reduction_output_unit(items, m) for m in op["measures"]}
                              if "measures" in op else {"$aggregate": reduction_output_unit(items, op)})
            group = {"row": list(key), "values": {**dict(zip(keys, key)), **totals},
                     "units": {name: unit for name, unit in {
                         **{name: cell[2] for name, cell in zip(keys, key_cells)}, **quantity_units}.items() if unit is not None}}
            kept, _ = choose([group], clauses, {})
            if group_evidence is not None:
                group_evidence.append({"key": list(key), "rows":[r["row"] for r in items], "included": bool(kept)})
            if not kept:
                continue
            mat.append([*[cell[0] for cell in key_cells], *totals.values()])
            types.append([cell[1] for cell in key_cells] + ["decimal"] * len(totals))
            units.append([cell[2] for cell in key_cells] + list(quantity_units.values()))
        from .ordering import sorted_matrices
        mat, types, units = sorted_matrices(mat, types, units, op)
        return grid(task, mat, types, units, operation=op)
    need(rows, "missing", "No matching source records")
    if which == "aggregate":
        return scalar(total(rows, op), task, "decimal", reduction_output_unit(rows, op))
    if which == "lookup":
        need(
            len(rows) == 1, "ambiguous", "Lookup must resolve to exactly one source row"
        )
        val = require_value(rows[0], op["field"])
        kind = op.get("value_type")
        unit = percentages.checked_unit(op.get("unit"), rows[0].get("units", {}).get(op["field"]))
        if kind in ("number", "decimal") or unit is not None:
            val = decimal_string(number(val))
            kind = "decimal"
        return scalar(val, task, kind, unit)
    raise EvidenceError("unsupported", f"Unsupported query type {which}")


def rebuild_query_writes(task, op, selected, *, group_evidence=None, scope=None):
    """Reconstruct destination geometry, projections and reductions independently of the writer."""
    kind = task["kind"]
    groups = op.get("group_by", [])
    if kind == "lookup":
        need(
            len(selected) == 1, "ambiguous", "Lookup population must contain one record"
        )
        kind_hint = op.get("value_type")
        v = require_value(selected[0], op["field"])
        unit = percentages.checked_unit(op.get("unit"), selected[0].get("units", {}).get(op["field"]))
        if kind_hint in ("number", "decimal") or unit is not None:
            v = decimal_string(number(v))
            kind_hint = "decimal"
        typed_rows = [[(v, kind_hint, unit)]]
    elif kind == "aggregate" and not groups:
        typed_rows = [[(independently_total(selected, op), "decimal", reduction_output_unit(selected, op))]]
    elif kind == "aggregate":
        unique = {}
        for rec in selected:
            key = tuple(require_value(rec, name) for name in groups)
            # A Boolean and an integer which compare equal in Python still
            # represent different exact business identifiers.
            identity = tuple((type(value), value) for value in key)
            unique.setdefault(identity, (key, []))[1].append(rec)
        typed_rows = []
        if op.get("include_headers", True):
            headings = [m["heading"] for m in op["measures"]] if "measures" in op else [op.get("heading", op["aggregate"])]
            typed_rows.append([(h, None, None) for h in [*groups, *headings]])
        checked_filters = group_filter_clauses(op, scope, independent=True)
        for key, records in unique.values():
            key_cells = grouped_key_cells(records, groups, key)
            fields = dict(zip(groups, key))
            numeric_cells = []
            quantity_units = {name: cell[2] for name, cell in zip(groups, key_cells)}
            for measure in op.get("measures", [op]):
                label = measure["heading"] if "measures" in op else "$aggregate"
                fields[label] = independently_total(records, {**measure, "rounding":op.get("rounding")})
                unit = reduction_output_unit(records, measure)
                quantity_units[label] = unit
                numeric_cells.append((fields[label], "decimal", unit))
            accepted, _ = reconstruct_selection([{"row": list(key), "values": fields,
                                                  "units": {name: unit for name, unit in quantity_units.items() if unit is not None}}], checked_filters, {})
            if group_evidence is not None:
                group_evidence.append({"key":list(key), "rows":[r["row"] for r in records], "included":bool(accepted)})
            if accepted:
                typed_rows.append([*key_cells, *numeric_cells])
    elif kind == "table":
        specs = op["columns"]
        need(specs and not groups, "unsupported", "Unrecognized table projection")
        typed_rows = (
            [[(c["heading"], None, None) for c in specs]]
            if op.get("include_headers", True)
            else []
        )
        for rec in selected:
            record = []
            for col in specs:
                if "unresolved" in col:
                    record.append((_unavailable_projection(rec, col, op), None, None))
                    continue
                dtype = col.get("value_type")
                try:
                    if "expression" in col:
                        need(not col.get("field"), "ambiguous", "Multiple column definitions")
                        bindings = (_ProjectionBindings(rec, op.get("constants", {})) if op.get("partial_output_contract") == 1
                                    else {**rec["values"], **op.get("constants", {})})
                        value = expressions.evaluate_independent(col["expression"], bindings, rounding=op.get("rounding"))
                    else:
                        value = require_value(rec, col["field"]) if op.get("partial_output_contract") == 1 else projected_field(rec, col)
                except (EvidenceError, expressions.ExpressionError) as exc:
                    record.append((_unavailable_projection(rec, col, op, _partial_projection_error(op, exc)), None, None))
                    continue
                unit = projection_output_unit(rec, col)
                if value is None:
                    dtype = None
                    unit = None
                elif isinstance(value, Decimal) or dtype in ("number", "decimal") or unit is not None:
                    value = decimal_string(number(value))
                    dtype = "decimal"
                record.append((value, dtype, unit))
            typed_rows.append(record)
    else:
        raise EvidenceError("unsupported", f"Unexpected verification operation {kind}")
    from .ordering import sorted_typed_rows
    _known_order_keys([[value for value, _, _ in row] for row in typed_rows], op)
    typed_rows = sorted_typed_rows(typed_rows, op, independent=True)
    r, c = coordinates(task["target"].upper())
    offsets = query_output_offsets(op)
    writes = []
    for i, rec in enumerate(typed_rows, r):
        need(len(rec) == len(offsets), "ambiguous", "Verified output differs from declared physical columns")
        for ordinal, (value, kind_hint, unit) in enumerate(rec):
            j = c + offsets[ordinal]
            need(
                i <= 1048576 and j <= 16384,
                "unsupported",
                "Verified output exceeds worksheet grid",
            )
            if op.get("partial_output_contract") == 1 and _unknown_projection_value(value):
                continue
            write = {
                "sheet": task["sheet"],
                "cell": f"{get_column_letter(j)}{i}",
                "value": value,
                "kind": "value",
            }
            if kind_hint:
                write["value_type"] = kind_hint
            if unit is not None:
                need(kind_hint in ("decimal", "number") and value is not None, "ambiguous",
                     "Percentage units require an observed numeric output")
                write["unit"] = percentages.checked_unit(unit)
            writes.append(write)
    return (
        [[v for v, _, _ in row] for row in typed_rows]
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
        "structural_counts": table["metadata"].get("structural_counts", {}),
        "selected_rows": [r["row"] for r in rows],
        "excluded_rows": excluded,
        "selected_count": len(rows),
        "matching_records": len(rows),
        "source_count": table["row_count"],
        "scope": scope,
        "operation": op,
    }


# Bound examples in each diagnostic receipt while retaining whole-population counts.
_FAILURE_LOCATION_LIMIT = 100


def _projection_fields(node, evaluator, fields):
    """For a lazy IF, inspect only the chosen arm and its condition's inputs."""
    if node[0] == "variable":
        fields.add(node[1])
    elif node[0] in ("unary", "binary"):
        for child in node[2:]:
            _projection_fields(child, evaluator, fields)
    elif node[0] == "call":
        args = node[2]
        if node[1] == "IF" and len(args) == 3:
            _projection_fields(args[0], evaluator, fields)
            try:
                condition = evaluator.visit(args[0])
            except (ValueError, ArithmeticError):
                return
            if type(condition) is bool:
                _projection_fields(args[1] if condition else args[2], evaluator, fields)
        else:
            for child in args:
                _projection_fields(child, evaluator, fields)


def _missing_values(rows, op, table):
    fixed = set(op.get("group_by", []))
    fixed.update(m["field"] for m in op.get("measures", []) if m.get("field") and m["aggregate"] != "count")
    if op.get("field") and op.get("aggregate") != "count":
        fixed.add(op["field"])
    conditional = []
    for col in op.get("columns", []):
        if col.get("field"):
            fixed.add(col["field"])
        elif col.get("expression"):
            expr = col["expression"]
            if re.search(r"\bIF\s*\(", expr, re.I):
                conditional.append(expressions._Parser(expr).parse())
            else:
                fixed.update(expressions.inspect_expression(expr)["variables"])
    constants = op.get("constants", {})
    by_field, locations, missing_records = Counter(), [], 0
    known_fields, unmapped = set(table["columns"]), set()
    positions = table.get("metadata", {}).get("column_positions", {})
    for row in rows:
        fields = fixed
        if conditional:
            fields = set(fixed)
            evaluator = expressions._Evaluator({**row["values"], **constants}, False)
            for tree in conditional:
                _projection_fields(tree, evaluator, fields)
        missing = []
        unavailable = row.get("evidence", {}).get("unavailable_fields", {})
        for field in sorted(fields - constants.keys()):
            if field not in known_fields:
                unmapped.add(field)
                continue
            # A formula without a cached value or an extraction error is not a blank.
            if field not in unavailable and row["values"].get(field) in ("", None):
                missing.append(field)
        if missing:
            missing_records += 1
        for field in missing:
            by_field[field] += 1
            if len(locations) < _FAILURE_LOCATION_LIMIT:
                location = {"field": field, "row": row["row"]}
                if field in positions:
                    location["column"] = positions[field]
                    if table.get("metadata", {}).get("format") in ("xlsx", "xlsm"):
                        location["cell"] = address(row["row"], positions[field])
                if "page" in row.get("evidence", {}):
                    location["page"] = row["evidence"]["page"]
                locations.append(location)
    return {"missing_records": missing_records if not unmapped else None, "missing_mapped_records": missing_records,
            "unmapped_value_fields": sorted(unmapped), "missing_values_by_field": dict(by_field),
            "missing_locations": locations, "missing_locations_truncated": sum(by_field.values()) > len(locations)}


def _locate_source_blanks(evidence, inventory):
    """Enrich a plain source scan without guessing through joins or transformations."""
    op = evidence["operation"]
    relation = op["relation"]
    inputs = evidence.get("inputs", [])
    if (not evidence["missing_locations"] or relation.get("type") != "source" or len(inputs) != 1
            or any(key in op for key in ("observed_comparison", "sales_return_report", "observed_scheme_listing",
                                         "invoice_margin"))):
        return
    source = inputs[0]
    table = next((t for t in inventory["tables"] if t["id"] == source["id"]), None)
    if (not table or table["metadata"].get("format") not in {"xlsx", "xlsm"}
            or source["id"] != relation["table_id"]):
        return
    for location in evidence["missing_locations"]:
        refs = location["row"]
        column = source["column_positions"].get(source["fields"].get(location["field"]))
        if not column or len(refs) != 1 or refs[0][0] != source["id"]:
            continue
        row = refs[0][1]
        location.update(source_row=row, column=column, cell=address(row, column), sheet=source["sheet"])


def _failure_evidence(task, context, rows, excluded, *, relation_inputs=()):
    inventory = context.get("inventory", {})
    files, tables = inventory.get("files", []), inventory.get("tables", [])
    statuses = Counter(f.get("status", "unknown") for f in files)
    evidence = {"inventory_sha256": inventory.get("sha256"), "scope": context.get("scope", {}),
                "inventory": {"inventoried_files": len(files), "files_by_status": dict(statuses),
                              "readable_files": sum(statuses[k] for k in ("indexed", "text_only", "empty", "cached", "ok")),
                              "unsupported_files": statuses["unsupported"], "catalog_tables": len(tables),
                              "traversal_or_file_issues": len(inventory.get("errors", []))},
                "selection_complete": rows is not None, "matching_records": None, "missing_records": None}
    op = task.get("operation", {})
    table_id = op.get("table_id")
    table = next((t for t in tables if t.get("id") == table_id), None) if table_id else None
    # A completed relation can feed a failed calculation. Only its actual
    # input receipts establish what it read, including expanded families.
    examined = {entry["id"] for entry in relation_inputs}
    others, examples = 0, []
    for candidate in tables:
        if candidate is table or candidate.get("id") in examined:
            continue
        others += 1
        if len(examples) < 10:
            examples.append({k: candidate.get(k) for k in ("id", "path", "sheet")})
    evidence["other_catalog_tables_not_examined"] = others
    evidence["other_catalog_table_examples"] = examples
    if task.get("kind") not in ("aggregate", "lookup", "table"):
        return evidence
    evidence.update(table_id=table_id, operation=op, search_scope="the mapped table only")
    if table is None:
        return evidence
    evidence.update({k: table.get(k) for k in ("path", "sheet", "sha256", "index_sha256")})
    evidence["source_count"] = table.get("row_count")
    evidence["source_record_type"] = table.get("metadata", {}).get("record_type")
    if rows is None:
        return evidence
    evidence["matching_records"] = len(rows)
    # A direct-table calculation may fail after successful selection. Keep the
    # bounded review sample distinct from a complete, verified row population.
    evidence["selected_row_examples"] = [row["row"] for row in rows[:10]]
    evidence["excluded_counts"] = {k: len(v) for k, v in excluded.items()}
    available = _FAILURE_LOCATION_LIMIT
    excluded_examples = {}
    for key, row_numbers in excluded.items():
        if available:
            excluded_examples[key] = row_numbers[:available]
            available -= len(excluded_examples[key])
    evidence["excluded_rows"] = excluded_examples
    evidence["excluded_rows_truncated"] = sum(evidence["excluded_counts"].values()) > _FAILURE_LOCATION_LIMIT
    try:
        evidence.update(_missing_values(rows, op, table))
    except (ValueError, KeyError, TypeError, ArithmeticError, RecursionError):
        evidence["missing_scan_status"] = "Could not resolve every requested projection field"
    return evidence


def execute_task(task, context):
    from . import relations
    try:
        require_compatible_source_population(context.get("inventory", {}))
    except SourcePopulationIncompatible as exc:
        # Do not enter generic failure analysis: it would enumerate the same
        # already reduced row population which cannot be accepted for this run.
        return {"status": "unresolved", "category": exc.category, "reason": str(exc),
                "value": None, "writes": [], "evidence": {"population_compatibility": exc.details}}
    rows, excluded, evidence = None, None, None
    try:
        op = task["operation"]
        kind = task["kind"]
        validate_partial_table(op, kind)
        _partial_source_population(op, context)
        scope = context.get("scope", {})
        validate_task_grounding(task, context)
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
            unit = expression_output_unit(task, context) if kind == "expression" else None
            value, writes = scalar(value, task, unit=unit)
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
            if "relation" in op:
                rows, evidence = relations.select_relation(op, context, requirement_refs=task.get("requirement_refs", []))
                excluded = evidence["excluded_rows"]
            else:
                root = relations.compile_query(op, context["inventory"], check_fields=False)
                exclusions = relations.check_exclusions(op, context, root, requirement_refs=task.get("requirement_refs", []))
                table = table_for(op, context)
                need(not (set(op.get("constants", {})) & set(table["columns"])), "ambiguous", "Projection constants cannot replace source fields")
                clauses = predicates(op, scope)
                # A failed predicate can leave the generator in a traceback.
                # Release the source shard before reporting the failed task.
                with closing(iter_records(context["inventory"], table["id"])) as records:
                    rows, excluded = choose(records, clauses, op)
                require_observed_scope(table, excluded, clauses)
                evidence = lineage(table, rows, excluded, op, scope)
                if exclusions:
                    evidence["population_exclusions"] = exclusions
            groups = []
            value, writes = query_output(task, op, rows, aggregate, expressions.evaluate, group_evidence=groups, scope=scope)
            if _observed_listing(op) or "sales_return_report" in op:
                if _observed_listing(op):
                    _observed_decimals(task, context, rows, value, writes, evidence, verify=False)
                _return_percentages(task, context, value, writes, evidence, verify=False)
                _withhold_unrepresentable_amounts(task, rows, value, writes, evidence)
            if op.get("group_by"):
                evidence.update(groups=groups, output_records=sum(g["included"] for g in groups))
            if "ranking" in op:
                before = evidence.get("output_records", len(rows))
                after = len(value) - int(op.get("include_headers", True))
                evidence.update(output_records=after, ranking={**op["ranking"], "eligible": before, "excluded": before - after})
        unknown = partial_output_cells(task, op, value)
        if unknown:
            return {"status": "partial", "partial_output_contract": 1, "value": value, "writes": writes,
                "unresolved_cells": unknown, "evidence": _partial_evidence(evidence, op, value, unknown),
                "category": "partial_output", "reason": f"{len(unknown)} requested table cells remain explicitly unresolved."}
        return {
            "status": "computed",
            "value": value,
            "writes": writes,
            "evidence": evidence,
            **(
                {"outcome": "no_matching_records"}
                if (kind == "table" or op.get("group_by")) and evidence.get("output_records", evidence["matching_records"]) == 0
                else {}
            ),
        }
    except Exception as exc:
        partial = evidence
        relation_inputs = (partial or {}).get("inputs", ()) if rows is not None else ()
        evidence = _failure_evidence(task, context, rows, excluded, relation_inputs=relation_inputs)
        if "relation" in task.get("operation", {}):
            evidence.update(operation=task["operation"], search_scope="declared source relation and catalog coverage")
            if partial and rows is not None:
                evidence.update(partial)
                try:
                    columns = relations.validate_query_schema(task["operation"], context["inventory"])
                    evidence.update(_missing_values(rows, task["operation"], {"columns": columns}))
                    _locate_source_blanks(evidence, context["inventory"])
                except (ValueError, KeyError, TypeError, ArithmeticError):
                    evidence["missing_scan_status"] = "Could not resolve every requested projection field"
        if getattr(exc, "source_location", None):
            evidence["selection_error_location"] = exc.source_location
        reason = str(exc)
        if evidence.get("missing_records"):
            fields = ", ".join(sorted(evidence["missing_values_by_field"]))
            reason += (f". Missing required values in {evidence['missing_records']} of "
                       f"{evidence['matching_records']} matching records (fields: {fields}).")
            first = next(iter(evidence.get("missing_locations", ())), {})
            if first.get("cell"):
                reason += f" First missing source cell was {first['cell']}."
        return {
            "status": "unresolved",
            "category": getattr(
                exc,
                "category",
                "unsupported"
                if isinstance(exc, (ValueError, TypeError, KeyError, ArithmeticError))
                else "processing_failure",
            ),
            "reason": reason,
            "value": None,
            "writes": [],
            "evidence": evidence,
        }


def verify_task(task, result, context):
    from . import relations
    try:
        require_compatible_source_population(context.get("inventory", {}))
    except SourcePopulationIncompatible as exc:
        return {"passed": False, "category": exc.category, "reason": str(exc),
                "checks": [{"name": "source_population_compatibility", "passed": False}],
                "evidence": {"population_compatibility": exc.details}}
    checks = []

    def check(name, passed):
        checks.append({"name": name, "passed": bool(passed)})
        if not passed:
            raise EvidenceError("verification_failed", f"{name} failed")

    try:
        partial = result.get("status") == "partial"
        check("computed_or_explicit_partial", valid_partial_result(result) if partial else result.get("status") == "computed")
        op = task["operation"]
        validate_partial_table(op, task["kind"])
        _partial_source_population(op, context)
        scope = context.get("scope", {})
        validate_task_grounding(task, context)
        check("template_numeric_provenance", True)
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
            unit = expression_output_unit(task, context) if task["kind"] == "expression" else None
            expected, writes = scalar(calculated, task, unit=unit)
            evidence = {
                "operation": op,
                "variables": variables,
                "upstream": op.get("variables", {}),
                "scope": scope,
            }
            check("verified_dependency_lineage", result["evidence"] == evidence)
        else:
            commitment = context.get("verified_catalog_sha256")
            if commitment is None:
                relations.verify_catalog(context["inventory"])
            else:
                check("catalog_commitment", relations.catalog_commitment(context["inventory"]) == commitment)
            if "relation" in op:
                rows, evidence = relations.select_relation(op, context, verify=True, requirement_refs=task.get("requirement_refs", []))
                check("source_snapshot_and_index_hashes", True)
            else:
                root = relations.compile_query(op, context["inventory"], check_fields=False)
                exclusions = relations.check_exclusions(op, context, root, verify=True, requirement_refs=task.get("requirement_refs", []))
                table = table_for(op, context)
                need(not (set(op.get("constants", {})) & set(table["columns"])), "ambiguous", "Projection constants cannot replace source fields")
                files = {f["path"]: f for f in context["inventory"]["files"]}
                relations.verify_table(table, files, {})
                check("source_snapshot_and_index_hashes", True)
                clauses = predicates(op, scope, independent=True)
                with closing(iter_records(context["inventory"], table["id"])) as records:
                    rows, excluded = reconstruct_selection(records, clauses, op)
                check("population_reconciliation", len(rows) + sum(map(len, excluded.values())) == table["row_count"])
                require_observed_scope(table, excluded, clauses)
                evidence = lineage(table, rows, excluded, op, scope)
                if exclusions:
                    evidence["population_exclusions"] = exclusions
            groups = []
            expected, writes = rebuild_query_writes(task, op, rows, group_evidence=groups, scope=scope)
            if _observed_listing(op) or "sales_return_report" in op:
                if _observed_listing(op):
                    _observed_decimals(task, context, rows, expected, writes, evidence, verify=True)
                _return_percentages(task, context, expected, writes, evidence, verify=True)
                _withhold_unrepresentable_amounts(task, rows, expected, writes, evidence)
            unknown = partial_output_cells(task, op, expected)
            check("partial_output_completeness", partial == bool(unknown))
            if unknown:
                check("partial_output_contract", result.get("partial_output_contract") == 1)
                check("partial_output_description", result.get("category") == "partial_output"
                      and result.get("reason") == f"{len(unknown)} requested table cells remain explicitly unresolved.")
                check("unresolved_projection_cells", result.get("unresolved_cells") == unknown)
                evidence = _partial_evidence(evidence, op, expected, unknown)
            if op.get("group_by"):
                evidence.update(groups=groups, output_records=sum(g["included"] for g in groups))
            if "ranking" in op:
                before = evidence.get("output_records", len(rows))
                after = len(expected) - int(op.get("include_headers", True))
                check("ranking_population", min(op["ranking"]["count"], before) <= after <= before)
                evidence.update(output_records=after, ranking={**op["ranking"], "eligible": before, "excluded": before - after})
            if task["kind"] == "table" or op.get("group_by"):
                count = evidence.get("output_records", len(rows))
                check("matching_records_outcome", result.get("outcome") == ("no_matching_records" if count == 0 else None))
            check("scope_and_lineage", canonical(result["evidence"]) == canonical(evidence))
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
        if partial:
            check("partial_known_writes", canonical(actual) == canonical(writes))
            check("partial_geometry_and_unknowns", result["value"] == expected)
        elif isinstance(expected, list):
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
            **({"partial_output_contract": 1, "fully_verified": False} if partial else {}),
        }
    except Exception as exc:
        return {"passed": False, "checks": checks, "reason": str(exc),
                **({"verification_incomplete": True} if context.get("retained_verification")
                   and isinstance(exc, (OSError, sqlite3.Error)) else {})}


def final_formula_issues(template_path, results, tasks, *, cell_policy=None):
    """Recalculate accepted formula caches against the *complete* proposed workbook.

    This deliberately disregards the planner's dependency list. A correctly checked
    task can still be stale when another accepted table writes a non-anchor operand.
    The independent arithmetic path sees every authorized final write and therefore
    exposes missed graph edges before the workbook can be certified.
    """
    issues = []
    task_map = {t["id"]: t for t in tasks}
    receipts = {}
    for task_id, raw in results.items():
        receipt = raw.get("result", raw) if isinstance(raw, dict) else {}
        if receipt.get("status") in ("computed", "verified"):
            receipts[task_id] = receipt
    all_writes = [w for result in receipts.values() for w in result.get("writes", [])]
    policy = load_cell_input_policy(explicit=cell_policy)
    if policy is not None:
        policy = {**policy, "written_cells": sorted({_input_key(w["sheet"], w["cell"]) for w in all_writes})}
    global_result = {"status": "computed", "writes": all_writes, "value": "final workbook"}
    for task_id, receipt in receipts.items():
        task = receipt.get("effective_task") or task_map.get(task_id)
        if not task:
            continue
        try:
            validate_task_grounding(task, {"template_path": str(template_path)}, cell_policy=policy)
        except Exception as exc:
            issues.append({"task_id": task_id, "sheet": task["sheet"], "cell": task["target"],
                           "category": "final_input_provenance", "reason": str(exc)})
            continue
        formula_writes = [w for w in receipt.get("writes", []) if w.get("kind") == "formula"]
        for actual in formula_writes:
            try:
                final_task = {
                    **task,
                    "sheet": actual["sheet"],
                    "target": actual["cell"],
                    "depends_on": ["__final_workbook__"],
                    "operation": {"excel_formula": actual["value"], **({"rounding": task["operation"]["rounding"]} if task["operation"].get("rounding") else {})},
                }
                expected, expected_writes, _ = formula_result(
                    final_task,
                    {"template_path": str(template_path), "upstream": {"__final_workbook__": global_result}, "cell_input_policy": policy},
                    expressions.evaluate_independent,
                )
                if expected_writes[0].get("spill_anchor") or any(w.get("spill_anchor") for w in receipt["writes"]):
                    need(expected_writes == receipt["writes"], "final_formula_mismatch", "Final spill range or values differ.")
                cached = actual.get("cached_value")
                expected_type = expected_writes[0]["value_type"]
                if expected_type == "decimal":
                    same = cached is not None and number(cached) == number(expected)
                else:
                    same = type(cached) is type(expected) and cached == expected
                need(same and actual.get("value_type") == expected_type, "final_formula_mismatch", f"Cached formula value {cached!r} differs from final workbook calculation {expected!r}")
            except Exception as exc:
                issues.append({
                    "task_id": task_id, "sheet": actual["sheet"], "cell": actual["cell"],
                    "category": "final_formula_mismatch", "reason": str(exc),
                })
    return issues
