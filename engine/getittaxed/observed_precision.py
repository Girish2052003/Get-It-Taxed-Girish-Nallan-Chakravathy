"""Lossless representation of observed workbook numbers."""

from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import re

from .customer_margins import _binary64


def _check_encoding(value):
    """Independently count minimum binary64 steps and resolve midpoint ties."""
    n, d = abs(value.numerator), value.denominator
    units = (n << 1074) // d
    step = Fraction(2) ** (units.bit_length() - 1075 - 52)
    divisor = d * step.numerator
    whole, remainder = divmod(n * step.denominator, divisor)
    if remainder * 2 > divisor or remainder * 2 == divisor and whole % 2:
        whole += 1
    return (whole if value > 0 else -whole) * step, step


def fixed_equivalence(raw, fmt, *, verify=False):
    """Prove a unique fixed-scale spelling has exactly the source binary64 value.

    Callers must establish physical, non-formula numeric provenance and a
    resolved source style. A matching display alone never establishes identity.
    """
    if (not isinstance(raw, str) or len(raw) > 1000
            or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,4})?", raw)
            or not isinstance(fmt, str) or len(fmt) > 255 or not re.fullmatch(r"0(?:\.0+)?", fmt)):
        return None
    original = Decimal(raw)
    if not original or not -307 <= original.adjusted() <= 307:
        return None
    literal = Fraction(original)
    places = len(fmt.partition(".")[2])
    scale = 10 ** places
    encode = _check_encoding if verify else _binary64
    stored, step = encode(literal)
    if step * scale >= 1:
        return None  # The encoding interval must be narrower than one display unit.
    if verify:
        # Find the only candidate from the encoding independently of the XML spelling.
        whole, remainder = divmod(stored.numerator * scale, stored.denominator)
        units = whole + int(remainder * 2 > stored.denominator)
    else:
        units = round(literal * scale)
    candidate = Fraction(units, scale)
    if not units or candidate == literal or len(str(abs(units)).rstrip("0")) > 15 or encode(candidate)[0] != stored:
        return None
    digits = str(abs(units)).zfill(places + 1)
    fixed = ("-" if units < 0 else "") + (digits[:-places] + "." + digits[-places:] if places else digits)
    return {"raw_xml": raw, "format": fmt, "fixed_decimal": fixed, "common_binary64": str(stored)}


def _source_formats(info, source):
    from .number_formats import SnapshotNumberFormats
    from .relation_schema import demand
    from .workbooks import inspect_template

    if (not source or source.get("detected_format", Path(info["path"]).suffix.lower()) not in {
            ".xlsx", ".xlsm", ".xltx", ".xltm"}
            or source["sha256"] != info["sha256"] or info["id"] not in source["table_ids"]):
        return None
    book = inspect_template(source["snapshot_path"])
    demand(book["sha256"] == info["sha256"], "input_integrity", "Changed observed numeric source snapshot")
    sheets = [s for s in book["sheets"] if s["name"] == info["sheet"]]
    if len(sheets) != 1 or sheets[0].get("number_format_overrides"):
        return None
    formats = SnapshotNumberFormats(sheets[0], book["metadata"]["number_formats"])
    if len(formats.cells) != len(sheets[0]["cells"]):
        return None  # Duplicate source coordinates cannot establish a unique observation.
    return formats


def _destination(write, target):
    """Retain original General, plain numeric and unscaled accounting styles."""
    from .number_formats import analyze_number_format, check_write_format

    loc = write["cell"]
    fields = target.fields(loc)
    if (target.cells.get(loc, {}).get("kind", "blank") != "blank"
            or check_write_format(write, fields, overrides=target.overrides)[0]):
        return None
    fmt = fields["number_format"]
    if fmt == "General":
        return {"destination_format": fmt, "display_places": None}
    active = analyze_number_format(fmt, write["value"])
    if active["conditional"]:
        return None
    section = re.sub(r"(?:_ |\* )", "", active["section_code"]).strip()
    if not re.fullmatch(r"(?:\\?-)?(?:#,##)?0(?:\.0+)?", section):
        return None
    return {"destination_format": fmt, "display_places": len(section.partition(".")[2])}


def project_observed(task, context, rows, matrix, writes, evidence, target, *, verify):
    """Change only the spelling of otherwise withheld direct numeric projections."""
    from .contracts import query_output_offsets
    from .workbooks import address, coordinates, precision_issues

    op = task["operation"]
    relation = op.get("relation", {})
    nodes = relation.get("inputs", []) if relation.get("type") == "union" else [relation]
    if (task["kind"] != "table" or op.get("partial_output_contract") != 1
            or op.get("include_headers", True) or len(matrix) != len(rows)
            or any(key in op for key in ("order_by", "ranking", "group_by", "rounding", "measures"))
            or not nodes or any(node.get("type") != "source" for node in nodes)):
        return
    issues = [i for i in precision_issues(writes) if i["precision_code"] == "significant_digits"]
    if not issues:
        return
    inputs = {i["id"]: i for i in evidence["inputs"]}
    if len(inputs) != len(evidence["inputs"]):
        return
    files = {f["path"]: f for f in context["inventory"]["files"]}
    by_cell = {w["cell"]: w for w in writes}
    top, left = coordinates(task["target"])
    offsets = query_output_offsets(op)
    styles, selected, proofs = {}, {}, []
    for issue in issues:
        loc = issue["cell"]
        write = by_cell[loc]
        r, c = coordinates(loc)
        i, j = r - top, offsets.index(c - left)
        column, row = op["columns"][j], rows[i]
        field = column.get("field")
        if (not field or "expression" in column or column.get("value_type") != "decimal"
                or write["kind"] != "value" or write.get("value_type") != "decimal"
                or write.get("unit") not in (None, "percent_points")
                or write["value"] != matrix[i][j] or len(row["refs"]) != 1
                or field in row["evidence"].get("unavailable_fields", {})):
            continue
        table, physical_row = row["refs"][0]
        info = inputs.get(table)
        if not info or not info["metadata_applies"]:
            continue
        if table not in selected:
            selected[table] = set(info["selected_rows"])
        if physical_row not in selected[table]:
            continue
        position = info["column_positions"].get(info["fields"].get(field))
        if not position or not (destination := _destination(write, target)):
            continue
        if table not in styles:
            styles[table] = _source_formats(info, files.get(info["path"]))
        source = styles[table]
        if source is None:
            continue
        cell = address(physical_row, position)
        original = source.cells.get(cell, {})
        fields = source.fields(cell)
        if (original.get("kind") != "value" or original.get("formula") or original.get("data_type") != "n"
                or fields.get("number_format_status") != "resolved"):
            continue
        raw = original["value"]
        proof = fixed_equivalence(raw, fields["number_format"], verify=verify)
        if (not proof or Decimal(raw) != Decimal(write["value"])
                or Decimal(raw) != Decimal(row["values"][field])):
            continue
        proofs.append({"cell": loc, "field": field, "table_id": table, "source_sheet": info["sheet"],
                       "source_cell": cell, "source_sha256": info["sha256"], "observed_decimal": write["value"],
                       **proof, **destination})
        matrix[i][j] = write["value"] = proof["fixed_decimal"]
    if proofs:
        evidence["observed_decimal_equivalence"] = {"cells": proofs, "notice":
            "The fixed decimal and source XML encode the identical binary64 number. "
            "Saved numeric values are checked at full precision. The original destination format may display fewer places."}
