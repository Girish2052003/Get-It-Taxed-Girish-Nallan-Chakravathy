"""Inert HTML table evidence with explicit multi-level header geometry.

Only declared heading spans are expanded, as coordinate references rather
than duplicated values. Data cells remain one physical cell per field.
"""
import re
from lxml import etree

from .source_snapshots import _document, _schema, _record, UnsupportedSnapshot

MAX_COLUMNS = 16384
MAX_HEADER_ROWS = 64
MAX_HEADER_CELLS = 100000
MAX_HEADING_BYTES = 4 * 1024**2
_DYNAMIC = ".//br|.//img|.//object|.//iframe"


def _cells(row, tag):
    cells = row.xpath("./th|./td")
    if not cells or any(c.tag != tag or c.xpath(_DYNAMIC) for c in cells):
        raise UnsupportedSnapshot("Expected explicit TH headers and rectangular text-only TD rows")
    return cells


def _text(cell):
    return "".join(cell.itertext()).strip()


def _span(cell, name, maximum):
    raw = cell.get(name, "1")
    if not re.fullmatch(r"[1-9][0-9]{0,5}", raw) or int(raw) > maximum:
        raise UnsupportedSnapshot("Invalid or oversized HTML header " + name)
    return int(raw)


def _headings(rows):
    if not 1 <= len(rows) <= MAX_HEADER_ROWS:
        raise UnsupportedSnapshot("HTML header depth exceeds the bounded contract")
    occupied, anchors = {}, []
    for r, row in enumerate(rows, 1):
        col = 1
        for position, cell in enumerate(_cells(row, "th"), 1):
            while (r, col) in occupied:
                col += 1
            height = _span(cell, "rowspan", len(rows))
            width = _span(cell, "colspan", MAX_COLUMNS)
            label = _text(cell)
            if (not label or r + height - 1 > len(rows) or col + width - 1 > MAX_COLUMNS
                    or len(occupied) + height * width > MAX_HEADER_CELLS):
                raise UnsupportedSnapshot("HTML heading is empty or spans outside the declared header geometry")
            anchor = {"row": r, "column": col, "physical_cell": position,
                      "rowspan": height, "colspan": width, "text": label,
                      "line": cell.sourceline}
            index = len(anchors)
            for i in range(r, r + height):
                for j in range(col, col + width):
                    if (i, j) in occupied:
                        raise UnsupportedSnapshot("Overlapping HTML header spans")
                    occupied[i, j] = index
            anchors.append(anchor)
            col += width
    width = max((col for _, col in occupied), default=0)
    if not width or len(occupied) != len(rows) * width:
        raise UnsupportedSnapshot("HTML header grid has an unidentified physical column")
    names, paths, canonical_names = [], {}, set()
    budget = MAX_HEADING_BYTES
    for col in range(1, width + 1):
        identity = []
        for r in range(1, len(rows) + 1):
            index = occupied[r, col]
            if not identity or identity[-1] != index:
                identity.append(index)
        labels = [anchors[index]["text"] for index in identity]
        name = " / ".join(labels)
        canonical = " ".join(name.casefold().split())
        budget -= len(name.encode("utf-8"))
        if not canonical or canonical in canonical_names or budget < 0:
            raise UnsupportedSnapshot("HTML header paths are ambiguous or exceed the bounded heading budget")
        canonical_names.add(canonical)
        names.append(name)
        paths[name] = {"labels": labels, "anchors": identity, "column": col}
    return names, anchors, paths


def tables(path):
    data = _document(path)
    data.decode("utf-8-sig", errors="strict")
    if b"\0" in data:
        raise ValueError("Invalid NUL in HTML source")
    parser = etree.HTMLParser(no_network=True, recover=False, encoding="utf-8")
    page = etree.fromstring(data, parser)
    tables = [] if page is None else page.xpath("//table")
    if not tables:
        raise UnsupportedSnapshot("No explicit HTML tables")
    for number, table in enumerate(tables, 1):
        if table.xpath(".//table|.//tfoot|.//script|.//style|.//template|.//input|.//noscript|.//select|.//textarea"):
            raise UnsupportedSnapshot("Supply static HTML tables without dynamic cells, nested tables or footers")
        rows = table.xpath("./tr|./thead/tr|./tbody/tr")
        if not rows or len(rows) != len(table.xpath(".//tr")):
            raise UnsupportedSnapshot("Unsupported HTML row layout")
        heads = table.xpath("./thead")
        if len(heads) > 1:
            raise UnsupportedSnapshot("Multiple HTML header sections need separate tables")
        if heads:
            header_rows = heads[0].xpath("./tr")
            if not header_rows or header_rows != rows[:len(header_rows)]:
                raise UnsupportedSnapshot("HTML header must precede the entire detail population")
        else:
            header_rows = rows[:1]
            # Do not infer multi-row header semantics from later body cells.
            if any(cell.get("rowspan", "1") != "1" or cell.get("colspan", "1") != "1"
                   for cell in _cells(header_rows[0], "th")):
                raise UnsupportedSnapshot("Spanning HTML headings need an explicit THEAD section")
        names, anchors, paths = _headings(header_rows)
        count = len(header_rows)
        metadata = _schema(names, "html", table_number=number, position="one-based table row",
                           header_row=count, encoding="utf-8",
                           interpretation="DOM text, including CSS-hidden rows",
                           html_header_contract=1, html_header_rows=list(range(1, count + 1)),
                           html_header_cells=anchors, html_header_paths=paths)

        def records():
            for index, row in enumerate(rows[count:], count + 1):
                cells = _cells(row, "td")
                if len(cells) != len(names) or any(
                        c.get("rowspan", "1") != "1" or c.get("colspan", "1") != "1" for c in cells):
                    raise UnsupportedSnapshot(f"HTML table {number} row {index} is not a rectangular physical data row")
                values = [_text(cell) for cell in cells]
                yield _record(index, names, values, html_table=number, line=row.sourceline,
                              html_cells=[{"row": index, "column": j, "line": cell.sourceline}
                                          for j, cell in enumerate(cells, 1)])

        yield f"Table {number}", names, metadata, records()
