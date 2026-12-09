import copy
import csv
import datetime as dt
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from getittaxed import execution, sources, workbooks
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.table import Table
from pypdf import PdfWriter
from engine.tests.source_layout_fixture import source_header, with_headers


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "sources"
        self.folder.mkdir()
        self.cache = self.base / "cache"
        self.scope = {
            "company": "Copper",
            "aliases": ["Copper Ltd"],
            "branch": "North",
            "branch_aliases": ["N"],
            "period_start": "2024-01-01",
            "period_end": "2024-12-31",
        }

    def transaction_file(
        self, layout=("Entity", "Unit", "Date", "Gross", "Serial"), name="details.csv"
    ):
        fields = ["Entity", "Unit", "Date", "Gross", "Serial"]
        rows = [
            ["Copper", "North", "2024-01-01", "100", "0007"],
            ["Copper Ltd", "N", "2024-12-31", "101.25", "0008"],
            ["Copper Ltd", "N", "2024-12-31", "101.25", "0008"],
            ["Copper", "South", "2024-01-01", "500", "0009"],
            ["Copper", "North", "2023-12-31", "300", "0010"],
            ["Copper", "North", "2025-01-01", "900", "0011"],
            ["Iron", "North", "2024-12-31", "50000", "0012"],
        ]
        dest = self.folder / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Generated transaction extract"])
            writer.writerow(layout)
            for row in rows:
                writer.writerow([dict(zip(fields, row))[key] for key in layout])
        inventory = sources.index_sources(self.folder, self.cache)
        table = next(t for t in inventory["tables"] if t["path"] == name)
        self.ctx = {"inventory": inventory, "scope": self.scope, "upstream": {}}
        self.set_requirement("Select records with Gross greater than 100.")
        self.authored_layout = layout
        self.op = with_headers({
            "table_id": table["id"],
            "aggregate": "sum",
            "field": "Gross",
            "scope_fields": {"company": "Entity", "branch": "Unit", "date": "Date"},
            "filters": [{"field": "Gross", "op": "gt", "value": "100"}],
        }, {table["id"]: self.header(layout)})
        return dest, table

    def header(self, layout):
        return source_header(layout, self.requirement_refs[1], row=2, preamble=[{
            "row": 1, "mode": "header", "cells": [{"column": 1, "value": "Generated transaction extract"}]}])

    def set_requirement(self, text):
        """Real user-authored fixture input, separate from the proposed operation."""
        book = Workbook()
        book.active.title = "Results"
        book.active["A1"] = text
        structure = "Treat the source column captions as headings and the preceding export title as report metadata."
        book.active["A2"] = structure
        path = self.base / "fixture-template.xlsx"
        book.save(path)
        self.ctx["template_path"] = str(path)
        self.requirement_refs = [{"sheet": "Results", "cell": "A1", "text": text},
                                 {"sheet": "Results", "cell": "A2", "text": structure}]

    def task(self, kind="aggregate", op=None):
        return {
            "id": "measure",
            "kind": kind,
            "sheet": "Results",
            "target": "C2",
            "depends_on": [],
            "operation": self.op if op is None else op,
            "requirement_refs": getattr(self, "requirement_refs", []),
        }

    def computed(self, task):
        result = execution.execute_task(task, self.ctx)
        self.assertEqual("computed", result["status"], result)
        check = execution.verify_task(task, result, self.ctx)
        self.assertTrue(check["passed"], check)
        return result

    def test_scoped_threshold_duplicates_lineage(self):
        _, table = self.transaction_file()
        task = self.task()
        gt = self.computed(task)
        self.assertEqual("202.5", gt["value"])
        self.assertEqual([[[table["id"], 4]], [[table["id"], 5]]], gt["evidence"]["selected_rows"])
        self.assertEqual({"filter_0": [[[table["id"], 3]]]}, gt["evidence"]["excluded_rows"])
        source, = gt["evidence"]["inputs"]
        self.assertEqual(table["id"], source["id"])
        self.assertEqual(9, source["row_count"])
        self.assertEqual([3, 4, 5], source["selected_rows"])
        self.assertEqual(
            {
                "branch": [6],
                "period_start": [7],
                "period_end": [8],
                "company": [9],
                "source_header": [1, 2],
            },
            source["excluded_rows"],
        )
        self.op["filters"][0]["op"] = "ge"
        self.assertEqual("302.5", self.computed(task)["value"])
        self.op["deduplicate"] = True
        dedup = self.computed(task)
        self.assertEqual("201.25", dedup["value"])
        self.assertEqual([[[table["id"], 5]]], dedup["evidence"]["excluded_rows"]["duplicate"])

    def test_changes_to_names_headings_order_and_period(self):
        path, table = self.transaction_file(
            layout=("Serial", "Gross", "Date", "Unit", "Entity"), name="sub/other.csv"
        )
        self.assertEqual("202.5", self.computed(self.task())["value"])
        self.assertEqual(2, table["metadata"]["column_positions"]["Gross"])
        prev = self.ctx["inventory"]["sha256"]
        path.rename(path.with_name("moved.csv"))
        path = path.with_name("moved.csv")
        path.write_text(
            path.read_text()
            .replace("Gross", "Settlement value")
            .replace("Unit", "Location")
        )
        self.ctx["inventory"] = sources.index_sources(self.folder, self.cache)
        t = self.ctx["inventory"]["tables"][0]
        self.assertNotEqual(prev, self.ctx["inventory"]["sha256"])
        self.assertEqual("sub/moved.csv", t["path"])
        self.op["field"] = "Settlement value"
        self.authored_layout = tuple({"Gross": "Settlement value", "Unit": "Location"}.get(name, name)
                                     for name in self.authored_layout)
        self.op["relation"].update(table_id=t["id"], header=self.header(self.authored_layout))
        self.op["filters"][0]["field"] = "Settlement value"
        self.op["scope_fields"]["branch"] = "Location"
        self.ctx["scope"]["period_end"] = "2024-01-01"
        self.op["filters"][0]["op"] = "ge"
        self.assertEqual("100", self.computed(self.task())["value"])

    def test_lookup_and_projection_preserve_identifiers_and_exact_products(self):
        self.transaction_file()
        self.set_requirement("Select Serial 0007 and multiply Gross by 2.")
        self.op["filters"] = [{"field": "Serial", "op": "eq", "value": "0007"}]
        self.op["field"] = "Serial"
        self.assertEqual("0007", self.computed(self.task("lookup"))["value"])
        self.op["columns"] = [
            {"heading": "Identifier", "field": "Serial"},
            {"heading": "Double", "expression": "[Gross]*2"},
        ]
        result = self.computed(self.task("table"))
        self.assertEqual([["Identifier", "Double"], ["0007", "200"]], result["value"])
        self.assertEqual("D3", result["writes"][-1]["cell"])
        self.assertEqual("decimal", result["writes"][-1]["value_type"])
        self.op["filters"] = []
        self.assertEqual(
            "ambiguous",
            execution.execute_task(self.task("lookup"), self.ctx)["category"],
        )

    def test_scope_and_missing_are_not_zero(self):
        self.transaction_file()
        self.op["scope_fields"].pop("branch")
        bad = execution.execute_task(self.task(), self.ctx)
        self.assertEqual("ambiguous", bad["category"])
        self.assertFalse(bad["writes"])
        self.op["scope_fields"]["branch"] = "Unit"
        self.op["filters"][0]["value"] = "999999"
        task_text = "Select records with Gross greater than 999999."
        self.set_requirement(task_text)
        self.assertEqual(
            "missing", execution.execute_task(self.task(), self.ctx)["category"]
        )
        self.op["aggregate"] = "count"
        self.assertEqual("0", self.computed(self.task())["value"])
        self.op["field"] = "Unknown"
        self.assertEqual(
            "missing", execution.execute_task(self.task(), self.ctx)["category"]
        )
        self.op["relation"]["table_id"] = "unavailable"
        self.assertEqual(
            "missing", execution.execute_task(self.task(), self.ctx)["category"]
        )

    def test_independent_verification_rejects_tampering(self):
        self.transaction_file()
        task = self.task()
        result = self.computed(task)
        with (
            patch.object(execution, "execute_task", side_effect=AssertionError),
            patch.object(execution, "choose", side_effect=AssertionError),
            patch.object(execution, "aggregate", side_effect=AssertionError),
        ):
            self.assertTrue(execution.verify_task(task, result, self.ctx)["passed"])
        for field in ("value", "writes", "evidence"):
            changed = copy.deepcopy(result)
            if field == "writes":
                changed["writes"][0]["value"] = "17"
            if field == "value":
                changed["value"] = "17"
            if field == "evidence":
                identity = task["operation"]["relation"]["table_id"]
                changed["evidence"]["selected_rows"] = [[[identity, 3]], [[identity, 4]]]
            self.assertFalse(execution.verify_task(task, changed, self.ctx)["passed"])
        Path(self.ctx["inventory"]["files"][0]["snapshot_path"]).write_text("altered")
        self.assertFalse(execution.verify_task(task, result, self.ctx)["passed"])

    def test_aggregate_rounding_grouping_and_zero(self):
        self.transaction_file()
        self.op["filters"] = []
        self.op["aggregate"] = "average"
        result = execution.execute_task(self.task(), self.ctx)
        self.assertEqual("ambiguous", result["category"])
        self.op["rounding"] = {"mode": "half_up", "places": 2}
        self.assertEqual("100.83", self.computed(self.task())["value"])
        self.op.update(group_by=["Serial"], aggregate="count")
        grouped = self.computed(self.task())
        self.assertEqual(
            [["Serial", "count"], ["0007", "1"], ["0008", "2"]], grouped["value"]
        )
        self.op.update(aggregate="min", group_by=[])
        self.assertEqual("100.00", self.computed(self.task())["value"])
        self.op.update(aggregate="max")
        self.assertEqual("101.25", self.computed(self.task())["value"])

    def test_signed_rounding_ties_and_recorded_zero(self):
        path = self.folder / "amounts.jsonl"
        path.write_text('{"amount":-0.001}\n{"amount":-1.225}\n{"amount":0.00}\n')
        inv = sources.index_sources(self.folder, self.cache)
        self.ctx = {"inventory": inv, "scope": {}}
        op = {
            "aggregate": "sum",
            "field": "amount",
            "table_id": inv["tables"][0]["id"],
            "filters": [{"field": "amount", "op": "eq", "value": "-0.001"}],
            "rounding": {"places": 2, "mode": "half_up"},
        }
        self.assertEqual("0.00", self.computed(self.task(op=op))["value"])
        op["filters"][0]["value"] = "-1.225"
        self.assertEqual("-1.23", self.computed(self.task(op=op))["value"])
        op["rounding"]["mode"] = "half_even"
        self.assertEqual("-1.22", self.computed(self.task(op=op))["value"])
        op["filters"][0]["value"] = "0.00"
        self.assertEqual("0.00", self.computed(self.task(op=op))["value"])

    def test_catalog_formats_and_extraction_failures(self):
        (self.folder / "rows.jsonl").write_text(
            '{"code":"0001","amount":0.1000}\n\n{"code":"0002","extra":3}\n'
        )
        (self.folder / "nested.json").write_text('{"items":[{"amount":19.95}]}')
        (self.folder / "bad.json").write_text("[{}")
        (self.folder / "unknown.bin").write_bytes(b"unknown data")
        (self.folder / "notes.txt").write_text("line one\nline two")
        (self.folder / "tab.tsv").write_text("id\tvalue\n01\t2.25\n")
        (self.folder / "missing.xlsx").write_bytes(b"not a workbook")
        with zipfile.ZipFile(self.folder / "notice.docx", "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>confirmed</w:t></w:r></w:p></w:body></w:document>',
            )
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        pdf.write(self.folder / "scan.pdf")
        inv = sources.index_sources(self.folder, self.cache)
        files = {f["path"]: f for f in inv["files"]}
        tables = {t["path"]: t for t in inv["tables"]}
        self.assertEqual("unsupported", files["unknown.bin"]["status"])
        self.assertEqual("processing_failure", files["bad.json"]["status"])
        self.assertEqual("processing_failure", files["missing.xlsx"]["status"])
        rows = list(sources.iter_records(inv, tables["rows.jsonl"]["id"]))
        self.assertEqual("0.1000", rows[0]["values"]["amount"])
        self.assertEqual(3, rows[1]["row"])
        self.assertEqual("0001", rows[0]["values"]["code"])
        self.assertEqual("items", tables["nested.json"]["sheet"])
        tsv_rows = list(sources.iter_records(inv, tables["tab.tsv"]["id"]))
        self.assertEqual([(1, "id"), (2, "01")], [(r["row"], r["values"]["id"]) for r in tsv_rows])
        self.assertEqual("ambiguous_header", tsv_rows[0]["evidence"]["row_role"])
        for name in ["notes.txt", "scan.pdf", "notice.docx"]:
            self.assertEqual("text_only", files[name]["status"])
        self.assertEqual(
            1,
            next(sources.iter_records(inv, tables["scan.pdf"]["id"]))["evidence"][
                "page"
            ],
        )
        self.assertEqual(
            "confirmed",
            next(sources.iter_records(inv, tables["notice.docx"]["id"]))["values"][
                "text"
            ],
        )
        self.ctx = {"scope": {}, "inventory": inv}
        task = self.task(
            op={"table_id": tables["scan.pdf"]["id"], "aggregate": "count"}
        )
        self.assertEqual(
            "unsupported", execution.execute_task(task, self.ctx)["category"]
        )
        self.assertEqual(
            inv["sha256"], sources.index_sources(self.folder, self.cache)["sha256"]
        )

    def test_excel_evidence_addresses_dates_and_formula_unknown(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Transactions"
        sheet.append(["report"])
        sheet.append([])
        sheet.append(["Key", "Date", "Qty", "Amount"])
        sheet.append(["r", dt.date(2024, 1, 1), 2, "=C4*100"])
        sheet["D5"] = "=1+1"
        book.create_sheet("Another").append(["A", "B"])
        book.save(self.folder / "rows.xlsx")
        inv = sources.index_sources(self.folder, self.cache)
        table = inv["tables"][0]
        self.assertEqual(2, len(inv["tables"]))
        self.assertIsNone(table["metadata"]["header_row"])
        self.assertEqual(3, table["metadata"]["header_candidate"]["row"])
        self.assertEqual(4, table["metadata"]["column_positions"]["Amount"])
        rows = list(sources.iter_records(inv, table["id"]))
        self.assertEqual([1, 3, 4, 5], [r["row"] for r in rows])
        self.assertIn("D4", rows[2]["evidence"]["unavailable_cells"])
        self.assertTrue(rows[2]["values"]["Date"].startswith("2024-01-01"))
        self.ctx = {"scope": {}, "inventory": inv}
        self.set_requirement("Sum Amount for the source records.")
        task = self.task(
            op=with_headers({"aggregate": "sum", "field": "Amount", "table_id": table["id"]}, {
                table["id"]: source_header(["Key", "Date", "Qty", "Amount"], self.requirement_refs[1], row=3,
                    preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "report"}]}])})
        )
        self.assertEqual(
            "unsupported", execution.execute_task(task, self.ctx)["category"]
        )

    def test_native_table_bounds_exclude_totals_and_adjacent_tables(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Layout"
        sheet["A1"] = "Two unrelated extracts"
        for addr, val in {
            "C3": "Code",
            "D3": "Amount",
            "C4": "001",
            "D4": 20,
            "C5": "002",
            "D5": 30,
            "C6": "Totals",
            "D6": 50,
            "H3": "Reference",
            "I3": "Amount",
            "H4": "X",
            "I4": 900,
        }.items():
            sheet[addr] = val
        sheet.add_table(Table(displayName="LeftTable", ref="C3:D6", totalsRowCount=1))
        sheet.add_table(Table(displayName="RightTable", ref="H3:I4"))
        book.save(self.folder / "layout.xlsx")
        inv = sources.index_sources(self.folder, self.cache)
        tables = {t["metadata"]["native_name"]: t for t in inv["tables"] if t["metadata"].get("native_name")}
        self.assertEqual({"LeftTable", "RightTable"}, set(tables))
        residual, = [t for t in inv["tables"] if not t["metadata"].get("native_name")]
        retained = list(sources.iter_records(inv, residual["id"]))
        self.assertEqual([1], [row["row"] for row in retained])
        self.assertEqual("Two unrelated extracts", retained[0]["values"]["Two unrelated extracts"])
        left = tables["LeftTable"]
        self.assertEqual(4, left["metadata"]["column_positions"]["Amount"])
        self.assertEqual(3, left["metadata"]["header_row"])
        self.assertEqual(
            [4, 5], [r["row"] for r in sources.iter_records(inv, left["id"])]
        )
        self.ctx = {"inventory": inv, "scope": {}}
        self.assertEqual(
            "50",
            self.computed(
                self.task(
                    op={"aggregate": "sum", "field": "Amount", "table_id": left["id"]}
                )
            )["value"],
        )

    def test_dependency_selectors_observations_and_unresolved(self):
        self.transaction_file()
        self.set_requirement("Select Gross greater than 100. Add 3 to the verified amount.")
        base = self.computed(self.task())
        self.ctx["upstream"] = {"measure": base}
        op = {
            "expression": "a + 3",
            "variables": {"a": {"task": "measure", "sheet": "Results", "cell": "C2"}},
        }
        task = self.task("expression", op)
        task["id"] = "other"
        task["depends_on"] = ["measure"]
        self.assertEqual("205.5", self.computed(task)["value"])
        task["kind"] = "observation"
        op["text"] = "Verified amount {a}"
        self.assertEqual("Verified amount 202.5", self.computed(task)["value"])
        op["text"] = "Unbound amount 600"
        self.assertEqual(
            "ungrounded_requirement", execution.execute_task(task, self.ctx)["category"]
        )
        op["text"] = "Verified amount {a}"
        del self.ctx["upstream"]["measure"]
        self.assertEqual(
            "dependency_blocked", execution.execute_task(task, self.ctx)["category"]
        )
        task = self.task(
            "unresolved", {"category": "contradictory", "reason": "Dates conflict"}
        )
        res = execution.execute_task(task, self.ctx)
        self.assertEqual("contradictory", res["category"])
        self.assertFalse(execution.verify_task(task, res, self.ctx)["passed"])

    def test_workbook_inventory_patching_structural_integrity_and_formula_cache(self):
        book = Workbook()
        output = book.active
        output.title = "Results"
        output["A1"] = "Instructions"
        output["C5"].font = Font(bold=True)
        output.merge_cells("A7:C7")
        output["A7"] = "Title"
        data = book.create_sheet("Inputs V2")
        data.sheet_state = "hidden"
        data["A1"] = 7
        data["A2"] = 8
        output["B4"] = "=SUM('Inputs V2'!A1:A2)+C2"
        output["C6"] = "='Inputs V2'!F20"
        path = self.base / "before.xlsx"
        book.save(path)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("customXml/extra.xml", b"<custom>value</custom>")
        before = workbooks.inspect_template(path)
        s = before["sheets"][0]
        cells = {c["address"]: c for c in s["cells"]}
        self.assertTrue(cells["C5"]["style"])
        self.assertIn("B7", cells)
        self.assertIn("A7:C7", s["merged_ranges"])
        self.assertIn("C2", cells)
        self.assertIn("F20", {c["address"] for c in before["sheets"][1]["cells"]})
        self.assertEqual("hidden", before["sheets"][1]["state"])
        self.transaction_file()
        receipt = self.computed(self.task())
        self.ctx.update(template_path=str(path), upstream={"measure": receipt})
        task = self.task("expression", {"excel_formula": output["B4"].value})
        task.update(id="formula", target="B4", depends_on=["measure"])
        result = self.computed(task)
        self.assertEqual("217.5", result["value"])
        target = self.base / "after.xlsx"
        info = workbooks.write_report(
            path,
            target,
            [
                *receipt["writes"],
                *result["writes"],
                {"sheet": "Results", "cell": "A12", "value": "0005", "kind": "value"},
            ],
        )
        self.assertEqual(before["sha256"], info["template_sha256"])
        self.assertEqual(before["sha256"], workbooks.digest_file(path))
        self.assertEqual(
            result["value"],
            str(load_workbook(target, data_only=True)["Results"]["B4"].value),
        )
        self.assertEqual(
            output["B4"].value, load_workbook(target)["Results"]["B4"].value
        )
        self.assertEqual("0005", load_workbook(target)["Results"]["A12"].value)
        with zipfile.ZipFile(path) as a, zipfile.ZipFile(target) as b:
            self.assertEqual(a.namelist(), b.namelist())
            self.assertEqual(
                ["xl/worksheets/sheet1.xml"],
                [p for p in a.namelist() if a.read(p) != b.read(p)],
            )
        self.assertTrue(
            workbooks.diff_templates(before, workbooks.inspect_template(target))[
                "changed"
            ]
        )
        self.assertEqual(3, info["writes"])
        old_hash = workbooks.digest_file(target)
        for ws, loc in [
            ("unknown", "B1"),
            ("Results", "B7"),
            ("Results", "XFE1"),
            ("Results", "C6"),
        ]:
            with self.assertRaises(ValueError):
                workbooks.write_report(
                    path,
                    target,
                    [{"sheet": ws, "cell": loc, "value": "x", "kind": "value"}],
                )
            self.assertEqual(old_hash, workbooks.digest_file(target))
        with self.assertRaises(ValueError):
            workbooks.write_report(path, path, [])
        with self.assertRaises(ValueError):
            workbooks.write_report(path, target, receipt["writes"] * 2)
        long = {
            "sheet": "Results",
            "cell": "C2",
            "kind": "value",
            "value_type": "decimal",
            "value": "12345678901234567.89",
        }
        self.assertEqual(
            "excel_precision",
            workbooks.write_report(path, target, [long])["warnings"][0]["category"],
        )

    def test_known_empty_table_and_unobserved_scope(self):
        self.transaction_file()
        self.set_requirement("Select records with Gross greater than 1000000.")
        self.op["filters"][0]["value"] = "1000000"
        self.op.update(
            columns=[{"heading": "Total", "field": "Gross"}], include_headers=False
        )
        result = self.computed(self.task("table"))
        self.assertEqual([], result["value"])
        self.assertEqual([], result["writes"])
        self.assertEqual(0, result["evidence"]["matching_records"])
        self.scope["branch"] = "Unobserved"
        self.scope["branch_aliases"] = []
        self.op["aggregate"] = "count"
        self.assertEqual(
            "missing", execution.execute_task(self.task(), self.ctx)["category"]
        )

    def test_verifier_independently_reconstructs_table_geometry(self):
        self.transaction_file()
        self.set_requirement("Select records with Gross greater than 100 and multiply Gross by 2.")
        self.op["columns"] = [
            {"heading": "ID", "field": "Serial"},
            {"heading": "Gross", "expression": "[Gross] * 2"},
        ]
        task = self.task("table")
        result = self.computed(task)
        with (
            patch.object(execution, "query_output", side_effect=AssertionError),
            patch.object(execution, "grid", side_effect=AssertionError),
        ):
            self.assertTrue(execution.verify_task(task, result, self.ctx)["passed"])
        modified = copy.deepcopy(result)
        modified["writes"][1]["cell"] = "E2"
        self.assertFalse(execution.verify_task(task, modified, self.ctx)["passed"])

    def test_template_changed_structure_and_unused_cells(self):
        p = self.base / "version.xlsx"
        book = Workbook()
        s = book.active
        s.title = "Old"
        s["A1"] = "greater than"
        removed = book.create_sheet("Obsolete")
        removed["A1"] = "x"
        book.save(p)
        first = workbooks.inspect_template(p)
        s.title = "Revised"
        s["A1"] = "at least"
        s["C4"] = "=B3"
        book.remove(removed)
        book.create_sheet("Appendix")
        book.save(p)
        diff = workbooks.diff_templates(first, workbooks.inspect_template(p))
        self.assertEqual(["Old", "Obsolete"], diff["sheets_before"])
        self.assertEqual(["Revised", "Appendix"], diff["sheets_after"])
        self.assertTrue(
            any(
                c["cell"] == "B3" and c["after"]["referenced"]
                for c in diff["cells"]
                if c["after"]
            )
        )


if __name__ == "__main__":
    unittest.main()
