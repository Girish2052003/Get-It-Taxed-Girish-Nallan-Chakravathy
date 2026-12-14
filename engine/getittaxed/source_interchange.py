"""Streaming OpenDocument and Excel 2003 XML source readers.

Only stored typed values enter the deterministic evidence catalog. Formula
caches are retained as unavailable fields, never promoted to trusted numbers.
"""

import zipfile
from decimal import Decimal, InvalidOperation

from lxml import etree as ET
from openpyxl.utils.cell import get_column_letter

from .source_grid import grid_tables

OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
SS = "urn:schemas-microsoft-com:office:spreadsheet"


def _tag(ns, key):
    return "{" + ns + "}" + key


def _positive(value, label):
    number = int(value)
    if number < 1:
        raise ValueError(f"Invalid {label}")
    return number


def _number(value):
    try:
        if not value or not Decimal(value).is_finite():
            raise ValueError("Invalid stored spreadsheet number")
    except InvalidOperation as exc:
        raise ValueError("Invalid stored spreadsheet number") from exc
    return value


def _release(node):
    node.clear()
    while node.getprevious() is not None:
        del node.getparent()[0]


def _events(stream):
    events = iter(ET.iterparse(stream, events=("start", "end"),
                              resolve_entities=False, no_network=True, load_dtd=False))
    first = next(events, None)
    if first is None:
        raise ValueError("Empty spreadsheet XML")
    if first[1].getroottree().docinfo.doctype:
        raise ValueError("Spreadsheet XML with a DTD is unsupported")
    return first[1], events


def _odf_text(cell):
    def content(node):
        value = node.text or ""
        for child in node:
            if child.tag == _tag(TEXT, "s"):
                count = _positive(child.get(_tag(TEXT, "c"), "1"), "space repeat")
                if count > 32767:
                    raise ValueError("OpenDocument text exceeds the supported cell limit")
                value += " " * count
            elif child.tag == _tag(TEXT, "tab"):
                value += "\t"
            elif child.tag == _tag(TEXT, "line-break"):
                value += "\n"
            else:
                value += content(child)
            value += child.tail or ""
        return value

    return "\n".join(content(p) for p in cell.findall(_tag(TEXT, "p")))


def _odf_value(cell):
    kind = cell.get(_tag(OFFICE, "value-type"))
    if kind in {"float", "currency", "percentage"}:
        return _number(cell.get(_tag(OFFICE, "value")))
    if kind == "boolean":
        value = cell.get(_tag(OFFICE, "boolean-value"))
        if value not in ("true", "false"):
            raise ValueError("Invalid OpenDocument boolean")
        return value == "true"
    if kind in {"date", "time"}:
        return cell.get(_tag(OFFICE, kind + "-value"))
    if kind not in {None, "string"}:
        raise ValueError(f"Unsupported OpenDocument value type {kind}")
    explicit = cell.get(_tag(OFFICE, "string-value"))
    return explicit if explicit is not None else (_odf_text(cell) or None)


def _odf_rows(events, table):
    row_no = 1
    for event, node in events:
        if event == "start" and node.tag == _tag(TABLE, "table"):
            raise ValueError("Nested OpenDocument tables are unsupported")
        if event != "end":
            continue
        if node is table:
            return
        if node.tag != _tag(TABLE, "table-row"):
            continue
        repetitions = _positive(node.get(_tag(TABLE, "number-rows-repeated"), "1"), "row repeat")
        if row_no + repetitions - 1 > 1048576:
            raise ValueError("OpenDocument row exceeds the supported spreadsheet grid")
        values, formulas, merges = [], {}, []
        for cell in node:
            if cell.tag not in {_tag(TABLE, "table-cell"), _tag(TABLE, "covered-table-cell")}:
                continue
            count = _positive(cell.get(_tag(TABLE, "number-columns-repeated"), "1"), "column repeat")
            start = len(values) + 1
            if len(values) + count > 16384:
                raise ValueError("OpenDocument column exceeds the supported spreadsheet grid")
            formula = cell.get(_tag(TABLE, "formula"))
            value = None if formula else _odf_value(cell)
            span = _positive(cell.get(_tag(TABLE, "number-columns-spanned"), "1"), "column span")
            if span > 1:
                if count != 1 or start + span - 1 > 16384:
                    raise ValueError("Unsupported repeated or out-of-range merged OpenDocument cell")
                merges.append((start, start + span - 1))
            for col in range(start, start + count):
                if formula:
                    formulas[col] = "=" + formula if not formula.startswith("=") else formula
                values.append(value)
        _release(node)
        # A repeated empty formatting row changes coordinates, not population.
        if any(value not in (None, "") for value in values) or formulas:
            for number in range(row_no, row_no + repetitions):
                evidence = {}
                if formulas:
                    evidence["unavailable_cells"] = {f"{get_column_letter(c)}{number}": value for c, value in formulas.items()}
                if merges:
                    evidence["horizontal_merges"] = [f"{get_column_letter(a)}{number}:{get_column_letter(b)}{number}" for a, b in merges]
                yield number, values, evidence
        row_no += repetitions


def _ods_tables(path):
    with zipfile.ZipFile(path) as package:
        if len(set(package.namelist())) != len(package.infolist()):
            raise ValueError("Duplicate OpenDocument package parts")
        if package.read("mimetype").strip() != b"application/vnd.oasis.opendocument.spreadsheet":
            raise ValueError("Package is not an OpenDocument spreadsheet")
        with package.open("content.xml") as stream:
            root, events = _events(stream)
            if root.tag != _tag(OFFICE, "document-content"):
                raise ValueError("Unsupported OpenDocument root")
            for event, node in events:
                if event == "start" and node.tag == _tag(TABLE, "table"):
                    if node.getparent().tag != _tag(OFFICE, "spreadsheet"):
                        raise ValueError("Unexpected embedded OpenDocument table")
                    name = node.get(_tag(TABLE, "name"))
                    yield from grid_tables(_odf_rows(events, node), name, "ods")
                    _release(node)


def _excel_xml_rows(events, worksheet):
    row_no = 0
    for event, node in events:
        if event != "end":
            continue
        if node is worksheet:
            return
        if node.tag != _tag(SS, "Row"):
            continue
        row = _positive(node.get(_tag(SS, "Index"), str(row_no + 1)), "row index")
        if row <= row_no or row > 1048576:
            raise ValueError("Repeated or out-of-range Excel XML row")
        row_no = row
        values, unavailable, merges = [], {}, []
        for cell in node.findall(_tag(SS, "Cell")):
            col = _positive(cell.get(_tag(SS, "Index"), str(len(values) + 1)), "column index")
            if col <= len(values) or col > 16384:
                raise ValueError("Repeated or out-of-range Excel XML column")
            values.extend([None] * (col - len(values)))
            formula = cell.get(_tag(SS, "Formula"))
            data = cell.find(_tag(SS, "Data"))
            value = "".join(data.itertext()) if data is not None else None
            kind = data.get(_tag(SS, "Type")) if data is not None else None
            if formula or kind == "Error":
                unavailable[f"{get_column_letter(col)}{row}"] = formula or value or "Source cell error"
            elif kind == "Number":
                values[-1] = _number(value)
            elif kind == "Boolean":
                if value not in ("0", "1"):
                    raise ValueError("Invalid Excel XML boolean")
                values[-1] = value == "1"
            elif kind in {None, "String", "DateTime"}:
                values[-1] = value
            else:
                raise ValueError(f"Unsupported Excel XML data type {kind}")
            span = int(cell.get(_tag(SS, "MergeAcross"), "0"))
            if span < 0 or col + span > 16384:
                raise ValueError("Out-of-range Excel XML merged cell")
            if span:
                merges.append(f"{get_column_letter(col)}{row}:{get_column_letter(col + span)}{row}")
                values.extend([None] * span)
        evidence = {}
        if unavailable:
            evidence["unavailable_cells"] = unavailable
        if merges:
            evidence["horizontal_merges"] = merges
        _release(node)
        yield row, values, evidence


def _excel_xml_tables(path):
    with open(path, "rb") as stream:
        root, events = _events(stream)
        if root.tag != _tag(SS, "Workbook"):
            raise ValueError("XML is not an Excel 2003 SpreadsheetML workbook")
        for event, node in events:
            if event == "start" and node.tag == _tag(SS, "Worksheet"):
                yield from grid_tables(_excel_xml_rows(events, node), node.get(_tag(SS, "Name")), "spreadsheetml")
                _release(node)


def xml_kind(path):
    """Dispatch by the actual root, not by a failed financial extraction."""
    with open(path, "rb") as stream:
        root, _ = _events(stream)
        return "spreadsheetml" if root.tag == _tag(SS, "Workbook") else "records"


def interchange_tables(path, fmt):
    if fmt == ".ods":
        yield from _ods_tables(path)
    elif xml_kind(path) == "spreadsheetml":
        # A malformed or incomplete spreadsheet must not be reinterpreted
        # as an ordinary flat XML record export.
        yield from _excel_xml_tables(path)
    else:
        from .source_snapshots import read
        yield from read(path, ".xmlrecords")
