"""One real audit run feeding per-branch and consolidated saved workbooks."""
from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook, load_workbook

from getittaxed import analytics_export as xlsx, consolidation
from scripts.universal_acceptance import configure, digest, host, run_audit, save_template


def inputs(root):
    folder = root / "data"
    folder.mkdir()
    records = [{"Company": "Marine Co", "Branch": branch, "Ticket": ticket,
                "Date": "2027-01-03", "Amount": amount} for branch, ticket, amount in (
                    ("East", "E1", "120.01"), ("East", "E2", "15"),
                    ("West", "W1", "70.03"), ("West", "W2", "15"),
                    ("Central", "H1", "60.03"), ("East", "E3", "-0.05"))]
    (folder / "fees.json").write_text(json.dumps(records), encoding="utf-8")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Movement"
    sheet["A1"] = "Company: Marine Co"
    sheet["A2"] = "Branches: East, West, Central"
    sheet["B3"] = "Period: 2027-01-01 to 2027-03-31"
    sheet["A4"] = "List Ticket, Amount starting at A7"
    sheet["A6"], sheet["B6"] = "Ticket", "Amount"
    sheet["E1"] = "Write sum of Amount in G1"
    output = root / "book.xlsx"
    save_template(workbook, output)
    return {"template": output, "source": folder}


class ConsolidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.state = cls.root / "app"
        cls.case = inputs(cls.root)
        with host(cls.state) as call:
            configure(call)
            record = run_audit(call, cls.case, cls.root / "reports", "deterministic")
            if record["status"] != "verified" or len(record["reports"]) != 3:
                raise AssertionError(record["issues"])
            cls.run_id = record["run_id"]
            cls.originals = {Path(p): digest(Path(p)) for p in record["reports"]}
            cls.options = call("audit.consolidation.options", run_id=cls.run_id)

    def request(self, name):
        return {"run_id": self.run_id, "confirmed": True, "output_path": str(self.root / f"{name}.xlsx"),
                "options_sha256": self.options["options_sha256"],
                "measures": [{"id": "Amount", "unit": "INR", "sheet": "Movement",
                              "column": "B", "task_id": "Movement!A7"}],
                "allocations": [{"measure": "Amount", "branch": "Central", "cell": "B7",
                                 "weights": {"East": "0.4", "West": "0.6"}, "reason": "Shared cost"}],
                "eliminations": [{"left": {"measure": "Amount", "branch": "East", "cell": "B8"},
                                  "right": {"measure": "Amount", "branch": "West", "cell": "B8"},
                                  "reason": "=INTERBRANCH"}]}

    def test_same_run_verified_branches_and_consolidated_workbook(self):
        self.assertEqual(self.options["branches"], ["Central", "East", "West"])
        self.assertEqual(self.options["company"], "Marine Co")
        self.assertIn({"sheet": "Movement", "cell": "G1"}, self.options["selections"])
        self.assertIn({"sheet": "Movement", "column": "B", "task_id": "Movement!A7"}, self.options["selections"])
        self.assertFalse(any(s.get("column") == "A" for s in self.options["selections"]))
        with host(self.state) as call:
            scalar = self.request("gross")
            scalar.update(measures=[{"id": "Sales", "unit": "INR", "sheet": "Movement", "cell": "G1"}],
                          allocations=[], eliminations=[])
            summary = call("audit.consolidate", **scalar)
        self.assertTrue(summary["verified"])
        self.assertEqual(summary["cells"], 3)
        self.assertEqual(Decimal(summary["totals"][0]["consolidated"]), Decimal("280.02"))
        self.assertEqual(summary["run_id"], self.run_id)
        for path, before in self.originals.items():
            self.assertEqual(digest(path), before)
        self.assertEqual(summary["sha256"], digest(Path(scalar["output_path"])))
        book = load_workbook(scalar["output_path"], read_only=True)
        try:
            entries = list(book["Workbooks"].values)[1:]
            self.assertEqual({row[2] for row in entries}, set(self.originals.values()))
            self.assertEqual(dict(book["Overview"].values)["Run id"], self.run_id)
            self.assertEqual(Decimal(list(book["Consolidation"].values)[1][4]), Decimal("280.02"))
        finally:
            book.close()

    def test_allocation_elimination_and_signed_branch_reconciliation(self):
        request = self.request("shared")
        with host(self.state) as call:
            result = call("audit.consolidate", **request)
            with self.assertRaisesRegex(ValueError, "new .xlsx"):
                call("audit.consolidate", **request)
        self.assertEqual(result["cells"], 6)
        self.assertEqual(result["adjustments"], 4)
        self.assertEqual(Decimal(result["totals"][0]["eliminated"]), 30)
        self.assertEqual(Decimal(result["totals"][0]["consolidated"]), Decimal("250.02"))
        expected = {"East": Decimal("143.972"), "West": Decimal("106.048"), "Central": Decimal("0")}
        self.assertEqual({r["branch"]: Decimal(r["net"]) for r in result["branches"]}, expected)
        book = load_workbook(request["output_path"], read_only=True)
        try:
            self.assertEqual(len(list(book["Inputs"].values)), 7)
            self.assertEqual(len(list(book["Adjustments"].values)), 5)
            self.assertEqual({r[1]: Decimal(r[7]) for r in list(book["Branches"].values)[1:]}, expected)
            self.assertIn("=INTERBRANCH", list(book["Adjustments"].values)[-1])
            self.assertFalse(any(cell.data_type == "f" for sheet in book for row in sheet for cell in row))
        finally:
            book.close()

    def test_reject_ambiguous_stale_or_reused_source_and_bad_weights(self):
        valid = self.request("blocked")
        def changed(key, value):
            return {**valid, key: value}
        bad_pair = copy.deepcopy(valid["eliminations"][0])
        bad_pair["left"]["cell"] = "B7"
        bad_weight = {**valid["allocations"][0], "weights": {"East": "0.4", "West": "0.59"}}
        with host(self.state) as call:
            for request, message in (
                    (changed("confirmed", False), "confirm"),
                    (changed("options_sha256", "0"*64), "selection has changed"),
                    (changed("measures", [{**valid["measures"][0], "column": "A"}]), "verified scalar"),
                    (changed("measures", valid["measures"] + [{**valid["measures"][0], "id": "Alias"}]), "source cell"),
                    (changed("allocations", [bad_weight]), "adding to one"),
                    (changed("allocations", [dict(bad_weight, weights={"Elsewhere": "1"})]), "destination branches"),
                    (changed("eliminations", [bad_pair]), "equal nonzero"),
                    (changed("eliminations", valid["eliminations"]*2), "twice"),
                    (changed("output_path", str(self.case["source"] / "blocked.xlsx")), "new .xlsx")):
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    call("audit.consolidate", **request)
        self.assertFalse(Path(valid["output_path"]).exists())

    def test_a_changed_branch_blocks_the_entire_consolidation(self):
        target = next(iter(self.originals))
        before = target.read_bytes()
        request = self.request("invalid")
        try:
            target.write_bytes(before + b" ")
            with host(self.state) as call, self.assertRaisesRegex(ValueError, "publication receipt"):
                call("audit.consolidate", **request)
        finally:
            target.write_bytes(before)
        self.assertFalse(Path(request["output_path"]).exists())

    def test_independent_oracle_rejects_modified_branch_or_missing_posting(self):
        request = self.request("never")
        rules = request["allocations"], request["eliminations"]
        measures = request["measures"]
        names, selected = consolidation._select(self.options, measures)
        _, postings = consolidation._rules(self.options, selected, *rules)
        branches, totals = consolidation._calculate(names, selected, self.options["branches"], postings)
        wrong_task = copy.deepcopy(selected)
        next(iter(wrong_task.values()))["task_id"] = "Movement!A8"
        with self.assertRaisesRegex(ValueError, "input reconciliation"):
            consolidation._verify(self.options, measures, *rules, wrong_task, postings, branches, totals)
        with self.assertRaisesRegex(ValueError, "lineage"):
            consolidation._verify(self.options, measures, *rules, selected, postings[:-1], branches, totals)
        branches[0]["net"] = "0.01"
        with self.assertRaisesRegex(ValueError, "Branch posting"):
            consolidation._verify(self.options, measures, *rules, selected, postings, branches, totals)

    def test_generated_headers_excluded_even_when_numeric(self):
        app = Mock()
        tasks = [{"id": "T", "target": "B7", "operation": {"type": "table"}}]
        reports = [({"company": "C", "branch": b}, tasks, [], Path(b), b) for b in ("A", "B")]
        app.memory._validated_run.return_value = (None, None, None, None, None, reports,
                                                  {"manifest_sha256": "m", "plan_sha256": "p"})
        data = {"scope": {"template_sha256": "t", "source_sha256": "s", "ledger_sha256": "l"},
                "cells": [{"task_id": "T", "sheet": "Sales", "cell": cell, "value": amount,
                           "status": "verified", "storage_type": "s", "number_format": "General"}
                          for cell, amount in (("B7", "2027"), ("B8", "25.10"))]}
        with patch.object(consolidation, "_records", return_value=data):
            found = consolidation._options(app, {"run_id": "run"})
        self.assertEqual([(c["branch"], c["cell"]) for c in found["cells"]], [("A", "B8"), ("B", "B8")])

    def test_split_workbook_readback_every_boundary_and_no_overwrite(self):
        path = self.root / "split.xlsx"
        rows = [("=1+1", "2.00"), ("b", None), ("c", "4.00"), ("d", "5.00"), ("e", "0.00")]
        tabs = [("Detail", ["ID", "amount"], rows)]
        receipt = xlsx.write_tabs(path, tabs, rows_per_part=2)
        self.assertEqual(list(receipt), ["Detail", "Detail 2", "Detail 3"])
        book = load_workbook(path, read_only=True)
        try:
            self.assertEqual([tuple(row) for sheet in book for row in list(sheet.iter_rows(max_col=2, values_only=True))[1:]], rows)
            self.assertEqual(book["Detail"]["A2"].data_type, "s")
        finally:
            book.close()
        with self.assertRaises(FileExistsError):
            xlsx.write_tabs(path, tabs, rows_per_part=2)
        for invalid in (False, 0, 1048576):
            with self.assertRaisesRegex(ValueError, "worksheet"):
                xlsx.write_tabs(path, tabs, rows_per_part=invalid)
