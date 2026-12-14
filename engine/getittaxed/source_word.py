"""Static Word main-body evidence, without executing Word or trusting field caches."""
import zipfile

from lxml import etree

from .source_grid import grid_tables
from .source_snapshots import DOCUMENT_BYTES, UnsupportedSnapshot, _schema

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def tag(name):
    return "{" + W + "}" + name


def _xml(package, name):
    part = package.getinfo(name)
    if part.file_size > DOCUMENT_BYTES:
        raise UnsupportedSnapshot("Partition the Word document into main parts of at most 32 MiB")
    with package.open(part) as stream:
        raw = stream.read(DOCUMENT_BYTES + 1)
    if len(raw) > DOCUMENT_BYTES:
        raise UnsupportedSnapshot("Word XML exceeds the bounded reader")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(raw, parser=parser)
    if root.getroottree().docinfo.doctype:
        raise UnsupportedSnapshot("Word evidence cannot contain a DTD")
    return root


def _body(path):
    with zipfile.ZipFile(path) as package:
        if len(set(package.namelist())) != len(package.infolist()):
            raise ValueError("Duplicate Word package parts")
        root = _xml(package, "word/document.xml")
    bodies = root.findall(tag("body"))
    if root.tag != tag("document") or len(bodies) != 1:
        raise UnsupportedSnapshot("Expected an ordinary WordprocessingML main document with one body")
    return bodies[0]


def has_word_tables(path):
    return next(_body(path).iter(tag("tbl")), None) is not None


def _children(node, allowed, reason):
    tags = {tag(name) for name in allowed}
    if any(isinstance(child.tag, str) and child.tag not in tags for child in node):
        raise UnsupportedSnapshot(reason)


def _paragraph_text(paragraph):
    _children(paragraph, {"pPr", "r"}, "Word financial cells need ordinary static paragraphs")
    parts = []
    for run in paragraph.findall(tag("r")):
        _children(run, {"rPr", "t", "tab", "br", "cr", "noBreakHyphen", "softHyphen"},
                  "Word financial cells contain a field, drawing or other unresolved content")
        for child in run:
            if child.tag == tag("t"):
                parts.append(child.text or "")
            elif child.tag == tag("tab"):
                parts.append("\t")
            elif child.tag in {tag("br"), tag("cr")}:
                if child.get(tag("type")) not in (None, "textWrapping"):
                    raise UnsupportedSnapshot("Word financial cells contain a non-text break")
                parts.append("\n")
            elif child.tag == tag("noBreakHyphen"):
                parts.append("\u2011")
            elif child.tag == tag("softHyphen"):
                parts.append("\u00ad")
    return "".join(parts)


def _table_rows(table, ordinal, paragraph_ids):
    _children(table, {"tblPr", "tblGrid", "tr"}, "Word table rows contain unsupported wrappers")
    forbidden = {tag(name) for name in (
        "tbl", "gridSpan", "vMerge", "hMerge", "gridBefore", "gridAfter",
        "cellIns", "cellDel", "cellMerge", "ins", "del", "moveFrom", "moveTo",
        "fldSimple", "fldChar", "instrText", "sdt", "altChunk", "drawing",
        "object", "vanish", "webHidden", "tblPrChange", "trPrChange", "tcPrChange",
        "pPrChange", "rPrChange", "numberingChange", "numPr",
    )}
    if any(node.tag in forbidden for node in table.iterdescendants()):
        raise UnsupportedSnapshot("Word table has merged, dynamic, hidden, nested or revised cells; supply confirmed flat values")
    rows = table.findall(tag("tr"))
    if not rows:
        raise UnsupportedSnapshot("Word table has no physical rows")
    widths = {len(row.findall(tag("tc"))) for row in rows}
    if len(widths) != 1 or not 1 <= next(iter(widths)) <= 16384:
        raise UnsupportedSnapshot("Word table is not a rectangular bounded grid")
    width = next(iter(widths))
    grid = table.find(tag("tblGrid"))
    if grid is not None and len(grid.findall(tag("gridCol"))) != width:
        raise UnsupportedSnapshot("Word table grid disagrees with its physical cells")
    marked, records = [], []
    for number, row in enumerate(rows, 1):
        _children(row, {"trPr", "tc"}, "Word table contains wrapped or nonphysical cells")
        marker = row.findall("./" + tag("trPr") + "/" + tag("tblHeader"))
        if len(marker) > 1:
            raise UnsupportedSnapshot("Word table has contradictory header declarations")
        if marker:
            value = marker[0].get(tag("val"), "true")
            if value not in {"true", "1", "on", "false", "0", "off"}:
                raise UnsupportedSnapshot("Word repeat-header declaration is invalid")
            if value in {"true", "1", "on"}:
                marked.append(number)
        values, locations = [], []
        for column, cell in enumerate(row.findall(tag("tc")), 1):
            _children(cell, {"tcPr", "p"}, "Word financial cells need ordinary static paragraphs")
            paragraphs = cell.findall(tag("p"))
            if not paragraphs:
                raise UnsupportedSnapshot("Word financial cell has no physical paragraph")
            values.append("\n".join(_paragraph_text(p) for p in paragraphs))
            locations.append({"column": column, "paragraphs": [paragraph_ids[p] for p in paragraphs]})
        records.append((number, values, {"word_table": ordinal, "table_row": number, "word_cells": locations}))
    if marked not in ([], [1]):
        raise UnsupportedSnapshot("Word table has an unsupported multi-row or non-leading declared header")
    return bool(marked), records


def word_tables(path):
    body = _body(path)
    paragraphs = list(body.iter(tag("p")))
    paragraph_ids = {p: i for i, p in enumerate(paragraphs, 1)}
    tables = list(body.iter(tag("tbl")))
    if any(table.getparent() is not body for table in tables):
        raise UnsupportedSnapshot("Nested or wrapped Word tables need an explicitly normalized flat export")
    if tables and (next(body.iter(tag("altChunk")), None) is not None
                   or any(node.tag in {tag("ins"), tag("del"), tag("moveFrom"), tag("moveTo")}
                          for node in body.iter())):
        raise UnsupportedSnapshot("Word table document contains unresolved inserted, deleted or imported content")
    # Keep body-paragraph text, including table paragraphs, separate from
    # executable numeric populations. The file's original bytes stay retained.
    yield None, ["text"], {
        "format": "docx", "record_type": "text",
        "limitations": "Main-body paragraph text. Not executable tabular evidence.",
    }, ((number, {"text": "".join(t.text or "" for t in p.iter(tag("t")))},
         {"paragraph": number}) for p, number in paragraph_ids.items())
    for ordinal, table in enumerate(tables, 1):
        marked, records = _table_rows(table, ordinal, paragraph_ids)
        captions = table.findall("./" + tag("tblPr") + "/" + tag("tblCaption"))
        if len(captions) > 1:
            raise UnsupportedSnapshot("Word table has multiple captions")
        caption = captions[0].get(tag("val")) if captions else None
        name = caption or f"Table {ordinal}"
        common = {"word_table_contract": 1, "word_table_number": ordinal,
                  "position": "one-based physical table row",
                  **({"native_name": caption} if caption else {})}
        if marked:
            header_no, names, header_evidence = records[0]
            meta = _schema(names, "docx", header_row=header_no,
                           declared_word_header={"values": names, **header_evidence},
                           **common)
            yield name, names, meta, ((row, dict(zip(names, values, strict=True)), evidence)
                                      for row, values, evidence in records[1:])
        else:
            if any(not any(value != "" for value in values) for _, values, _ in records):
                raise UnsupportedSnapshot("Unmarked Word grid contains an entirely empty row; confirm the table layout")
            for sheet, columns, meta, rows in grid_tables(iter(records), name, "docx"):
                meta.update(common)
                yield sheet, columns, meta, rows
