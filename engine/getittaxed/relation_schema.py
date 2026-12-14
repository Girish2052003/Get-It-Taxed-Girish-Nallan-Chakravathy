"""Finite declarative relations, catalog population checks and physical column binding."""

import unicodedata
from dataclasses import dataclass, field

from .contracts import PlanError, fingerprint, named, require, valid_citation_location
from .expressions import inspect_expression
from .predicate_tree import filter_fields

TYPES = {"decimal", "text", "date", "exact"}
MODES = {"inner", "left", "right", "full", "semi", "anti"}
COUNTS = {"one_to_one", "one_to_many", "many_to_one", "many_to_many"}
NUMERIC_MEASURE_FUNCTIONS = {"ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "TRUNC", "INT", "CEILING", "FLOOR", "SUM", "MIN", "MAX"}


def measure_fields(measure):
    return ({measure["field"]} if "field" in measure else
            set(inspect_expression(measure["expression"])["variables"]) if "expression" in measure else set())


class RelationError(PlanError):
    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def demand(condition, category, message):
    if not condition:
        raise RelationError(category, message)


def _mapping(value):
    return isinstance(value, dict) and bool(value) and all(named(k) and named(v) for k, v in value.items())


def relation_specs(spec):
    """Walk only declared relation children, never arbitrary source/model objects."""
    if not isinstance(spec, dict):
        return
    yield spec
    kind = spec.get("type")
    if kind in ("group", "project"):
        yield from relation_specs(spec.get("input"))
    elif kind == "join":
        for side in ("left", "right"):
            yield from relation_specs(spec.get(side))
    elif kind == "union":
        for child in spec.get("inputs", []):
            yield from relation_specs(child)


def _rounding(rule):
    require(
        rule is None or (
            isinstance(rule, dict) and set(rule) == {"places", "mode"}
            and type(rule["places"]) is int and abs(rule["places"]) <= 100
            and isinstance(rule["mode"], str) and rule["mode"] in {"half_even", "half_up", "down"}
        ),
        "A relation stage needs an explicit supported decimal rounding policy",
    )


def _selection_spec(node):
    from .predicate_tree import filter_leaves, valid_filter_leaf

    if "date_format" in node:
        require(node["date_format"] in {"%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y"},
                "A relation selection needs an explicit supported date order")

    if "where" in node:
        list(filter_leaves(node["where"]))
    unique = node.get("deduplicate_by", [])
    require(
        type(node.get("deduplicate", False)) is bool
        and isinstance(unique, list) and all(named(f) for f in unique)
        and len(unique) == len(set(unique)) and not (unique and node.get("deduplicate")),
        "Invalid or conflicting stage duplicate policies",
    )
    filters = node.get("filters", [])
    require(
        isinstance(filters, list) and all(valid_filter_leaf(clause) for clause in filters),
        "Invalid relation stage filter",
    )


def _check_node(node):
    require(isinstance(node, dict), "A relation must be an object")
    kind = node.get("type")
    if kind in ("source", "family"):
        key = "table_id" if kind == "source" else "family_id"
        allowed = {"type", key, "fields", "scope_fields", "scope_evidence", "date_format", "date_basis", "detail_key", "context_fields", "header"}
        if "conditional_fields" in node:
            allowed.add("conditional_fields")
            require(kind == "source" and isinstance(node["conditional_fields"], list)
                    and set(node["conditional_fields"]) <= {"item_code", "party"}
                    and not set(node["conditional_fields"]).intersection(node.get("fields", {})),
                    "Unsupported conditional source fields")
        if kind == "family":
            allowed.add("member_label")
            if "member_label" in node:
                label = node["member_label"]
                require(
                    isinstance(label, dict)
                    and set(label) == {"kind", "value"}
                    and label["kind"] in ("header", "sheet", "preamble", "native_name")
                    and named(label["value"]),
                    "Invalid family member label",
                )
        require(
            set(node) <= allowed and named(node.get(key)),
            "Source relation requires one catalog identity and recognized bindings",
        )
        if "fields" in node:
            require(_mapping(node["fields"]), "Invalid logical-to-physical field map")
        if "context_fields" in node:
            from .source_context import validate_context_fields

            validate_context_fields(node["context_fields"])
        if "header" in node:
            from .source_headers import validate_header

            validate_header(node["header"])
        if "detail_key" in node:
            rule = node["detail_key"]
            require(
                isinstance(rule, dict)
                and {"fields", "exclude_roles", "requirement"} <= set(rule)
                and set(rule) <= {"fields", "exclude_roles", "include_roles", "requirement"},
                "Invalid detail-key rule",
            )
            fields, roles, ref = rule["fields"], rule["exclude_roles"], rule["requirement"]
            include = rule.get("include_roles", [])
            ambiguous_roles = {"ambiguous_section", "ambiguous_header", "ambiguous_summary"}
            require(
                isinstance(fields, list)
                and fields
                and all(named(v) for v in fields)
                and len(set(fields)) == len(fields)
                and isinstance(roles, list)
                and isinstance(include, list)
                and (roles or include)
                and all(isinstance(r, str) and r in ambiguous_roles for r in roles + include)
                and len(set(roles)) == len(roles)
                and len(set(include)) == len(include)
                and isinstance(ref, dict)
                and named(ref.get("sheet"))
                and named(ref.get("text"))
                and valid_citation_location(ref),
                "A detail-key rule requires named logical fields, structural roles and an actual requirement citation",
            )
        if "scope_fields" in node:
            fields = node["scope_fields"]
            require(
                isinstance(fields, dict)
                and all(k in ("branch", "company", "date") and named(v) for k, v in fields.items()),
                "Invalid relation scope mapping",
            )
        if "scope_evidence" in node:
            from .source_scope import validate_scope_evidence

            validate_scope_evidence(node["scope_evidence"])
        if "date_format" in node:
            require(named(node["date_format"]), "Invalid source date format")
        if "date_basis" in node:
            basis = node["date_basis"]
            require(isinstance(basis, dict) and {"mode", "requirement"} <= set(basis)
                    and set(basis) <= {"mode", "requirement", "source"}
                    and basis.get("mode") in {"snapshot_start", "snapshot_end"}
                    and ("source" not in basis or named(basis["source"])), "Invalid source snapshot date basis")
            ref = basis["requirement"]
            require(isinstance(ref, dict) and named(ref.get("sheet")) and named(ref.get("text"))
                    and valid_citation_location(ref), "A snapshot date basis requires a cited original instruction")
    elif kind == "union":
        require(
            set(node) <= {"type", "inputs", "types"}
            and isinstance(node.get("inputs"), list)
            and node["inputs"],
            "A union requires an explicit list of inputs",
        )
        types = node.get("types", {})
        require(
            isinstance(types, dict) and all(named(k) and v in TYPES for k, v in types.items()),
            "Invalid union type map",
        )
        for child in node["inputs"]:
            _check_node(child)
    elif kind == "join":
        require(
            set(node) - {"as_of"} == {"type", "left", "right", "how", "on", "cardinality"},
            "A join needs two relations, its mode, cardinality and typed keys",
        )
        require(node["how"] in MODES and node["cardinality"] in COUNTS, "Invalid join mode or cardinality")
        if "as_of" in node:
            window = node["as_of"]
            require(node["how"] in {"left", "inner"} and node["cardinality"] == "many_to_one"
                    and isinstance(window, dict) and set(window) == {"event", "start", "end", "inclusive", "source"}
                    and all(named(window[k]) for k in ("event", "start", "end", "source"))
                    and window["start"] != window["end"] and type(window["inclusive"]) is bool,
                    "Validity joins require a dated event, a named master source and explicit interval bounds")
        keys = node["on"]
        require(
            isinstance(keys, list)
            and keys
            and all(
                isinstance(k, dict)
                and set(k) == {"left", "right", "type"}
                and named(k["left"])
                and named(k["right"])
                and k["type"] in TYPES
                for k in keys
            ),
            "A join requires explicit typed key pairs",
        )
        _check_node(node["left"])
        _check_node(node["right"])
    elif kind == "group":
        require(
            set(node) <= {"type", "input", "group_by", "measures", "filters", "where", "deduplicate", "deduplicate_by", "rounding", "date_format", "partial_measure_contract"},
            "Unknown member in a group relation",
        )
        groups, measures = node.get("group_by"), node.get("measures")
        require(
            isinstance(groups, list) and bool(groups) and all(named(k) for k in groups)
            and len(groups) == len(set(groups)),
            "A group relation needs distinct input key fields",
        )
        require(isinstance(measures, list) and bool(measures), "A group relation needs named measures")
        for measure in measures:
            require(
                isinstance(measure, dict) and set(measure) <= {"heading", "aggregate", "field", "expression", "value_type", "comparison"}
                and named(measure.get("heading"))
                and measure.get("aggregate") in {"sum", "count", "count_nonblank", "count_distinct", "min", "max", "average", "median", "single"}
                and ((measure["aggregate"] == "count" and "field" not in measure and "expression" not in measure)
                     or (measure["aggregate"] != "count" and named(measure.get("field")) and "expression" not in measure)
                     or (measure["aggregate"] in {"sum", "min", "max", "average", "median"}
                         and named(measure.get("expression")) and "field" not in measure))
                and ("value_type" not in measure or (
                    measure["aggregate"] == "single" and measure["value_type"] in TYPES
                )),
                "Invalid grouped relation measure",
            )
            require("comparison" not in measure or (measure["aggregate"] == "single"
                    and measure.get("value_type") == "text" and measure["comparison"] == "case_whitespace"),
                    "Normalized consensus is limited to an explicitly typed single text value")
            if "expression" in measure:
                info = inspect_expression(measure["expression"])
                require(not info["strings"] and set(info["functions"]) <= NUMERIC_MEASURE_FUNCTIONS,
                        "A grouped expression requires numeric source operands and bounded arithmetic functions")
        require("partial_measure_contract" not in node or type(node["partial_measure_contract"]) is int and node["partial_measure_contract"] == 1,
                "Unknown grouped measure availability contract")
        headings = [m["heading"] for m in measures]
        require(len(headings) == len(set(headings)) and not (set(headings) & set(groups)),
                "Group measure headings overlap each other or a key")
        _selection_spec(node)
        _rounding(node.get("rounding"))
        _check_node(node.get("input"))
    elif kind == "project":
        require(set(node) <= {"type", "input", "columns", "rounding", "filters", "where", "deduplicate", "deduplicate_by", "date_format", "field_availability_contract"}, "Unknown member in a project relation")
        require("field_availability_contract" not in node or type(node["field_availability_contract"]) is int and node["field_availability_contract"] == 1,
                "Unknown pass-through field availability contract")
        columns = node.get("columns")
        require(
            isinstance(columns, list) and bool(columns) and all(
                isinstance(col, dict)
                and set(col) <= {"heading", "field", "expression", "value_type", "nullable", "unit"}
                and named(col.get("heading"))
                and (("field" in col) != ("expression" in col))
                and named(col.get("field") if "field" in col else col.get("expression"))
                and col.get("value_type", "exact") in TYPES
                and ("nullable" not in col or (named(col.get("field")) and type(col["nullable"]) is bool))
                for col in columns
            ),
            "A project relation needs explicit field or expression columns",
        )
        headings = [c["heading"] for c in columns]
        require(len(headings) == len(set(headings)), "Projection headings must be distinct")
        from .percentages import checked_unit

        for column in columns:
            checked_unit(column.get("unit"))
            require(not column.get("unit") or column.get("value_type", "decimal") in {"decimal", "exact"},
                    "Percentage units apply only to numeric projection values")
        _rounding(node.get("rounding"))
        _selection_spec(node)
        _check_node(node.get("input"))
    else:
        raise PlanError("Unknown relation type")


def validate_relation_spec(op):
    from .contracts import validate_partial_table
    validate_partial_table(op, op.get("type"))
    require(("relation" in op) != ("table_id" in op), "Specify exactly one table_id or relation")
    if "relation" in op:
        _check_node(op["relation"])
        require("observed_scheme_listing" in op or not any("conditional_fields" in s for s in relation_specs(op["relation"])),
                "Only a grounded promotion issue listing can declare conditional item fields")
        require("invoice_margin" in op or "observed_scheme_listing" in op or "sales_return_report" in op
                or "observed_comparison" in op
                or not any("window_start" in s.get("scope_evidence", {}).get("date", {})
                                                  for s in relation_specs(op["relation"])),
                "A source calendar anchor needs an independently bound reporting period")
        require(not any(node.get("partial_measure_contract") for node in relation_specs(op["relation"]))
                or op.get("type") == "table" and op.get("partial_output_contract") == 1,
                "Unavailable grouped measures require an explicitly partial final table")
        require(not any(node.get("field_availability_contract") for node in relation_specs(op["relation"]))
                or op.get("type") == "table" and op.get("partial_output_contract") == 1,
                "Unavailable pass-through fields require an explicitly partial final table")
    else:
        require(named(op["table_id"]), "Missing source table identity")
    unique = op.get("deduplicate_by", [])
    require(
        isinstance(unique, list)
        and all(named(f) for f in unique)
        and len(unique) == len(set(unique))
        and not (unique and op.get("deduplicate")),
        "Invalid or conflicting duplicate policies",
    )
    measures = op.get("measures", [])
    if "measures" in op:
        require(
            isinstance(measures, list)
            and measures
            and op.get("group_by")
            and "aggregate" not in op
            and "field" not in op
            and all(
                isinstance(m, dict)
                and set(m) <= {"heading", "aggregate", "field"}
                and named(m.get("heading"))
                and m.get("aggregate") in ("sum", "count", "count_nonblank", "count_distinct", "min", "max", "average", "median")
                and (m["aggregate"] == "count" or named(m.get("field")))
                for m in measures
            ),
            "Named measures require grouped source reductions and unique headings",
        )
        names = [m["heading"] for m in measures]
        require(
            len(names) == len(set(names)) and not (set(names) & {*op["group_by"], "$aggregate"}),
            "Measure names overlap a group field or another measure",
        )
    having = op.get("having", [])
    from .predicate_tree import valid_filter_leaf
    group_fields = {*([m["heading"] for m in measures] if measures else ["$aggregate"]), *op.get("group_by", [])}
    require(
        isinstance(having, list)
        and all(
            valid_filter_leaf(f) and filter_fields(f) <= group_fields
            for f in having
        )
        and (not having or op.get("group_by")),
        "Invalid aggregate group filter",
    )
    exclusions = op.get("population_exclusions", [])
    require(isinstance(exclusions, list), "Invalid population exclusions")
    for item in exclusions:
        require(
            isinstance(item, dict)
            and (("table_id" in item) != ("family_id" in item))
            and named(item.get("table_id") or item.get("family_id")),
            "Population exclusion needs one catalog selector",
        )
        selector = "table_id" if "table_id" in item else "family_id"
        if item.get("reason") == "different_dataset":
            require(
                set(item) == {selector, "reason", "requirement", "selected", "candidate"},
                "Dataset exclusion needs the requirement citation and both source labels",
            )
            for key in ("selected", "candidate"):
                label = item[key]
                allowed = {"kind", "value", "table_id", "term"} if key == "selected" else {"kind", "value"}
                require(
                    isinstance(label, dict)
                    and set(label) <= allowed
                    and {"kind", "value"} <= set(label)
                    and (key != "selected" or named(label.get("table_id")))
                    and ("term" not in label or named(label["term"]))
                    and label["kind"] in ("header", "sheet", "native_name", "preamble")
                    and named(label["value"]),
                    "Invalid source classification citation",
                )
            ref = item["requirement"]
        else:
            require(set(item) == {"table_id", "sheet", "cell", "text"}, "Unsupported source exclusion")
            ref = item
        require(
            isinstance(ref, dict)
            and named(ref.get("sheet"))
            and valid_citation_location(ref)
            and named(ref.get("text")),
            "Population exclusions require an exact template citation",
        )


def _name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def schema_family_id(table):
    return fingerprint(
        [
            table.get("metadata", {}).get("record_type", "table"),
            sorted(_name(name) for name in table["columns"]),
        ]
    )


@dataclass
class Node:
    kind: str
    spec: dict
    columns: list
    children: list = field(default_factory=list)
    table: dict = field(default_factory=dict)
    mapping: dict = field(default_factory=dict)
    scope_fields: dict = field(default_factory=dict)
    validity: dict = field(default_factory=dict)


def leaves(node):
    if node.kind == "source":
        yield node
    else:
        for child in node.children:
            yield from leaves(child)


def _unite(spec, children):
    cols = children[0].columns
    demand(
        all(set(c.columns) == set(cols) for c in children),
        "ambiguous",
        "Union inputs require the same logical fields; map renamed headings explicitly",
    )
    demand(set(spec.get("types", {})) <= set(cols), "missing", "Union type specifies an unavailable field")
    ids = [{leaf.table["id"] for leaf in leaves(child)} for child in children]
    demand(
        sum(map(len, ids)) == len(set.union(*ids)), "ambiguous", "Union repeats a physical input population"
    )
    return Node("union", spec, cols, children)


def _build(spec, tables, scope_fields):
    kind = spec["type"]
    if kind == "family":
        members = [table for table in tables.values() if schema_family_id(table) == spec["family_id"]]
        if "member_label" in spec:
            label = spec["member_label"]
            members = [table for table in members if label["value"] in source_labels(table, label["kind"])]
        demand(members, "missing", "Source schema family has no matching catalog members")
        columns = spec.get("fields") or {c: c for c in members[0]["columns"]}
        children = []
        for table in members:
            physical = {_name(c): c for c in table["columns"]}
            demand(
                len(physical) == len(table["columns"])
                and all(_name(c) in physical for c in columns.values()),
                "ambiguous",
                "Schema family contains an ambiguous or missing field binding",
            )
            child = {k: v for k, v in spec.items() if k not in ("type", "family_id", "member_label")}
            child.update(
                type="source",
                table_id=table["id"],
                fields={k: physical[_name(v)] for k, v in columns.items()},
            )
            children.append(_build(child, tables, scope_fields))
        return _unite(spec, children)
    if kind == "source":
        table = tables.get(spec["table_id"])
        demand(table is not None, "missing", "Selected source table is unavailable")
        demand(
            table.get("metadata", {}).get("record_type", "table") == "table",
            "unsupported",
            "Text extraction cannot establish a structured data population",
        )
        demand(
            not table.get("metadata", {}).get("unresolved_population_ranges"),
            "unsupported",
            "Source population depends on unexecuted calculations or refreshes; its declared ranges are unresolved",
        )
        demand(
            not table.get("metadata", {}).get("ambiguous_structure_count")
            or spec.get("detail_key")
            or spec.get("header")
            or spec.get("scope_evidence"),
            "ambiguous",
            "Source structure contains unresolved detail or summary rows",
        )
        mapping = spec.get("fields") or {c: c for c in table["columns"]}
        demand(
            set(mapping.values()) <= set(table["columns"]),
            "missing",
            "Mapped physical source field does not exist",
        )
        context_fields = spec.get("context_fields", {})
        demand(set(mapping).isdisjoint(context_fields), "ambiguous", "Context fields cannot replace physical source fields")
        columns = [*mapping, *context_fields, *spec.get("conditional_fields", [])]
        demand(
            set(spec.get("detail_key", {}).get("fields", [])) <= set(mapping),
            "missing",
            "Detail key identifiers must use physical source fields, never section context",
        )
        bindings = spec.get("scope_fields", scope_fields)
        demand(
            set(bindings).isdisjoint(spec.get("scope_evidence", {})),
            "ambiguous",
            "Scope dimension has two competing bindings",
        )
        demand(set(bindings.values()) <= set(columns), "missing", "Source scope field is unavailable")
        demand(not spec.get("date_basis") or "date" in bindings or "date" in spec.get("scope_evidence", {}),
               "missing", "A snapshot source requires a current row date or original source metadata date")
        return Node(kind, spec, columns, table=table, mapping=mapping, scope_fields=bindings)
    if kind == "union":
        return _unite(spec, [_build(child, tables, scope_fields) for child in spec["inputs"]])
    if kind in ("group", "project"):
        from .predicate_tree import filter_leaves

        child = _build(spec["input"], tables, scope_fields)
        selection_fields = {name for f in spec.get("filters", []) for name in filter_fields(f)}
        if "where" in spec:
            selection_fields.update(name for f in filter_leaves(spec["where"]) for name in filter_fields(f))
        selection_fields.update(spec.get("deduplicate_by", []))
        demand(selection_fields <= set(child.columns), "missing", "A relation stage selects an unavailable input field")
        if kind == "group":
            used = set(spec["group_by"]) | set().union(*(measure_fields(m) for m in spec["measures"]))
            used.update(name for f in spec.get("filters", []) for name in filter_fields(f))
            used.update(spec.get("deduplicate_by", []))
            demand(used <= set(child.columns), "missing", "A group relation uses an unavailable input field")
            columns = [*spec["group_by"], *(m["heading"] for m in spec["measures"])]
        else:
            # Constants are checked separately after the entire query is built.
            fields = {c["field"] for c in spec["columns"] if "field" in c}
            demand(fields <= set(child.columns), "missing", "A projection uses an unavailable input field")
            columns = [c["heading"] for c in spec["columns"]]
        return Node(kind, spec, columns, [child])
    left, right = (_build(spec[side], tables, scope_fields) for side in ("left", "right"))
    for key in spec["on"]:
        demand(key["left"] in left.columns and key["right"] in right.columns, "missing", "Missing join key")
    if window := spec.get("as_of"):
        demand(window["event"] in left.columns and {window["start"], window["end"]} <= set(right.columns),
               "missing", "A declared validity field is unavailable")
        demand(all(n.kind in {"source", "union"} and all(
                   item.get("type") in {"source", "family", "union"} and not item.get("types")
                   for item in relation_specs(n.spec)) for n in (left, right)),
               "unsupported", "Join effective-dated records directly to their original events without derived dates")
        for leaf in leaves(left):
            demand(leaf.scope_fields.get("date") == window["event"] and not leaf.spec.get("date_basis")
                   and leaf.spec.get("date_format", "%Y-%m-%d") == "%Y-%m-%d",
                   "ambiguous", "The dated event must bind the transaction scope and use ISO calendar days")
        for leaf in leaves(right):
            demand("date" not in leaf.scope_fields and "date" not in leaf.spec.get("scope_evidence", {})
                   and leaf.spec.get("date_format", "%Y-%m-%d") == "%Y-%m-%d",
                   "ambiguous", "A validity interval uses ISO calendar days and cannot also select one master-row date")
            leaf.validity = window
    cols = left.columns
    if spec["how"] not in ("semi", "anti"):
        demand(
            set(cols).isdisjoint(right.columns),
            "ambiguous",
            "Name overlapping join fields explicitly on each side",
        )
        cols = [*cols, *right.columns]
    return Node(kind, spec, cols, [left, right])


def _used_fields(op):
    used = set(op.get("group_by", [])) | set(op.get("deduplicate_by", []))
    used.update(name for f in op.get("filters", []) for name in filter_fields(f))
    if "where" in op:
        from .predicate_tree import filter_leaves
        used.update(name for f in filter_leaves(op["where"]) for name in filter_fields(f))
    used.update(m["field"] for m in op.get("measures", []) if m.get("field"))
    if op.get("field"):
        used.add(op["field"])
    for col in op.get("columns", []):
        if "field" in col:
            used.add(col["field"])
        if "expression" in col:
            used.update(
                set(inspect_expression(col["expression"])["variables"]) - op.get("constants", {}).keys()
            )
    return used


def source_labels(table, kind):
    if kind == "header":
        return table["columns"]
    if kind == "preamble":
        return [
            v for row in table["metadata"].get("preamble", []) for v in row["values"] if isinstance(v, str)
        ]
    return [table["sheet"] if kind == "sheet" else table["metadata"].get("native_name")]


def excluded_members(rule, tables):
    if "table_id" in rule:
        members = [table for table in tables if table["id"] == rule["table_id"]]
    else:
        label = rule["candidate"]
        members = [
            table
            for table in tables
            if schema_family_id(table) == rule["family_id"]
            and label["value"] in source_labels(table, label["kind"])
        ]
    demand(members, "missing", "Population exclusion references an unavailable source")
    return members


def _coverage(root, tables, used, op):
    selected = list(leaves(root))
    allowed = {
        t["id"] for r in op.get("population_exclusions", []) for t in excluded_members(r, tables.values())
    }
    ids = {n.table["id"] for n in selected}
    demand(
        allowed.isdisjoint(ids) and allowed <= tables.keys(),
        "ambiguous",
        "Population exclusions must identify distinct, unselected catalog members",
    )
    omitted = set()
    # Group by physical signatures. Complexity depends on distinct source schemas,
    # not the product of the selected and catalog partition counts.
    signatures = set()
    for leaf, required in _leaf_usage(root, used, set(op.get("constants", {}))):
        physical = frozenset(_name(f) for f in leaf.table["columns"])
        required = required | set(leaf.scope_fields.values())
        required_physical = frozenset(_name(leaf.mapping[f]) for f in required if f in leaf.mapping)
        native = leaf.table.get("metadata", {}).get("native_name")
        signatures.add((physical, required_physical, leaf.table["path"] if native else None, native))
    for other in tables.values():
        if (
            other["id"] in ids
            or other["id"] in allowed
            or other.get("metadata", {}).get("record_type", "table") != "table"
        ):
            continue
        physical = {_name(f) for f in other["columns"]}
        for all_fields, required, path, native in signatures:
            # Distinct named Excel tables in the same workbook are native dataset
            # boundaries. Identical layouts still require partition reconciliation.
            distinct_native = path == other["path"] and other.get("metadata", {}).get("native_name") not in (
                None,
                native,
            )
            # A strong overlap can indicate a renamed/additive schema revision.
            # Equal width alone cannot establish that two disjoint datasets belong together.
            shared = len(all_fields & physical)
            possible_rename = (
                shared > 0
                and abs(len(all_fields) - len(physical)) <= 1
                and shared >= max(len(all_fields), len(physical)) - 1
            )
            if all_fields <= physical or (
                not distinct_native and (possible_rename or (required and required <= physical))
            ):
                omitted.add(other["id"])
                break
    if omitted:
        issue = RelationError(
            "ambiguous",
            f"Unaccounted compatible source partitions ({len(omitted)}): " + ", ".join(sorted(omitted)[:10]),
        )
        issue.candidate_ids = sorted(omitted)
        raise issue


def _leaf_usage(node, used, constants):
    """Trace every executed stage operand back to original physical populations."""
    if node.kind == "source":
        yield node, used.intersection(node.columns)
    elif node.kind == "group":
        inputs = set(node.spec["group_by"]) | set().union(*(measure_fields(m) for m in node.spec["measures"]))
        inputs.update(name for f in node.spec.get("filters", []) for name in filter_fields(f))
        if "where" in node.spec:
            from .predicate_tree import filter_leaves
            inputs.update(name for f in filter_leaves(node.spec["where"]) for name in filter_fields(f))
        inputs.update(node.spec.get("deduplicate_by", []))
        if node.spec.get("deduplicate"):
            inputs.update(node.children[0].columns)
        yield from _leaf_usage(node.children[0], inputs, constants)
    elif node.kind == "project":
        inputs = {c["field"] for c in node.spec["columns"] if "field" in c}
        inputs.update(name for f in node.spec.get("filters", []) for name in filter_fields(f))
        if "where" in node.spec:
            from .predicate_tree import filter_leaves
            inputs.update(name for f in filter_leaves(node.spec["where"]) for name in filter_fields(f))
        inputs.update(node.spec.get("deduplicate_by", []))
        if node.spec.get("deduplicate"):
            inputs.update(node.children[0].columns)
        for col in node.spec["columns"]:
            if "expression" in col:
                inputs.update(set(inspect_expression(col["expression"])["variables"]) - constants)
        yield from _leaf_usage(node.children[0], inputs, constants)
    elif node.kind == "join":
        for side, child in zip(("left", "right"), node.children):
            inputs = used.intersection(child.columns) | {k[side] for k in node.spec["on"]}
            if window := node.spec.get("as_of"):
                inputs.update([window["event"]] if side == "left" else [window["start"], window["end"]])
            yield from _leaf_usage(child, inputs, constants)
    else:
        for child in node.children:
            yield from _leaf_usage(child, used, constants)


def _check_stage_bindings(node, constants):
    demand(set(constants).isdisjoint(node.columns), "ambiguous", "Projection constants cannot replace relation fields")
    if node.kind == "project":
        available = set(node.children[0].columns) | set(constants)
        for col in node.spec["columns"]:
            if "expression" in col:
                used = set(inspect_expression(col["expression"])["variables"])
                demand(used <= available, "missing", "A projection expression uses an unavailable input field")
    for child in node.children:
        _check_stage_bindings(child, constants)


def compile_query(op, inventory, *, check_fields=True):
    from .sources import INDEX_VERSION, verify_inventory_integrity

    captured = inventory.get("index_version") is not None or bool(inventory.get("files") and inventory.get("sha256"))
    if captured and inventory.get("index_version") != INDEX_VERSION:
        # Historical readback remains available. A calculation cannot reuse an
        # older authenticated capture that lacks current population safeguards.
        verify_inventory_integrity(inventory, require_current_reader=True)
    validate_relation_spec(op)
    tables = {t["id"]: t for t in inventory["tables"]}
    demand(
        len(tables) == len(inventory["tables"]),
        "input_integrity",
        "Catalog contains duplicate table identities",
    )
    if "files" in inventory:
        declared = {i for f in inventory["files"] for i in f.get("table_ids", [])}
        demand(
            declared == set(tables),
            "input_integrity",
            "Catalog membership differs from the indexed file manifest",
        )
    spec = op["relation"] if "relation" in op else {"type": "source", "table_id": op["table_id"]}
    root = _build(spec, tables, op.get("scope_fields", {}))
    _check_stage_bindings(root, op.get("constants", {}))
    used = _used_fields(op)
    if check_fields:
        demand(
            used <= set(root.columns),
            "missing",
            "Mapped source column is absent: " + ", ".join(sorted(used - set(root.columns))),
        )
    _coverage(root, tables, used, op)
    return root


def validate_query_schema(op, inventory):
    return compile_query(op, inventory).columns


def query_scope_bindings(op, inventory):
    """Return physical scope fields; context-backed scopes need the richer input API."""
    bound = list(leaves(compile_query(op, inventory)))
    demand(
        all(set(leaf.scope_fields.values()) <= set(leaf.mapping) for leaf in bound),
        "unsupported",
        "Section context scope is not a physical column; use query_scope_inputs",
    )
    return [
        (leaf.table, {k: leaf.mapping[v] for k, v in leaf.scope_fields.items()})
        for leaf in bound
    ]


def query_scope_inputs(op, inventory):
    from .source_scope import metadata_scope

    result = []
    for leaf in leaves(compile_query(op, inventory)):
        dims, _ = metadata_scope(leaf.table, leaf.spec.get("scope_evidence", {}))
        if leaf.validity:
            # Effective-dated reference data supplies neither transaction dates
            # nor a new reporting branch. Its dates are verified at the join.
            dims["date"] = {"mode": "validity", **leaf.validity}
        result.append(
            {
                "table": leaf.table,
                "scope_fields": (leaf.scope_fields if leaf.spec.get("context_fields") or leaf.spec.get("detail_key") or leaf.spec.get("header") else
                                 {k: leaf.mapping[v] for k, v in leaf.scope_fields.items()}),
                **({"fields": leaf.mapping} if leaf.spec.get("context_fields") or leaf.spec.get("detail_key") or leaf.spec.get("header") else {}),
                **({"context_fields": leaf.spec["context_fields"]} if leaf.spec.get("context_fields") else {}),
                **({"detail_key": leaf.spec["detail_key"]} if leaf.spec.get("detail_key") else {}),
                **({"header": leaf.spec["header"]} if leaf.spec.get("header") else {}),
                "date_format": leaf.spec.get("date_format", op.get("date_format")),
                "scope_values": dims,
            }
        )
    return result
