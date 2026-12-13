"""Version 1 declarative wire contracts and dependency analysis."""
import hashlib
import json
import math
import re
from collections import defaultdict
from datetime import date

KINDS = {"aggregate", "table", "lookup", "expression", "observation", "unresolved"}
CELL_KINDS = {"static", "blank", "output", "formula", "observation", "unresolved"}
ADDRESS = re.compile(r"[A-Za-z]{1,3}[1-9][0-9]{0,6}\Z")


class PlanError(ValueError):
    pass


def canonical(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise PlanError("Input must consist of finite JSON values") from exc


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def require(condition, message):
    if not condition:
        raise PlanError(message)


def named(value):
    return isinstance(value, str) and bool(value.strip())


def address(value):
    if not isinstance(value, str) or not ADDRESS.fullmatch(value):
        return False
    col, row = re.fullmatch(r"([A-Z]+)([0-9]+)", value.upper()).groups()
    index = 0
    for letter in col:
        index = 26 * index + ord(letter) - 64
    return index <= 16384 and int(row) <= 1048576


def valid_citation_location(ref):
    if "instruction_id" in ref:
        return "cell" not in ref and isinstance(ref["instruction_id"], str) and bool(re.fullmatch(r"[a-f0-9]{64}", ref["instruction_id"]))
    return address(ref.get("cell"))


def positive_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def valid_checks(verification):
    if not isinstance(verification, dict) or verification.get("passed") is not True:
        return False
    checks = verification.get("checks")
    return isinstance(checks, list) and bool(checks) and all(
        isinstance(c, dict) and ("passed" in c or "ok" in c) and c.get("passed", True) is True
        and c.get("ok", True) is True for c in checks
    )


def query_is_tabular(op):
    kind = op.get("type", op.get("kind"))
    return bool(op.get("group_by")) or (kind == "table" if kind else "columns" in op)


def query_output_offsets(op):
    """Ordered physical column offsets, relative to the table's first target."""
    if op.get("group_by"):
        require(isinstance(op["group_by"], list) and isinstance(op.get("measures", [None]), list),
                "Grouped output columns must be lists")
        count = len(op["group_by"]) + len(op.get("measures", [None]))
    else:
        require("columns" not in op or isinstance(op["columns"], list), "Output columns must be a list")
        count = len(op["columns"]) if "columns" in op else 1
    offsets = op.get("column_offsets", list(range(count)))
    require("column_offsets" not in op or query_is_tabular(op),
            "Explicit output column offsets require a tabular operation")
    require(isinstance(offsets, list) and len(offsets) == count and bool(offsets)
            and all(type(value) is int and 0 <= value < 16384 for value in offsets)
            and offsets[0] == 0 and all(left < right for left, right in zip(offsets, offsets[1:])),
            "Output column offsets must start at zero and give one increasing Excel column per output")
    return list(offsets)


def query_output_width(op):
    """Physical span, including any gaps; use offsets for actual ownership."""
    return query_output_offsets(op)[-1] + 1


def empty_table_result(result):
    evidence = result.get("evidence") if isinstance(result, dict) else None
    return (isinstance(evidence, dict) and result.get("outcome") == "no_matching_records"
            and result.get("writes") == [] and result.get("value") == []
            and type(evidence.get("matching_records")) is int
            and isinstance(evidence.get("selected_rows"), list)
            and evidence["matching_records"] == len(evidence["selected_rows"])
            and (not evidence["selected_rows"] or
                 (type(evidence.get("output_records")) is int and evidence["output_records"] == 0
                  and isinstance(evidence.get("groups"), list) and bool(evidence["groups"])
                  and all(isinstance(g, dict) and g.get("included") is False for g in evidence["groups"]))))


def valid_result(result):
    if (not isinstance(result, dict) or result.get("status") != "computed" or result.get("value") is None
            or result.get("partial_output_contract") is not None or result.get("unresolved_cells")
            or not isinstance(result.get("evidence"), dict) or not result["evidence"]
            or not isinstance(result.get("writes"), list) or (not result["writes"] and not empty_table_result(result))):
        return False
    seen = set()
    for write in result["writes"]:
        if (not isinstance(write, dict) or not named(write.get("sheet")) or not address(write.get("cell"))
                or write.get("kind") not in ("value", "formula") or "value" not in write):
            return False
        key = (write["sheet"].casefold(), write["cell"].upper())
        if key in seen:
            return False
        seen.add(key)
    return True


def valid_partial_result(result):
    """A checked subset is a separate receipt, never a successful task result."""
    if (not isinstance(result, dict) or result.get("status") != "partial"
            or type(result.get("partial_output_contract")) is not int or result["partial_output_contract"] != 1
            or result.get("category") != "partial_output" or not named(result.get("reason"))
            or not isinstance(result.get("value"), list) or not result["value"]
            or not isinstance(result.get("writes"), list) or not isinstance(result.get("evidence"), dict) or not result["evidence"]
            or not isinstance(result.get("unresolved_cells"), list) or not result["unresolved_cells"]):
        return False
    occupied = set()
    for write in result["writes"]:
        if (not isinstance(write, dict) or not named(write.get("sheet")) or not address(write.get("cell"))
                or write.get("kind") != "value" or "value" not in write or isinstance(write["value"], (dict, list))):
            return False
        key = (write["sheet"].casefold(), write["cell"].upper())
        if key in occupied:
            return False
        occupied.add(key)
    for cell in result["unresolved_cells"]:
        if (not isinstance(cell, dict) or not named(cell.get("sheet")) or not address(cell.get("cell"))
                or cell.get("category") not in {"missing", "ambiguous", "unsupported", "contradictory"}
                or not named(cell.get("reason")) or not named(cell.get("heading"))
                or not named(cell.get("requested_expression")) or not isinstance(cell.get("required_fields"), list)
                or type(cell.get("row_index")) is not int or cell["row_index"] < 0
                or type(cell.get("column_index")) is not int or cell["column_index"] < 0):
            return False
        key = (cell["sheet"].casefold(), cell["cell"].upper())
        if key in occupied:
            return False
        occupied.add(key)
    return True


def valid_partial_checks(verification):
    return (valid_checks(verification) and type(verification.get("partial_output_contract")) is int
            and verification["partial_output_contract"] == 1
            and verification.get("fully_verified") is False)


def validate_partial_table(op, kind):
    """Only final table projections can declare explicit unavailable outputs."""
    declared = "partial_output_contract" in op
    require(not declared or (kind == "table" and type(op["partial_output_contract"]) is int
                            and op["partial_output_contract"] == 1 and not op.get("group_by")),
            "Partial output contract 1 requires a final table projection")
    for column in op.get("columns", []):
        if not isinstance(column, dict) or "unresolved" not in column:
            continue
        value = column["unresolved"]
        require(declared and set(column) == {"heading", "unresolved"} and named(column.get("heading"))
                and isinstance(value, dict) and set(value) == {"category", "reason", "requested_expression", "required_fields"}
                and value.get("category") in {"missing", "ambiguous", "unsupported"}
                and named(value.get("reason")) and len(value["reason"]) <= 4000
                and named(value.get("requested_expression")) and len(value["requested_expression"]) <= 16000
                and isinstance(value.get("required_fields"), list) and all(named(field) for field in value["required_fields"])
                and len(value["required_fields"]) == len(set(value["required_fields"])),
                "An unresolved table column needs its original requested expression, required fields and explicit reason")
    return declared


def _validate_operation(op, kind, deps, ident):
    from .percentages import checked_unit
    from .ordering import validate_order
    from .predicate_tree import filter_leaves

    validate_partial_table(op, kind)

    if "where" in op:
        require(kind in {"aggregate", "table", "lookup"}, "Boolean selection requires a source query")
        list(filter_leaves(op["where"]))
    if "order_by" in op or "ranking" in op:
        validate_order(op)

    checked_unit(op.get("unit"))
    if "column_offsets" in op:
        query_output_offsets(op)
    constants = op.get("constants", {})
    refs = op.get("constant_refs", [])
    require(isinstance(constants, dict) and all(named(k) and type(v) in (str, int) for k, v in constants.items()),
            f"Invalid constant bindings for {ident}")
    require(isinstance(refs, list) and all(isinstance(r, dict) and named(r.get("name")) and named(r.get("sheet"))
            and address(r.get("cell")) and type(r.get("value")) in (str, int) for r in refs),
            f"Invalid constant references for {ident}")
    if "rounding" in op and op["rounding"] is not None:
        rule = op["rounding"]
        require(isinstance(rule, dict) and type(rule.get("places")) is int and abs(rule["places"]) <= 100
                and rule.get("mode") in ("half_even", "half_up", "down"), f"Invalid rounding policy for {ident}")
    if kind in ("expression", "observation"):
        bindings = op.get("variables", {})
        def valid_binding(selector):
            if isinstance(selector, dict):
                return (set(selector) == {"task", "sheet", "cell"} and named(selector["sheet"])
                        and address(selector["cell"]) and selector["task"] in deps)
            return named(selector) and selector in deps
        require(isinstance(bindings, dict) and all(named(k) and valid_binding(v) for k, v in bindings.items()),
                f"Variables must bind declared dependencies for {ident}")
    if kind == "expression":
        require(named(op.get("expression")) or named(op.get("excel_formula")), f"Missing expression for {ident}")
    elif kind == "observation":
        require(named(op.get("text")), f"Missing observation text for {ident}")
    elif kind == "unresolved":
        require(named(op.get("reason")) and named(op.get("category")), f"Missing unresolved reason or category for {ident}")
    else:
        from .relation_schema import validate_relation_spec
        validate_relation_spec(op)
        if "having" in op:
            require(kind == "aggregate" and op.get("group_by"), "having requires a grouped aggregate")
        fields = op.get("scope_fields", {})
        require(isinstance(fields, dict) and all(k in ("branch", "company", "date") and named(v)
                                                for k, v in fields.items()), f"Invalid scope fields for {ident}")
        grouping = op.get("group_by", [])
        require(isinstance(grouping, list) and all(named(v) for v in grouping) and len(grouping) == len(set(grouping))
                and (not grouping or kind == "aggregate"), f"Invalid group_by for {ident}")
        if kind == "aggregate" and "measures" not in op:
            require(op.get("aggregate") in ("sum", "count", "count_nonblank", "count_distinct", "min", "max", "average", "median"), f"Unknown aggregate for {ident}")
        if kind == "lookup" or (kind == "aggregate" and "measures" not in op and op["aggregate"] != "count"):
            require(named(op.get("field")), f"Missing source field for {ident}")
        if kind == "table":
            columns = op.get("columns")
            require(isinstance(columns, list) and columns and all(isinstance(c, dict) and named(c.get("heading")) and
                    ((named(c.get("field")) != named(c.get("expression"))) or "unresolved" in c) for c in columns), f"Invalid table projection for {ident}")
            for column in columns:
                checked_unit(column.get("unit"))


def validate_plan(plan):
    """Validate shape and logical identity. Graph defects are separately reportable."""
    canonical(plan)
    require(isinstance(plan, dict) and type(plan.get("version")) is int and plan["version"] == 1, "Unsupported plan version")
    require(isinstance(plan.get("template_sha256"), str) and re.fullmatch(r"[a-fA-F0-9]{64}", plan["template_sha256"]),
            "template_sha256 must be a SHA-256 digest")
    scope = plan.get("scope")
    require(isinstance(scope, dict), "scope must be an object")
    for key in ("branches", "aliases"):
        require(isinstance(scope.get(key, []), list) and all(named(s) for s in scope.get(key, [])), f"Invalid scope {key}")
    require(scope.get("company") is None or named(scope["company"]), "Invalid company scope")
    require(isinstance(scope.get("metadata", {}), dict), "Invalid scope metadata")
    for key in ("period_start", "period_end"):
        if scope.get(key) is not None:
            try:
                require(isinstance(scope[key], str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", scope[key]),
                        f"Invalid ISO date in {key}")
                date.fromisoformat(scope[key])
            except (TypeError, ValueError) as exc:
                raise PlanError(f"Invalid ISO date in {key}") from exc
    if scope.get("period_start") and scope.get("period_end"):
        require(scope["period_start"] <= scope["period_end"], "Inverted audit period")
    for key in ("cells", "tasks", "issues"):
        require(isinstance(plan.get(key), list), f"{key} must be a list")
    ids, targets = set(), set()
    for task in plan["tasks"]:
        require(isinstance(task, dict) and named(task.get("id")), "Task requires a nonempty id")
        ident = task["id"]
        require(ident not in ids, f"Duplicate task id {ident}")
        ids.add(ident)
        require(named(task.get("sheet")) and address(task.get("target")), f"Invalid target for {ident}")
        target = (task["sheet"].casefold(), task["target"].upper())
        require(target not in targets, f"Duplicate logical output {target}")
        targets.add(target)
        require(isinstance(task.get("kind"), str) and task["kind"] in KINDS, f"Unsupported task kind for {ident}")
        operation = task.get("operation")
        require(isinstance(operation, dict), f"Invalid operation for {ident}")
        discriminator = operation.get("type", operation.get("kind", task["kind"]))
        require(discriminator == task["kind"], f"Operation kind disagrees for {ident}")
        deps = task.get("depends_on")
        require(isinstance(deps, list) and all(named(d) for d in deps) and len(set(deps)) == len(deps),
                f"Invalid dependency list for {ident}")
        _validate_operation(operation, task["kind"], deps, ident)
        if query_is_tabular(operation):
            offset = query_output_offsets(operation)[-1]
            column = 0
            for letter in re.match(r"[A-Z]+", task["target"].upper()).group():
                column = column * 26 + ord(letter) - 64
            require(column + offset <= 16384, f"Output column positions exceed Excel bounds for {ident}")
        refs = task.get("requirement_refs")
        require(isinstance(refs, list) and all(isinstance(r, dict) and named(r.get("sheet"))
                and valid_citation_location(r) and isinstance(r.get("text"), str) for r in refs),
                f"Invalid requirement_refs for {ident}")
        if "timeout_seconds" in task:
            require(positive_number(task["timeout_seconds"]), f"Invalid timeout for {ident}")
        if "max_tool_calls" in task:
            require(type(task["max_tool_calls"]) is int and task["max_tool_calls"] >= 0, f"Invalid tool budget for {ident}")
        filters = operation.get("filters", [])
        from .predicate_tree import valid_filter_leaf
        require(isinstance(filters, list) and all(valid_filter_leaf(f) for f in filters), f"Invalid filters for {ident}")
        require(type(operation.get("deduplicate", False)) is bool, f"Invalid deduplication flag for {ident}")
    locations = set()
    for cell in plan["cells"]:
        require(isinstance(cell, dict) and named(cell.get("sheet")) and address(cell.get("cell")), "Invalid classified cell")
        require(isinstance(cell.get("kind"), str) and cell["kind"] in CELL_KINDS and isinstance(cell.get("reason"), str),
                "Invalid cell classification")
        key = (cell["sheet"].casefold(), cell["cell"].upper())
        require(key not in locations, f"Duplicate cell classification {key}")
        locations.add(key)
        if "task_id" in cell and cell["task_id"] is not None:
            require(isinstance(cell["task_id"], str) and cell["task_id"] in ids, f"Unknown classified task for {key}")


def graph_issues(tasks):
    """Find missing dependencies and strongly connected components without recursion."""
    graph = {t["id"]: t["depends_on"] for t in tasks}
    reverse = defaultdict(list)
    issues = {}
    for name, deps in graph.items():
        absent = [d for d in deps if d not in graph]
        if absent:
            issues[name] = ("dependency_blocked", "Missing dependencies: " + ", ".join(absent))
        for dep in deps:
            if dep in graph:
                reverse[dep].append(name)
    visited, order = set(), []
    for name in graph:
        if name in visited:
            continue
        visited.add(name)
        stack = [(name, iter(graph[name]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                order.append(node)
                stack.pop()
            elif child in graph and child not in visited:
                visited.add(child)
                stack.append((child, iter(graph[child])))
    visited.clear()
    for name in reversed(order):
        if name in visited:
            continue
        visited.add(name)
        stack, component = [name], []
        while stack:
            node = stack.pop()
            component.append(node)
            for child in reverse[node]:
                if child not in visited:
                    visited.add(child)
                    stack.append(child)
        if len(component) > 1 or name in graph[name]:
            message = "Cyclic dependency among " + ", ".join(sorted(component))
            for node in component:
                issues[node] = ("dependency_cycle", message)
    return issues
