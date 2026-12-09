"""Independent OOXML declarations must not disguise cached calculations as input.

Each fixture stores deliberately incorrect numeric caches in physical cells.
Only the XML declaration identifies their dependency; no spreadsheet runtime or
network service is involved. Unrelated constants remain usable evidence.
"""

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table
from engine.tests.source_layout_fixture import source_header, with_headers

from getittaxed import execution, relations, sources, workbooks
from getittaxed.catalog_proof import verify_catalog
from getittaxed.source_store import ShardWriter


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def q(name):
    return "{" + MAIN + "}" + name


def rewrite(path, changes):
    with zipfile.ZipFile(path) as original:
        parts = {item.filename: original.read(item) for item in original.infolist()}
    for name, value in changes.items():
        parts[name] = value(parts.get(name)) if callable(value) else value
    with zipfile.ZipFile(path, "w") as saved:
        for name, value in parts.items():
            saved.writestr(name, value)


def relation(kind, target, *, ident="dependency"):
    def apply(raw):
        tree = ET.fromstring(raw) if raw is not None else ET.Element("{" + REL + "}Relationships", nsmap={None: REL})
        ET.SubElement(tree, "{" + REL + "}Relationship", Id=ident, Type=DOC_REL + "/" + kind, Target=target)
        return ET.tostring(tree)
    return apply


def formula_range(kind, area="B2:B3"):
    def apply(raw):
        tree = ET.fromstring(raw)
        cell = tree.find(".//" + q("c") + "[@r='B2']")
        formula = ET.Element(q("f"), t=kind, ref=area)
        if kind == "dataTable":
            formula.set("r1", "D2")
        else:
            formula.text = "ROW(B2:B3)"
        cell.insert(0, formula)
        return ET.tostring(tree)
    return apply


class WorkbookComputationFeatureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.cache = self.root / "cache"
        self.template = self.root / "template.xlsx"
        # Literal captions authored by this fixture, not inferred from indexed
        # columns. Individual physical-layout mutations update this declaration.
        self.authored_headers = {"Evidence": ["ID", "Amount", "Independent"],
                                 "Static": ["Reference", "Static value"]}
        book = Workbook()
        book.active.title = "Audit"
        book.active["A1"] = "Calculate the total of the selected source amounts."
        book.save(self.template)

    def book(self, filename="evidence.xlsx", *, native=False):
        path = self.source / filename
        book = Workbook()
        sheet = book.active
        sheet.title = "Evidence"
        sheet.append(["ID", "Amount", "Independent"])
        sheet.append(["a", 999, 2])
        sheet.append(["b", 888, 3])
        if native:
            sheet.add_table(Table(displayName="Entries", ref="A1:C3"))
        other = book.create_sheet("Static")
        other.append(["Reference", "Static value"])
        other.append(["ordinary", 5])
        book.save(path)
        return path

    def index(self):
        inventory = sources.index_sources(self.source, self.cache)
        self.assertEqual([], inventory["errors"], inventory["errors"])
        verify_catalog(inventory)
        return inventory

    def rows(self, inventory, sheet="Evidence", *, structural=False):
        table = next(t for t in inventory["tables"] if t["sheet"] == sheet)
        reader = sources.iter_structural_records if structural else sources.iter_records
        captured = list(reader(inventory, table["id"]))
        # These assertions concern the physical calculation body. V18 also
        # retains the fixture's literal first-row captions; check that evidence
        # explicitly before separating it from body assertions. Unavailable
        # first-row values (for example a whole-grid query) remain in captured.
        captions = [value for value in self.authored_headers.get(sheet, []) if value is not None]
        for record in captured:
            if (record["row"] == 1 and captions
                    and [value for value in record["values"].values() if value is not None] == captions):
                self.assertEqual("ambiguous_header", record["evidence"]["row_role"])
                captured = [item for item in captured if item is not record]
                break
        return table, captured

    def aggregate(self, inventory, table, field, *, aggregate="sum"):
        operation = {"table_id": table["id"], "aggregate": aggregate}
        if field is not None:
            operation["field"] = field
        task = {"id": "total", "sheet": "Audit", "target": "B2", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": "Calculate the total of the selected source amounts."}],
                "operation": operation}
        if table.get("metadata", {}).get("header_candidate"):
            task["operation"] = with_headers(operation, {table["id"]: source_header(
                self.authored_headers[table["sheet"]], task["requirement_refs"][0])})
        context = {"inventory": inventory, "scope": {}, "template_path": str(self.template), "upstream": {}}
        result = execution.execute_task(task, context)
        return result, execution.verify_task(task, result, context)

    def legacy_inventory(self, path, *, array_anchor=False, index_version="v12", query_body=False):
        """Construct an authenticated old-format capture from literal old rows."""
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        legacy_rows = [(2, {"ID": "a", "Amount": None if array_anchor else "999", "Independent": "2"},
                        {"unavailable_fields": {"Amount": {"cell": "B2", "category": "unsupported", "detail": "=ROW(B2:B3)"}}}
                        if array_anchor else {}),
                       (3, {"ID": "b", "Amount": "888", "Independent": "3"}, {})]
        if query_body:
            legacy_rows = [(row, {field: None for field in ("ID", "Amount", "Independent")},
                            {"unavailable_fields": {field: {"cell": workbooks.address(row, col),
                              "category": "unsupported", "detail": "=query_table A2:C3: cached value unavailable"}
                             for col, field in enumerate(("ID", "Amount", "Independent"), 1)}})
                           for row in (2, 3)]
        with ShardWriter(self.cache, index_version) as storage:
            old = storage.add(sha, path.suffix, iter([
                ("Evidence", ["ID", "Amount", "Independent"], {"format": "xlsx", "record_type": "table"}, iter(legacy_rows)),
                ("Static", ["Reference", "Static value"], {"format": "xlsx", "record_type": "table"},
                 iter([(2, {"Reference": "ordinary", "Static value": "5"}, {})]))]))
        snapshot = self.cache / (sha + ".source")
        snapshot.write_bytes(raw)
        tables = []
        for number, descriptor in old.details:
            ident = hashlib.sha256(sources.encoded([path.name, sha, number]).encode()).hexdigest()
            table = {**descriptor, "id": ident, "path": path.name, "sha256": sha, "table_no": number}
            old.bind(table)
            tables.append(table)
        files = [{"path": path.name, "sha256": sha, "status": "indexed", "error": None,
                  "snapshot_path": str(snapshot), "table_ids": [table["id"] for table in tables]}]
        return {"root": str(self.source), "index_version": index_version, "files": files, "tables": tables, "errors": [],
                "sha256": sources.inventory_fingerprint(files, [], index_version)}

    def test_array_and_data_table_follower_caches_are_unavailable(self):
        for kind in ("array", "dataTable"):
            with self.subTest(kind=kind):
                path = self.book()
                rewrite(path, {"xl/worksheets/sheet1.xml": formula_range(kind)})
                inventory = self.index()
                table, rows = self.rows(inventory)
                self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
                self.assertEqual(["2", "3"], [row["values"]["Independent"] for row in rows])
                self.assertEqual(["B2", "B3"], [row["evidence"]["unavailable_fields"]["Amount"]["cell"] for row in rows])
                result, verified = self.aggregate(inventory, table, "Amount")
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual("unsupported", result["category"])
                self.assertFalse(verified["passed"])
                plain, _ = self.rows(inventory, "Static")
                result, verified = self.aggregate(inventory, plain, "Static value")
                self.assertEqual("5", result["value"])
                self.assertTrue(verified["passed"], verified)

    def test_declared_computation_includes_absent_cells_on_existing_rows(self):
        path = self.book()
        def absent_follower(raw):
            tree = ET.fromstring(formula_range("array")(raw))
            cell = tree.find(".//" + q("c") + "[@r='B3']")
            cell.getparent().remove(cell)
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": absent_follower})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertIn("Amount", rows[1]["evidence"].get("unavailable_fields", {}))
        self.assertEqual("B3", rows[1]["evidence"]["unavailable_fields"]["Amount"]["cell"])
        result, _ = self.aggregate(inventory, table, "Amount")
        self.assertEqual("unsupported", result["category"])

    def test_shared_formula_membership_does_not_override_a_stored_constant(self):
        path = self.book()
        def shared_with_exception(raw):
            tree = ET.fromstring(formula_range("shared")(raw))
            tree.find(".//" + q("c") + "[@r='B2']/" + q("f")).set("si", "0")
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": shared_with_exception})
        inventory = self.index()
        _, rows = self.rows(inventory)
        # A shared group applies only to members carrying t='shared' and si.
        # A literal stored at another coordinate inside its ref is an override.
        self.assertIsNone(rows[0]["values"]["Amount"])
        self.assertEqual("888", rows[1]["values"]["Amount"])
        self.assertNotIn("Amount", rows[1]["evidence"].get("unavailable_fields", {}))

    def test_malformed_formula_range_cannot_leave_trusted_follower_values(self):
        for area in ("XFE2:XFE3", "B9:B10", "[elsewhere.xlsx]Sheet!B2:B3"):
            with self.subTest(area=area):
                path = self.book()
                rewrite(path, {"xl/worksheets/sheet1.xml": formula_range("array", area)})
                inventory = sources.index_sources(self.source, self.cache)
                self.assertEqual("processing_failure", inventory["files"][0]["status"])
                self.assertEqual([], inventory["tables"])

    def test_table_column_and_totals_declarations_withhold_only_derived_cells(self):
        path = self.book(native=True)
        def formulas(raw):
            table = ET.fromstring(raw)
            columns = table.findall(q("tableColumns") + "/" + q("tableColumn"))
            ET.SubElement(columns[1], q("calculatedColumnFormula")).text = "[Independent]*2"
            table.set("ref", "A1:C4")
            table.set("totalsRowCount", "1")
            columns[1].set("totalsRowFunction", "custom")
            ET.SubElement(columns[1], q("totalsRowFormula")).text = "SUM([Amount])"
            columns[2].set("totalsRowFunction", "sum")
            return ET.tostring(table)
        def total_row(raw):
            tree = ET.fromstring(raw)
            row = ET.SubElement(tree.find(q("sheetData")), q("row"), r="4")
            cell = ET.SubElement(row, q("c"), r="A4", t="inlineStr")
            ET.SubElement(ET.SubElement(cell, q("is")), q("t")).text = "Total"
            for loc, value in (("B4", "777"), ("C4", "666")):
                ET.SubElement(ET.SubElement(row, q("c"), r=loc), q("v")).text = value
            return ET.tostring(tree)
        rewrite(path, {"xl/tables/table1.xml": formulas, "xl/worksheets/sheet1.xml": total_row})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
        self.assertEqual(["2", "3"], [row["values"]["Independent"] for row in rows])
        _, totals = self.rows(inventory, structural=True)
        self.assertEqual(1, len(totals))
        self.assertEqual({"Amount", "Independent"}, set(totals[0]["evidence"]["unavailable_fields"]))
        self.assertEqual([None, None], [totals[0]["values"][name] for name in ("Amount", "Independent")])
        result, verified = self.aggregate(inventory, table, "Independent")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_pivot_relation_binds_exact_location_and_preserves_static_cells(self):
        path = self.book()
        pivot = ('<pivotTableDefinition xmlns="' + MAIN + '" name="Summary" cacheId="1" dataCaption="Values">'
                 '<location ref="B2:B3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/>'
                 '</pivotTableDefinition>').encode()
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot-output.xml"),
                       "xl/custom/pivot-output.xml": pivot})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
        self.assertEqual(["a", "b"], [row["values"]["ID"] for row in rows])
        result, verified = self.aggregate(inventory, table, "Independent")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)
        features = table["metadata"].get("computation_features", [])
        self.assertTrue(any(f.get("feature") == "pivot_table" and f.get("range") == "B2:B3" for f in features), features)

    def test_computation_in_a_wholly_absent_row_cannot_vanish_from_population(self):
        path = self.book(native=True)
        pivot = ('<pivotTableDefinition xmlns="' + MAIN + '" name="Summary" cacheId="1" dataCaption="Values">'
                 '<location ref="B3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/>'
                 '</pivotTableDefinition>').encode()
        def absent_row(raw):
            tree = ET.fromstring(raw)
            row = tree.find(".//" + q("row") + "[@r='3']")
            row.getparent().remove(row)
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot-output.xml", ident="pivot"),
                       "xl/custom/pivot-output.xml": pivot, "xl/worksheets/sheet1.xml": absent_row})
        inventory = self.index()
        table, rows = self.rows(inventory)
        result, verified = self.aggregate(inventory, table, "Amount")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"], verified)
        self.assertEqual([2], [row["row"] for row in rows])
        self.assertEqual(1, table["row_count"])
        self.assertEqual({}, table["metadata"]["structural_counts"])
        self.assertEqual([("B3", "missing_declared_rows")],
                         [(issue["range"], issue["cause"]) for issue in table["metadata"]["unresolved_population_ranges"]])
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"], verified)
        plain, _ = self.rows(inventory, "Static")
        result, verified = self.aggregate(inventory, plain, "Static value")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_missing_rows_within_and_after_a_grid_are_retained_without_duplicates(self):
        path = self.book()
        def absent_rows(raw):
            tree = ET.fromstring(formula_range("array", "B2:B5")(raw))
            middle = tree.find(".//" + q("row") + "[@r='3']")
            middle.getparent().remove(middle)
            row = ET.SubElement(tree.find(q("sheetData")), q("row"), r="4")
            cell = ET.SubElement(row, q("c"), r="B4")
            ET.SubElement(cell, q("v")).text = "222"
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": absent_rows})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([2, 4], [row["row"] for row in rows])
        self.assertEqual([None] * 2, [row["values"]["Amount"] for row in rows])
        self.assertEqual({"ambiguous_header": 1}, table["metadata"]["structural_counts"])
        self.assertEqual(["B3", "B5"],
                         [issue["range"] for issue in table["metadata"]["unresolved_population_ranges"]])
        result, verified = self.aggregate(inventory, table, "Amount")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"], verified)

    def test_owned_stale_date_cache_is_not_decoded_before_becoming_unavailable(self):
        path = self.source / "date-cache.xlsx"
        book = Workbook()
        book.active.title = "Evidence"
        book.active.append(["ID", "Amount", "Independent"])
        book.active.append(["a", 999, 2])
        book.active.append(["b", 888, 3])
        book.active["B3"].number_format = "yyyy-mm-dd"
        plain = book.create_sheet("Static")
        plain.append(["Reference", "Static value"])
        plain.append(["ordinary", 5])
        book.save(path)
        def stale_date(raw):
            tree = ET.fromstring(formula_range("array")(raw))
            tree.find(".//" + q("c") + "[@r='B3']/" + q("v")).text = "1e99"
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": stale_date})
        inventory = self.index()
        _, rows = self.rows(inventory)
        self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
        plain, _ = self.rows(inventory, "Static")
        result, verified = self.aggregate(inventory, plain, "Static value")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_query_table_relation_withholds_body_without_hiding_other_sheet(self):
        for mode in ("related", "declared"):
            with self.subTest(mode=mode):
                path = self.book(native=True)
                query = ('<queryTable xmlns="' + MAIN + '" name="RemoteRows" connectionId="1"/>').encode()
                changes = {"xl/custom/source-query.xml": query}
                if mode == "related":
                    changes["xl/tables/_rels/table1.xml.rels"] = relation("queryTable", "../custom/source-query.xml")
                else:
                    def declare(raw):
                        tree = ET.fromstring(raw)
                        tree.set("tableType", "queryTable")
                        tree.set("connectionId", "1")
                        return ET.tostring(tree)
                    changes["xl/tables/table1.xml"] = declare
                rewrite(path, changes)
                inventory = self.index()
                table, rows = self.rows(inventory)
                self.assertEqual(["ID", "Amount", "Independent"], table["columns"])
                self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
                self.assertTrue(all(set(row["evidence"]["unavailable_fields"]) == {"ID", "Amount", "Independent"} for row in rows))
                plain, _ = self.rows(inventory, "Static")
                result, verified = self.aggregate(inventory, plain, "Static value")
                self.assertEqual("5", result["value"])
                self.assertTrue(verified["passed"], verified)

    def test_refresh_owned_native_population_cannot_certify_count(self):
        for kind in ("query", "pivot"):
            with self.subTest(kind=kind):
                path = self.book(native=True)
                book = load_workbook(path)
                for location, value in (("E1", "Local reference"), ("F1", "Local value"),
                                        ("E2", "x"), ("F2", 7), ("E3", "y"), ("F3", 8)):
                    book["Evidence"][location] = value
                book["Evidence"].add_table(Table(displayName="StaticEntries", ref="E1:F3"))
                book.save(path)
                if kind == "query":
                    def declare(raw):
                        table = ET.fromstring(raw)
                        table.set("tableType", "queryTable")
                        table.set("connectionId", "1")
                        return ET.tostring(table)
                    changes = {"xl/tables/table1.xml": declare}
                else:
                    changes = {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml", ident="pivot"),
                               "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                                       '<location ref="A2:C3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()}
                rewrite(path, changes)
                inventory = self.index()
                table, rows = self.rows(inventory)
                result, verified = self.aggregate(inventory, table, None, aggregate="count")
                self.assertEqual("unresolved", result["status"], result)
                self.assertEqual("unsupported", result["category"])
                self.assertFalse(verified["passed"])
                self.assertEqual(2, len(rows))
                self.assertTrue(any(issue["cause"] == "refresh_required"
                                    for issue in table["metadata"]["unresolved_population_ranges"]))
                local = next(t for t in inventory["tables"] if t["metadata"].get("native_name") == "StaticEntries")
                self.assertNotIn("unresolved_population_ranges", local["metadata"])
                result, verified = self.aggregate(inventory, local, "Local value")
                self.assertEqual("15", result["value"])
                self.assertTrue(verified["passed"], verified)
                plain, _ = self.rows(inventory, "Static")
                result, verified = self.aggregate(inventory, plain, "Static value")
                self.assertEqual("5", result["value"])
                self.assertTrue(verified["passed"], verified)

    def test_header_only_query_cannot_certify_a_zero_population(self):
        path = self.book(native=True)
        def declare(raw):
            table = ET.fromstring(raw)
            table.set("ref", "A1:C1")
            table.set("tableType", "queryTable")
            table.set("connectionId", "1")
            return ET.tostring(table)
        def headers_only(raw):
            tree = ET.fromstring(raw)
            data = tree.find(q("sheetData"))
            for row in list(data):
                if row.get("r") != "1":
                    data.remove(row)
            return ET.tostring(tree)
        rewrite(path, {"xl/tables/table1.xml": declare, "xl/worksheets/sheet1.xml": headers_only})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([], rows)
        self.assertEqual(["ID", "Amount", "Independent"], table["columns"])
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"])
        self.assertEqual("refresh_required", table["metadata"]["unresolved_population_ranges"][0]["cause"])

    def test_population_guard_precedes_scope_detail_keys_and_independent_receipts(self):
        path = self.book(native=True)
        def declare(raw):
            table = ET.fromstring(raw)
            table.set("tableType", "queryTable")
            return ET.tostring(table)
        rewrite(path, {"xl/tables/table1.xml": declare})
        inventory = self.index()
        table, _ = self.rows(inventory)
        base = {"type": "source", "table_id": table["id"]}
        rule = {"fields": ["ID"], "exclude_roles": ["ambiguous_summary"],
                "requirement": {"sheet": "Audit", "cell": "A1", "text": "Use only records with an ID"}}
        for extra in ({}, {"detail_key": rule}, {"scope_evidence": {"company": {"kind": "path_component", "index": 0}}}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "population") as raised:
                relations.compile_query({"relation": {**base, **extra}, "aggregate": "count"}, inventory)
            self.assertEqual("unsupported", raised.exception.category)
        task = {"id": "cached-count", "sheet": "Audit", "target": "B2", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": "Calculate the total of the selected source amounts."}],
                "operation": {"table_id": table["id"], "aggregate": "count"}}
        receipt = {"status": "computed", "value": "2", "evidence": {},
                   "writes": [{"sheet": "Audit", "cell": "B2", "value": "2", "kind": "value", "value_type": "decimal"}]}
        proof = execution.verify_task(task, receipt, {"inventory": inventory, "scope": {}, "template_path": str(self.template), "upstream": {}})
        self.assertFalse(proof["passed"], proof)
        self.assertIn("population", proof["reason"])

    def test_full_grid_declaration_stays_symbolic_without_fabricated_rows_or_columns(self):
        path = self.book()
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml"),
                       "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                               '<location ref="A1:XFD1048576" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
        original_address, locations = workbooks.address, []
        def bounded_address(row, column):
            locations.append((row, column))
            if len(locations) > 256:
                raise AssertionError("Declared rectangle expanded absent source cells")
            return original_address(row, column)
        with patch.object(workbooks, "address", bounded_address):
            inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([1, 2, 3], [row["row"] for row in rows])
        self.assertEqual(3, len(table["columns"]))
        self.assertEqual(3, table["row_count"])
        self.assertTrue(any(issue["range"] == "A4:XFD1048576"
                            for issue in table["metadata"]["unresolved_population_ranges"]))
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"])
        plain, _ = self.rows(inventory, "Static")
        result, verified = self.aggregate(inventory, plain, "Static value")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_formatting_or_unrelated_cells_cannot_supply_native_population_membership(self):
        for unrelated in (False, True, "blank_cell"):
            with self.subTest(unrelated=unrelated):
                path = self.book(native=True)
                def missing_membership(raw):
                    tree = ET.fromstring(raw)
                    row = tree.find(".//" + q("row") + "[@r='3']")
                    row.clear()
                    row.set("r", "3")
                    row.set("ht", "20")
                    if unrelated == "blank_cell":
                        ET.SubElement(row, q("c"), r="B3", s="0")
                    elif unrelated:
                        ET.SubElement(ET.SubElement(row, q("c"), r="G3"), q("v")).text = "7"
                    return ET.tostring(tree)
                rewrite(path, {"xl/worksheets/sheet1.xml": missing_membership,
                               "xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml", ident="pivot"),
                               "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                                       '<location ref="B3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
                inventory = self.index()
                table, rows = self.rows(inventory)
                result, verified = self.aggregate(inventory, table, None, aggregate="count")
                self.assertEqual("unresolved", result["status"], result)
                self.assertFalse(verified["passed"])
                self.assertEqual([2], [row["row"] for row in rows])
                self.assertEqual(["B3"], [issue["range"] for issue in table["metadata"]["unresolved_population_ranges"]])
                plain, _ = self.rows(inventory, "Static")
                result, verified = self.aggregate(inventory, plain, "Static value")
                self.assertEqual("5", result["value"])
                self.assertTrue(verified["passed"], verified)

    def test_trailing_formatting_does_not_hide_whole_grid_pivot_ownership(self):
        path = self.book()
        def trailing_format(raw):
            tree = ET.fromstring(raw)
            ET.SubElement(tree.find(q("sheetData")), q("row"), r="100", ht="20")
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": trailing_format,
                       "xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml"),
                       "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                               '<location ref="A2:C3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
        inventory = self.index()
        table, rows = self.rows(inventory)
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"])
        self.assertEqual([2, 3], [row["row"] for row in rows])
        self.assertTrue(any(issue["range"] == "A2:C3" and issue["cause"] == "refresh_required"
                            for issue in table["metadata"]["unresolved_population_ranges"]))

    def test_static_rows_cannot_certify_refresh_owned_full_width_members(self):
        path = self.book(native=True)
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml", ident="pivot"),
                       "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                               '<location ref="A2:C2" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual("b", rows[1]["values"]["ID"])
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"])
        self.assertEqual([("A2:C2", "refresh_required")],
                         [(issue["range"], issue["cause"]) for issue in table["metadata"]["unresolved_population_ranges"]])

    def test_leading_empty_columns_do_not_hide_pivot_population_ownership(self):
        for complete in (True, False):
            with self.subTest(complete=complete):
                path = self.book()
                def shift(raw):
                    tree = ET.fromstring(raw)
                    for cell in tree.iter(q("c")):
                        row, column = workbooks.coordinates(cell.get("r"))
                        cell.set("r", workbooks.address(row, column + 1))
                    return ET.tostring(tree)
                area = "B2:D3" if complete else "C2:C3"
                rewrite(path, {"xl/worksheets/sheet1.xml": shift,
                               "xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml"),
                               "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                                       '<location ref="' + area + '" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
                self.authored_headers["Evidence"] = [None, "ID", "Amount", "Independent"]
                inventory = self.index()
                table, _ = self.rows(inventory)
                if complete:
                    result, verified = self.aggregate(inventory, table, None, aggregate="count")
                    self.assertEqual("unresolved", result["status"], result)
                    self.assertFalse(verified["passed"])
                    self.assertTrue(any(issue["range"] == area and issue["cause"] == "refresh_required"
                                        for issue in table["metadata"]["unresolved_population_ranges"]))
                else:
                    result, verified = self.aggregate(inventory, table, "Independent")
                    self.assertEqual("5", result["value"])
                    self.assertTrue(verified["passed"], verified)

    def test_empty_computed_sheet_keeps_an_unresolved_population_descriptor(self):
        path = self.book()
        def empty(raw):
            tree = ET.fromstring(raw)
            tree.find(q("sheetData")).clear()
            return ET.tostring(tree)
        rewrite(path, {"xl/worksheets/sheet1.xml": empty,
                       "xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml"),
                       "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                               '<location ref="B2:B1048576" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()})
        original_address, locations = workbooks.address, []
        def bounded_address(row, column):
            locations.append((row, column))
            if len(locations) > 256:
                raise AssertionError("Empty declared population expanded into invented rows")
            return original_address(row, column)
        with patch.object(workbooks, "address", bounded_address):
            inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual([], rows)
        self.assertEqual([], table["columns"])
        self.assertEqual(0, table["row_count"])
        self.assertEqual("B2:B1048576", table["metadata"]["unresolved_population_ranges"][0]["range"])
        result, verified = self.aggregate(inventory, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertFalse(verified["passed"])

    def test_retained_v13_query_cache_is_readable_but_not_current_count_evidence(self):
        path = self.book(native=True)
        def declare(raw):
            table = ET.fromstring(raw)
            table.set("tableType", "queryTable")
            table.set("connectionId", "1")
            return ET.tostring(table)
        rewrite(path, {"xl/tables/table1.xml": declare})
        legacy = self.legacy_inventory(path, index_version="v13", query_body=True)
        original = sources.encoded(legacy)
        shard = Path(legacy["tables"][0]["data_path"]).read_bytes()
        verify_catalog(legacy)
        table, rows = self.rows(legacy)
        self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
        with self.assertRaises(sources.SourceCompatibilityError):
            sources.verify_inventory_integrity(legacy, require_current_reader=True)
        result, verified = self.aggregate(legacy, table, None, aggregate="count")
        self.assertEqual("unresolved", result["status"], result)
        self.assertEqual("source_contract_incompatible", result["category"])
        self.assertFalse(verified["passed"])
        task = {"id": "cached-count", "sheet": "Audit", "target": "B2", "kind": "aggregate", "depends_on": [],
                "requirement_refs": [{"sheet": "Audit", "cell": "A1", "text": "Calculate the total of the selected source amounts."}],
                "operation": {"table_id": table["id"], "aggregate": "count"}}
        receipt = {"status": "computed", "value": "2", "evidence": {},
                   "writes": [{"sheet": "Audit", "cell": "B2", "value": "2", "kind": "value", "value_type": "decimal"}]}
        proof = execution.verify_task(task, receipt, {"inventory": legacy, "scope": {}, "template_path": str(self.template), "upstream": {}})
        self.assertFalse(proof["passed"], proof)
        self.assertIn("new audit", proof["reason"])
        self.assertEqual(original, sources.encoded(legacy))
        self.assertEqual(shard, Path(table["data_path"]).read_bytes())
        current = self.index()
        self.assertEqual("v18", current["index_version"])
        self.assertNotEqual(table["data_path"], self.rows(current)[0]["data_path"])

    def test_versionless_historical_catalog_checks_current_execution_but_plain_schemas_still_compile(self):
        try:
            import duckdb
        except ImportError:
            self.skipTest("Legacy DuckDB reader is not installed on this native platform")
        for query in (True, False):
            with self.subTest(query=query):
                path = self.book(filename="legacy-query.xlsx" if query else "legacy-static.xlsx", native=True)
                if query:
                    def declare(raw):
                        table = ET.fromstring(raw)
                        table.set("tableType", "queryTable")
                        return ET.tostring(table)
                    rewrite(path, {"xl/tables/table1.xml": declare})
                legacy = self.legacy_inventory(path, index_version="v13", query_body=query)
                database = self.cache / ("query.duckdb" if query else "static.duckdb")
                with duckdb.connect(str(database)) as connection:
                    connection.execute("CREATE TABLE records(table_no INTEGER,row_no BIGINT,payload VARCHAR,location VARCHAR)")
                    connection.execute("CREATE TABLE structural AS SELECT * FROM records WHERE FALSE")
                    connection.execute("CREATE TABLE catalog(table_no INTEGER,details VARCHAR)")
                    for table in legacy["tables"]:
                        description = {key: table[key] for key in ("sheet", "columns", "metadata", "row_count")}
                        connection.execute("INSERT INTO catalog VALUES(?,?)", [table["table_no"], sources.encoded(description)])
                        for row in sources.iter_records(legacy, table["id"]):
                            connection.execute("INSERT INTO records VALUES(?,?,?,?)", [table["table_no"], row["row"],
                                               sources.encoded(row["values"]), sources.encoded(row["evidence"])])
                for table in legacy["tables"]:
                    for key in ("index_backend", "index_member", "index_version"):
                        table.pop(key, None)
                    table.update(data_path=str(database), index_sha256=workbooks.digest_file(database))
                legacy.pop("index_version")
                legacy["sha256"] = sources.inventory_fingerprint(legacy["files"], [])
                verify_catalog(legacy)
                original, captured = sources.encoded(legacy), database.read_bytes()
                table, _ = self.rows(legacy)
                result, verified = self.aggregate(legacy, table, None if query else "Amount", aggregate="count" if query else "sum")
                if query:
                    self.assertEqual("unresolved", result["status"], result)
                    self.assertEqual("source_contract_incompatible", result["category"])
                    self.assertFalse(verified["passed"])
                else:
                    self.assertEqual("1887", result["value"])
                    self.assertTrue(verified["passed"], verified)
                self.assertEqual(original, sources.encoded(legacy))
                self.assertEqual(captured, database.read_bytes())
        minimal = {"tables": [{"id": "schema", "columns": ["Amount"], "sheet": "Example", "path": "example.csv",
                                "metadata": {"record_type": "table"}}]}
        self.assertEqual(["Amount"], relations.compile_query({"table_id": "schema", "aggregate": "count"}, minimal).columns)

    def test_unused_macro_and_normal_hyperlink_do_not_block_static_source(self):
        path = self.book("evidence.xlsm")
        rewrite(path, {"xl/vbaProject.bin": b"unexecuted synthetic macro bytes",
                       "xl/worksheets/_rels/sheet1.xml.rels": (
                           '<Relationships xmlns="' + REL + '"><Relationship Id="ordinaryLink" Type="' + DOC_REL +
                           '/hyperlink" Target="https://example.invalid/evidence" TargetMode="External"/></Relationships>').encode()})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertEqual(["999", "888"], [row["values"]["Amount"] for row in rows])
        self.assertTrue(all(not row["evidence"].get("unavailable_fields") for row in rows))
        result, verified = self.aggregate(inventory, table, "Amount")
        self.assertEqual("1887", result["value"])
        self.assertTrue(verified["passed"], verified)
        features = table["metadata"].get("workbook_features", [])
        self.assertTrue(any(f.get("feature") == "workbook_macro" for f in features), features)

    def test_unbound_worksheet_query_is_explicit_without_blocking_other_sheets(self):
        path = self.book()
        query = ('<queryTable xmlns="' + MAIN + '" name="UnboundQuery" connectionId="1"/>').encode()
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("queryTable", "../custom/query.xml"),
                       "xl/custom/query.xml": query})
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertTrue(rows)
        self.assertEqual(3, len(rows), "Unbound queries must not expand an entire worksheet grid")
        self.assertTrue(all(not any(value is not None for value in row["values"].values()) for row in rows))
        self.assertTrue(all(row["evidence"].get("unavailable_fields") for row in rows))
        features = table["metadata"].get("computation_features", [])
        self.assertTrue(any(f.get("feature") == "query_table" and f.get("binding") == "worksheet_only" for f in features))
        plain, _ = self.rows(inventory, "Static")
        result, verified = self.aggregate(inventory, plain, "Static value")
        self.assertEqual("5", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_external_computational_part_is_not_ignored_like_a_hyperlink(self):
        path = self.book()
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": (
            '<Relationships xmlns="' + REL + '"><Relationship Id="query" Type="' + DOC_REL +
            '/queryTable" Target="https://example.invalid/query.xml" TargetMode="External"/></Relationships>').encode()})
        inventory = sources.index_sources(self.source, self.cache)
        self.assertEqual("processing_failure", inventory["files"][0]["status"])
        self.assertEqual([], inventory["tables"])

    def test_template_declares_calculated_ranges_even_without_follower_formulas(self):
        path = self.book(native=True)
        def table_formula(raw):
            table = ET.fromstring(raw)
            column = table.findall(q("tableColumns") + "/" + q("tableColumn"))[2]
            ET.SubElement(column, q("calculatedColumnFormula")).text = "[Amount]*2"
            return ET.tostring(table)
        rewrite(path, {"xl/tables/table1.xml": table_formula,
                       "xl/worksheets/sheet1.xml": formula_range("array")})
        snapshot = workbooks.inspect_template(path)
        features = snapshot["metadata"]["unsupported"]
        self.assertTrue({"array_formula", "calculated_column"} <= {feature["feature"] for feature in features}, features)
        declared = next(feature for feature in features if feature["feature"] == "calculated_column")
        self.assertEqual(("Evidence", "C2:C3"), (declared["sheet"], declared["range"]))
        output = self.root / "unchanged-features.xlsx"
        workbooks.write_report(path, output, [{"sheet": "Static", "cell": "B2", "kind": "value", "value": "6", "value_type": "decimal"}])
        with zipfile.ZipFile(path) as original, zipfile.ZipFile(output) as report:
            self.assertEqual(original.read("xl/tables/table1.xml"), report.read("xl/tables/table1.xml"))
            self.assertEqual(original.read("xl/worksheets/sheet1.xml"), report.read("xl/worksheets/sheet1.xml"))

    def test_template_pivot_and_addin_inventory_preserves_original_parts(self):
        path = self.book()
        pivot = ('<pivotTableDefinition xmlns="' + MAIN + '" name="Summary" cacheId="1" dataCaption="Values">'
                 '<location ref="B2:B3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/>'
                 '</pivotTableDefinition>').encode()
        addin = b'<webextension xmlns="http://schemas.microsoft.com/office/webextensions/webextension/2010/11"/>'
        rewrite(path, {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot-output.xml"),
                       "xl/custom/pivot-output.xml": pivot, "xl/webextensions/webextension1.xml": addin})
        snapshot = workbooks.inspect_template(path)
        features = snapshot["metadata"]["unsupported"]
        self.assertTrue({"pivot_table", "web_addin"} <= {feature["feature"] for feature in features}, features)
        output = self.root / "preserved.xlsx"
        workbooks.write_report(path, output, [{"sheet": "Static", "cell": "B2", "kind": "value", "value": "6", "value_type": "decimal"}])
        with zipfile.ZipFile(output) as package:
            self.assertEqual(pivot, package.read("xl/custom/pivot-output.xml"))
            self.assertEqual(addin, package.read("xl/webextensions/webextension1.xml"))
        self.assertEqual(features, workbooks.inspect_template(output)["metadata"]["unsupported"])

    def test_fresh_index_does_not_reuse_pre_feature_cache(self):
        path = self.book()
        rewrite(path, {"xl/worksheets/sheet1.xml": formula_range("array")})
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        old_rows = iter([(2, {"ID": "a", "Amount": None, "Independent": "2"}, {}),
                         (3, {"ID": "b", "Amount": "888", "Independent": "3"}, {})])
        with ShardWriter(self.cache, "v12") as storage:
            old = storage.add(sha, ".xlsx", iter([("Evidence", ["ID", "Amount", "Independent"],
                                                   {"format": "xlsx", "record_type": "table"}, old_rows)]))
        inventory = self.index()
        table, rows = self.rows(inventory)
        self.assertNotEqual(old.path, table["data_path"])
        self.assertEqual([None, None], [row["values"]["Amount"] for row in rows])
        # Already retained historical members remain present for explicit legacy readback.
        self.assertTrue(Path(old.path).is_file())
        again = self.index()
        self.assertEqual(inventory["sha256"], again["sha256"])
        self.assertEqual(rows, self.rows(again)[1])

    def test_retained_array_capture_remains_readable_but_cannot_resume_as_current(self):
        path = self.book()
        rewrite(path, {"xl/worksheets/sheet1.xml": formula_range("array")})
        legacy = self.legacy_inventory(path, array_anchor=True)
        before = json.dumps(legacy, sort_keys=True)
        original_shard = Path(legacy["tables"][0]["data_path"]).read_bytes()
        verify_catalog(legacy)
        self.assertEqual("888", self.rows(legacy)[1][1]["values"]["Amount"])
        with self.assertRaisesRegex(ValueError, "new audit") as caught:
            sources.verify_inventory_integrity(legacy, require_current_reader=True)
        self.assertEqual("source_contract_incompatible", caught.exception.category)
        self.assertEqual("v12", caught.exception.details["recorded_index_version"])
        self.assertEqual(before, json.dumps(legacy, sort_keys=True))
        self.assertEqual(original_shard, Path(legacy["tables"][0]["data_path"]).read_bytes())
        # A new extraction is supported, while the old evidence remains intact.
        current = self.index()
        sources.verify_inventory_integrity(current, require_current_reader=True)
        self.assertEqual([None, None], [row["values"]["Amount"] for row in self.rows(current)[1]])

    def test_retained_table_pivot_and_query_captures_require_current_extraction(self):
        for kind in ("table", "pivot", "query"):
            with self.subTest(kind=kind):
                path = self.book(native=kind == "table")
                if kind == "table":
                    def calculate(raw):
                        table = ET.fromstring(raw)
                        column = table.findall(q("tableColumns") + "/" + q("tableColumn"))[1]
                        ET.SubElement(column, q("calculatedColumnFormula")).text = "[Independent]*2"
                        return ET.tostring(table)
                    changes = {"xl/tables/table1.xml": calculate}
                elif kind == "pivot":
                    changes = {"xl/worksheets/_rels/sheet1.xml.rels": relation("pivotTable", "../custom/pivot.xml"),
                               "xl/custom/pivot.xml": ('<pivotTableDefinition xmlns="' + MAIN + '" name="Pivot" cacheId="1" dataCaption="Values">'
                                                       '<location ref="B2:B3" firstHeaderRow="0" firstDataRow="0" firstDataCol="0"/></pivotTableDefinition>').encode()}
                else:
                    changes = {"xl/worksheets/_rels/sheet1.xml.rels": relation("queryTable", "../custom/query.xml"),
                               "xl/custom/query.xml": ('<queryTable xmlns="' + MAIN + '" name="Unbound" connectionId="1"/>').encode()}
                rewrite(path, changes)
                legacy = self.legacy_inventory(path)
                verify_catalog(legacy)
                with self.assertRaisesRegex(ValueError, "new audit"):
                    sources.verify_inventory_integrity(legacy, require_current_reader=True)

    def test_retained_static_workbooks_macro_presence_and_csv_still_verify(self):
        path = self.book("static.xlsm")
        rewrite(path, {"xl/vbaProject.bin": b"unexecuted synthetic macro bytes"})
        (self.source / "plain.csv").write_text("Reference,Adjustment\nentry,1.25\n", encoding="utf-8")
        # These unchanged constant-only readers create genuine old namespaces;
        # no mock replaces an integrity check, row reader or arithmetic operation.
        with patch.object(sources, "INDEX_VERSION", "v12"):
            legacy = sources.index_sources(self.source, self.cache)
        verify_catalog(legacy)
        sources.verify_inventory_integrity(legacy, require_current_reader=True)
        table, _ = self.rows(legacy)
        result, verified = self.aggregate(legacy, table, "Amount")
        self.assertEqual("1887", result["value"])
        self.assertTrue(verified["passed"], verified)

    def test_retained_single_anchor_already_withheld_does_not_block_safe_static_values(self):
        path = self.book()
        rewrite(path, {"xl/worksheets/sheet1.xml": formula_range("array", "B2")})
        for version in ("v12", "v13", "v14", "v15", "v16"):
            with self.subTest(version=version):
                legacy = self.legacy_inventory(path, array_anchor=True, index_version=version)
                verify_catalog(legacy)
                # These readers rejected every cell carrying <f>, so a one-cell
                # array adds no calculated follower or missing row placement.
                sources.verify_inventory_integrity(legacy, require_current_reader=True)
                table, rows = self.rows(legacy)
                self.assertIsNone(rows[0]["values"]["Amount"])
                self.assertEqual("888", rows[1]["values"]["Amount"])
                result, verified = self.aggregate(legacy, table, "Independent")
                self.assertEqual("5", result["value"])
                self.assertTrue(verified["passed"], verified)


if __name__ == "__main__":
    unittest.main()
