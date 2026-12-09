"""Provider-facing types for the existing declarative requirement contract.

These types constrain structure only. Original workbook citations, scope and
financial meaning still pass the independent grounding and execution checks.
"""

TEXT = {"type": "string"}
TEXTS = {"type": "array", "items": TEXT}
REFERENCE = {"type": "object", "properties": {
    "sheet": TEXT, "cell": TEXT, "instruction_id": TEXT, "text": TEXT},
    "required": ["sheet"], "additionalProperties": False,
    "oneOf": [{"required": ["cell"]}, {"required": ["instruction_id"]}]}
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
    "id": TEXT, "sheet": TEXT, "target": TEXT, "description": TEXT,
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
