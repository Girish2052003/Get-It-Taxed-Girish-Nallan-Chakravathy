"""Late heading discovery must preserve every possible source record."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import execution, source_grid, sources


class LateGridHeadings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "source"
        self.folder.mkdir()

    def index(self):
        inventory = sources.index_sources(self.folder, self.root / "cache")
        self.assertFalse(inventory["errors"], inventory["errors"])
        sources.verify_inventory_integrity(inventory, require_current_reader=True)
        return inventory

    def test_long_introductions_retain_every_row_and_sparse_physical_locations(self):
        for depth in (17, 63, 64, 81, 257):
            book = Workbook()
            sheet = book.active
            for i in range(depth):
                sheet.cell(i + 1, 1, f"General explanatory text {i}")
            row = depth + (10 if depth == 257 else 1)
            for i, values in enumerate((("Ticket", "Amount"), ("Q", 19), ("R", 25))):
                for col, value in enumerate(values, 1):
                    sheet.cell(row + i, col, value)
            book.save(self.folder / f"{depth}.xlsx")
            book.close()
        inv = self.index()
        self.assertEqual(5, len(inv["tables"]))
        for table in inv["tables"]:
            depth = int(Path(table["path"]).stem)
            row = depth + (10 if depth == 257 else 1)
            meta = table["metadata"]
            self.assertEqual(["Ticket", "Amount"], table["columns"])
            self.assertEqual(row, meta["header_candidate"]["row"])
            self.assertIsNone(meta["header_row"])
            self.assertEqual(depth, len(meta["preamble"]))
            records = list(sources.iter_records(inv, table["id"]))
            self.assertEqual([*range(1, depth + 1), row, row + 1, row + 2], [r["row"] for r in records])
            self.assertEqual(["19", "25"], [r["values"]["Amount"] for r in records[-2:]])
            self.assertEqual("ambiguous_header", records[-3]["evidence"]["row_role"])
            self.assertTrue(all(r["evidence"]["row_role"] == "ambiguous_section" for r in records[:-3]))

    def test_spilled_preamble_needs_every_exact_grounded_decision(self):
        rows = [f"Ångström line {i}" for i in range(1, 90)]
        (self.folder / "long.csv").write_text("\n".join(rows + ["Ticket,Amount", "Q,19", "R,25"]), encoding="utf-8")
        with patch.object(source_grid, "_PREAMBLE_BYTES", 1):
            inv = self.index()
        table, = inv["tables"]
        meta = table["metadata"]
        self.assertEqual(len(rows), meta["preamble_count"])
        self.assertEqual([], meta["preamble"])
        self.assertEqual("records", meta["preamble_storage"])
        observed = list(sources.iter_structural_records(inv, table["id"]))
        self.assertEqual(rows, [r["values"]["Ticket"] for r in observed[:-1]])
        self.assertEqual(list(range(1, 91)), [r["evidence"]["line_end"] for r in observed])
        wording = "Count records after introductory rows 1 to 89 and headings Ticket and Amount in row 90."
        master = self.root / "template.xlsx"
        book = Workbook()
        book.active["A1"] = wording
        book.save(master)
        book.close()
        ref = {"sheet": "Sheet", "cell": "A1", "text": wording}
        rule = {"row": 90, "mode": "header", "requirement": ref,
                "cells": [{"column": 1, "value": "Ticket"}, {"column": 2, "value": "Amount"}]}
        task = {"id": "count", "sheet": "Sheet", "target": "B1", "kind": "aggregate",
                "requirement_refs": [ref], "depends_on": [],
                "operation": {"type": "aggregate", "aggregate": "count",
                              "relation": {"type": "source", "table_id": table["id"], "header": rule}}}
        context = {"inventory": inv, "scope": {}, "template_path": str(master), "upstream": {}}
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])
        rule["preamble"] = [{"row": n, "cells": [{"column": 1, "value": v}], "mode": "header"}
                            for n, v in enumerate(rows, 1)]
        answer = execution.execute_task(task, context)
        self.assertEqual("computed", answer["status"], answer)
        self.assertEqual("2", answer["value"])
        self.assertTrue(execution.verify_task(task, answer, context)["passed"])
        self.assertEqual([91, 92], answer["evidence"]["inputs"][0]["selected_rows"])
        rule["preamble"][-1]["cells"][0]["value"] = "Misquoted preamble"
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])

    def test_late_mixed_row_is_never_skipped_for_a_nicer_heading(self):
        def rows():
            for n in range(1, 601):
                yield n, ["Prefix " + str(n)], {}
            yield 601, ["Possible record", "25"], {}
            yield 602, ["Ticket", "Amount"], {}
            yield 603, ["Known", "9"], {}

        with patch.object(source_grid, "_PREAMBLE_BYTES", 1024):
            _, columns, meta, body = next(source_grid.grid_tables(rows(), "Sample", "xlsx"))
        records = list(body)
        self.assertEqual(603, len(records))
        self.assertEqual(["Column A", "Column B"], columns)
        self.assertEqual(601, meta["header_candidate"]["row"])
        self.assertEqual("25", records[-3][1]["Column B"])
        self.assertEqual("ambiguous_header", records[-3][2]["row_role"])
        self.assertEqual("ambiguous_header", records[-2][2]["row_role"])

    def test_merged_parents_disambiguate_repeated_leaves_with_exact_anchors(self):
        for filename, offset, labels in (("named", 0, ("Prior", "Current")),
                                         ("period", 0, ("2026", "2027")),
                                         ("shifted", 63, ("Earlier", "Later")),
                                         ("long", 86, ("Old", "New"))):
            book = Workbook()
            sheet = book.active
            for i in range(offset):
                sheet.append([f"Overview {i}"])
            sheet.append([labels[0], None, labels[1], None])
            for start in (1, 3):
                sheet.merge_cells(start_row=offset+1, end_row=offset+1, start_column=start, end_column=start+1)
            sheet.append(["Units", "Amount", "Units", "Amount"])
            sheet.append([1, 25, 3, 33])
            sheet.append([2, 10, 7, 5])
            book.save(self.folder / f"{filename}.xlsx")
            book.close()
        inventory = self.index()
        self.assertEqual(4, len(inventory["tables"]))
        for t in inventory["tables"]:
            rows = list(sources.iter_records(inventory, t["id"]))
            parent, leaf, left, right = rows[-4:]
            meta = t["metadata"]
            names = t["columns"]
            self.assertEqual([], meta["generated_headings"])
            self.assertEqual(leaf["row"], meta["header_candidate"]["row"])
            self.assertEqual(["1", "25", "3", "33"], [left["values"][key] for key in names])
            self.assertEqual(["2", "10", "7", "5"], [right["values"][key] for key in names])
            self.assertEqual("ambiguous_section", parent["evidence"]["row_role"])
            self.assertEqual("ambiguous_header", leaf["evidence"]["row_role"])
            self.assertEqual(2, len(parent["evidence"]["horizontal_merges"]))
            for index, key in enumerate(names):
                path = meta["header_paths"][key]
                self.assertEqual(path["parent"] + " / " + path["leaf"], key)
                self.assertEqual(parent["values"][names[index - index % 2]], path["parent"])
                self.assertEqual(leaf["values"][key], path["leaf"])
                self.assertEqual("AACC"[index] + str(parent["row"]), path["parent_cell"])
                self.assertEqual("ABCD"[index] + str(leaf["row"]), path["leaf_cell"])

    def test_qualified_amount_requires_an_exact_parent_and_leaf_decision(self):
        book = Workbook()
        sheet = book.active
        for line in (["First", None, "Second"], ["Units", "Amount"] * 2, [1, 25, 3, 33], [2, 10, 7, 5]):
            sheet.append(line)
        for span in ("A1:B1", "C1:D1"):
            sheet.merge_cells(span)
        book.save(self.folder / "ledger.xlsx")
        book.close()
        inv = self.index()
        table, = inv["tables"]
        master = self.root / "master.xlsx"
        wording = "Sum Second / Amount in B1. Rows 1 and 2 are grouped headings. Include all following records."
        book = Workbook()
        book.active["A1"] = wording
        book.save(master)
        book.close()
        ref = {"sheet": "Sheet", "cell": "A1", "text": wording}
        rule = {"row": 2, "mode": "header", "requirement": ref,
                "cells": [{"column": i, "value": v} for i, v in enumerate(["Units", "Amount"] * 2, 1)]}
        task = {"id": "total", "sheet": "Sheet", "target": "B1", "kind": "aggregate",
                "requirement_refs": [ref], "depends_on": [],
                "operation": {"type": "aggregate", "aggregate": "sum", "field": "Second / Amount",
                              "relation": {"type": "source", "table_id": table["id"], "header": rule}}}
        context = {"inventory": inv, "scope": {}, "template_path": str(master), "upstream": {}}
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])
        rule["preamble"] = [{"row": 1, "mode": "header",
                            "cells": [{"column": 1, "value": "First"}, {"column": 3, "value": "Second"}]}]
        answer = execution.execute_task(task, context)
        self.assertEqual("computed", answer["status"], answer)
        self.assertEqual("38", answer["value"])
        self.assertTrue(execution.verify_task(task, answer, context)["passed"])
        self.assertEqual([3, 4], answer["evidence"]["inputs"][0]["selected_rows"])
        rule["preamble"][0]["cells"][1]["value"] = "First"
        self.assertEqual("unresolved", execution.execute_task(task, context)["status"])

    def test_spilled_single_column_source_is_replayed_without_claiming_a_later_header(self):
        def rows():
            for n in range(1, 1001):
                yield n, ["Repeated label" if n % 3 else f"Receipt {n}"], {}

        with patch.object(source_grid, "_PREAMBLE_BYTES", 0):
            _, columns, meta, body = next(source_grid.grid_tables(rows(), "Sample", "xlsx"))
        self.assertEqual(["Repeated label"], columns)
        self.assertEqual(1, meta["header_candidate"]["row"])
        self.assertNotIn("preamble_storage", meta)
        actual = ((n, values["Repeated label"]) for n, values, evidence in body)
        expected = ((n, values[0]) for n, values, evidence in rows())
        self.assertTrue(all(left == right for left, right in zip(expected, actual, strict=True)))

    def test_no_hierarchy_for_conflicting_names_gap_unknown_cell_or_missing_merge(self):
        for parent, headings, spans, extra in (
            (["A", None, "A"], ["Q", "Cost"] * 2, ["A1:B1", "C1:D1"], {}),
            (["A", None, "B"], ["Q", "Cost", None, "Cost"], ["A1:B1", "C1:D1"], {}),
            (["A", None, "B"], ["Q", "Cost"] * 2, ["A1:B1"], {}),
            (["A", None, "B"], ["Q", "Cost"] * 2, ["A1:B1", "C1:D1"], {"unavailable_cells": {"C2": "=ERROR()"}}),
        ):
            _, _, meta, records = next(source_grid.grid_tables([
                (1, parent, {"horizontal_merges": spans}), (2, headings, extra),
                (3, ["1", "5", "2", "7"], {})], "Report", "xlsx"))
            self.assertNotIn("header_paths", meta)
            self.assertEqual([1, 2, 3], [r[0] for r in records])
