"""Locate declared OOXML calculations without executing workbook content.

A value without its own ``f`` element can still be an array, data-table,
calculated-column, pivot or external-query cache. Declarations bind these
dependencies to physical ranges; their mere presence elsewhere never discredits
an unrelated constant. Range traversal is streamed, not expanded over the grid.
"""

import hashlib
import heapq
import posixpath
import zipfile
from bisect import bisect_left

from lxml import etree as ET

from . import workbooks as wb


def _relationships(package, part):
    folder, base = posixpath.split(part)
    path = posixpath.join(folder, "_rels", base + ".rels")
    if path not in package.namelist():
        return {}
    for link in wb.xml(package, path):
        if (link.get("Type", "").rsplit("/", 1)[-1] in {"table", "pivotTable", "queryTable"}
                and link.get("TargetMode") == "External"):
            raise ValueError("An external computational part relationship cannot establish local source values")
    return wb.relationships(package, part)


def _feature(kind, part, area, declaration, **extra):
    if not isinstance(area, str) or not area:
        raise ValueError(f"Declared {kind} dependency has no cell range")
    area = area.replace("$", "").upper()
    top, left, bottom, right = wb.bounds(area)
    if "anchor" in extra:
        row, col = wb.coordinates(extra["anchor"])
        if not top <= row <= bottom or not left <= col <= right:
            raise ValueError("Formula anchor is outside its declared calculation range")
    return {"feature": kind, "part": part, "range": area,
            "declaration_sha256": hashlib.sha256(ET.tostring(declaration)).hexdigest(),
            "handling": "preserved_not_executed", "cached_values_trusted": False,
            "reason": "Stored results require a calculation or refresh that this reader does not execute.", **extra}


def _area(top, left, bottom, right):
    start, end = wb.address(top, left), wb.address(bottom, right)
    return start if start == end else start + ":" + end


def _table_features(package, part, table):
    top, left, bottom, right = wb.bounds(table.get("ref", ""))
    headers, totals = int(table.get("headerRowCount", "1")), int(table.get("totalsRowCount", "0"))
    columns = table.findall(wb.tag("tableColumns") + "/" + wb.tag("tableColumn"))
    if (headers not in (0, 1) or totals not in (0, 1)
            or len(columns) != right - left + 1 or headers + totals > bottom - top + 1):
        raise ValueError("Table calculation declaration has inconsistent row or column geometry")
    result = []
    body_start, body_end = top + headers, bottom - totals
    queries = [target for kind, target in _relationships(package, part).values() if kind == "queryTable"]
    if table.get("tableType") == "queryTable" or int(table.get("connectionId", "0")) != 0:
        queries = queries or [part]
    for query_part in queries:
        declaration = table if query_part == part else wb.xml(package, query_part)
        if query_part != part and declaration.tag != wb.tag("queryTable"):
            raise ValueError("Referenced query-table part has an unsupported declaration")
        result.append(_feature("query_table", query_part,
                               _area(body_start, left, bottom, right) if body_start <= bottom else table.get("ref"),
                               declaration, table_part=part, table_range=table.get("ref"),
                               **({"population_only": True} if body_start > bottom else {})))
    for index, column in enumerate(columns, left):
        formulas = column.findall(wb.tag("calculatedColumnFormula"))
        total_formulas = column.findall(wb.tag("totalsRowFormula"))
        if len(formulas) > 1 or len(total_formulas) > 1:
            raise ValueError("Table column repeats a calculation declaration")
        if formulas and body_start <= body_end:
            result.append(_feature("calculated_column", part, _area(body_start, index, body_end, index),
                                   formulas[0], column=column.get("name"), formula=formulas[0].text or ""))
        function = column.get("totalsRowFunction", "none")
        if totals and (total_formulas or function != "none"):
            declaration = total_formulas[0] if total_formulas else column
            result.append(_feature("table_total", part, _area(bottom, index, bottom, index), declaration,
                                   column=column.get("name"), function=function,
                                   formula=total_formulas[0].text or "" if total_formulas else None))
    return result


def inspect_computations(package, part, tables=(), *, row_progress=None):
    """Return range-bound dependencies and horizontal merge observations.

    ``tables`` contains the exact relationship-resolved table parts and XML
    nodes. Workbook names, customer labels and file names carry no semantics.
    """
    features, merged = [], {}
    row_tag, cell_tag, formula_tag = map(wb.tag, ("row", "c", "f"))
    seen = 0
    with package.open(part) as stream:
        for _, node in ET.iterparse(stream, events=("end",), tag=(row_tag, wb.tag("mergeCell")),
                                    resolve_entities=False, no_network=True, load_dtd=False):
            if node.tag == row_tag:
                # Filter in libxml before creating Python objects. Rows may
                # contain thousands of styled cells and no formulas at all.
                for formula in node.iter(formula_tag):
                    kind = formula.get("t", "normal")
                    area = formula.get("ref")
                    # A shared group's ref is not blanket ownership: a member
                    # must carry t='shared' and si. Explicit literal overrides
                    # inside that rectangle remain source constants.
                    if kind in {"array", "dataTable"} or (area and kind != "shared"):
                        # As in the cell reader, only the first direct <f>
                        # of a direct <c> is the cell's formula declaration.
                        cell = formula.getparent()
                        if (cell.tag != cell_tag or cell.getparent() is not node
                                or cell.find(formula_tag) is not formula):
                            continue
                        features.append(_feature({"array": "array_formula", "dataTable": "data_table_formula"}
                                                 .get(kind, "special_formula_range"),
                                                 part, area, formula, anchor=cell.get("r"),
                                                 formula="=" + (formula.text or "")))
                seen += 1
                if row_progress and seen % 256 == 0:
                    row_progress(seen)
            else:
                ref = node.get("ref")
                top, left, bottom, right = wb.bounds(ref)
                if top == bottom and left != right:
                    merged.setdefault(top, []).append(ref)
            node.clear()
            while node.getprevious() is not None:
                del node.getparent()[0]
    for table_part, table in tables:
        features.extend(_table_features(package, table_part, table))
    bound_queries = {feature["part"] for feature in features if feature["feature"] == "query_table"}
    for kind, target in _relationships(package, part).values():
        if kind == "queryTable" and target not in bound_queries:
            definition = wb.xml(package, target)
            if definition.tag != wb.tag("queryTable"):
                raise ValueError("Referenced query-table part has an unsupported declaration")
            # A worksheet relationship establishes ownership but does not state
            # a cell range. Never guess placement from a query or sheet name.
            # Only this sheet is unresolved; unrelated sheets remain readable.
            features.append(_feature("query_table", target, "A1:XFD1048576", definition,
                                     binding="worksheet_only", stored_cells_only=True))
            continue
        if kind != "pivotTable":
            continue
        definition = wb.xml(package, target)
        location = definition.find(wb.tag("location"))
        if definition.tag != wb.tag("pivotTableDefinition") or location is None:
            raise ValueError("Referenced pivot table has no supported location declaration")
        features.append(_feature("pivot_table", target, location.get("ref"), definition))
    return features, merged


class RowDependencies:
    """Walk dependencies covering a stored source row without expanding ranges."""

    def __init__(self, features):
        self.pending = sorted((wb.bounds(f["range"])[0], i, wb.bounds(f["range"]), f)
                              for i, f in enumerate(features) if not f.get("population_only"))
        self.position = 0
        self.active = {}
        self.ends = []

    def for_row(self, row):
        while self.ends and self.ends[0][0] < row:
            _, ident = heapq.heappop(self.ends)
            self.active.pop(ident, None)
        while self.position < len(self.pending) and self.pending[self.position][0] <= row:
            _, ident, (top, left, bottom, right), feature = self.pending[self.position]
            self.position += 1
            if bottom >= row:
                self.active[ident] = (left, right, feature)
                heapq.heappush(self.ends, (bottom, ident))
        return self.active.values()


class RowCoverage:
    """Compact coverage of observed rows within one indexed source table."""

    def __init__(self):
        self.spans, self.ends = [], []
        self.left = self.right = None

    def observe(self, number, columns=()):
        if not (self.ends[-1] if self.ends else 0) < number <= 1048576:
            raise ValueError("Source table contains repeated, unordered or out-of-range rows")
        if self.ends and number == self.ends[-1] + 1:
            self.spans[-1][1] = self.ends[-1] = number
        else:
            self.spans.append([number, number])
            self.ends.append(number)
        for column in columns:
            self.left = column if self.left is None else min(self.left, column)
            self.right = column if self.right is None else max(self.right, column)

    def missing(self, top, bottom):
        position = top
        index = bisect_left(self.ends, top)
        while index < len(self.spans):
            first, last = self.spans[index]
            if first > bottom:
                break
            if first > position:
                yield position, first - 1
            position = max(position, last + 1)
            if position > bottom:
                return
            index += 1
        if position <= bottom:
            yield position, bottom


def _intersection(left, right):
    if left is None or right is None:
        return None
    top, first = max(left[0], right[0]), max(left[1], right[1])
    bottom, last = min(left[2], right[2]), min(left[3], right[3])
    return (top, first, bottom, last) if top <= bottom and first <= last else None


def _outside(rectangle, excluded):
    """Subtract native-table rectangles using geometry, never cell enumeration."""
    remaining = [rectangle] if rectangle is not None else []
    for mask in excluded:
        pieces = []
        for area in remaining:
            overlap = _intersection(area, mask)
            if overlap is None:
                pieces.append(area)
                continue
            top, left, bottom, right = area
            r1, c1, r2, c2 = overlap
            for piece in ((top, left, r1 - 1, right), (r2 + 1, left, bottom, right),
                          (r1, left, r2, c1 - 1), (r1, c2 + 1, r2, right)):
                if piece[0] <= piece[2] and piece[1] <= piece[3]:
                    pieces.append(piece)
        remaining = pieces
    return remaining


def unresolved_populations(features, coverage, *, ownership, body=None, table_part=None, excluded=()):
    """Bind unrepresented rows and refresh-owned populations to one source table.

    Stored row counts remain literal observations. Missing spans are symbolic
    evidence that selection/counting cannot establish a complete population.
    Partial-column pivots do not discredit unrelated stored columns.
    """
    result = []

    def add(feature, area, cause):
        result.append({"feature": feature["feature"], "part": feature["part"],
                       "range": _area(*area), "declaration_sha256": feature["declaration_sha256"],
                       "cause": cause})

    for feature in features:
        declared = wb.bounds(feature["range"])
        regions = _outside(_intersection(declared, ownership), excluded)
        if not feature.get("stored_cells_only") and not feature.get("population_only"):
            for top, left, bottom, right in regions:
                for first, last in coverage.missing(top, bottom):
                    add(feature, (first, left, last, right), "missing_declared_rows")
        if feature["feature"] not in {"query_table", "pivot_table"}:
            continue
        if table_part and feature.get("table_part") == table_part:
            add(feature, body or wb.bounds(feature["table_range"]), "refresh_required")
        elif (body is not None and declared[1] <= body[1] and declared[3] >= body[3]
              and _intersection(declared, body) is not None):
            for area in _outside(_intersection(declared, body), excluded):
                add(feature, area, "refresh_required")
        elif body is None and feature.get("stored_cells_only"):
            for area in regions:
                add(feature, area, "refresh_required")
    return result


def unavailable_detail(feature):
    # Existing grid readers classify leading '=' declarations as unsupported
    # computations, preserving the category through ordinary/named source grids.
    return ("=" + feature["feature"] + " " + feature["range"] + " (" + feature["part"] +
            "): stored result is unverified; calculation or refresh was not executed")


def first_snapshot_computation(path, *, previous_index_version=None):
    """Find a newly understood dependency in an authenticated retained workbook.

    Compatibility checks need only one concrete affected declaration to require a
    fresh extraction; they never modify the original inventory or read user files
    that have changed since that inventory was captured.
    """
    with zipfile.ZipFile(path) as package:
        _, _, layout = wb.package_layout(package)
        for name, _, kind, part in layout:
            if kind != "worksheet":
                continue
            tables = [(target, wb.xml(package, target))
                      for kind, target in _relationships(package, part).values() if kind == "table"]
            features, _ = inspect_computations(package, part, tables)
            for feature in features:
                # v12 through v16 withheld every cell carrying <f>, even an empty
                # formula declaration. A singleton range adds no follower or
                # missing-row placement. Do not block unrelated static values
                # merely because that known-safe old rejection is now inventoried.
                anchor = feature.get("anchor")
                if previous_index_version in {"v12", "v13", "v14", "v15", "v16"} and anchor:
                    row, col = wb.coordinates(anchor)
                    if wb.bounds(feature["range"]) == (row, col, row, col):
                        continue
                return {**feature, "sheet": name}
    return None


def first_snapshot_text_difference(path):
    """Stream literal OOXML cells whose prior raw spelling changes identity.

    Keep only differing shared-string indices, never a workbook-wide text copy.
    An unused entry, a formula cache or an escape split between rich-text runs
    cannot invalidate an otherwise unchanged retained source value.
    """
    def changed(node, *, rich):
        if rich:
            raw = "".join(text.text or "" for text in node.xpath("./m:t|./m:r/m:t", namespaces={"m": wb.NS}))
        else:
            raw = node.text or ""
        try:
            return (wb.rich_text(node) if rich else wb.decode_xstring(raw)) != raw
        except ValueError:
            # Defer malformed unused shared text until a literal cell uses it.
            return True

    with zipfile.ZipFile(path) as package:
        _, links, layout = wb.package_layout(package)
        shared = next((part for kind, part in links.values() if kind == "sharedStrings"), None)
        different = set()
        if shared:
            with package.open(shared) as stream:
                for index, (_, node) in enumerate(ET.iterparse(stream, events=("end",), tag=wb.tag("si"),
                                                              resolve_entities=False, no_network=True)):
                    if changed(node, rich=True):
                        different.add(index)
                    node.clear()
                    while node.getprevious() is not None:
                        del node.getparent()[0]
        for name, _, kind, part in layout:
            if kind != "worksheet":
                continue
            with package.open(part) as stream:
                for _, row in ET.iterparse(stream, events=("end",), tag=wb.tag("row"),
                                           resolve_entities=False, no_network=True):
                    for cell in row.findall(wb.tag("c")):
                        if cell.find(wb.tag("f")) is not None:
                            continue  # These stored results were already unavailable.
                        storage = cell.get("t", "n")
                        node = cell.find(wb.tag("is") if storage == "inlineStr" else wb.tag("v"))
                        if node is None:
                            continue
                        affected = (int(node.text) in different if storage == "s" and node.text is not None else
                                    changed(node, rich=storage == "inlineStr") if storage in {"inlineStr", "str"} else False)
                        if affected:
                            return {"feature": "ooxml_escaped_text", "sheet": name, "part": part,
                                    "cell": cell.get("r"), "text_storage": storage,
                                    "declaration_sha256": hashlib.sha256(ET.tostring(cell)).hexdigest(),
                                    "reason": "Current OOXML decoding changes a previously retained literal text identity"}
                    row.clear()
                    while row.getprevious() is not None:
                        del row.getparent()[0]
    return None
