"""Compile reviewed syntax into the application's existing financial contracts."""
from __future__ import annotations

import copy
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..contracts import fingerprint
from ..expressions import inspect_expression
from ..number_formats import SnapshotNumberFormats, analyze_number_format
from ..relation_schema import validate_query_schema
from .language import RuleError, aggregate, expression, field_key, heading_definition, normalized, parse_instruction
from .source_binding import SourceBinder


COMPILER_CONTRACT = 1


def unresolved(requirement, category, reason, *, clause=None, candidates=None):
    task = {"id": requirement["sheet"] + "!" + requirement["target"], "sheet": requirement["sheet"],
            "target": requirement["target"], "kind": "unresolved", "depends_on": [],
            "operation": {"type": "unresolved", "category": category, "reason": reason},
            "requirement_refs": copy.deepcopy(requirement["refs"]),
            "deterministic": {"compiler_contract": COMPILER_CONTRACT, "status": "unresolved"}}
    if clause is not None:
        task["deterministic"]["unparsed_clause"] = clause
    if candidates:
        task["deterministic"]["candidate_bindings"] = copy.deepcopy(candidates)
    return task


def _output_unit(template, requirement, index, expression_text, semantic_heading, declared=None):
    if declared:
        return declared
    if not re.search(r"%|\b(?:percentage|percent|ratio)\b", semantic_heading, re.I):
        return None
    if "/" not in expression_text and not expression_text.upper().startswith("PERCENT_POINTS("):
        return None
    sheet = next(sheet for sheet in template["sheets"] if sheet["name"] == requirement["sheet"])
    row, col = coordinate_to_tuple(requirement["target"])
    offsets = [column.get("column_offset", i) for i, column in enumerate(requirement.get("output_columns", []))]
    target = f"{get_column_letter(col + (offsets[index] if offsets else 0))}{row}"
    formatter = SnapshotNumberFormats(sheet, template.get("metadata", {}).get("number_formats", {}))
    fields = formatter.fields(target)
    if fields.get("number_format_status") != "resolved":
        raise RuleError("unsupported", "The effective output number format is unresolved.")
    analysis = analyze_number_format(fields.get("number_format"), "1")
    if analysis.get("status") != "resolved":
        raise RuleError("unsupported", "The current output format has unsupported numeric semantics.")
    if expression_text.upper().startswith("PERCENT_POINTS("):
        if analysis.get("percentage_scaling"):
            raise RuleError("contradictory", "The expression produces percentage points but the destination scales a fraction.")
        return "percent_points"
    # A ratio remains an exact fraction. General formatting may deliberately
    # display fractions; explicit PERCENT_POINTS requests produce points.
    return "fraction"


def _expression_task(requirement, intent, template):
    raw = intent.get("expression")
    if not raw:
        raise RuleError("unsupported", "No complete expression is defined for this output.")
    values = {}
    def replace(match):
        sheet = (match[1] or match[2] or requirement["sheet"]).replace("''", "'")
        cell = match[3].replace("$", "").upper()
        if sheet not in {item["name"] for item in template["sheets"]}:
            raise RuleError("ambiguous", "A calculation references an unknown current worksheet.")
        variable = "input_" + str(len(values))
        values[variable] = {"task": sheet + "!" + cell, "sheet": sheet, "cell": cell}
        return variable
    # Bracketed source headings are not silently reinterpreted as cell references.
    cell_pattern = r"(?<![\w\[])(?:(?:'((?:[^']|'')+)'|([A-Za-z_][\w .-]*))!)?(\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})(?![\w\]])"
    compiled = re.sub(cell_pattern, replace, raw)
    compiled = expression(compiled, [])
    info = inspect_expression(compiled)
    if set(info["variables"]) != set(values):
        raise RuleError("missing", "Scalar expressions must bind current worksheet outputs or verified dependencies; source aggregates need explicit separate requirements.")
    return {"type": "expression", "expression": compiled, "variables": values}, sorted({item["task"] for item in values.values()})


def _schema_fields(inventory, intent, guidance):
    fields = {field for table in inventory.get("tables", []) for field in table.get("columns", [])}
    fields.update(intent.get("aliases", {}))
    for hint in (guidance or {}).get("hints", []):
        if hint.get("trust") in {"user_approved", "engine_verified"}:
            fields.update(label["logical"] for label in hint.get("labels", []) if label.get("mapping_kind") == "field")
    return fields


def _prepare_definitions(intent, schema):
    raw = intent.get("definitions", {})
    names = set(raw)
    definitions = {}
    for label, text in raw.items():
        spec = aggregate(text)
        definitions[label] = {"aggregate": spec} if spec else {"expression": expression(text, schema | names)}
    return definitions


def _required_expression_fields(value):
    return set(inspect_expression(value)["variables"])


def _project_stage(relation, available, additions, *, units=None):
    columns = [{"heading": field, "field": field} for field in available if field not in additions]
    for label, expr in additions.items():
        columns.append({"heading": label, "expression": expr, "value_type": "decimal", **({"unit": units[label]} if (units or {}).get(label) else {})})
    return {"type": "project", "input": relation, "columns": columns}, [column["heading"] for column in columns]


def _bind_population(required, intent, binder, refs):
    joins = intent.get("joins", [])
    if not joins:
        return binder.bind(sorted(required), intent, refs)
    if not intent.get("source"):
        raise RuleError("unsupported", "A typed join needs an explicit current left dataset.")
    from ..relation_schema import relation_specs
    titles = [intent["source"], *(join["source"] for join in joins)]
    populations = [[table for table in binder.inventory.get("tables", []) if binder._label(table, title)] for title in titles]
    if any(not tables for tables in populations):
        raise RuleError("missing", "A named join input is not present in the current source catalog.")
    assignments = [set() for _ in titles]
    def belongs(field, tables):
        try:
            return all(binder.bind_field(field, table, intent.get("aliases")) for table in tables)
        except RuleError:
            return False
    for index, join in enumerate(joins, 1):
        for key in join["on"]:
            eligible = [i for i in range(index) if belongs(key["left"], populations[i])]
            prior = [i for i in eligible if key["left"] in assignments[i]]
            if prior:
                eligible = [prior[0]]
            if len(eligible) != 1:
                raise RuleError("ambiguous", "The left join key has no unique previous current input: " + key["left"])
            assignments[eligible[0]].add(key["left"])
            assignments[index].add(key["right"])
    for field in sorted(required):
        prior = [i for i, assigned in enumerate(assignments) if field in assigned]
        if prior:
            continue
        eligible = [index for index, tables in enumerate(populations) if belongs(field, tables)]
        if len(eligible) != 1:
            raise RuleError("ambiguous" if eligible else "missing", "A joined field must bind to exactly one named current input: " + field)
        assignments[eligible[0]].add(field)
    relation, exclusions = binder.bind(sorted(assignments[0]), intent, refs)
    available = set(next(node for node in relation_specs(relation) if node.get("type") == "source")["fields"])
    for index, join in enumerate(joins, 1):
        right, additional = binder.bind(sorted(assignments[index]), {**intent, "source": titles[index]}, refs)
        right_leaves = [node for node in relation_specs(right) if node.get("type") == "source"]
        renames = {name: "join" + str(index) + "." + name for name in right_leaves[0]["fields"] if name in available}
        for node in right_leaves:
            node["fields"] = {renames.get(name, name): physical for name, physical in node["fields"].items()}
            node["scope_fields"] = {dimension: renames.get(name, name) for dimension, name in node["scope_fields"].items()}
            if node.get("detail_key"):
                node["detail_key"]["fields"] = [renames.get(name, name) for name in node["detail_key"]["fields"]]
        keys = [{**key, "right": renames.get(key["right"], key["right"])} for key in join["on"]]
        if not all(key["left"] in available for key in keys):
            raise RuleError("ambiguous", "A chained join key does not identify a previous projected input.")
        relation = {"type": "join", "left": relation, "right": right, "how": join["how"], "on": keys, "cardinality": join["cardinality"]}
        if join["how"] not in {"semi", "anti"}:
            available.update(right_leaves[0]["fields"])
        exclusions.extend(additional)
    selected = {node["table_id"] for node in relation_specs(relation) if node.get("type") == "source"}
    return relation, [item for index, item in enumerate(exclusions) if item["table_id"] not in selected and item not in exclusions[:index]]


def _queries(requirement, intent, template, inventory, scope, guidance, advice, cancel):
    if requirement.get("columns_unresolved"):
        raise RuleError("ambiguous", requirement["columns_unresolved"])
    outputs = requirement.get("output_columns", [])
    output_labels = {}
    definitions = dict(intent.get("definitions", {}))
    for column in outputs:
        label, inline = heading_definition(column["heading"])
        output_labels[column["heading"]] = label
        if inline:
            if label in definitions:
                raise RuleError("contradictory", "The caption and heading both define the same output calculation.", clause=label)
            definitions[label] = inline
    if len({field_key(label) for label in output_labels.values()}) != len(output_labels):
        raise RuleError("ambiguous", "The current output headings define duplicate logical labels.")
    intent = {**intent, "definitions": definitions}
    schema = _schema_fields(inventory, intent, guidance)
    definitions = _prepare_definitions(intent, schema)
    declared_units = intent.get("units", {})
    kind = intent["kind"]
    grouped = bool(intent.get("group_by"))
    if not grouped and (intent.get("having") or intent.get("having_where")):
        raise RuleError("unsupported", "A HAVING condition needs a grouped output and cannot be dropped from a row selection.")
    grouped_projection = grouped and any(column["role"] == "value" for column in outputs)
    columns, measures, required = [], [], set()
    group_by = list(intent.get("group_by", []))
    required.update(group_by)
    if outputs:
        for index, column in enumerate(outputs):
            heading = column["heading"]
            label = output_labels[heading]
            definition = definitions.get(label)
            if grouped:
                if field_key(label) in {field_key(key) for key in group_by}:
                    required.add(label)
                    if grouped_projection:
                        columns.append({"heading": heading, "field": label})
                    continue
                spec = copy.deepcopy(definition.get("aggregate")) if definition and "aggregate" in definition else aggregate(label) if not definition else None
                if spec:
                    if spec.get("field"):
                        raw = spec["field"]
                        if field_key(raw) not in {field_key(field) for field in schema}:
                            computed = expression(raw, schema | set(definitions))
                            label = "calculation_" + fingerprint(computed)[:12]
                            definitions[label] = {"expression": computed}
                            spec["field"] = label
                        else:
                            required.add(raw)
                    measures.append({"heading": label, **spec})
                elif not definition or "expression" not in definition:
                    raise RuleError("unsupported", "A grouped output needs a stated aggregate or a complete derived expression.", clause=heading)
                if grouped_projection:
                    columns.append({"heading": heading, "field": label, "value_type": "decimal"})
            else:
                expr = definition.get("expression") if definition else None
                if definition and not expr:
                    raise RuleError("unsupported", "A row projection cannot silently apply an aggregate.", clause=heading)
                if expr:
                    columns.append({"heading": heading, "field": label, "value_type": "decimal"})
                else:
                    required.add(label)
                    columns.append({"heading": heading, "field": label})
    elif kind == "aggregate":
        if intent.get("field"):
            raw = intent["field"]
            if field_key(raw) in {field_key(field) for field in schema}:
                required.add(raw)
            else:
                expr = expression(raw, schema | set(definitions))
                derived = "calculation_" + fingerprint(expr)[:12]
                definitions[derived] = {"expression": expr}
                intent = {**intent, "field": derived}
    elif kind == "lookup":
        required.add(intent["field"])
    for clause in [*intent.get("filters", []), *intent.get("having", [])]:
        if clause["field"] not in {measure["heading"] for measure in measures}:
            required.add(clause["field"])
    def where_fields(node):
        if not node:
            return set()
        if "field" in node:
            return {node["field"]}
        return set().union(*(where_fields(child) for key in ("all", "any") for child in node.get(key, [])), where_fields(node.get("not")))
    required.update(where_fields(intent.get("where")))
    required.update(where_fields(intent.get("having_where")) - {measure["heading"] for measure in measures})
    required.update(intent.get("deduplicate_by", []))
    for label, definition in definitions.items():
        if "expression" in definition:
            required.update(_required_expression_fields(definition["expression"]))
    required.difference_update(definitions)
    required.update(measure["field"] for measure in measures if measure.get("field") and measure["field"] not in {key for key, value in definitions.items() if "expression" in value})
    binder = SourceBinder(inventory, scope, guidance=guidance, advice=advice, cancel=cancel)
    relation, exclusions = _bind_population(required, intent, binder, requirement["refs"])
    # All source dimensions are already applied at their own source leaves.
    from ..relation_schema import relation_specs
    leaves = [node for node in relation_specs(relation) if node.get("type") == "source"]
    selected_tables = [table for table in inventory.get("tables", []) if table["id"] in {leaf["table_id"] for leaf in leaves}]
    for population in {*intent.get("scope_fields_by_source", {}), *intent.get("date_basis_by_source", {})}:
        if not any(binder._label(table, population) for table in selected_tables):
            raise RuleError("missing", "A current source-specific declaration names an unselected or unavailable population: " + population)
    available = list(dict.fromkeys(field for node in leaves for field in node["fields"]))
    pending = {label: item["expression"] for label, item in definitions.items() if "expression" in item}
    units = dict(declared_units)
    for index, column in enumerate(outputs):
        label = output_labels[column["heading"]]
        if label in pending:
            unit = _output_unit(template, requirement, index, pending[label], label, units.get(label))
            if unit:
                units[label] = unit
    def predicate_leaves(node):
        if not node:
            return []
        if "field" in node:
            return [node]
        return [leaf for key in ("all", "any") for child in node.get(key, []) for leaf in predicate_leaves(child)] + predicate_leaves(node.get("not"))
    # Unit evidence applies to every Boolean branch. A disjunction is never an
    # escape from the ambiguity check on a raw numeric percentage field.
    for clause in [*intent.get("filters", []), *intent.get("having", []), *predicate_leaves(intent.get("where")), *predicate_leaves(intent.get("having_where"))]:
        if clause.get("value_type") in {"percentage", "percent_points"}:
            field = clause["field"]
            if units.get(field) not in {"fraction", "percent_points"}:
                raise RuleError("ambiguous", "A percentage comparison needs current fraction/percentage-point evidence or an explicit ratio calculation.", clause=field)
            if clause["value_type"] == "percent_points":
                if units[field] != "percent_points":
                    raise RuleError("contradictory", "A percentage-point threshold conflicts with a fraction-valued field.")
                clause["value_type"] = "decimal"
    post_names = {measure["heading"] for measure in measures} if grouped else set()
    while True:
        additional = {label for label, expr in pending.items() if _required_expression_fields(expr) & post_names}
        if additional <= post_names:
            break
        post_names.update(additional)
    post_pending = {label: expr for label, expr in pending.items() if label in post_names}
    pending = {label: expr for label, expr in pending.items() if label not in post_names}
    def apply_pending(current, fields, expressions):
        while expressions:
            ready = {label: expr for label, expr in expressions.items() if _required_expression_fields(expr) <= set(fields)}
            if not ready:
                raise RuleError("dependency_blocked", "Calculated fields contain a cycle or an unbound current operand.", candidates=list(expressions))
            current, fields = _project_stage(current, fields, ready, units=units)
            for label in ready:
                del expressions[label]
        return current, fields
    relation, available = apply_pending(relation, available, pending)
    def apply_units(current, fields):
        physical_units = {field: unit for field, unit in units.items() if field in fields and field not in definitions}
        if physical_units:
            return {"type": "project", "input": current, "columns": [
                {"heading": field, "field": field, **({"value_type": "decimal", "unit": physical_units[field]} if field in physical_units else {})}
                for field in fields]}
        return current
    relation = apply_units(relation, available)
    if grouped_projection:
        stage = {"type": "group", "input": relation, "group_by": group_by, "measures": measures,
                 "filters": copy.deepcopy(intent.get("filters", []))}
        for key in ("rounding", "deduplicate_by", "where"):
            if intent.get(key):
                stage[key] = copy.deepcopy(intent[key])
        relation, available = stage, [*group_by, *(measure["heading"] for measure in measures)]
        relation, available = apply_pending(relation, available, post_pending)
    elif post_pending:
        raise RuleError("unsupported", "A derived grouped result needs a fully inventoried final projection.")
    # The source projection already binds physical-field units before selection.
    operation = {"type": "table" if grouped_projection else "aggregate" if grouped else kind, "relation": relation,
                 "filters": copy.deepcopy(intent.get("having", []) if grouped_projection else intent.get("filters", []))}
    if exclusions:
        operation["population_exclusions"] = exclusions
    selection_tree = intent.get("having_where") if grouped_projection else intent.get("where")
    if selection_tree:
        operation["where"] = copy.deepcopy(selection_tree)
    if intent.get("rounding"):
        operation["rounding"] = copy.deepcopy(intent["rounding"])
    if intent.get("deduplicate_by") and not grouped_projection:
        operation["deduplicate_by"] = list(intent["deduplicate_by"])
    if outputs:
        operation["include_headers"] = False
        operation["column_offsets"] = [column.get("column_offset", i) for i, column in enumerate(outputs)]
    if grouped_projection:
        operation["columns"] = columns
    elif grouped:
        if not measures:
            raise RuleError("unsupported", "Grouped output has no independently inventoried measure columns.")
        operation.update(group_by=group_by, measures=measures)
        if intent.get("having"):
            operation["having"] = copy.deepcopy(intent["having"])
    elif kind == "table":
        if not columns:
            raise RuleError("ambiguous", "A detail report needs all its current output headings.")
        operation["columns"] = columns
    elif kind == "aggregate":
        operation["aggregate"] = intent["aggregate"]
        if intent.get("field"):
            operation["field"] = intent["field"]
    elif kind == "lookup":
        operation["field"] = intent["field"]
    if intent.get("order_by"):
        headings = {column["heading"] for column in outputs}
        numeric = {column["heading"] for column in columns if column.get("value_type") == "decimal"} | {measure["heading"] for measure in measures}
        order_by = []
        for order in intent["order_by"]:
            display = next((heading for heading, label in output_labels.items() if label == order["field"]), order["field"])
            if display not in headings:
                raise RuleError("missing", "The requested sort field is not a displayed output.", clause=order["field"])
            order_by.append({**order, "field": display, "value_type": "decimal" if display in numeric or order["field"] in numeric else "exact"})
        operation["order_by"] = order_by
    validate_query_schema(operation, inventory)
    return operation, [item for item in binder.receipts if item["table_id"] in {leaf["table_id"] for leaf in leaves}]


def intent_from_requirement(requirement, scope):
    from .template_semantics import DESTINATION, SCOPE_LABELS
    heading_refs = [ref for column in requirement.get("output_columns", []) for ref in column.get("refs", [])]
    captions = []
    for ref in requirement.get("refs", []):
        if ref in heading_refs:
            continue
        text = ref["text"].strip()
        if normalized(text.split(":", 1)[0]) in SCOPE_LABELS or re.fullmatch(r"[+\-]?[0-9.,]+", text):
            continue
        destination = DESTINATION.search(text)
        if destination:
            target_sheet = (destination["quoted"] or destination["plain"] or ref["sheet"]).replace("''", "'")
            target_cell = destination["cell"].replace("$", "").upper()
            if (target_sheet, target_cell) != (requirement["sheet"], requirement["target"]):
                continue
            text = text[:destination.start()].strip()
        if text and text not in captions:
            captions.append(text)
    if not captions:
        raise RuleError("unsupported", "The reviewed requirement has no directly compilable original caption; an interpretation is still required.")
    return parse_instruction("; ".join(captions), scope=scope)


def compile_requirement(requirement, template, inventory, scope, *, intent=None, guidance=None, advice=None, cancel=None):
    """Return one accountable ordinary task, including explicit unsupported cases."""
    try:
        from .source_binding import scoped_guidance
        guidance = scoped_guidance(guidance, scope)
        intent = copy.deepcopy(intent) if intent is not None else intent_from_requirement(requirement, scope)
        if intent.get("error"):
            raise RuleError(intent["error"]["category"], intent["error"]["reason"], clause=intent["error"].get("clause"))
        reused_method = None
        if intent["kind"] == "approved_method":
            candidates = [hint for hint in (guidance or {}).get("hints", []) if hint.get("id") == intent["method_id"]
                          and hint.get("trust") in {"user_approved", "engine_verified"} and hint.get("layer") == "procedural"]
            if len(candidates) != 1:
                raise RuleError("missing", "The named method is not uniquely available as approved, scoped procedural memory.")
            hint = candidates[0]
            pattern = hint.get("pattern", {})
            if (pattern.get("kind") != "aggregate" or pattern.get("aggregate") not in {"sum", "count", "min", "max", "average"}
                    or pattern.get("grouping") or pattern.get("dependency_slots") or len(pattern.get("filters", [])) != len(intent.get("filters", []))):
                raise RuleError("unsupported", "The approved method needs additional current bindings or a more detailed supported procedure.")
            intent = {**intent, "kind": "aggregate", "aggregate": pattern["aggregate"]}
            if pattern["aggregate"] == "count":
                intent.pop("field", None)
            reused_method = {"id": hint["id"], "version": hint.get("version"), "pattern_sha256": fingerprint(pattern),
                             "binding_policy": "All operands, predicates, scope and output are freshly bound from the current template and source."}
        if intent["kind"] == "expression":
            operation, dependencies = _expression_task(requirement, intent, template)
            bindings = []
        else:
            operation, bindings = _queries(requirement, intent, template, inventory, scope, guidance, advice, cancel)
            dependencies = []
        return {"id": requirement["sheet"] + "!" + requirement["target"], "sheet": requirement["sheet"], "target": requirement["target"],
                "kind": operation["type"], "depends_on": dependencies, "operation": operation,
                "requirement_refs": copy.deepcopy(requirement["refs"]),
                "deterministic": {"compiler_contract": COMPILER_CONTRACT, "status": "compiled", "clause_coverage": intent.get("coverage", []),
                                  "bindings": bindings, "rules_sha256": fingerprint(intent), **({"reused_method": reused_method} if reused_method else {})}}
    except (RuleError, ValueError) as exc:
        return unresolved(requirement, getattr(exc, "category", "unsupported"), str(exc), clause=getattr(exc, "clause", None), candidates=getattr(exc, "candidates", []))
