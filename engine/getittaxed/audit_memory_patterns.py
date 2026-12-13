"""Non-executable, answer-free learning patterns built from retained audit evidence.

Every leaf that could carry a historical answer, threshold, scope, filename,
coordinate or identifier becomes a binding to the *current* audit.  These are
planning hints, never operations that the execution engine can run directly.
"""
import re
import unicodedata

from .contracts import fingerprint
from .expressions import ExpressionError, _Parser, _FUNCTIONS
from .audit_memory_style import observation_style, validate_style


SLOTS = {
    "current_requirement_literal", "current_requirement_boolean", "verified_current_input",
    "current_formula", "current_output", "current_source_table", "current_source_family",
    "current_source_field", "current_scope", "current_period", "current_comparison_operator",
    "current_rounding", "current_deduplication_rule", "current_observation_template",
    "current_source_population", "current_join_key", "current_projection_heading",
    "current_requirement_citation", "current_schema_mapping",
}
KINDS = {"aggregate", "table", "lookup", "expression", "observation", "historical_template_pattern", "historical_report_pattern"}
AGGREGATES = {"sum", "count", "min", "max", "average", "median", "single"}
OPS = {"+", "-", "*", "/", "^", "%", "&", "=", "==", "!=", "<>", "<", ">", "<=", ">="}
CORRECTIONS = {
    "source_population", "scope_mapping", "threshold", "formula", "dependency",
    "duplicate", "missing_evidence", "output_mapping", "other",
}


def slot(name):
    if name not in SLOTS:
        raise ValueError("Unknown current-audit binding slot")
    return {"bind": name}


def expression_shape(expression):
    """Keep the verified grammar, discard all historical literals and references."""
    try:
        parser = _Parser(expression)
        tree = parser.parse()
        if parser.items[parser.index][0] != "end":
            raise ExpressionError("Trailing formula tokens")
    except (ExpressionError, TypeError, IndexError):
        # Workbook ranges/structured references need the current workbook resolver.
        # A remembered formula string must never bypass that fresh binding.
        return slot("current_formula")

    def walk(node):
        kind = node[0]
        if kind in {"number", "string"}:
            return slot("current_requirement_literal")
        if kind == "bool":
            return slot("current_requirement_boolean")
        if kind == "variable":
            return slot("verified_current_input")
        if kind == "call":
            return {"function": node[1], "args": [walk(child) for child in node[2]]}
        if kind in {"unary", "binary"}:
            return {"operator": node[1], "args": [walk(child) for child in node[2:]]}
        raise ValueError("Unrecognized formula grammar")

    return walk(tree)


def relation_shape(node):
    if not isinstance(node, dict):
        return slot("current_source_population")
    kind = node.get("type")
    if kind in {"source", "family"}:
        return {"relation": kind, "input": slot("current_source_table" if kind == "source" else "current_source_family"),
                "fields": [slot("current_source_field") for _ in [*node.get("fields", {}), *node.get("context_fields", {})]],
                "scope": slot("current_scope")}
    if kind == "union":
        return {"relation": "union", "inputs": [relation_shape(child) for child in node.get("inputs", [])]}
    if kind == "join":
        return {"relation": "join", "left": relation_shape(node.get("left")), "right": relation_shape(node.get("right")),
                "how": node.get("how") if node.get("how") in {"inner", "left", "right", "full", "semi", "anti"} else "inner",
                "keys": [slot("current_join_key") for _ in node.get("on", [])],
                "cardinality": node.get("cardinality") if node.get("cardinality") in {"one_to_one", "one_to_many", "many_to_one", "many_to_many"} else "many_to_many"}
    if kind == "group":
        return {"relation": "group", "input": relation_shape(node.get("input")),
                "grouping": [slot("current_source_field") for _ in node.get("group_by", [])],
                "measures": [{"heading": slot("current_projection_heading"),
                              "aggregate": m.get("aggregate") if m.get("aggregate") in AGGREGATES else "sum",
                              **({"field": slot("current_source_field")} if "field" in m else {})}
                             for m in node.get("measures", [])],
                "filters": [{"field": slot("current_source_field"), "comparison": slot("current_comparison_operator"),
                             "value": slot("current_requirement_literal")} for _ in node.get("filters", [])],
                "deduplication": slot("current_deduplication_rule"), "rounding": slot("current_rounding")}
    if kind == "project":
        return {"relation": "project", "input": relation_shape(node.get("input")),
                "projection": [{"heading": slot("current_projection_heading"),
                                "value": expression_shape(c["expression"]) if "expression" in c else slot("current_source_field")}
                               for c in node.get("columns", [])], "rounding": slot("current_rounding")}
    return slot("current_source_population")


def method_from_task(task):
    kind, op = task.get("kind"), task.get("operation", {})
    if kind not in KINDS or kind in {"historical_template_pattern", "historical_report_pattern"}:
        return None
    result = {"schema": 1, "kind": kind, "target": slot("current_output"),
              "scope": slot("current_scope"), "period": slot("current_period"),
              "requirements": slot("current_requirement_citation"), "fresh_binding_required": True,
              "dependency_slots": [slot("verified_current_input") for _ in task.get("depends_on", [])]}
    if kind in {"aggregate", "table", "lookup"}:
        result["source"] = relation_shape(op.get("relation")) if "relation" in op else slot("current_source_population")
        result["filters"] = [{"field": slot("current_source_field"), "comparison": slot("current_comparison_operator"),
                              "value": slot("current_requirement_literal")} for _ in op.get("filters", [])]
        result["grouping"] = [slot("current_source_field") for _ in op.get("group_by", [])]
        result["deduplication"] = slot("current_deduplication_rule")
        if op.get("aggregate") in AGGREGATES:
            result["aggregate"] = op["aggregate"]
        if "field" in op:
            result["field"] = slot("current_source_field")
        result["measures"] = [{"aggregate": m.get("aggregate") if m.get("aggregate") in AGGREGATES else "sum",
                               "field": slot("current_source_field")} for m in op.get("measures", [])]
        result["projection"] = [{"heading": slot("current_projection_heading"),
                                "value": expression_shape(c["expression"]) if "expression" in c else slot("current_source_field")}
                               for c in op.get("columns", [])]
    elif kind == "expression":
        result["calculation"] = expression_shape(op.get("excel_formula") or op.get("expression"))
    elif kind == "observation":
        result["text"] = slot("current_observation_template")
        style = observation_style(op.get("text"))
        if style is not None:
            result["style"] = style
    result["rounding"] = slot("current_rounding")
    validate_pattern(result)
    return result


def template_shape(template):
    """Structural relevance key; text, amounts, labels and dates never enter hints."""
    return fingerprint([{
        "cells": [(cell.get("address"), bool(cell.get("formula")), cell.get("kind")) for cell in sheet.get("cells", [])],
        "merges": sheet.get("merged_ranges", []),
    } for sheet in template.get("sheets", [])])


def history_pattern(template, reports):
    patterns, changed, formulas = [], 0, 0
    for sheet_no, sheet in enumerate(template.get("sheets", [])):
        original = {cell.get("address"): cell for cell in sheet.get("cells", [])}
        for cell in original.values():
            if cell.get("formula"):
                formulas += 1
                shape = expression_shape(cell.get("formula_effective") or cell["formula"])
                if shape not in patterns:
                    patterns.append(shape)
        for report in reports:
            if sheet_no >= len(report.get("sheets", [])):
                continue
            for cell in report["sheets"][sheet_no].get("cells", []):
                prior = original.get(cell.get("address"), {})
                if cell.get("value") != prior.get("value") or cell.get("formula") != prior.get("formula"):
                    changed += 1
    pattern = {"schema": 1, "kind": "historical_template_pattern", "fresh_binding_required": True,
               "target": slot("current_output"), "requirements": slot("current_requirement_citation"),
               "formula_shapes": patterns, "scope": slot("current_scope"),
               "mapping": slot("current_schema_mapping")}
    return pattern, {"changed_cells": changed, "formula_cells": formulas, "report_count": len(reports)}


def report_pattern(reports):
    """Retain formula grammar without inventing a missing historical master.

    A completed-looking workbook cannot tell us which cells were intended as
    outputs or whether a source population was complete. Only observed formula
    structure is proposed, with every literal/reference replaced by a current
    binding. No changed-cell comparison or source mapping is inferred.
    """
    shapes, formulas = [], 0
    for report in reports:
        for sheet in report.get("sheets", []):
            for cell in sheet.get("cells", []):
                if cell.get("formula"):
                    formulas += 1
                    shape = expression_shape(cell.get("formula_effective") or cell["formula"])
                    if shape not in shapes:
                        shapes.append(shape)
    pattern = {"schema": 1, "kind": "historical_report_pattern", "fresh_binding_required": True,
               "target": slot("current_output"), "requirements": slot("current_requirement_citation"),
               "formula_shapes": shapes, "scope": slot("current_scope")}
    validate_pattern(pattern)
    return pattern, {"formula_cells": formulas, "report_count": len(reports)}


def schema_pattern(tasks):
    """Remember mapping roles, not private column labels or source identities."""
    mappings = []

    def source(node):
        if not isinstance(node, dict):
            return
        roles = sorted(key for key in node.get("scope_fields", {}) if key in {"company", "branch", "date"})
        record = {"roles": roles, "field_slots": [slot("current_source_field")
                  for _ in [*node.get("fields", {}), *node.get("context_fields", {})]]}
        if roles or record["field_slots"]:
            if record not in mappings:
                mappings.append(record)
        for child in node.get("inputs", []):
            source(child)
        source(node.get("left"))
        source(node.get("right"))
        source(node.get("input"))

    for task in tasks:
        source(task.get("operation", {}))
        source(task.get("operation", {}).get("relation"))
    return {"schema": 1, "mapping_roles": mappings, "fresh_binding_required": True}


def safe_label(value):
    """An identifier label, never a value, formula, path or old numerical rule.

    Labels are still untrusted data. The planner must find a matching current
    source column and cite current requirements before it may use a mapping.
    """
    if not isinstance(value, str):
        return None
    value = unicodedata.normalize("NFKC", value).strip()
    if (not 1 <= len(value) <= 80 or not any(c.isalpha() for c in value)
            or any(c.isnumeric() for c in value)
            or any(not (c.isalpha() or c in " _-.()&") for c in value)
            or ".." in value):
        return None
    return value


def validate_labels(labels):
    if not isinstance(labels, list):
        raise ValueError("Semantic mappings must be a list")
    for label in labels:
        if not isinstance(label, dict) or set(label) != {"mapping_kind", "logical", "physical", "schema_headers"}:
            raise ValueError("Unsupported semantic mapping schema")
        if label["mapping_kind"] not in {"field", "scope", "alias"}:
            raise ValueError("Unknown semantic mapping kind")
        if any(safe_label(label[k]) != label[k] for k in ("logical", "physical")):
            raise ValueError("Mappings accept short text identifiers, not amounts, numerical thresholds, paths or formulas")
        if not isinstance(label["schema_headers"], list) or any(safe_label(h) != h for h in label["schema_headers"]):
            raise ValueError("Unsupported source-schema heading")
        if label["mapping_kind"] == "scope" and label["logical"] not in {"company", "branch", "date"}:
            raise ValueError("Scope mapping must identify company, branch or date")


def semantic_labels(tasks, inventory):
    """Retain verified source-to-logical mappings in their company only."""
    tables = {table["id"]: table for table in inventory.get("tables", [])}
    labels = []

    def add(kind, logical, physical, headers):
        logical, physical = safe_label(logical), safe_label(physical)
        if logical and physical:
            item = {"mapping_kind": kind, "logical": logical, "physical": physical,
                    "schema_headers": [label for h in headers if (label := safe_label(h))]}
            if item not in labels:
                labels.append(item)

    def source(node):
        if not isinstance(node, dict):
            return
        table = tables.get(node.get("table_id"), {})
        headers = table.get("columns", [])
        fields = node.get("fields", {})
        for logical, physical in fields.items():
            add("field", logical, physical, headers)
        for logical, physical in node.get("scope_fields", {}).items():
            if logical in {"company", "branch", "date"} and physical not in node.get("context_fields", {}):
                add("scope", logical, fields.get(physical, physical), headers)
        if table:
            for name in [node.get("field"), *node.get("group_by", [])]:
                if name in headers:
                    add("field", name, name, headers)
            for column in node.get("columns", []):
                if column.get("field") in headers:
                    add("field", column.get("heading") or column["field"], column["field"], headers)
        for child in node.get("inputs", []):
            source(child)
        source(node.get("left"))
        source(node.get("right"))
        source(node.get("input"))

    for task in tasks:
        source(task.get("operation", {}))
        source(task.get("operation", {}).get("relation"))
    validate_labels(labels)
    return labels


def historical_labels(template, inventory):
    """Candidate literal heading matches, not inferred semantic equivalence."""
    words = {label.casefold(): label for sheet in template.get("sheets", []) for cell in sheet.get("cells", [])
             if (label := safe_label(cell.get("value")))}
    result = []
    for table in inventory.get("tables", []):
        headers = [label for h in table.get("columns", []) if (label := safe_label(h))]
        for header in headers:
            if header.casefold() in words:
                item = {"mapping_kind": "field", "logical": words[header.casefold()], "physical": header, "schema_headers": headers}
                if item not in result:
                    result.append(item)
    validate_labels(result)
    return result


def validate_pattern(value, depth=0):
    """Closed export/import grammar: no arbitrary text, code or financial literals."""
    if depth > 80:
        raise ValueError("Memory pattern nesting is too deep")
    keys = {"schema", "kind", "target", "scope", "period", "requirements", "fresh_binding_required", "dependency_slots",
            "source", "filters", "grouping", "deduplication", "aggregate", "field", "measures", "projection", "heading",
            "value", "calculation", "text", "rounding", "function", "args", "operator", "bind", "relation", "input", "fields",
            "inputs", "left", "right", "how", "keys", "cardinality", "comparison", "formula_shapes", "mapping", "mapping_roles",
            "roles", "field_slots", "category", "method", "style", "disposition"}
    strings = SLOTS | KINDS | AGGREGATES | OPS | set(_FUNCTIONS) | CORRECTIONS | {
        "source", "family", "union", "join", "group", "project", "inner", "left", "right", "full", "semi", "anti",
        "one_to_one", "one_to_many", "many_to_one", "many_to_many", "company", "branch", "date", "previous_attempt_failed",
    }
    if isinstance(value, dict):
        if not set(value) <= keys:
            raise ValueError("Memory pattern has unsupported fields")
        if "bind" in value and (set(value) != {"bind"} or value["bind"] not in SLOTS):
            raise ValueError("Invalid memory binding slot")
        for key, child in value.items():
            if key == "schema":
                if type(child) is not int or child != 1:
                    raise ValueError("Unsupported memory pattern schema")
            elif key == "fresh_binding_required":
                if child is not True:
                    raise ValueError("Learned methods always require current bindings")
            elif key == "style":
                validate_style(child)
            else:
                validate_pattern(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            validate_pattern(child, depth + 1)
    elif not isinstance(value, str) or value not in strings:
        raise ValueError("Memory patterns may not contain historical literals or arbitrary text")
