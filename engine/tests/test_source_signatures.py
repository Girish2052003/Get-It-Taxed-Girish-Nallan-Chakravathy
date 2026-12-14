"""Declared separators and detectable SpreadsheetML names bind to retained bytes."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from openpyxl import Workbook

from getittaxed import sources
from getittaxed.analytics import analyze
from getittaxed.catalog_proof import verify_catalog


class SourceSignatures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "source"
        self.folder.mkdir()

    def index(self):
        inv = sources.index_sources(self.folder, self.root / "cache")
        verify_catalog(inv)
        return inv

    def workbook(self, path, *, masked=False):
        book = Workbook()
        ws = book.active
        ws.title = "Sales Ω"
        ws.append(["Ticket", "Amount"])
        ws.append([7, 25])
        ws.append([9, 26])
        if masked:
            ws["A2"].number_format = "00000"
        book.save(path)
        book.close()

    def test_explicit_separator_preserves_lines_quotes_unicode_and_analytics(self):
        for sep, encoding in (("^", "utf-8-sig"), ("§", "utf-16"), ("~", "utf-32"), ("\t", "utf-8")):
            with self.subTest(separator=sep):
                path = self.folder / "ledger.csv"
                path.write_bytes((f'SEP={sep}\r\nTicket{sep}Description{sep}Amount\r\n'
                                  f'001{sep}"Row ""A""{sep}x\nnext"{sep}13.14\r\n002{sep}Plain{sep}0.13\r\n').encode(encoding))
                inv = self.index()
                self.assertEqual(inv["errors"], [])
                table, = inv["tables"]
                records = list(sources.iter_records(inv,table["id"]))
                self.assertEqual([(r["row"], r["evidence"]["line_end"]) for r in records],
                                 [(1,1),(2,2),(3,4),(5,5)])
                self.assertEqual(records[0]["values"]["Ticket"], "SEP=")
                self.assertEqual(records[2]["values"], {"Ticket":"001", "Description":f'Row "A"{sep}x\nnext', "Amount":"13.14"})
                self.assertEqual(table["metadata"]["separator_directive"], {"row":1,"separator":sep})
                summary = analyze({"source":str(path), "metric":"Amount"})
                self.assertEqual(summary["total"], "13.27")
                self.assertEqual(summary["overview"]["evidence"], ["S1:3","S1:5"])
                self.assertEqual(summary["sources"][0]["separator_directive"], {"row":1,"separator":sep})

    def test_invalid_or_conflicting_declarations_never_reach_a_table(self):
        for directive in ("", "||", "=", '"', "x", "0", "\x00", "\x1f", "ꞏꞏ"):
            (self.folder / f"bad{len(list(self.folder.iterdir()))}.csv").write_text(
                "sep=" + directive + "\nTicket,Amount\n001,15\n", encoding="utf-8")
        (self.folder / "bad.tsv").write_text("sep=|\nTicket|Amount\n001|15\n",encoding="utf-8")
        (self.folder / "wrong.csv").write_text("sep=^\nTicket,Amount\n001,15\n",encoding="utf-8")
        inv = self.index()
        self.assertEqual([],inv["tables"])
        self.assertEqual(len(inv["errors"]),11)
        self.assertTrue(all(e["category"] == "processing_failure" and "sep=" in e["message"] for e in inv["errors"]))

    def test_analytics_cannot_skip_unrecognized_lines_after_separator(self):
        path = self.folder / "data.csv"
        path.write_text("sep=^\nExplanatory preamble\nTicket^Amount\nQ1^150\n",encoding="utf-8")
        with self.assertRaises(ValueError):
            analyze({"source":str(path),"metric":"Amount"})

    def test_renamed_workbook_keeps_path_identity_and_uses_validated_reader(self):
        original = self.folder / "source.xlsx"
        self.workbook(original)
        for name in ("renamed.csv","lost-extension","other.bin"):
            (self.folder/name).write_bytes(original.read_bytes())
        for _ in range(2):
            inv = self.index()
            self.assertEqual([],inv["errors"])
            self.assertEqual(len({t["id"] for t in inv["tables"]}),4)
            self.assertEqual(len({t["index_member"] for t in inv["tables"]}),1)
            for table in inv["tables"]:
                self.assertEqual(table["metadata"]["format"],"xlsx")
                if table["path"] != original.name:
                    self.assertEqual(table["detected_format"],".xlsx")
                records = list(sources.iter_records(inv,table["id"]))
                self.assertEqual([(r["evidence"]["path"],r["values"]["Amount"]) for r in records[1:]],
                                 [(table["path"],"25"),(table["path"],"26")])
        tampered = copy.deepcopy(inv)
        next(t for t in tampered["tables"] if "detected_format" in t).pop("detected_format")
        with self.assertRaisesRegex(ValueError,"does not match"):
            verify_catalog(tampered)
        self.assertEqual(analyze({"source":str(self.folder/"other.bin"), "metric":"Amount"})["total"], "51")

    def test_other_zip_and_false_workbook_content_type_cannot_claim_xlsx(self):
        clean = self.root / "source.xlsx"
        self.workbook(clean)
        with zipfile.ZipFile(clean) as source, zipfile.ZipFile(self.folder/"impostor.bin","w") as out:
            for name in source.namelist():
                body = source.read(name)
                if name == "[Content_Types].xml":
                    body = body.replace(b"spreadsheetml.sheet.main+xml",b"wordprocessingml.document.main+xml")
                out.writestr(name,body)
        with zipfile.ZipFile(self.folder/"random.bin","w") as out:
            out.writestr("xl/workbook.xml","Not a spreadsheet")
        (self.folder/"bad.xlsx").write_bytes(b"Ticket,Amount\nQ1,70\n")
        inv = self.index()
        self.assertEqual([],inv["tables"])
        self.assertEqual(len(inv["errors"]),3)

    def test_prior_wrong_delimiter_or_signature_remains_readable_but_not_executable(self):
        source = self.folder / "input.csv"
        source.write_text("sep=^\nTicket^Amount\nQ1^13\n",encoding="utf-8")
        with patch.object(sources, "INDEX_VERSION", "v18"), patch.object(sources, "_declared_separator", return_value=None), \
                patch.object(sources, "_csv_delimiter", return_value=","):
            prior = self.index()
        sources.verify_inventory_integrity(prior)
        with self.assertRaisesRegex(sources.SourceCompatibilityError, "explicit_separator"):
            sources.verify_inventory_integrity(prior,require_current_reader=True)
        source.unlink()
        self.workbook(self.folder/"unknown.bin")
        with patch.object(sources,"INDEX_VERSION","v18"), patch.object(sources,"detected_workbook",return_value=None):
            prior = self.index()
        sources.verify_inventory_integrity(prior)
        with self.assertRaisesRegex(sources.SourceCompatibilityError,"workbook_signature_under_other_name"):
            sources.verify_inventory_integrity(prior,require_current_reader=True)

    def test_prior_integer_mask_blocked_only_for_changed_numeric_display(self):
        path = self.folder/"old.xlsx"
        for masked in (False,True):
            self.workbook(path,masked=masked)
            with patch.object(sources,"INDEX_VERSION","v18"), patch.object(sources,"_zero_masks",return_value={}):
                prior = self.index()
            sources.verify_inventory_integrity(prior)
            if masked:
                with self.assertRaisesRegex(sources.SourceCompatibilityError,"fixed_width_numeric_display"):
                    sources.verify_inventory_integrity(prior,require_current_reader=True)
            else:
                sources.verify_inventory_integrity(prior,require_current_reader=True)

    def test_prior_short_probe_and_unqualified_merged_headers_require_reindex(self):
        import itertools
        from getittaxed import source_grid

        def short_probe(rows):
            prefix = list(itertools.islice(rows, 64))
            return prefix, itertools.chain(prefix, rows), 0, None

        for feature in ("long_source_preamble", "merged_header_hierarchy"):
            book = Workbook()
            ws = book.active
            if feature == "long_source_preamble":
                for i in range(81):
                    ws.append([f"Introductory line {i}"])
                ws.append(["Ticket", "Amount"])
                ws.append(["Q3", 27])
            else:
                ws.append(["Prior", None, "Current", None])
                ws.merge_cells("A1:B1")
                ws.merge_cells("C1:D1")
                ws.append(["Units", "Amount", "Units", "Amount"])
                ws.append([1, 25, 3, 33])
                ws.append([2, 10, 7, 5])
            book.save(self.folder / "data.xlsx")
            book.close()
            with patch.object(sources, "INDEX_VERSION", "v18"), patch.object(source_grid, "_heading_sample", short_probe), \
                    patch.object(source_grid, "_merged_paths", return_value=None):
                prior = self.index()
            sources.verify_inventory_integrity(prior)
            with self.assertRaisesRegex(sources.SourceCompatibilityError, feature):
                sources.verify_inventory_integrity(prior, require_current_reader=True)
            current = self.index()
            sources.verify_inventory_integrity(current, require_current_reader=True)

    def test_renamed_binary_excel_word_and_opendocument_use_actual_readers(self):
        from engine.tests.xls_fixture import workbook_bytes
        from engine.tests.test_source_xlsb import package as binary_package, sheet, row, text, real
        from engine.tests.test_word_sources import package as word_package, grid
        cfb = self.folder / "historic.dat"
        cfb.write_bytes(workbook_bytes([{"name": "Old", "cells": [
            ("text", 0, 0, "ID"), ("text", 0, 1, "Amount"),
            ("text", 1, 0, "001"), ("number", 1, 1, 3.25)]}]))
        binary_package(self.folder / "binary.unknown", [sheet(
            row(0, 0, 1) + text(0, "ID") + text(1, "Amount") +
            row(1, 0, 1) + text(0, "002") + real(1, 4.25))])
        word_package(self.folder / "document.bin", grid([["ID", "Amount"], ["003", "5.25"]], caption="Word data"))
        odf = '''<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
             xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
             xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:spreadsheet>
             <table:table table:name="Open data"><table:table-row>
             <table:table-cell office:value-type="string"><text:p>ID</text:p></table:table-cell>
             <table:table-cell office:value-type="string"><text:p>Amount</text:p></table:table-cell>
             </table:table-row><table:table-row>
             <table:table-cell office:value-type="string"><text:p>004</text:p></table:table-cell>
             <table:table-cell office:value-type="float" office:value="6.25"/>
             </table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'''
        with zipfile.ZipFile(self.folder / "open.data", "w") as archive:
            archive.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
            archive.writestr("content.xml", odf)
        inv = self.index()
        self.assertEqual([], inv["errors"])
        self.assertEqual({"historic.dat": ".xls", "binary.unknown": ".xlsb",
                          "document.bin": ".docx", "open.data": ".ods"},
                         {f["path"]: f["detected_format"] for f in inv["files"]})
        tables = {t["path"]: t for t in inv["tables"] if t["metadata"]["record_type"] == "table"}
        for path, expected in (("historic.dat", ("001", "3.25")), ("binary.unknown", ("002", "4.25")),
                               ("document.bin", ("003", "5.25")), ("open.data", ("004", "6.25"))):
            records = list(sources.iter_records(inv, tables[path]["id"]))
            self.assertEqual(expected, (records[-1]["values"]["ID"], records[-1]["values"]["Amount"]))
        sources.verify_inventory_integrity(inv, require_current_reader=True)
        self.assertEqual(inv["sha256"], self.index()["sha256"])

    def test_false_office_signatures_are_not_admitted_as_financial_tables(self):
        from engine.tests.test_source_xlsb import package, sheet, row, text, real
        from engine.tests.test_word_sources import package as word_package
        with zipfile.ZipFile(self.folder / "impostor.odf", "w") as archive:
            archive.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
            archive.writestr("content.xml", '<document/>')
        word_package(self.folder / "impostor.word", "<w:tbl/>")
        # A document body is genuine Word routing evidence, but an empty
        # table is not a successful financial population.
        package(self.folder / "impostor.binary", [sheet(row(0, 0, 0) + text(0, "ID"))],
                workbook_override=b"not a workbook")
        (self.folder / "impostor.cfb").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(512))
        inv = self.index()
        self.assertEqual([], inv["tables"])
        self.assertEqual(4, len(inv["errors"]))
        by_path = {f["path"]: f for f in inv["files"]}
        self.assertEqual(".docx", by_path["impostor.word"]["detected_format"])
        self.assertTrue(all("detected_format" not in f for path, f in by_path.items() if path != "impostor.word"))
