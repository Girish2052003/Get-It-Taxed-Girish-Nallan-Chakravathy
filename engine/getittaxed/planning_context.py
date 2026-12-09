"""Lossless workbook geometry and locally paged planning documents."""

import json
from collections import Counter, defaultdict

from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from .config import DEFAULT_PLANNING_PAGE_BYTES
from .contracts import PlanError, canonical, fingerprint
from .requirements import instruction_id
from .template_references import TemplateReferences

PAGE_BYTES = DEFAULT_PLANNING_PAGE_BYTES
REQUEST_BYTES = 65536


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


class PlanningDocuments:
    def __init__(self, template, inventory, limit=PAGE_BYTES, *, lazy_table_details=False):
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
        for sheet in template["sheets"]:
            self.add("sheet:" + sheet["name"], sheet_records(sheet, self.references))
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
            self._add_table(name, self.lazy_tables.pop(name))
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
        pages = set()
        for page in inline_pages:
            name, number = page.get("document"), page.get("page")
            if name not in self.template_documents:
                raise PlanError("An inventory page must belong to the current template.")
            original = self.read(name, number)
            if any(page.get(key) != original[key] for key in original):
                raise PlanError("Delivered inventory page differs from the original template document.")
            pages.add((name, number))
        for name, number in delivered:
            if name in self.template_documents or (
                isinstance(name, str) and name.startswith("record:")
                and self.references.is_template_record(name.removeprefix("record:"))
            ):
                pages.add((name, number))
        records = (entry for name, number in pages for entry in self.read(name, number)["entries"])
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
