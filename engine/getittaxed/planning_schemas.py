"""Provider-facing types for the existing declarative requirement contract.

These types constrain structure only. Original workbook citations, scope and
financial meaning still pass the independent grounding and execution checks.
"""

from .template_references import REFERENCE_ID_PATTERN

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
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
    {"type": "object", "properties": {"sheet": TEXT, "cell": TEXT, "text": TEXT},
     "required": ["sheet", "cell"], "additionalProperties": False},
    {"type": "object", "properties": {"sheet": TEXT, "instruction_id": TEXT, "text": TEXT},
     "required": ["sheet", "instruction_id"], "additionalProperties": False},
]}
OPTIONAL_REFERENCES = {"type": "array", "items": REFERENCE}
REFERENCES = {**OPTIONAL_REFERENCES, "minItems": 1}
ISSUE = {"type": "object", "properties": {
    "category": TEXT, "reason": TEXT, "sheet": TEXT, "cell": TEXT}, "required": ["category", "reason"]}
SCOPE_FIELDS = {
    "company": {"type": ["string", "null"]}, "aliases": TEXTS, "branches": TEXTS,
    "period_start": {"type": ["string", "null"]}, "period_end": {"type": ["string", "null"]},
    # Scope can omit a dimension entirely. Its unused metadata reference lists
    # remain empty; actual named identities and dates require grounded refs.
    "metadata": {"type": "object", "properties": {"requirement_refs": OPTIONAL_REFERENCES, "period_refs": OPTIONAL_REFERENCES,
        "branch_aliases": {"type": "object", "additionalProperties": TEXTS}}},
}
SCOPE = {"type": "object", "properties": {**SCOPE_FIELDS,
    "companies": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": SCOPE_FIELDS}}}}
REQUIREMENT = {"type": "object", "properties": {
    "id": TEXT, "sheet": TEXT, "target": CELL_COORDINATE, "description": TEXT,
    "metric": {"type": "string", "enum": ["count", "sum", "min", "max", "average", "table", "lookup", "expression", "observation", "output"]},
    "refs": REFERENCES,
    "predicates": {"type": "array", "items": {"type": "object", "properties": {
        "op": {"type": "string", "enum": ["gt", "ge", "lt", "le", "eq"]}, "value": TEXT, "field": TEXT},
        "required": ["op", "value"], "additionalProperties": False}},
    "output_columns": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
        "heading": TEXT, "role": {"type": "string", "enum": ["value", "group", "count", "sum", "min", "max", "average"]},
        "refs": REFERENCES}, "required": ["heading", "role", "refs"], "additionalProperties": False}},
    "columns_unresolved": TEXT,
}, "required": ["sheet", "target", "metric", "description", "refs"], "additionalProperties": False}
INVENTORY_SCHEMA = {"type": "object", "properties": {
    "requirements": {"type": "array", "items": REQUIREMENT}, "scope": SCOPE,
    "issues": {"type": "array", "items": ISSUE}},
    "required": ["requirements", "scope", "issues"], "additionalProperties": False}


def inventory_request_schema(read_schema):
    """The two complete, closed branches need no duplicate outer properties.

    This has the same accepted JSON set as the previous outer-properties plus
    anyOf contract. Avoid repeating a large schema on every original page.
    """
    return {"type": "object", "anyOf": [INVENTORY_SCHEMA,
        {**read_schema, "required": ["read"], "additionalProperties": False}]}
