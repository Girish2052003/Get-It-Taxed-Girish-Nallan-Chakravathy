"""Regression oracles for actual omitted source cells and interchange formats."""
import copy
import json
import tempfile
import tracemalloc
import unittest
import zipfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.table import Table

from getittaxed import sources
from getittaxed.catalog_proof import verify_catalog


class SourceCoverageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "SOURCE"
        self.folder.mkdir()
        self.cache = self.root / "cache"

    def index(self):
        result = sources.index_sources(self.folder, self.cache)
        self.assertEqual([], result["errors"])
        verify_catalog(result)
        return result

    def test_native_table_does_not_hide_unstructured_records_on_same_sheet(self):
        book = Workbook()
        sheet = book.active
        for row in (["ID", "Amount"], ["001", 100], ["002", 200]):
            sheet.append(row)
        sheet.add_table(Table(displayName="Declared", ref="A1:B3"))
        sheet["E1"], sheet["F1"] = "Reference", "Adjustment"
        sheet["E2"], sheet["F2"] = "C001", 7
        sheet["E3"], sheet["F3"] = "C002", 11
        book.save(self.folder / "combined.xlsx")
        result = self.index()
        self.assertEqual(2, len(result["tables"]))
        native = next(t for t in result["tables"] if t["metadata"].get("native_name"))
        other = next(t for t in result["tables"] if not t["metadata"].get("native_name"))
        self.assertEqual(["100", "200"], [r["values"]["Amount"] for r in sources.iter_records(result, native["id"])])
        self.assertEqual(6, other["metadata"]["column_positions"]["Adjustment"])
        self.assertEqual([(1, "Adjustment"), (2, "7"), (3, "11")],
                         [(r["row"], r["values"]["Adjustment"]) for r in sources.iter_records(result, other["id"])])
        self.assertTrue(all(r["values"].get("Column A") is None for r in sources.iter_records(result, other["id"])))

    def test_native_table_retains_context_and_later_population_without_duplication(self):
        book = Workbook()
        sheet = book.active
        sheet["A1"] = "Aster Trading"
        sheet["A2"] = "2026-01-01 to 2026-03-31"
        for row, values in ((4, ["ID", "Amount"]), (5, ["001", 5]), (8, ["Return", "Credit"]), (9, ["R1", 9])):
            for col, value in enumerate(values, 1):
                sheet.cell(row, col, value)
        sheet.add_table(Table(displayName="Declared", ref="A4:B5"))
        book.save(self.folder / "vertical.xlsx")
        result = self.index()
        native = next(t for t in result["tables"] if t["metadata"].get("native_name"))
        self.assertEqual("Aster Trading", native["metadata"]["preamble"][0]["values"][0])
        later = next(t for t in result["tables"] if "Credit" in t["columns"])
        self.assertEqual([(1, None), (2, None), (8, "Credit"), (9, "9")],
                         [(r["row"], r["values"]["Credit"]) for r in sources.iter_records(result, later["id"])])

    def test_bom_utf16_csv_and_explicit_separator_keep_original_line_numbers(self):
        (self.folder / "wide.csv").write_text('sep=;\nID;Amount;Description\n001;19.95;"contains, comma"\n002;0.05;plain\n', encoding="utf-16")
        result = self.index()
        table = result["tables"][0]
        self.assertEqual(["ID", "Amount", "Description"], table["columns"])
        self.assertEqual([(1, "sep=", ""), (2, "ID", "Amount"), (3, "001", "19.95"), (4, "002", "0.05")],
                         [(r["row"], r["values"]["ID"], r["values"]["Amount"]) for r in sources.iter_records(result, table["id"])])

    def test_semicolon_csv_without_directive_preserves_quoted_delimiters(self):
        (self.folder / "regional.csv").write_text('ID;Description;Amount\n001;"A,B";3.25\n002;"C;D";7.75\n', encoding="utf-8")
        result = self.index()
        table = result["tables"][0]
        self.assertEqual(["ID", "Description", "Amount"], table["columns"])
        self.assertEqual(["Description", "A,B", "C;D"], [r["values"]["Description"] for r in sources.iter_records(result, table["id"])])

    def test_semicolon_export_preamble_does_not_split_decimal_comma_amounts(self):
        (self.folder / "regional.csv").write_text("Regional export\nID;Amount\n001;1,20\n002;2,40\n", encoding="utf-8")
        result = self.index()
        table = result["tables"][0]
        self.assertEqual(["ID", "Amount"], table["columns"])
        self.assertIsNone(table["metadata"]["header_row"])
        self.assertEqual(2, table["metadata"]["header_candidate"]["row"])
        self.assertEqual([None, "Amount", "1,20", "2,40"],
                         [r["values"]["Amount"] for r in sources.iter_records(result, table["id"])])

    def test_numeric_residual_is_evidence_not_a_consumed_heading(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["ID", "Amount"])
        sheet.append(["001", 100])
        sheet.add_table(Table(displayName="Declared", ref="A1:B2"))
        sheet["F5"] = 777
        book.save(self.folder / "sparse.xlsx")
        result = self.index()
        table = next(t for t in result["tables"] if not t["metadata"].get("native_name"))
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual([(5, "777")], [(r["row"], r["values"]["Column F"]) for r in rows])
        self.assertIsNone(table["metadata"]["header_row"])

    def test_inconsistent_xml_coordinates_and_duplicate_rows_or_cells_fail(self):
        from lxml import etree as ET
        from getittaxed.workbooks import tag

        for mutation in ("wrong_row", "duplicate_cell", "duplicate_row"):
            path = self.folder / (mutation + ".xlsx")
            book = Workbook()
            book.active.append(["ID", "Amount"])
            book.active.append(["001", 10])
            book.save(path)
            with zipfile.ZipFile(path) as archive:
                parts = {name: archive.read(name) for name in archive.namelist()}
            tree = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
            row = tree.find(".//" + tag("row") + "[@r='2']")
            cell = row.find(tag("c") + "[@r='B2']")
            if mutation == "wrong_row":
                cell.set("r", "B9")
            elif mutation == "duplicate_cell":
                row.append(copy.deepcopy(cell))
            else:
                row.getparent().append(copy.deepcopy(row))
            parts["xl/worksheets/sheet1.xml"] = ET.tostring(tree)
            with zipfile.ZipFile(path, "w") as archive:
                for name, value in parts.items():
                    archive.writestr(name, value)
        result = sources.index_sources(self.folder, self.cache)
        self.assertEqual(3, len(result["errors"]))
        self.assertEqual([], result["tables"])
        self.assertTrue(all(f["status"] == "processing_failure" for f in result["files"]))

    def test_opendocument_repeated_records_sparse_cells_dates_and_formula_are_accounted(self):
        xml = '''<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:spreadsheet><table:table table:name="Entries"><table:table-row><table:table-cell office:value-type="string"><text:p>ID</text:p></table:table-cell><table:table-cell office:value-type="string"><text:p>Amount</text:p></table:table-cell><table:table-cell office:value-type="string"><text:p>Day</text:p></table:table-cell></table:table-row><table:table-row table:number-rows-repeated="2"><table:table-cell office:value-type="string"><text:p>001</text:p></table:table-cell><table:table-cell office:value-type="float" office:value="0.10"/><table:table-cell office:value-type="date" office:date-value="2026-04-30"/></table:table-row><table:table-row><table:table-cell office:value-type="string"><text:p>002</text:p></table:table-cell><table:table-cell table:formula="of:=1+2" office:value-type="float" office:value="3"/><table:table-cell/></table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'''
        with zipfile.ZipFile(self.folder / "data.ods", "w") as package:
            package.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
            package.writestr("content.xml", xml)
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual("Entries", table["sheet"])
        self.assertEqual([1, 2, 3, 4], [r["row"] for r in rows])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        self.assertEqual([(2, "001", "0.10", "2026-04-30"), (3, "001", "0.10", "2026-04-30")], [(r["row"], r["values"]["ID"], r["values"]["Amount"], r["values"]["Day"]) for r in rows[1:3]])
        self.assertIsNone(rows[3]["values"]["Amount"])
        self.assertEqual("unsupported", rows[3]["evidence"]["unavailable_fields"]["Amount"]["category"])

    def test_excel_xml_sparse_coordinates_and_decimal_strings(self):
        xml = '''<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="Entries"><Table><Row ss:Index="3"><Cell><Data ss:Type="String">ID</Data></Cell><Cell ss:Index="3"><Data ss:Type="String">Amount</Data></Cell></Row><Row><Cell><Data ss:Type="String">0001</Data></Cell><Cell ss:Index="3"><Data ss:Type="Number">123456789012345.67</Data></Cell></Row></Table></Worksheet></Workbook>'''
        (self.folder / "legacy.xml").write_text(xml, encoding="utf-8")
        result = self.index()
        table = result["tables"][0]
        self.assertIsNone(table["metadata"]["header_row"])
        self.assertEqual(3, table["metadata"]["header_candidate"]["row"])
        self.assertEqual(3, table["metadata"]["column_positions"]["Amount"])
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual([3, 4], [r["row"] for r in rows])
        self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
        self.assertEqual((4, "0001", "123456789012345.67"), (rows[1]["row"], rows[1]["values"]["ID"], rows[1]["values"]["Amount"]))

    def test_duplicate_content_keeps_every_physical_identity_and_cache_tampering_is_rejected(self):
        for i in range(10):
            (self.folder / f"part-{i}.csv").write_text("ID,Amount\n001,1.25\n")
        result = self.index()
        self.assertEqual(10, len(result["tables"]))
        self.assertEqual(10, len({t["id"] for t in result["tables"]}))
        self.assertEqual(1, len({t["data_path"] for t in result["tables"]}))
        self.assertEqual(20, sum(t["row_count"] for t in result["tables"]))
        for table in result["tables"]:
            rows = list(sources.iter_records(result, table["id"]))
            self.assertEqual([1, 2], [r["row"] for r in rows])
            self.assertEqual("ambiguous_header", rows[0]["evidence"]["row_role"])
            self.assertEqual("1.25", rows[1]["values"]["Amount"])
        Path(result["files"][0]["snapshot_path"]).write_bytes(b"corrupted")
        bad = sources.index_sources(self.folder, self.cache)
        self.assertEqual(10, len(bad["errors"]))
        self.assertTrue(all(f["status"] == "processing_failure" for f in bad["files"]))

    def test_large_json_array_yields_first_record_without_materializing_the_file(self):
        path = self.folder / "large.json"
        with path.open("w") as stream:
            stream.write("[")
            for i in range(20000):
                if i:
                    stream.write(",")
                stream.write(json.dumps({"ID": str(i), "Amount": "0.10", "Description": "x" * 400}))
            stream.write("]")
        tracemalloc.start()
        try:
            tables = sources._json_tables(path, ".json")
            _sheet, _columns, _meta, rows = next(tables)
            row, values, _extra = next(rows)
            self.assertEqual((1, "0", "0.10"), (row, values["ID"], values["Amount"]))
            _current, peak = tracemalloc.get_traced_memory()
            self.assertLess(peak, 2_000_000, "Reading one JSON record allocated the complete multi-megabyte file")
            rows.close()
            tables.close()
        finally:
            tracemalloc.stop()

    def test_json_array_stream_rejects_trailing_data_and_duplicate_keys(self):
        for index, value in enumerate(('[{"ID":"one"}] junk', '[{"ID":"one", "ID":"two"}]', '[{"ID":"one"},]')):
            (self.folder / f"bad-{index}.json").write_text(value)
        result = sources.index_sources(self.folder, self.cache)
        self.assertEqual(3, len(result["errors"]))
        self.assertEqual([], result["tables"])

    def test_json_stream_crosses_buffers_without_losing_escaped_text_or_late_fields(self):
        path = self.folder / "chunked.json"
        with path.open("w", encoding="utf-8") as stream:
            stream.write("[")
            for i in range(500):
                if i:
                    stream.write(",")
                row = {"ID": f"{i:05}", "Amount": "0.01", "Note": "é\n\"\\" * 80}
                if i == 499:
                    row["Adjustment"] = "7.25"
                stream.write(json.dumps(row, ensure_ascii=False))
            stream.write("]")
        result = self.index()
        table = result["tables"][0]
        rows = list(sources.iter_records(result, table["id"]))
        self.assertEqual(500, len(rows))
        self.assertEqual((1, "00000", None), (rows[0]["row"], rows[0]["values"]["ID"], rows[0]["values"]["Adjustment"]))
        self.assertEqual((500, "00499", "7.25"), (rows[-1]["row"], rows[-1]["values"]["ID"], rows[-1]["values"]["Adjustment"]))
        self.assertEqual("é\n\"\\" * 80, rows[250]["values"]["Note"])

    def test_streamed_commitments_match_the_canonical_wire_format(self):
        import hashlib
        from getittaxed.catalog_proof import catalog_commitment
        from getittaxed.contracts import fingerprint

        (self.folder / "part.csv").write_text("ID,Amount\n001,1.25\n")
        result = self.index()
        payload = [result["index_version"], [(f["path"], f["sha256"], f["status"]) for f in result["files"]], result["errors"]]
        expected = hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        self.assertEqual(expected, result["sha256"])
        self.assertEqual(fingerprint([result["tables"], result["files"], result["errors"], result["sha256"]]), catalog_commitment(result))


if __name__ == "__main__":
    unittest.main()
