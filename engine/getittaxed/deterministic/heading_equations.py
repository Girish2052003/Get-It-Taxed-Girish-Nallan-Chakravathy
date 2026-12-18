"""Re-establish a heading-only table's exact operations before accepting results."""
import re

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from ..contracts import PlanError, query_output_offsets
from ..expressions import inspect_expression
from ..relation_schema import relation_specs
from .language import aggregate, field_key, heading_definition
from .keyed_rows import external_condition, has_external_settings, verify_source_scope


def cites_equations(task):
    """Repairs may omit planner metadata but must retain the original citations."""
    metadata = task.get("deterministic")
    if isinstance(metadata, dict) and metadata.get("heading_equations"):
        return True
    refs = task.get("requirement_refs", [])
    if (task.get("kind") != "table" or not task.get("target") or len(refs) < 2
            or not any("=" in ref.get("text", "") for ref in refs)):
        return False
    # A separate, explicit list instruction is a different contract. Its
    # own filters must not be mistaken for an invented heading-only query.
    if any(re.match(r"\s*(?:list|select|table of|details of)\s+", ref["text"], re.I) for ref in refs):
        return False
    row, col = coordinate_to_tuple(task["target"])
    headings = {coordinate_to_tuple(ref["cell"]): ref["text"] for ref in refs
                if ref.get("sheet") == task.get("sheet") and ref.get("cell")}
    return (row - 1, col) in headings and any(
        r == row - 1 and c >= col and "=" in value for (r, c), value in headings.items())


def verify_equations(task, cells, policy, inventory):
    from ..execution import static_input_allowed

    sheet, op = task["sheet"], task["operation"]
    row, start = coordinate_to_tuple(task["target"])
    columns, refs = op.get("columns", []), task["requirement_refs"]
    if (task["kind"] != "table" or row < 2 or not columns or len(columns) != len(refs)
            or op.get("include_headers") is not False or op.get("filters")
            or set(op) - {"type", "columns", "column_offsets", "relation", "include_headers",
                          "filters", "partial_output_contract"}):
        raise PlanError("The cited heading grid does not authorize a different table selection.")
    measures, labels, fields = [], [], set()
    for column, offset in zip(columns, query_output_offsets(op), strict=True):
        address = f"{get_column_letter(start + offset)}{row-1}"
        cell = cells.get((sheet, address), {})
        title = cell.get("value")
        if (cell.get("formula") or not isinstance(title, str) or title.strip() != column["heading"]
                or {"sheet": sheet, "cell": address, "text": title} not in refs
                or not static_input_allowed(sheet, address, policy)):
            raise PlanError("The calculated heading does not match the output's physical column.")
        name, equation = heading_definition(title)
        measure = aggregate(equation) if equation else None
        if equation and not measure:
            fields.update(inspect_expression(equation)["variables"])
            expected = {"heading": title.strip(), "expression": equation, "value_type": "decimal"}
            if "/" in equation and re.search(r"%|\b(?:percentage|percent|ratio)\b", name, re.I):
                expected["unit"] = "fraction"
        else:
            expected = {"heading": title.strip(), "field": name}
            if measure:
                expected["value_type"] = "decimal"
                measures.append({"heading": name, **measure})
                if "field" in measure:
                    fields.add(measure["field"])
            else:
                labels.append(name)
                fields.add(name)
        # Exact projection matters. Decimal coercion can silently collapse a
        # text identifier with leading zeroes into a different record key.
        if column != expected:
            raise PlanError("The proposed projection differs from the original output heading.")
    source = op.get("relation", {})
    if measures:
        if (source.get("type") != "group" or source.get("measures") != measures
                or source.get("group_by") != labels or source.get("filters")
                or set(source) - {"type", "input", "group_by", "measures", "filters", "partial_measure_contract"}):
            raise PlanError("The grouping or reduction differs from the current calculated headings.")
        source = source["input"]
    if source.get("type") not in {"source", "union"}:
        raise PlanError("A heading-only report cannot introduce unrequested transformations.")
    for node in relation_specs(source):
        if node["type"] == "union" and not node.get("types"):
            continue
        verify_source_scope(node, inventory)
        if node["type"] != "source" or any(
                field_key(field) != field_key(node.get("fields", {}).get(field, "")) for field in fields):
            raise PlanError("The reported field does not match the original source operand.")
    selected = {n["table_id"] for n in relation_specs(source) if n["type"] == "source"}
    available = {field_key(name) for table in (inventory or {}).get("tables", [])
                 if table["id"] in selected for name in table["columns"]}
    if inventory is None:
        available = {field_key(name) for node in relation_specs(source) if node["type"] == "source"
                     for name in node["fields"].values()}
    if has_external_settings(cells, sheet, available) or any(
            owner != sheet and not cell.get("formula") and isinstance(cell.get("value"), str)
            and external_condition(cell["value"], available) for (owner, _), cell in cells.items()):
        raise PlanError("A condition on another worksheet could restrict this report.")
