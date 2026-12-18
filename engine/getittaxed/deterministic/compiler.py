"""Compile reviewed syntax into the application's existing financial contracts."""
from __future__ import annotations

import copy
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..contracts import fingerprint
from ..expressions import inspect_expression
from ..number_formats import SnapshotNumberFormats, analyze_number_format
from ..relation_schema import validate_query_schema, measure_fields, NUMERIC_MEASURE_FUNCTIONS
from .language import RuleError, aggregate, expression, field_key, heading_definition, normalized, parse_instruction
from .source_binding import SourceBinder


COMPILER_CONTRACT = 21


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
    fields.update(m["heading"] for spec in intent.get("source_groups", {}).values() for m in spec["measures"])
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
        comparison = intent.get("single_comparisons", {}).get(label)
        kind = intent.get("definition_types", {}).get(label, "text" if comparison else "exact" if spec and spec["aggregate"] == "single" else "decimal")
        definitions[label]["value_type"] = kind
        if spec and spec["aggregate"] == "single":
            spec["value_type"] = kind
        if comparison:
            if not spec or spec["aggregate"] != "single" or kind != "text":
                raise RuleError("unsupported", "Case/whitespace consensus requires a named single text measure.", clause=label)
            spec["comparison"] = comparison
        if label in intent.get("window_groups", {}):
            if not spec or label in schema:
                raise RuleError("ambiguous", "A partitioned measure needs an aggregate and a new unambiguous logical heading.", clause=label)
            definitions[label]["partition_by"] = intent["window_groups"][label]
    if set(intent.get("single_comparisons", {})) - set(definitions):
        raise RuleError("missing", "A consensus normalization clause names no current single-value calculation.")
    return definitions


def _required_expression_fields(value):
    return set(inspect_expression(value)["variables"])


def _predicate_fields(node):
    if not node:
        return set()
    if "field" in node:
        return {node["field"], *([node["value_field"]] if node.get("value_field") else [])}
    return set().union(*(_predicate_fields(child) for key in ("all", "any") for child in node.get(key, [])),
                       _predicate_fields(node.get("not")))


def _plain_operand(raw, schema):
    return (field_key(raw) in {field_key(name) for name in schema}
            or bool(re.fullmatch(r"\[[^\[\]\r\n]+\]", raw))
            or bool(re.fullmatch(r"[A-Za-z_][\w .]*", raw))
            and not re.search(r"\b(?:minus|plus|times|divided|multiplied|difference|ratio|product|sum)\b", raw, re.I))


def _definition_dependencies(label, definitions, schema, trail=()):
    if label not in definitions:
        return {label}
    if label in trail:
        raise RuleError("dependency_blocked", "Calculated fields contain a cycle.", candidates=[*trail, label])
    definition = definitions[label]
    if "aggregate" in definition:
        raw = definition["aggregate"].get("field")
        if not raw:
            return set(definition.get("partition_by", []))
        if _plain_operand(raw, schema):
            # A measure named Sales = sum of Sales binds the original physical
            # Sales input; its own output is not a recursive aggregate operand.
            return {raw.strip("[] "), *definition.get("partition_by", [])}
        fields = _required_expression_fields(expression(raw, schema | set(definitions)))
    else:
        fields = _required_expression_fields(definition["expression"])
    return set().union(*(_definition_dependencies(field, definitions, schema, (*trail, label)) for field in fields))


def _inline_final_expression(text, definitions, eligible, trail=()):
    # language.expression has already bracketed every recognized named
    # definition. Preserve string literals and inline only exact bound names.
    pieces = re.split(r'("(?:[^"]|"")*")', text)
    def replace(match):
        label = match[1]
        if label not in eligible:
            return match[0]
        if label in trail:
            raise RuleError("dependency_blocked", "Final calculated fields contain a cycle.", candidates=[*trail, label])
        return "(" + _inline_final_expression(definitions[label]["expression"], definitions, eligible, (*trail, label)) + ")"
    for index in range(0, len(pieces), 2):
        pieces[index] = re.sub(r"\[([^\[\]\r\n]+)\]", replace, pieces[index])
    result = "".join(pieces)
    inspect_expression(result)
    return result


def _project_stage(relation, available, additions, *, units=None, types=None):
    columns = [{"heading": field, "field": field} for field in available if field not in additions]
    for label, expr in additions.items():
        columns.append({"heading": label, "expression": expr, "value_type": (types or {}).get(label, "decimal"), **({"unit": units[label]} if (units or {}).get(label) else {})})
    return {"type": "project", "input": relation, "columns": columns}, [column["heading"] for column in columns]


def _named_group_measure(label, spec, definitions, schema, required):
    spec = copy.deepcopy(spec)
    if spec.get("field"):
        raw = spec["field"]
        if _plain_operand(raw, schema):
            required.add(raw)
        else:
            computed = expression(raw, schema | set(definitions))
            info = inspect_expression(computed)
            if spec["aggregate"] in {"sum", "min", "max", "average", "median"} and not info["strings"] and set(info["functions"]) <= NUMERIC_MEASURE_FUNCTIONS:
                # Numeric row arithmetic belongs inside the aggregate's source
                # availability check; a missing cost cannot erase other groups.
                spec.pop("field")
                spec["expression"] = computed
                required.update(info["variables"])
            else:
                intermediate = "calculation_" + fingerprint(computed)[:12]
                definitions[intermediate] = {"expression": computed}
                spec["field"] = intermediate
    return {"heading": label, **spec}


def _selection_leaves(intent):
    def leaves(node):
        if not node:
            return
        if "field" in node:
            yield node
        for gate in ("all", "any"):
            for child in node.get(gate, []):
                yield from leaves(child)
        yield from leaves(node.get("not"))
    yield from intent.get("filters", [])
    yield from intent.get("having", [])
    yield from leaves(intent.get("where"))
    yield from leaves(intent.get("having_where"))


def _filter_reference(template, ref, owner):
    """Resolve the current workbook name in the requesting sheet's scope."""
    from ..workbook_references import resolve_formula_reference
    if "name" not in ref:
        from ..workbooks import bounds
        sheet = ref.get("sheet") or owner
        matches = [item["name"] for item in template["sheets"] if item["name"].casefold() == sheet.casefold()]
        try:
            bounds(ref["cell"])
        except ValueError as exc:
            raise RuleError("dependency_blocked", "The filter input is outside the workbook grid.", clause=ref["cell"]) from exc
        if len(matches) != 1:
            raise RuleError("dependency_blocked", "The filter input worksheet is absent or ambiguous.", clause=sheet)
        return {"sheet": matches[0], "cell": ref["cell"]}
    name = ref["name"]
    try:
        resolved = resolve_formula_reference(template, name, owner)
    except ValueError as exc:
        raise RuleError("dependency_blocked", str(exc), clause=name) from exc
    if (not resolved.get("definitions") or "table" in resolved
            or "range" not in resolved or ":" in resolved["range"]):
        raise RuleError("ambiguous", "A named filter parameter must identify a single fixed worksheet cell.",
                        clause=name)
    return {"name": name, "definitions": resolved["definitions"],
            "sheet": resolved["sheet"], "cell": resolved["range"]}


def _bound_filter_cells(intent, requirement, template):
    from decimal import Decimal
    from ..percentages import percentage_literal
    cells = {(sheet["name"], cell["address"]): cell for sheet in template["sheets"] for cell in sheet["cells"]}
    refs = copy.deepcopy(requirement["refs"])
    for selection in [intent, *intent.get("source_selections", {}).values()]:
        ranges = {}
        for clause in _selection_leaves(selection):
            if "value_cell" in clause:
                from openpyxl.styles.numbers import is_datetime, is_timedelta_format
                requested = clause.pop("value_cell")
                mode = requested.get("value_type", "decimal")
                ref = _filter_reference(template, requested, requirement["sheet"])
                sheet, address = ref["sheet"], ref["cell"]
                cell = cells.get((sheet, address), {})
                current_sheet = next(item for item in template["sheets"] if item["name"] == sheet)
                formats = SnapshotNumberFormats(current_sheet, template.get("metadata", {}).get("number_formats", {}))
                format_fields = formats.fields(address)
                if mode == "date":
                    from ..template_calendar_input import date_input
                    try:
                        value = date_input(cell, format_fields, current_sheet, address, template)
                    except (ValueError, OverflowError) as exc:
                        raise RuleError("dependency_blocked", str(exc), clause=sheet + "!" + address) from exc
                else:
                    if cell.get("formula") or cell.get("data_type") != "n" or cell.get("value") is None:
                        raise RuleError("dependency_blocked", "A filter bound needs a current numeric input cell; formulas and output dependencies require their verified results.", clause=sheet + "!" + address)
                    from ..numeric_literals import parse_number_literal
                    value = parse_number_literal(str(cell["value"]))
                    if value is None:
                        raise RuleError("ambiguous", "The referenced threshold is not a finite exact numeric input.")
                    if format_fields.get("number_format_status") != "resolved":
                        raise RuleError("unsupported", "The referenced threshold's current number format is unresolved.")
                    semantics = analyze_number_format(format_fields.get("number_format"), value)
                    if semantics.get("status") != "resolved":
                        raise RuleError("unsupported", "The referenced threshold's current numeric display semantics are unresolved.")
                    code = semantics.get("section_code")
                    if code and (is_datetime(code) or is_timedelta_format(code)):
                        raise RuleError("ambiguous", "A date/time-formatted cell is not an ordinary numeric threshold; declare the intended calendar comparison.")
                    if semantics.get("percentage_scaling") and intent.get("units", {}).get(clause["field"]) != "fraction":
                        raise RuleError("ambiguous", "A percentage-formatted threshold cell requires a current fraction unit declaration for its compared field.")
                original = {"sheet": sheet, "cell": address, "text": str(cell["value"])}
                if original not in refs:
                    refs.append(original)
                intent.setdefault("filter_parameters", []).append({**ref, "field": clause["field"],
                                                                    "op": clause["op"], "value": value,
                                                                    **({"value_type": "date"} if mode == "date" else {})})
                clause.update(value=value, value_type=mode)
            if pair := clause.pop("range_pair", None):
                unit = intent.get("units", {}).get(clause["field"])
                kind = clause["value_type"]
                if kind == "date":
                    from ..calendar_math import resolve_date_bound
                    try:
                        magnitude = resolve_date_bound(clause["value"], {})
                    except ValueError as exc:
                        raise RuleError("unsupported", "Mixed workbook date ranges need a fixed calendar-day endpoint.", clause=pair) from exc
                elif kind == "percentage":
                    if unit not in {"fraction", "percent_points"}:
                        raise RuleError("ambiguous", "A mixed percentage range needs an explicit fraction or percentage-point field unit.")
                    magnitude = percentage_literal(clause["value"])
                    if unit == "percent_points":
                        sign, digits, exponent = magnitude.as_tuple()
                        magnitude = Decimal((sign, digits, exponent + 2))
                elif kind == "percent_points":
                    if unit != "percent_points":
                        raise RuleError("contradictory", "A percentage-point range requires a percentage-point source field.")
                    magnitude = Decimal(clause["value"])
                else:
                    magnitude = Decimal(clause["value"])
                ranges.setdefault(pair, {})[clause["op"]] = magnitude
        for pair, endpoints in ranges.items():
            if (set(endpoints) != {"ge", "le"} or type(endpoints["ge"]) != type(endpoints["le"])
                    or endpoints["ge"] > endpoints["le"]):
                raise RuleError("contradictory", "The current workbook range has reversed or missing bounds.", clause=pair)
    return {**requirement, "refs": refs}


def _rename_relation(relation, mapping):
    from ..relation_schema import relation_specs
    for node in relation_specs(relation):
        if node["type"] == "source":
            node["fields"] = {mapping.get(name, name): physical for name, physical in node["fields"].items()}
            node["scope_fields"] = {dimension: mapping.get(name, name) for dimension, name in node.get("scope_fields", {}).items()}
            if node.get("detail_key"):
                node["detail_key"]["fields"] = [mapping.get(name, name) for name in node["detail_key"]["fields"]]
        if node.get("deduplicate_by"):
            node["deduplicate_by"] = [mapping.get(name, name) for name in node["deduplicate_by"]]
        for column in node.get("columns", []):
            column["heading"] = mapping.get(column["heading"], column["heading"])
            if "field" in column:
                column["field"] = mapping.get(column["field"], column["field"])
        for leaf in _selection_leaves(node):
            for key in ("field", "value_field"):
                if key in leaf:
                    leaf[key] = mapping.get(leaf[key], leaf[key])


def _relation_output_fields(node):
    """Logical output grain of compiler-built finite relation stages."""
    kind = node["type"]
    if kind == "source":
        return list(node["fields"])
    if kind == "union":
        return _relation_output_fields(node["inputs"][0])
    if kind == "group":
        return [*node["group_by"], *(m["heading"] for m in node["measures"])]
    if kind == "project":
        return [column["heading"] for column in node["columns"]]
    if kind == "join":
        left = _relation_output_fields(node["left"])
        return left if node["how"] in {"semi", "anti"} else [*left, *_relation_output_fields(node["right"])]
    raise RuleError("unsupported", "Unrecognized compiler relation output grain.")


def _bind_population(required, intent, binder, refs):
    joins = intent.get("joins", [])
    if not joins:
        if intent.get("source_groups"):
            raise RuleError("unsupported", "Source-local reduction requires an explicit join.")
        return binder.bind(sorted(required), intent, refs)
    if not intent.get("source"):
        raise RuleError("unsupported", "A typed join needs an explicit current left dataset.")
    from ..relation_schema import relation_specs
    titles = [intent["source"], *(join["source"] for join in joins)]
    populations = [[table for table in binder.inventory.get("tables", []) if binder._label(table, title)] for title in titles]
    if any(not tables for tables in populations):
        raise RuleError("missing", "A named join input is not present in the current source catalog.")
    groups = {}
    for population, spec in intent.get("source_groups", {}).items():
        matches = [index for index, title in enumerate(titles) if normalized(title) == normalized(population)]
        if len(matches) != 1 or matches[0] in groups:
            raise RuleError("ambiguous", "A source summary must identify exactly one named join input.", clause=population)
        groups[matches[0]] = spec
    if groups:
        if any(join.get("as_of") for join in joins) or intent.get("window_groups"):
            raise RuleError("unsupported", "Source-local summaries cannot silently change effective-date or window semantics.")
        ids = [table["id"] for tables in populations for table in tables]
        if len(set(ids)) != len(ids):
            raise RuleError("ambiguous", "Pre-join summaries require distinct physical input populations.")
        headings = [m["heading"] for spec in groups.values() for m in spec["measures"]]
        if len(set(map(field_key, headings))) != len(headings):
            raise RuleError("ambiguous", "Pre-join measure names must distinguish their source populations.")
    assignments = [set() for _ in titles]
    def group_fields(spec):
        return [*spec["group_by"], *(m["heading"] for m in spec["measures"])]
    def belongs(field, index):
        if index in groups:
            return field in group_fields(groups[index])
        try:
            return all(binder.bind_field(field, table, intent.get("aliases")) for table in populations[index])
        except RuleError:
            return False
    def bind_input(index):
        group = groups.get(index)
        fields = assignments[index]
        if group:
            if not fields <= set(group_fields(group)):
                raise RuleError("missing", "A join or output uses a field outside its declared pre-join grain.",
                                candidates=sorted(fields - set(group_fields(group))))
            fields = set(group["group_by"]) | set().union(*(measure_fields(m) for m in group["measures"]))
        relation, excluded = binder.bind(sorted(fields), {**intent, "source": titles[index],
                                         "validity_master": bool(index and joins[index-1].get("as_of"))}, refs)
        if group:
            relation = {"type": "group", "input": relation, **copy.deepcopy(group)}
        return relation, excluded
    for index, join in enumerate(joins, 1):
        if validity := join.get("as_of"):
            if index != 1:
                raise RuleError("unsupported", "Join effective-dated records directly to their original events.")
            assignments[0].add(validity["event"])
            assignments[index].update((validity["start"], validity["end"]))
        for key in join["on"]:
            eligible = [i for i in range(index) if belongs(key["left"], i)]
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
        eligible = [index for index in range(len(populations)) if belongs(field, index)]
        if len(eligible) != 1:
            raise RuleError("ambiguous" if eligible else "missing", "A joined field must bind to exactly one named current input: " + field)
        assignments[eligible[0]].add(field)
    if joins[0].get("as_of"):
        event = joins[0]["as_of"]["event"]
        specific = copy.deepcopy(intent.get("scope_fields_by_source", {}))
        if specific.setdefault(titles[0], {}).setdefault("date", event) != event:
            raise RuleError("contradictory", "The reporting date conflicts with the validity-join event date.")
        intent = {**intent, "scope_fields_by_source": specific}
    relation, exclusions = bind_input(0)
    available = set(_relation_output_fields(relation))
    for index, join in enumerate(joins, 1):
        right, additional = bind_input(index)
        right_fields = _relation_output_fields(right)
        if index in groups and set(right_fields) & available:
            raise RuleError("ambiguous", "A pre-join summary needs distinct output names from its previous inputs.",
                            candidates=sorted(set(right_fields) & available))
        renames = {name: "join" + str(index) + "." + name for name in right_fields if name in available}
        _rename_relation(right, renames)
        keys = [{**key, "right": renames.get(key["right"], key["right"])} for key in join["on"]]
        if not all(key["left"] in available for key in keys):
            raise RuleError("ambiguous", "A chained join key does not identify a previous projected input.")
        relation = {"type": "join", "left": relation, "right": right, "how": join["how"], "on": keys, "cardinality": join["cardinality"]}
        if validity := join.get("as_of"):
            if {validity["start"], validity["end"]} & set(renames):
                raise RuleError("ambiguous", "Name distinct validity fields on the effective-dated source.")
            relation["as_of"] = {**validity, "source": titles[index]}
        if join["how"] not in {"semi", "anti"}:
            available.update(_relation_output_fields(right))
        exclusions.extend(additional)
    selected = {node["table_id"] for node in relation_specs(relation) if node.get("type") == "source"}
    # Each named input proposes exclusions relative to itself. After all
    # joins have bound their actual inputs, each remaining table has exactly
    # one exclusion to verify, even if several inputs cited different labels.
    by_id = {}
    for item in exclusions:
        if item["table_id"] not in selected:
            by_id.setdefault(item["table_id"], item)
    return relation, list(by_id.values())


def _queries(requirement, intent, template, inventory, scope, guidance, advice, cancel, *, force_final_projection=False):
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
    source_group_measures = {m["heading"] for spec in intent.get("source_groups", {}).values() for m in spec["measures"]}
    if source_group_measures & set(definitions):
        raise RuleError("contradictory", "A pre-join measure cannot also have a separate current calculation definition.")
    definitions = _prepare_definitions(intent, schema)
    for leaf in _selection_leaves(intent):
        field = leaf["field"]
        if field in definitions or field_key(field) in {field_key(name) for name in schema} or _plain_operand(field, schema):
            continue
        if "value_field" in leaf:
            raise RuleError("unsupported", "A compound field-to-field comparison needs separately named current calculation definitions.", clause=field)
        computed = expression(field, schema | set(definitions))
        label = "selection_" + fingerprint(computed)[:12]
        definitions[label] = {"expression": computed, "value_type": "decimal"}
        leaf["field"] = label
    windows = {label: item for label, item in definitions.items() if item.get("partition_by")}
    definition_types = {label: item.get("value_type", "decimal") for label, item in definitions.items()}
    declared_units = intent.get("units", {})
    kind = intent["kind"]
    grouped = bool(intent.get("group_by"))
    if not grouped and (intent.get("having") or intent.get("having_where")):
        raise RuleError("unsupported", "A HAVING condition needs a grouped output and cannot be dropped from a row selection.")
    grouped_projection = grouped and (force_final_projection or any(column["role"] == "value" for column in outputs))
    columns, measures, required = [], [], set()
    group_by = list(intent.get("group_by", []))
    required.update(group_by)
    if outputs:
        for index, column in enumerate(outputs):
            heading = column["heading"]
            label = output_labels[heading]
            definition = definitions.get(label)
            if grouped:
                if definition and definition.get("partition_by") and label not in group_by:
                    raise RuleError("unsupported", "A partitioned detail measure needs an explicit final grouped reduction.", clause=heading)
                if field_key(label) in {field_key(key) for key in group_by}:
                    required.add(label)
                    if grouped_projection:
                        columns.append({"heading": heading, "field": label})
                    continue
                spec = copy.deepcopy(definition.get("aggregate")) if definition and "aggregate" in definition else aggregate(label) if not definition else None
                if spec:
                    measures.append(_named_group_measure(label, spec, definitions, schema, required))
                elif not definition or "expression" not in definition:
                    raise RuleError("unsupported", "A grouped output needs a stated aggregate or a complete derived expression.", clause=heading)
                if grouped_projection:
                    columns.append({"heading": heading, "field": label, "value_type": definition_types.get(label, "decimal")})
            else:
                expr = definition.get("expression") if definition else None
                if definition and not expr and label not in windows:
                    raise RuleError("unsupported", "A row projection cannot silently apply an aggregate.", clause=heading)
                if expr or label in windows:
                    columns.append({"heading": heading, "field": label, "value_type": definition_types[label]})
                else:
                    required.add(label)
                    # Source-local reductions are computed numeric measures,
                    # unlike raw source identifiers whose text must survive.
                    columns.append({"heading": heading, "field": label,
                                    **({"value_type": "decimal"} if label in source_group_measures else {})})
    elif kind == "aggregate":
        if intent.get("field"):
            raw = intent["field"]
            if _plain_operand(raw, schema):
                required.add(raw)
            else:
                expr = expression(raw, schema | set(definitions))
                derived = "calculation_" + fingerprint(expr)[:12]
                definitions[derived] = {"expression": expr}
                intent = {**intent, "field": derived}
    elif kind == "lookup":
        required.add(intent["field"])
    if grouped:
        # Named control measures can feed requested calculations and HAVING
        # without occupying an invented output column in the current template.
        for label, definition in list(definitions.items()):
            if "aggregate" not in definition or definition.get("partition_by") or label in {measure["heading"] for measure in measures}:
                continue
            measures.append(_named_group_measure(label, definition["aggregate"], definitions, schema, required))
    for clause in [*intent.get("filters", []), *intent.get("having", [])]:
        required.update(_predicate_fields(clause) - {measure["heading"] for measure in measures})
    required.update(_predicate_fields(intent.get("where")))
    required.update(_predicate_fields(intent.get("having_where")) - {measure["heading"] for measure in measures})
    required.update(intent.get("deduplicate_by", []))
    for label, definition in definitions.items():
        if "expression" in definition:
            required.update(_required_expression_fields(definition["expression"]))
        if label in windows:
            required.update(definition["partition_by"])
            if definition["aggregate"].get("field"):
                required.add(definition["aggregate"]["field"])
    required.difference_update(definitions)
    required.update(measure["field"] for measure in measures if measure.get("field")
                    and measure["field"] not in {key for key, value in definitions.items() if "expression" in value or value.get("partition_by")})
    binder = SourceBinder(inventory, scope, guidance=guidance, advice=advice, cancel=cancel)
    relation, exclusions = _bind_population(required, intent, binder, requirement["refs"])
    # All source dimensions are already applied at their own source leaves.
    from ..relation_schema import relation_specs
    leaves = [node for node in relation_specs(relation) if node.get("type") == "source"]
    selected_ids = {leaf["table_id"] for leaf in leaves}
    selected_tables = [table for table in inventory.get("tables", []) if table["id"] in selected_ids]
    for population in {*intent.get("scope_fields_by_source", {}), *intent.get("date_basis_by_source", {}),
                       *intent.get("source_selections", {}), *intent.get("date_format_by_source", {})}:
        if not any(binder._label(table, population) for table in selected_tables):
            raise RuleError("missing", "A current source-specific declaration names an unselected or unavailable population: " + population)
    available = (_relation_output_fields(relation) if intent.get("source_groups")
                 else list(dict.fromkeys(field for node in leaves for field in node["fields"])))
    pending = {label: item["expression"] for label, item in definitions.items() if "expression" in item}
    units = dict(declared_units)
    for index, column in enumerate(outputs):
        label = output_labels[column["heading"]]
        if label in pending:
            unit = _output_unit(template, requirement, index, pending[label], label, units.get(label))
            if unit:
                units[label] = unit
    final_expressions = {}
    if kind == "table" and not grouped or grouped_projection:
        selection = set().union(*(_predicate_fields(clause) for clause in [*intent.get("filters", []), *intent.get("having", [])]))
        selection.update(_predicate_fields(intent.get("where")) | _predicate_fields(intent.get("having_where")))
        selection.update(group_by); selection.update(intent.get("deduplicate_by", []))
        selection.update(set().union(*(measure_fields(measure) for measure in measures)))
        for item in windows.values():
            selection.update(item["partition_by"])
            if item["aggregate"].get("field"):
                selection.add(item["aggregate"]["field"])
        # A definition that is neither requested nor a helper of a requested
        # calculation remains material; it cannot quietly disappear.
        referenced = set().union(*(_required_expression_fields(value) for value in pending.values()))
        selection.update(set(pending) - set(output_labels.values()) - referenced)
        # Conversion results need a real typed projection with retained
        # physical basis, even when displayed directly in the final report.
        from ..audit_conversion import cites_conversion
        selection.update(label for label, expr in pending.items() if cites_conversion(expr))
        while True:
            expanded = set().union(*(_required_expression_fields(pending[name]) for name in selection if name in pending))
            if expanded <= selection:
                break
            selection.update(expanded)
        eligible = set(pending) - selection
        for column in columns:
            label = column.get("field")
            if label in eligible:
                final_expressions[label] = _inline_final_expression(pending[label], definitions, eligible, (label,))
                column.pop("field")
                column["expression"] = final_expressions[label]
                if units.get(label):
                    column["unit"] = units[label]
        for label in eligible:
            pending.pop(label)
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
            current, fields = _project_stage(current, fields, ready, units=units, types=definition_types)
            for label in ready:
                del expressions[label]
        return current, fields
    window_dependents = set(windows)
    while True:
        following = {label for label, expr in pending.items() if _required_expression_fields(expr) & window_dependents}
        if following <= window_dependents:
            break
        window_dependents.update(following)
    after_window = {label: expr for label, expr in pending.items() if label in window_dependents}
    pending = {label: expr for label, expr in pending.items() if label not in window_dependents}
    relation, available = apply_pending(relation, available, pending)
    if windows:
        for item in windows.values():
            operands = {*item["partition_by"], *([item["aggregate"]["field"]] if item["aggregate"].get("field") else [])}
            if not operands <= set(available):
                raise RuleError("dependency_blocked", "A partitioned measure requires complete independent current grouping and value inputs.")
        basis = relation
        if intent.get("deduplicate_by"):
            basis = {"type": "project", "input": basis, "columns": [{"heading": name, "field": name} for name in available],
                     "deduplicate_by": list(intent["deduplicate_by"])}
            relation = basis
        partitions = {}
        for label, item in windows.items():
            partitions.setdefault(tuple(item["partition_by"]), []).append({"heading": label, **item["aggregate"]})
        for index, (keys, window_measures) in enumerate(partitions.items()):
            aliases = {key: "window_" + str(index) + "_" + str(i) for i, key in enumerate(keys)}
            if set(aliases.values()) & set(available):
                raise RuleError("ambiguous", "A generated partition key conflicts with a current logical field.")
            group = {"type": "group", "input": copy.deepcopy(basis), "group_by": list(keys), "measures": window_measures,
                     "partial_measure_contract": 1}
            if intent.get("rounding"):
                group["rounding"] = copy.deepcopy(intent["rounding"])
            right = {"type": "project", "input": group, "columns": [
                *({"heading": aliases[key], "field": key} for key in keys),
                *({"heading": measure["heading"], "field": measure["heading"]} for measure in window_measures)]}
            relation = {"type": "join", "left": relation, "right": right, "how": "inner", "cardinality": "many_to_one",
                        "on": [{"left": key, "right": aliases[key], "type": "exact"} for key in keys]}
            available.extend(measure["heading"] for measure in window_measures)
            relation = {"type": "project", "input": relation, "columns": [{"heading": name, "field": name} for name in available]}
    relation, available = apply_pending(relation, available, after_window)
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
                 "filters": copy.deepcopy(intent.get("filters", [])), "partial_measure_contract": 1}
        for key in ("rounding", "deduplicate_by", "where"):
            if intent.get(key):
                stage[key] = copy.deepcopy(intent[key])
        relation, available = stage, [*group_by, *(measure["heading"] for measure in measures)]
        early = [copy.deepcopy(leaf) for leaf in intent.get("having", []) if _predicate_fields(leaf) <= set(available)]
        early_tree = (copy.deepcopy(intent["having_where"]) if intent.get("having_where")
                      and _predicate_fields(intent["having_where"]) <= set(available) else None)
        if post_pending and (early or early_tree):
            # A proved grouped condition can exclude an undefined denominator
            # before its derived arithmetic is evaluated. Keep the final
            # predicates too, so the declared output contract remains explicit.
            relation = {"type": "project", "input": relation,
                        "columns": [{"heading": field, "field": field} for field in available], "filters": early}
            if early_tree:
                relation["where"] = early_tree
        relation, available = apply_pending(relation, available, post_pending)
    elif post_pending:
        raise RuleError("unsupported", "A derived grouped result needs a fully inventoried final projection.")
    # The source projection already binds physical-field units before selection.
    operation = {"type": "table" if grouped_projection else "aggregate" if grouped else kind, "relation": relation,
                 "filters": copy.deepcopy(intent.get("having", []) if grouped_projection else intent.get("filters", []))}
    formats = {node.get("date_format") for node in leaves if node.get("date_format")}
    if len(formats) == 1:
        operation["date_format"] = next(iter(formats))
    elif formats and any(leaf.get("value_type") == "date" for leaf in _selection_leaves(intent)):
        raise RuleError("ambiguous", "A final date comparison across differently formatted sources requires explicit current normalization.")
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
    if operation["type"] == "table":
        # Exact final-column unavailability has its own independently checked
        # partial receipt. Population, selection, join and grouping keys remain
        # atomic; explicit grouped-measure availability is carried to this final
        # projection and can never become a verified upstream numeric result.
        operation["partial_output_contract"] = 1
        for stage in relation_specs(operation["relation"]):
            if stage["type"] == "project":
                stage["field_availability_contract"] = 1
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
        if intent.get("ranking"):
            if order_by[0]["field"] != intent["order_by"][0]["field"]:
                raise RuleError("ambiguous", "Ranking needs an unambiguous heading without an inline definition.")
            operation["ranking"] = dict(intent["ranking"])
            order_by[0]["value_type"] = "decimal"
    validate_query_schema(operation, inventory)
    return operation, [item for item in binder.receipts if item["table_id"] in selected_ids]


def _partial_queries(requirement, intent, template, inventory, scope, guidance, advice, cancel):
    """Compile separately known final outputs after proving the whole row set."""
    outputs = requirement.get("output_columns", [])
    if len(outputs) < 2 or not (intent.get("kind") == "table" or intent.get("group_by")) or intent.get("joins"):
        raise RuleError("missing", "The complete requested operation has an unbound current operand.")
    if inventory.get("errors") or not inventory.get("files") or any(
            item.get("status") not in {"indexed", "text_only", "archive", "ok", "cached", "non_source"} for item in inventory["files"]):
        raise RuleError("processing_failure", "A partial report requires a complete admitted source population.")
    raw_definitions = dict(intent.get("definitions", {}))
    labels = {}
    for column in outputs:
        label, inline = heading_definition(column["heading"])
        labels[column["heading"]] = label
        if inline:
            raw_definitions[label] = inline
    schema = _schema_fields(inventory, intent, guidance)
    definitions = _prepare_definitions({**intent, "definitions": raw_definitions}, schema)
    dependencies = {column["heading"]: _definition_dependencies(labels[column["heading"]], definitions, schema) for column in outputs}
    mandatory = set(intent.get("group_by", [])) | set(intent.get("deduplicate_by", [])) | set(intent.get("detail_fields", []))
    mandatory.update(_predicate_fields(intent.get("where")) | _predicate_fields(intent.get("having_where")))
    mandatory.update(set().union(*(_predicate_fields(clause) for clause in [*intent.get("filters", []), *intent.get("having", [])])))
    mandatory.update(order["field"] for order in intent.get("order_by", []))
    referenced = set().union(*(_required_expression_fields(item["expression"]) for item in definitions.values() if "expression" in item))
    mandatory.update(set(definitions) - set(labels.values()) - referenced)
    mandatory = set().union(*(_definition_dependencies(label, definitions, schema) for label in mandatory))
    required = set().union(mandatory, *dependencies.values())
    binder = SourceBinder(inventory, scope, guidance=guidance, advice=advice, cancel=cancel)
    from .source_binding import GENERIC_SOURCE
    title = intent.get("source")
    title = None if normalized(title or "") in GENERIC_SOURCE else title
    tables = [table for table in inventory.get("tables", []) if table.get("metadata", {}).get("record_type", "table") == "table"
              and (not title or binder._label(table, title))]
    if not tables:
        raise RuleError("missing", "The requested current source population is absent.")
    missing = set()
    for field in required:
        failures = []
        for table in tables:
            try:
                binder.bind_field(field, table, intent.get("aliases"))
            except RuleError as exc:
                failures.append(exc.category)
        if len(failures) == len(tables) and set(failures) == {"missing"}:
            missing.add(field)
    if not missing or missing & mandatory:
        raise RuleError("missing", "An unbound operand affects the current population, selection, grouping or output order.")
    unknown = {heading: fields & missing for heading, fields in dependencies.items() if fields & missing}
    known = [column for column in outputs if column["heading"] not in unknown]
    if not known:
        raise RuleError("missing", "No independently bound final output is available.")
    retained_definitions = {label: raw for label, raw in raw_definitions.items()
                            if not (_definition_dependencies(label, definitions, schema) & missing)}
    # Inline definitions are still carried by each retained original heading;
    # only separately stated caption definitions belong in this input mapping.
    retained_definitions = {label: raw for label, raw in retained_definitions.items() if label in intent.get("definitions", {})}
    reduced = {**requirement, "output_columns": known}
    operation, bindings = _queries(reduced, {**intent, "definitions": retained_definitions}, template, inventory, scope,
                                   guidance, advice, cancel, force_final_projection=True)
    if operation["type"] != "table":
        raise RuleError("unsupported", "The independently bound outputs do not form a safe final table projection.")
    compiled = iter(operation["columns"])
    columns = []
    for column in outputs:
        heading = column["heading"]
        if heading in unknown:
            fields = sorted(unknown[heading])
            columns.append({"heading": heading, "unresolved": {"category": "missing",
                "reason": "Requested output has no current binding for: " + ", ".join(fields) + ".",
                "requested_expression": heading, "required_fields": fields}})
        else:
            columns.append(next(compiled))
    operation.update(columns=columns, partial_output_contract=1,
                     column_offsets=[column.get("column_offset", index) for index, column in enumerate(outputs)])
    validate_query_schema(operation, inventory)
    return operation, bindings


def intent_from_requirement(requirement, scope):
    from .template_semantics import directed_caption, SCOPE_LABELS
    heading_refs = [ref for column in requirement.get("output_columns", []) for ref in column.get("refs", [])]
    captions = []
    for ref in requirement.get("refs", []):
        if ref in heading_refs:
            continue
        text = ref["text"].strip()
        if normalized(text.split(":", 1)[0]) in SCOPE_LABELS or re.fullmatch(r"[+\-]?[0-9.,]+", text):
            continue
        destination, text = directed_caption(text)
        if destination:
            target_sheet = (destination["quoted"] or destination["plain"] or ref["sheet"]).replace("''", "'")
            target_cell = destination["cell"].replace("$", "").upper()
            if (target_sheet, target_cell) != (requirement["sheet"], requirement["target"]):
                continue
        if text and text not in captions:
            captions.append(text)
    if not captions:
        raise RuleError("unsupported", "The reviewed requirement has no directly compilable original caption; an interpretation is still required.")
    return parse_instruction("; ".join(captions), scope=scope)


def compile_requirement(requirement, template, inventory, scope, *, intent=None, guidance=None, advice=None, cancel=None,
                        first_row_headings=False):
    """Return one accountable ordinary task, including explicit unsupported cases."""
    try:
        from .source_binding import scoped_guidance
        guidance = scoped_guidance(guidance, scope)
        intent = copy.deepcopy(intent) if intent is not None else intent_from_requirement(requirement, scope)
        if intent.get("error"):
            raise RuleError(intent["error"]["category"], intent["error"]["reason"], clause=intent["error"].get("clause"))
        # The switch comes only from the user's captured run choice, never
        # from a model, saved method, inferred caption or a previous audit.
        intent.pop("_first_row_headings", None)
        if first_row_headings is True:
            intent["_first_row_headings"] = True
        requirement = _bound_filter_cells(intent, requirement, template)
        reused_method = None
        if intent["kind"] == "approved_method":
            candidates = [hint for hint in (guidance or {}).get("hints", []) if hint.get("id") == intent["method_id"]
                          and hint.get("trust") in {"user_approved", "engine_verified"} and hint.get("layer") == "procedural"]
            if len(candidates) != 1:
                raise RuleError("missing", "The named method is not uniquely available as approved, scoped procedural memory.")
            hint = candidates[0]
            pattern = hint.get("pattern", {})
            if (pattern.get("kind") != "aggregate" or pattern.get("aggregate") not in {"sum", "count", "min", "max", "average", "median"}
                    or pattern.get("grouping") or pattern.get("dependency_slots") or len(pattern.get("filters", [])) != len(intent.get("filters", []))):
                raise RuleError("unsupported", "The approved method needs additional current bindings or a more detailed supported procedure.")
            intent = {**intent, "kind": "aggregate", "aggregate": pattern["aggregate"]}
            if pattern["aggregate"] == "count":
                intent.pop("field", None)
            reused_method = {"id": hint["id"], "version": hint.get("version"), "pattern_sha256": fingerprint(pattern),
                             "binding_policy": "All operands, predicates, scope and output are freshly bound from the current template and source."}
        if intent["kind"] == "scheme_listing":
            from ..scheme_reports import compile_report
            operation = compile_report(requirement, intent, inventory, scope)
            dependencies, bindings = [], []
        elif intent["kind"] == "invoice_margin":
            from ..invoice_reports import compile_report
            operation = compile_report(requirement, inventory, scope)
            dependencies, bindings = [], []
        elif intent["kind"] == "sales_return_report":
            from ..sales_return_reports import compile_report
            operation = compile_report(requirement, intent, inventory, scope)
            dependencies, bindings = [], []
        elif intent["kind"] == "observed_comparison":
            from ..comparison_reports import compile_report
            operation = compile_report(requirement, intent, inventory, scope)
            dependencies, bindings = [], []
        elif intent["kind"] == "expression":
            operation, dependencies = _expression_task(requirement, intent, template)
            bindings = []
        else:
            try:
                operation, bindings = _queries(requirement, intent, template, inventory, scope, guidance, advice, cancel)
            except RuleError as error:
                if error.category != "missing":
                    raise
                try:
                    operation, bindings = _partial_queries(requirement, intent, template, inventory, scope, guidance, advice, cancel)
                except RuleError:
                    raise error
            dependencies = []
        return {"id": requirement["sheet"] + "!" + requirement["target"], "sheet": requirement["sheet"], "target": requirement["target"],
                "kind": operation["type"], "depends_on": dependencies, "operation": operation,
                "requirement_refs": copy.deepcopy(requirement["refs"]),
                "deterministic": {"compiler_contract": COMPILER_CONTRACT, "status": "compiled", "clause_coverage": intent.get("coverage", []),
                                  "bindings": bindings, "rules_sha256": fingerprint(intent),
                                  **({"keyed_row": True} if intent.get("keyed_row") else {}),
                                  **({"filtered_grid": True} if intent.get("setting_refs") else {}),
                                  **({"heading_equations": True} if intent.get("heading_equations") else {}),
                                  **({"filter_parameters": intent["filter_parameters"]} if intent.get("filter_parameters") else {}),
                                  **({"partial_output_intents": [copy.deepcopy(column["unresolved"]) for column in operation.get("columns", []) if "unresolved" in column]}
                                     if any("unresolved" in column for column in operation.get("columns", [])) else {}),
                                  **({"reused_method": reused_method} if reused_method else {})}}
    except (RuleError, ValueError) as exc:
        return unresolved(requirement, getattr(exc, "category", "unsupported"), str(exc), clause=getattr(exc, "clause", None), candidates=getattr(exc, "candidates", []))
