"""Provider-facing types for the existing declarative requirement contract.

These types constrain structure only. Original workbook citations, scope and
financial meaning still pass the independent grounding and execution checks.
"""

from .template_references import REFERENCE_ID_PATTERN

TEXT = {"type": "string"}
NAMED_TEXT = {"type": "string", "minLength": 1}
TEXTS = {"type": "array", "items": NAMED_TEXT}
# Syntax and worksheet bounds already enforced by contracts.address(). This
# tells constrained decoders the same target type; it selects no output cells.
CELL_COORDINATE = {"type": "string", "pattern": (
    r"^(?:[A-Z]{1,2}|[A-W][A-Z]{2}|X[A-E][A-Z]|XF[A-D])"
    r"(?:[1-9][0-9]{0,5}|10[0-3][0-9]{4}|104[0-7][0-9]{3}|1048[0-4][0-9]{2}|10485[0-6][0-9]|104857[0-6])$"),
    "description": "Bare uppercase A1-style output cell coordinate within Excel worksheet bounds. Put the exact worksheet name in sheet; put headings, labels and source instructions in description/refs. No worksheet prefix, range, dollar signs or heading prose."}
# Some constrained decoders treat oneOf as a grammar union. Keep the branches
# disjoint so they enforce the same exactly-one-location rule as local checks.
REFERENCE = {"type": "object", "oneOf": [
    {"type": "object", "properties": {"ref_id": {"type": "string", "pattern": REFERENCE_ID_PATTERN}},
     "required": ["ref_id"], "additionalProperties": False},
    {"type": "object", "properties": {"sheet": NAMED_TEXT, "cell": {**CELL_COORDINATE,
        "description": "Bare uppercase A1-style coordinate of the original cited cell. This evidence location is separate from the requirement's output target."}, "text": NAMED_TEXT},
     "required": ["sheet", "cell"], "additionalProperties": False},
    {"type": "object", "properties": {"sheet": NAMED_TEXT,
        "instruction_id": NAMED_TEXT, "text": NAMED_TEXT},
     "required": ["sheet", "instruction_id"], "additionalProperties": False},
]}
OPTIONAL_REFERENCES = {"type": "array", "items": REFERENCE}
REFERENCES = {**OPTIONAL_REFERENCES, "minItems": 1}
ISSUE = {"type": "object", "properties": {
    "category": TEXT, "reason": NAMED_TEXT, "sheet": TEXT, "cell": TEXT}, "required": ["category", "reason"]}
SCOPE_FIELDS = {
    "company": {"type": ["string", "null"], "description": "Company identity from this original workbook page. Cite it in metadata.requirement_refs in this same scope object. For one company, use this field and omit companies."}, "aliases": TEXTS,
    "branches": {**TEXTS, "description": "Explicitly expected branch names grounded in current template citations. When the template requests branch discovery from SOURCE, omit this field or use [] to defer discovery to the later source-planning phase; that deferral alone is not ambiguity or missing evidence. Preserve any explicit expected-branch list and its citations instead of replacing it with discovery."},
    "period_start": {"type": ["string", "null"]}, "period_end": {"type": ["string", "null"]},
    # Scope can omit a dimension entirely. Its unused metadata reference lists
    # remain empty; actual named identities and dates require grounded refs.
    "metadata": {"type": "object", "properties": {"requirement_refs": OPTIONAL_REFERENCES, "period_refs": OPTIONAL_REFERENCES,
        "branch_aliases": {"type": "object", "additionalProperties": TEXTS}}},
}
SCOPE = {"type": "object", "properties": {**SCOPE_FIELDS,
    "companies": {"type": "array", "minItems": 1, "description": "Use only for an explicitly multi-company audit. Each company is declared once with its own scope and citations; do not repeat it for individual requirements. Omit for a single company.", "items": {"type": "object", "properties": SCOPE_FIELDS}}}}
REQUIREMENT_FIELDS = {
    "id": TEXT, "sheet": NAMED_TEXT, "target": CELL_COORDINATE, "description": NAMED_TEXT,
    "refs": REFERENCES,
    "predicates": {"type": "array", "items": {"type": "object", "properties": {
        "op": {"type": "string", "enum": ["gt", "ge", "lt", "le", "eq"]}, "value": NAMED_TEXT, "field": NAMED_TEXT,
        "value_type": {"type": "string", "enum": ["decimal", "percentage"],
                       "description": "Use percentage only with an explicit percentage literal, such as 7.5%, grounded in the cited original field and comparison. Omission retains a plain decimal predicate."}},
        "required": ["op", "value"], "additionalProperties": False}},
}
REQUIRED_FIELDS = ["sheet", "target", "metric", "description", "refs"]


def _column(roles):
    return {"type": "object", "properties": {
        "heading": NAMED_TEXT, "role": {"type": "string", "enum": roles}, "refs": REFERENCES,
        "column_offset": {"type": "integer", "minimum": 0, "maximum": 16383,
            "description": "Zero-based physical column offset from this table's output target, grounded in this heading's own exact template cell. Preserve actual spacer columns; ordered offsets begin at zero and strictly increase."}},
        "required": ["heading", "role", "refs"], "additionalProperties": False}


# A detail table projects value columns. A grouped table uses grouping keys
# and aggregates; the original local check additionally enforces their order
# and requires at least one of each. No model-specific conditional keywords.
OUTPUT_COLUMNS = {"oneOf": [
    {"type": "array", "minItems": 1, "items": _column(["value"])},
    {"type": "array", "minItems": 2, "items": _column(["group", "count", "count_nonblank", "count_distinct", "sum", "min", "max", "average", "median"])},
]}

# Each branch is complete for grammar-constrained endpoints. A scalar cannot
# acquire table-layout fields; a table supplies exactly one layout outcome.
REQUIREMENT = {"type": "object", "oneOf": [
    {"type": "object", "properties": {**REQUIREMENT_FIELDS,
        "metric": {"type": "string", "enum": ["count", "count_nonblank", "count_distinct", "sum", "min", "max", "average", "median", "lookup", "expression", "observation", "output"]}},
     "required": REQUIRED_FIELDS, "additionalProperties": False},
    {"type": "object", "properties": {**REQUIREMENT_FIELDS,
        "metric": {"type": "string", "enum": ["table"]}, "output_columns": OUTPUT_COLUMNS},
     "required": [*REQUIRED_FIELDS, "output_columns"], "additionalProperties": False},
    {"type": "object", "properties": {**REQUIREMENT_FIELDS,
        "metric": {"type": "string", "enum": ["table"]}, "columns_unresolved": NAMED_TEXT},
     "required": [*REQUIRED_FIELDS, "columns_unresolved"], "additionalProperties": False},
]}
INVENTORY_SCHEMA = {"type": "object", "properties": {
    "requirements": {"type": "array", "items": REQUIREMENT}, "scope": SCOPE,
    "issues": {"type": "array", "items": ISSUE}},
    "required": ["requirements", "scope", "issues"], "additionalProperties": False}


def generated_inventory_schema(worksheet_names):
    """Use current worksheet names and one citation spelling for generation.

    Imported inventories retain the original coordinate/instruction alternatives.
    A generated handle is still checked against complete delivered originals and
    all semantic grounding rules. Do not enumerate every workbook reference in
    the schema: that would repeat unseen cells on every bounded evidence page.
    """
    names = list(dict.fromkeys(worksheet_names))
    reference = {"type": "object", "properties": {
        "ref_id": {"type": "string", "pattern": REFERENCE_ID_PATTERN,
                   "description": "Copy the exact ref_id shown beside a complete original workbook record delivered in this request or an earlier retrieved page."}},
        "required": ["ref_id"], "additionalProperties": False}

    def specialize(value):
        if value is REFERENCE:
            return specialize(reference)
        if isinstance(value, list):
            return [specialize(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {key: specialize(item) for key, item in value.items()}
        if "sheet" in result.get("properties", {}):
            result["properties"]["sheet"] = {
                **NAMED_TEXT, "enum": list(names),
                "description": "Copy the exact current workbook worksheet name. Omit an optional issue sheet when the issue is not located on a worksheet."}
        return result

    return specialize(INVENTORY_SCHEMA)


def inventory_request_schema(read_schema, worksheet_names=None):
    """The two complete, closed branches need no duplicate outer properties.

    This has the same accepted JSON set as the previous outer-properties plus
    anyOf contract. Avoid repeating a large schema on every original page.
    """
    final = INVENTORY_SCHEMA if worksheet_names is None else generated_inventory_schema(worksheet_names)
    return {"type": "object", "anyOf": [final,
        {**read_schema, "required": ["read"], "additionalProperties": False}]}
