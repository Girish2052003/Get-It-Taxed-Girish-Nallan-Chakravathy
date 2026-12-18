"""Lossless workbook geometry and locally paged planning documents."""

import json
from collections import Counter, defaultdict
from itertools import groupby

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .config import DEFAULT_PLANNING_PAGE_BYTES
from .contracts import PlanError, canonical, fingerprint
from .requirements import instruction_id
from .template_references import TemplateReferences

PAGE_BYTES = DEFAULT_PLANNING_PAGE_BYTES
REQUEST_BYTES = 65536


def compact_inventory_enabled(settings):
    """New interactive runs can use the compact encoding, including manual page sizes."""
    return settings.get("planning_page_selection") == "automatic" or (
        settings.get("execution_mode_contract") == 1 and settings.get("execution_mode") == "agentic")


def request_bytes(page_bytes):
    """Keep retained layouts identical. Larger opt-in pages allow a bounded
    envelope for two inline pages, a retrieved page and their contract.
    Provider context checks and all run reservations still apply.
    """
    return REQUEST_BYTES if page_bytes <= 22000 else min(4 * REQUEST_BYTES, REQUEST_BYTES + 3 * page_bytes)


def wire_size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def pack(records, limit=PAGE_BYTES):
    """Page by serialized bytes, preserving every record in order."""
    page, size = [], 2
    for record in records:
        n = wire_size(record) + 2
        if n + 2 > limit:
            raise PlanError("An individual planning record exceeds the page budget.")
        if page and size + n > limit:
            yield page
            page, size = [], 2
        page.append(record)
        size += n
    if page:
        yield page


def fragments(record, limit):
    """Split an oversized record losslessly, including a maximal-length Excel string."""
    if wire_size(record) + 4 <= limit:
        yield record
        return
    encoded = canonical(record)
    ident = fingerprint(record)
    i = 0
    while i < len(encoded):
        end = min(i + max(1, (limit - 512) // 8), len(encoded))
        yield {"json_fragment": encoded[i:end], "record_id": ident, "offset": i, "final": end == len(encoded)}
        i = end


def _areas(cells):
    """Merge horizontal runs, then vertically adjoining runs of equal width."""
    rows = defaultdict(list)
    for row, col in cells:
        rows[row].append(col)
    rectangles, active, previous = [], {}, None
    for row in sorted(rows):
        if previous != row - 1:
            rectangles.extend(active.values())
            active = {}
        intervals = []
        for col in sorted(rows[row]):
            if intervals and intervals[-1][1] == col - 1:
                intervals[-1][1] = col
            else:
                intervals.append([col, col])
        current = {}
        for first, last in intervals:
            item = active.pop((first, last), [first, row, last, row])
            item[3] = row
            current[first, last] = item
        rectangles.extend(active.values())
        active, previous = current, row
    rectangles.extend(active.values())
    for c1, r1, c2, r2 in rectangles:
        start = f"{get_column_letter(c1)}{r1}"
        yield start if (c1, r1) == (c2, r2) else f"{start}:{get_column_letter(c2)}{r2}"


def sheet_records(sheet, references=None):
    """Nonempty cells retain exact values/formulas. Geometry retains all original attributes."""
    blanks = defaultdict(list)
    yield {
        "layout": {
            k: v
            for k, v in sheet.items()
            if k
            not in {
                "cells",
                "formatted_ranges",
                "referenced_ranges",
                "merged_ranges",
                "symbolic_ranges",
                "data_validations",
                "instructions",
            }
        }
    }
    for cell in sheet.get("cells", []):
        if cell.get("value") not in (None, "") or cell.get("formula"):
            record = {"cell": cell}
            yield references.annotate(sheet["name"], record) if references is not None else record
        else:
            attrs = canonical({k: v for k, v in cell.items() if k != "address"})
            blanks[attrs].append(coordinate_to_tuple(cell["address"]))
    for attrs, coords in blanks.items():
        areas = list(_areas(coords))
        for page in pack(areas, PAGE_BYTES // 2):
            yield {"blank_areas": page, "attributes": json.loads(attrs)}
    formatted_rows = defaultdict(list)
    for entry in sheet.get("formatted_ranges", []):
        if "row" in entry:
            formatted_rows[canonical({k: v for k, v in entry.items() if k != "row"})].append(entry["row"])
        else:
            yield {"formatted_ranges": entry}
    for attrs, rows in formatted_rows.items():
        for area in _areas((row, 1) for row in rows):
            yield {"formatted_rows": area.replace("A", ""), "attributes": json.loads(attrs)}
    for key in ("merged_ranges", "referenced_ranges", "symbolic_ranges", "data_validations", "instructions"):
        for record in sheet.get(key, []):
            if key == "instructions":
                record = {**record, "instruction_id": instruction_id(record)}
            entry = {key: record}
            yield references.annotate(sheet["name"], entry) if references is not None else entry


def _large_style_inventory(template, *, compact_limit=None):
    """Keep single-batch workbooks on the existing guided response path.

    Before the compact layout, only formatting keys by themselves exceeding
    a native request triggered compression. Preserve that rule for old runs.
    On fresh runs factor repeated attributes as soon as the styled cells alone
    cannot fit a single workbook batch. Count only the ambient cell bytes,
    without expanding individual coordinates from symbolic range records.
    """
    used = styled = 0
    for sheet in template["sheets"]:
        for cell in sheet.get("cells", []):
            if "number_format_style" in cell:
                used += sum(len(key) for key in cell if key.startswith("number_format"))
                if used > REQUEST_BYTES:
                    return True
                if compact_limit is not None and (cell.get("value") not in (None, "") or cell.get("formula")):
                    styled += wire_size(cell)
                    if styled > compact_limit:
                        return True
    return False


def _style_fields(record, *, dense=False):
    """Keep retained layouts style-only. New dense tables include geometry.

    Only group adjacent records with exactly the same shape. Never expand a
    symbolic range into physical cells or infer a missing key from its peers.
    """
    root = next(iter(record))
    if dense and root in {"merged_ranges", "referenced_ranges"}:
        return (root,)
    if root not in {"cell", "formatted_ranges", "formatted_rows", "blank_areas"} and not (
            dense and root in {"instructions", "data_validations", "symbolic_ranges"}):
        return None
    nested = "attributes" if root in {"blank_areas", "formatted_rows"} else root
    fields = record.get(nested)
    if not isinstance(fields, dict) or not fields or (not dense and "number_format_style" not in fields) or any(
            not isinstance(key, str) or "." in key for key in (*fields, *record)):
        return None
    return tuple([nested + "." + key for key in fields] + [key for key in record if key != nested])


def _layout(record, *, expand=False):
    """Keep ordered column defaults (including overlaps) and row defaults intact."""
    if "layout" not in record:
        return record
    layout = record["layout"]
    defaults = layout.get("number_format_defaults")
    if not isinstance(defaults, dict):
        return record
    result = dict(defaults)
    for name in ("columns", "rows"):
        values = defaults.get(name)
        if expand:
            if isinstance(values, dict) and set(values) == {"fields", "values"}:
                result[name] = [dict(zip(values["fields"], row, strict=True)) for row in values["values"]]
        elif (isinstance(values, list) and values and isinstance(values[0], dict)
              and all(isinstance(v, dict) and v.keys() == values[0].keys() for v in values)):
            fields = list(values[0])
            compact = {"fields": fields, "values": [[row[k] for k in fields] for row in values]}
            if wire_size(compact) < wire_size(values):
                result[name] = compact
    return {"layout": {**layout, "number_format_defaults": result}}


def expand_sheet_entry(entry):
    """Reconstruct exact individual records before allowing a citation."""
    if "fields" not in entry or "rows" not in entry:
        yield _layout(entry, expand=True)
        return
    for row in entry["rows"]:
        record = {}
        values = {**entry.get("shared", {}), **dict(zip(entry["fields"], row, strict=True))}
        for name, value in values.items():
            root, dot, field = name.partition(".")
            if dot:
                record.setdefault(root, {})[field] = value
            else:
                record[root] = value
        yield record


def entry_count(page):
    """A compact style table is an ordered collection of original records."""
    return sum(len(e["rows"]) if "fields" in e and "rows" in e else 1 for e in page["entries"])


def inventory_window(page, start, stop):
    """Render a contiguous, zero-based range of original records without re-paging.

    Full page numbers remain valid for retrieval. Keep field names and all
    shared attributes with each subtable, and never cut a record or UTF-8 text.
    """
    count = entry_count(page)
    if type(start) is not int or type(stop) is not int or not 0 <= start < stop <= count:
        raise PlanError("Invalid inventory page section.")
    if start == 0 and stop == count:
        return page
    entries, offset = [], 0
    for entry in page["entries"]:
        rows = entry["rows"] if "fields" in entry and "rows" in entry else None
        end = offset + (len(rows) if rows is not None else 1)
        if start < end and stop > offset:
            if rows is not None:
                entry = {**entry, "rows": rows[max(0, start - offset):stop - offset]}
            entries.append(entry)
        offset = end
        if offset >= stop:
            break
    return {**page, "entries": entries, "record_window": [start, stop]}


def compact_sheet_records(records, limit, *, dense=False):
    """Factor repeated field names, never text or coordinates, into self-contained tables.

    Keep oversize originals in the normal fragment path. Each table is delivered
    in full within one page, including its field names and all original ref IDs.
    """
    for fields, items in groupby(records, lambda record: _style_fields(record, dense=dense)):
        if not fields:
            for item in items:
                yield _layout(item)
            continue
        def emit():
            def varies(column):
                if dense:
                    # Nested JSON with True and 1 or 0.0 and -0.0 compares
                    # equal in Python. Shared values must retain exact types.
                    first = canonical(column[0])
                    return any(canonical(x) != first for x in column[1:])
                return any(type(x) is not type(column[0]) or x != column[0] for x in column[1:])

            varying = [i for i, column in enumerate(zip(*rows)) if varies(column)]
            table = {"shared": {k: rows[0][i] for i, k in enumerate(fields) if i not in varying},
                     "fields": [fields[i] for i in varying],
                     "rows": [[row[i] for i in varying] for row in rows]}
            if len(rows) < 3 or wire_size(table) + 4 > limit or wire_size(table) >= original_size:
                yield from originals
            else:
                if canonical(list(expand_sheet_entry(table))) != canonical(originals):
                    raise PlanError("Worksheet table does not reconstruct the original evidence.")
                yield table

        rows, originals, original_size = [], [], 0
        # A table without a single constant column still has a shared
        # dictionary. Counting it avoids throwing away all compaction when
        # otherwise-full tables overflow the limit by a few bytes.
        overhead = wire_size({"fields": list(fields), "rows": [], **({"shared": {}} if dense else {})}) + 4
        size = overhead
        for record in items:
            row = [record[k][sub] if dot else record[k] for k, dot, sub in
                   (field.partition(".") for field in fields)]
            cost = wire_size(row) + 2
            if rows and size + cost > limit:
                yield from emit()
                rows, originals, original_size = [], [], 0
                size = overhead
            rows.append(row)
            originals.append(record)
            original_size += wire_size(record)
            size += cost
        if rows:
            yield from emit()


class PlanningDocuments:
    def __init__(self, template, inventory, limit=PAGE_BYTES, *, lazy_table_details=False, compact_inventory=False,
                 dense_inventory=False):
        self.limit = limit
        self.docs = {}
        self.lazy_tables = {}
        self.lazy_structure = {}
        self.inventory = inventory
        self.structure_files = None
        self.structure_checked = {}
        self.workbook = []
        # Source-only repair catalogues intentionally have no template cells or
        # template hash. They cannot issue template reference handles.
        self.references = TemplateReferences(template.get("sha256"))
        self.template_documents = {"sheet:" + sheet["name"] for sheet in template["sheets"]}
        self.table_count = len(inventory.get("tables", []))
        compact_styles = dense_inventory or _large_style_inventory(
            template, compact_limit=2 * limit + 1024 if compact_inventory else None)
        self.compact_inventory = compact_inventory
        self.table_encoding = compact_inventory and compact_styles
        for sheet in template["sheets"]:
            records = sheet_records(sheet, self.references)
            self.add("sheet:" + sheet["name"], compact_sheet_records(
                records, limit, dense=dense_inventory) if compact_styles else records)
            self.workbook.append({"name": sheet["name"], "pages": len(self.docs["sheet:" + sheet["name"]])})
        self.add("workbook-index", self.workbook)
        self.add(
            "workbook-metadata",
            (
                {"key": k, "value": v}
                for k, values in template.get("metadata", {}).items()
                for v in (values if isinstance(values, list) else [values])
            ),
        )
        self.add(
            "source-files", ({k: v for k, v in f.items() if k != "data_path"} for f in inventory.get("files", []))
        )
        self.add("source-errors", inventory.get("errors", []))
        families = defaultdict(list)
        if self.table_count:
            from .relations import schema_family_id

            for table in inventory["tables"]:
                families[schema_family_id(table)].append(table)
        descriptors = []
        for ident, members in sorted(families.items()):
            # Physical spelling/order can vary inside a normalized schema family.
            # Every original column and every member is retrievable.
            for table in members:
                if any(table.get("metadata", {}).get("structural_counts", {}).values()):
                    self.lazy_structure["source-structure:" + table["id"]] = table
                if lazy_table_details:
                    self.lazy_tables["table:" + table["id"]] = table
                else:
                    self._add_table("table:" + table["id"], table)
            self.add(
                "family:" + ident,
                (
                    {
                        "id": t["id"],
                        "path": t.get("path"),
                        "sheet": t.get("sheet"),
                        "row_count": t.get("row_count"),
                        **({"structure_document": "source-structure:" + t["id"]}
                           if "source-structure:" + t["id"] in self.lazy_structure else {}),
                    }
                    for t in members
                ),
            )
            descriptor = {"family_id": ident, "columns": members[0]["columns"], "members": len(members)}
            if len(members) == 1:
                descriptor["table_id"] = members[0]["id"]
            descriptors.append(descriptor)
        self.add("source-families", descriptors)

    def add(self, name, records):
        def flatten():
            for record in records:
                parts = list(fragments(record, self.limit))
                if len(parts) > 1:
                    ident = "record:" + parts[0]["record_id"]
                    self.docs[ident] = list(pack(parts, self.limit))
                yield from parts

        self.docs[name] = list(pack(flatten(), self.limit)) or [[]]

    def _add_table(self, name, table):
        def records():
            yield from ({"key": k, "value": v} for k, v in table.items() if k != "data_path")
            document = "source-structure:" + table["id"]
            if document in self.lazy_structure or document in self.docs:
                yield {"key": "structure_document", "value": {"document": document,
                    "contains": "All original classified and uncertain structural rows, with physical coordinates and source evidence. Uncertain rows are not accepted section bindings."}}
        self.add(name, records())

    def _add_structure(self, name, table):
        from .relations import verify_table
        from .sources import iter_structural_records
        if self.structure_files is None:
            self.structure_files = {file["path"]: file for file in self.inventory.get("files", [])}
        verify_table(table, self.structure_files, self.structure_checked)
        positions = table.get("metadata", {}).get("column_positions", {})
        expected = {key: value for key, value in table.get("metadata", {}).get("structural_counts", {}).items() if value}
        def records():
            actual, previous = Counter(), None
            # The structural store includes uncertain rows as well. Those rows
            # also remain in the detail population until a grounded rule can
            # exclude them; reading them here changes neither population.
            for record in iter_structural_records({"tables": [table]}, table["id"]):
                row = record["row"]
                if type(row) is not int or row <= 0 or previous is not None and row <= previous:
                    raise PlanError("Source structure contains invalid or repeated physical row identities.")
                previous = row
                actual[record["evidence"].get("row_role")] += 1
                cells = {field: f"{get_column_letter(column)}{row}" for field, column in positions.items()
                         if type(column) is int and 1 <= column <= 16384}
                yield {"table_id": table["id"], "source_record": record, "physical_cells": cells}
            if dict(actual) != expected:
                raise PlanError("Source structure differs from its captured structural row counts.")
        self.add(name, records())

    def read(self, name, page=1):
        if name in self.lazy_tables:
            self._add_table(name, self.lazy_tables[name])
            self.lazy_tables.pop(name)
        if name in self.lazy_structure:
            self._add_structure(name, self.lazy_structure[name])
            self.lazy_structure.pop(name)
        if name not in self.docs or type(page) is not int or not 1 <= page <= len(self.docs[name]):
            raise PlanError("Unknown planning document or page.")
        return {
            "document": name,
            "page": page,
            "pages": len(self.docs[name]),
            "entries": self.docs[name][page - 1],
        }

    def directory(self, name):
        first = self.read(name)
        if first["pages"] == 1 and wire_size(first) <= self.limit // 4:
            return first
        return {"document": name, "pages": first["pages"], "inline": False}

    def resolve_inventory_references(self, proposal, inline_pages, delivered):
        """Use exact template pages, never model notes or copied source text."""
        entries = []
        for page in inline_pages:
            name, number = page.get("document"), page.get("page")
            if name not in self.template_documents:
                raise PlanError("An inventory page must belong to the current template.")
            original = self.read(name, number)
            if "record_window" in page:
                window = page["record_window"]
                if not isinstance(window, list) or len(window) != 2:
                    raise PlanError("Invalid inventory page section.")
                original = inventory_window(original, *window)
            if any(page.get(key) != original[key] for key in original):
                raise PlanError("Delivered inventory page differs from the original template document.")
            entries.extend(original["entries"])
        for name, number in delivered:
            if name in self.template_documents or (
                isinstance(name, str) and name.startswith("record:")
                and self.references.is_template_record(name.removeprefix("record:"))
            ):
                entries.extend(self.read(name, number)["entries"])
        records = (entry for raw in entries for entry in expand_sheet_entry(raw))
        return self.references.resolve_inventory(proposal, self.references.available(records))

    def sources(self):
        return {"family_index": self.directory("source-families"), "table_count": self.table_count}

    def workbook_pages(self):
        # Pack small worksheets together, partition large ones, preserve source sheet/page ownership.
        pieces = (
            {"name": sheet["name"], **self.read("sheet:" + sheet["name"], i)}
            for sheet in self.workbook
            for i in range(1, sheet["pages"] + 1)
        )
        yield from pack(pieces, self.limit * 2 + 1024)
