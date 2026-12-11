"""Original stock/expiry observations and current finite functional recipes."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed.config import atomic_json
from getittaxed.contracts import valid_partial_result, valid_result
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.execution import build_cell_input_policy, execute_task, verify_task
from getittaxed.publication import verify_saved_report
from getittaxed.scheduler import run_tasks
from getittaxed.service import Application, final_accountability
from getittaxed.sources import index_sources
from getittaxed.updates import sha256_file
from getittaxed.workbooks import inspect_template

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "docs/specs/legacy-stock-expiry-characterization-v1.json"


class OriginalStockExpiryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt = json.loads(RECEIPT.read_text())
        cls.observed = cls.receipt["observations"]

    def test_receipt_pins_effective_source_and_records_actual_function_entries(self):
        value = copy.deepcopy(self.receipt)
        checksum = value.pop("sha256")
        self.assertEqual(checksum, hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
        inventory = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        self.assertEqual(inventory["source_sha256"], value["source_sha256"])
        self.assertEqual(inventory["inventory_sha256"], value["inventory_sha256"])
        self.assertEqual(sha256_file(ROOT / "scripts/characterize_legacy_stock_expiry.py"), value["probe_sha256"])
        effective = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
        for anchor in value["anchors"]:
            self.assertEqual((anchor["line"], anchor["ast_sha256"]),
                             (effective[anchor["symbol_sha256"]]["line"], effective[anchor["symbol_sha256"]]["ast_sha256"]))
        self.assertEqual((54, 52, 50), (len(value["observations"]), len(value["anchors"]), len(value["executed_declarations"])))
        self.assertTrue(set(value["executed_declarations"]) <= {anchor["symbol_sha256"] for anchor in value["anchors"]})

    def test_original_movement_and_month_end_hold_boundaries(self):
        observed = self.observed
        self.assertEqual([49, 30], [row["age"] for row in observed["nonmoving_complete"]["rows"]])
        self.assertEqual(observed["nonmoving_complete"]["rows"], observed["nonmoving_identical_repeat"]["rows"])
        missing = next(row for row in observed["nonmoving_missing_purchase"]["rows"] if row["code"] == "001")
        self.assertEqual(("8", "80", None), (missing["quantity"], missing["value"], missing["age"]))
        self.assertEqual(["001"], [row["code"] for row in observed["nonmoving_strict_age"]["rows"]])
        self.assertEqual(("-2", "-20"), tuple(observed["nonmoving_signed_quantity"]["rows"][0][key] for key in ("quantity", "value")))
        missing = observed["slow_missing_outputs"]["rows"][0]
        self.assertEqual(("10", "5", "100", None, None), tuple(missing[key] for key in ("quantity", "percent_points", "value", "sales", "batch")))
        self.assertEqual([], observed["slow_missing_eligibility"]["rows"])
        self.assertEqual(1, observed["slow_broader_than_export"]["issues"])
        self.assertEqual({"february_end": "2026-03-31", "january_non_end": "2026-02-28", "leap_end": "2024-03-31"}, observed["calendar_forward_edges"])
        self.assertEqual(["002"], [row["code"] for row in observed["hold_strict_month"]["rows"]])
        self.assertEqual(["002", "001"], [row["code"] for row in observed["hold_inclusive_month"]["rows"]])
        self.assertEqual(["4", "7"], [row["quantity"] for row in observed["hold_distinct_rows_same_batch"]["rows"]])

    def test_original_physical_batch_adjustment_and_snapshot_controls(self):
        observed = self.observed
        self.assertEqual({"code": "001", "physical": "8", "system": "6", "variance": "2"}, observed["physical_aligned"]["rows"][0])
        self.assertEqual({"code": "001", "physical": "8", "system": "6", "variance": None}, observed["physical_date_mismatch"]["rows"][0])
        self.assertIsNone(observed["physical_ambiguous_system"]["rows"][0]["system"])
        self.assertEqual([None, "-0.2", "-0.2"], [row["variation"] for row in observed["batch_complete"]["rows"]])
        self.assertTrue(all(row["variation"] is None for row in observed["batch_zero_denominator"]["rows"]))
        self.assertEqual("-6", observed["adjustment_complete"]["groups"][0]["short_value"])
        self.assertEqual("-12", observed["adjustment_count_each"]["groups"][0]["short_value"])
        self.assertEqual(1, observed["adjustment_review_repeat"]["issues"])
        self.assertEqual({"001", "1"}, {row["code"] for row in observed["adjustment_distinct_codes"]["groups"]})
        self.assertEqual([], observed["adjustment_conflicting_layout"]["groups"])
        for case in ("bad_control", "coverage_gap", "missing_value"):
            self.assertEqual(1, observed["adjustment_" + case]["issues"])
        self.assertEqual(["6", "4"], [row["quantity"] for row in observed["closing_complete"]["balances"]])
        self.assertEqual(observed["closing_complete"]["balances"], observed["closing_same_snapshot"]["balances"])
        self.assertEqual(["002"], [row["code"] for row in observed["closing_missing_quantity"]["balances"]])
        for case in ("conflicting_snapshot", "missing_identity", "wrong_date"):
            self.assertEqual([], observed["closing_" + case]["balances"])

    def test_original_credit_allocation_uses_complete_document_and_distinct_basis(self):
        observed = self.observed
        self.assertEqual(("10", "100"), tuple(observed["expiry_fully_pending"]["rows"][0][key] for key in ("quantity", "value")))
        self.assertEqual((None, "40"), tuple(observed["expiry_partly_settled"]["rows"][0][key] for key in ("quantity", "value")))
        self.assertEqual((None, "15"), tuple(observed["expiry_complete_line_allocation"]["rows"][0][key] for key in ("quantity", "value")))
        for case in ("multi_item_unallocated", "incomplete_line_allocation", "conflicting_pending"):
            self.assertIsNone(observed["expiry_" + case]["rows"][0]["value"])
        self.assertEqual(1, observed["expiry_claims_without_declared_basis"]["issues"])
        self.assertIsNone(observed["expiry_missing_company"]["rows"][0]["company"])
        self.assertEqual(1, len(observed["expiry_near_month_edge"]["rows"]))
        self.assertEqual([], observed["expiry_near_outside"]["rows"])

    @unittest.skipUnless(os.environ.get("GETITTAXED_REVIEWED_LEGACY_SOURCE"), "Authorized private source was not configured")
    def test_original_probe_reproduces_without_importing_private_application(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            spec = importlib.util.spec_from_file_location("reviewed_stock_probe", ROOT / "scripts/characterize_legacy_stock_expiry.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertEqual(self.receipt, module.characterize(os.environ["GETITTAXED_REVIEWED_LEGACY_SOURCE"]))
        finally:
            sys.path.pop(0)


class CurrentStockExpiryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="portable-stock-expiry-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.template_path = self.root / "current-stock-template.xlsx"
        self.counter = 0

    def tables(self, tables):
        book = Workbook()
        book.remove(book.active)
        for number, (name, rows) in enumerate(tables.items()):
            sheet = book.create_sheet(name)
            for row in rows:
                sheet.append(row)
            sheet.add_table(Table(displayName=f"CurrentPopulation{number}", ref=sheet.dimensions))
        book.save(self.source / "renamed-stock-export.xlsx")
        book.close()

    def compile(self, caption, headings):
        self.counter += 1
        book = Workbook()
        sheet = book.active
        sheet.title = "Moved stock review"
        sheet["A1"] = caption + " starting at D7"
        for number, heading in enumerate(headings, 4):
            sheet.cell(6, number, heading)
        sheet["B3"] = "Retain original stock note"
        book.save(self.template_path)
        book.close()
        template = inspect_template(self.template_path)
        inventory = index_sources(self.source, self.root / f"snapshots-{self.counter}")
        self.assertEqual([], inventory["errors"])
        plan = DeterministicPlanner(self.root / f"plan-{self.counter}").build(template, inventory)
        tasks = [task for task in plan["tasks"] if task["target"] == "D7"]
        self.assertEqual(1, len(tasks), plan)
        context = {"inventory": inventory, "scope": plan["scope"], "template_path": str(self.template_path), "upstream": {},
            "run_dir": str(self.root), "cell_input_policy": build_cell_input_policy(plan, template),
            "settings": {"max_workers": 1, "task_timeout_seconds": 10, "run_timeout_seconds": 30, "repair_limit": 3}}
        policy = self.root / f"publication-{self.counter}.json"
        atomic_json(policy, {"plan": plan, "template": template})
        context["publication_policy"] = {"path": str(policy), "sha256": sha256_file(policy)}
        return tasks[0], context, plan, template

    def checked(self, fixture, status="computed"):
        task, context, _, _ = fixture
        self.assertNotEqual("unresolved", task["kind"], task)
        result = execute_task(task, context)
        self.assertEqual(status, result["status"], result)
        checked = verify_task(task, result, context)
        self.assertTrue(checked["passed"], checked)
        return result

    def test_nonmoving_missing_purchase_preserves_current_signed_stock_fields(self):
        self.tables({"Admitted nonmoving": [["Code", "Balance", "Valuation", "Last purchase"],
            ["001", 8, 80, None], ["002", -2, -20, "2026-02-10"], ["003", 0, 0, "2026-01-01"]]})
        caption = ('List Code, Balance, Valuation, Purchase age from Admitted nonmoving; '
                   'Calculate Purchase age = DAYS("2026-03-31",[Last purchase]); where Balance != 0')
        fixture = self.compile(caption, ["Code", "Balance", "Valuation", "Purchase age"])
        result = self.checked(fixture, "partial")
        self.assertEqual(["001", "8", "80"], result["value"][0][:3])
        self.assertEqual(["002", "-2", "-20", "49"], result["value"][1])
        self.assertEqual(["G7"], [cell["cell"] for cell in result["unresolved_cells"]])
        task, context, _, _ = self.compile(caption + "; where Purchase age > 30", ["Code", "Balance", "Valuation", "Purchase age"])
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_source_percentage_proves_slow_eligibility_without_invented_sales_or_batch(self):
        self.tables({"Admitted slow items": [["Item", "Balance", "Movement", "Sales quantity", "Lot", "Value", "Purchased"],
            ["A", 10, 5, None, None, 100, "2026-02-01"], ["B", 10, 10, 1, "B2", 100, "2026-02-01"],
            ["C", 10, 5, 1, "B3", 100, "2026-03-01"]]})
        caption = ("List Item, Balance, Sales quantity, Lot, Value from Admitted slow items; Movement is stored as percentage points; "
                   "where Movement < 10%; where Purchased before 2026-03-01; where Balance > 0")
        result = self.checked(self.compile(caption, ["Item", "Balance", "Sales quantity", "Lot", "Value"]), "partial")
        self.assertEqual(1, len(result["value"]))
        self.assertEqual(("A", "10", "100"), (result["value"][0][0], result["value"][0][1], result["value"][0][-1]))
        self.assertEqual({"F7", "G7"}, {cell["cell"] for cell in result["unresolved_cells"]})

    def test_hold_months_are_forward_and_explicitly_preserve_month_ends(self):
        self.tables({"Held items": [["Code", "Lot", "Held date", "Quantity"],
            ["001", "B1", "2026-02-28", 3], ["002", "B2", "2026-02-27", 4], ["002", "B2", "2026-02-27", 7],
            ["002", "B2", "2026-02-27", 4], ["003", "B3", "2026-04-01", 2]]})
        caption = ("List Code, Lot, Quantity from Held items; deduplicate by Code, Lot, Held date, Quantity; "
                   "where age of Held date as of 2026-03-31 more than 1 month preserving month ends; where Quantity > 0")
        headings = ["Code", "Lot", "Quantity"]
        self.assertEqual([["002", "B2", "4"], ["002", "B2", "7"]], self.checked(self.compile(caption, headings))["value"])
        inclusive = self.checked(self.compile(caption.replace("more than 1", "at least 1"), headings))
        self.assertEqual(["001", "002", "002"], [row[0] for row in inclusive["value"]])
        clamp = self.checked(self.compile(caption.replace(" preserving month ends", ""), headings))
        self.assertEqual(["001", "002", "002"], [row[0] for row in clamp["value"]])

    def physical(self, mode="aligned"):
        observed = "2026-03-31" if mode == "aligned" else "2026-03-30"
        tables = {"Observed counts": [["Code", "Rack", "Observed on", "Physical"], ["001", "A", observed, 8]],
                  "Ledger snapshot": [["Stock code", "Stock rack", "Snapshot day", "System"],
                                      ["001", "A", "2026-03-31", 6], ["001", "B", "2026-03-31", 9]]}
        if mode == "ambiguous":
            tables["Ledger snapshot"].append(list(tables["Ledger snapshot"][1]))
        self.tables(tables)
        caption = ('List Code, Physical, System, Variance from Observed counts; '
                   'left join Ledger snapshot on Code = Stock code and Rack = Stock rack as exact many to one; '
                   'Calculate Variance = IF(DAYS([Observed on],[Snapshot day])=0,[Physical]-[System],NA())')
        return self.compile(caption, ["Code", "Physical", "System", "Variance"])

    def test_physical_variance_requires_same_day_and_exact_rack_identity(self):
        self.assertEqual([["001", "8", "6", "2"]], self.checked(self.physical())["value"])
        result = self.checked(self.physical("mismatch"), "partial")
        self.assertEqual(["001", "8", "6"], result["value"][0][:3])
        self.assertEqual(["G7"], [cell["cell"] for cell in result["unresolved_cells"]])
        task, context, _, _ = self.physical("ambiguous")
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_batch_minimum_and_variation_keep_full_company_item_pack_lot_identity(self):
        self.tables({"Batch prices": [["Maker", "Item", "Pack", "Lot", "Quantity", "Rate"],
            ["Maker A", "A", "Box", "B1", 2, 80], ["Maker A", "A", "Box", "B1", 3, 100],
            ["Maker A", "A", "Box", "B1", 4, 100], ["Maker A", "A", "Unit", "B1", 2, 60],
            ["Maker B", "A", "Box", "B1", 2, 40]]})
        caption = ("List Maker, Item, Pack, Lot, Rate, Lowest, Variation from Batch prices; "
            "Calculate Lowest = MIN(Rate) per Maker, Item, Pack, Lot; "
            "Calculate Distinct rates = Count distinct(Rate) per Maker, Item, Pack, Lot; "
            "Calculate Variation = ([Lowest]-[Rate])/[Rate]; where Distinct rates > 1")
        result = self.checked(self.compile(caption, ["Maker", "Item", "Pack", "Lot", "Rate", "Lowest", "Variation"]))
        self.assertEqual([["Maker A", "A", "Box", "B1", "80", "80", "0"],
                          ["Maker A", "A", "Box", "B1", "100", "80", "-0.2"],
                          ["Maker A", "A", "Box", "B1", "100", "80", "-0.2"]], result["value"])

    def test_adjustment_sign_and_explicit_duplicate_policy_follow_current_instruction(self):
        self.tables({"Adjustment lines": [["Code", "Item", "Pack", "Entry", "Short quantity", "Raw value"],
            ["001", "A", "Box", "T1", -2, 6], ["001", "A", "Box", "T1", -2, 6], ["1", "A", "Box", "T2", -2, 6]]})
        caption = ('List Code, Quantity total, Value total from Adjustment lines; group by Code; '
            'Calculate Signed value = IF([Short quantity]<0,-ABS([Raw value]),ABS([Raw value])); '
            'Calculate Quantity total = SUM(Short quantity); Calculate Value total = SUM(Signed value)')
        headings = ["Code", "Quantity total", "Value total"]
        self.assertEqual([["001", "-4", "-12"], ["1", "-2", "-6"]], self.checked(self.compile(caption, headings))["value"])
        deduplicated = self.checked(self.compile(caption + "; deduplicate by Code, Item, Pack, Entry, Short quantity, Raw value", headings))
        self.assertEqual([["001", "-2", "-6"], ["1", "-2", "-6"]], deduplicated["value"])

    def test_unknown_closing_batch_invalidates_only_its_group_measure(self):
        self.tables({"Approved closing": [["Code", "Item", "Pack", "Lot", "Quantity", "Valuation"],
            ["001", "A", "Box", "B1", 8, 80], ["001", "A", "Box", "B2", None, -20],
            ["002", "B", "Box", "B3", 4, 40]]})
        caption = ("List Code, Item, Pack, Closing quantity, Closing value from Approved closing; group by Code, Item, Pack; "
            "Calculate Closing quantity = SUM(Quantity); Calculate Closing value = SUM(Valuation)")
        fixture = self.compile(caption, ["Code", "Item", "Pack", "Closing quantity", "Closing value"])
        result = self.checked(fixture, "partial")
        self.assertEqual(["001", "A", "Box"], result["value"][0][:3])
        self.assertEqual("60", result["value"][0][-1])
        self.assertEqual(["002", "B", "Box", "4", "40"], result["value"][1])
        self.assertEqual(["G7"], [cell["cell"] for cell in result["unresolved_cells"]])
        changed = copy.deepcopy(result)
        changed["unresolved_cells"][0]["lineage_sha256"] = "0" * 64
        self.assertFalse(verify_task(fixture[0], changed, fixture[1])["passed"])
        task, context, _, _ = self.compile(caption + "; having Closing quantity > 0", ["Code", "Item", "Pack", "Closing quantity", "Closing value"])
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_signed_closing_quantities_deduplicate_only_explicit_complete_record_keys(self):
        self.tables({"Approved closing": [["Code", "Item", "Pack", "Lot", "Quantity"],
            ["001", "A", "Box", "B1", 8], ["001", "A", "Box", "B2", -2],
            ["002", "B", "Box", "B3", 4], ["002", "B", "Box", "B3", 4]]})
        caption = ("List Code, Item, Pack, Closing quantity from Approved closing; group by Code, Item, Pack; "
            "Calculate Closing quantity = SUM(Quantity); deduplicate by Code, Item, Pack, Lot, Quantity")
        self.assertEqual([["001", "A", "Box", "6"], ["002", "B", "Box", "4"]],
                         self.checked(self.compile(caption, ["Code", "Item", "Pack", "Closing quantity"]))["value"])

    def test_month_only_expiry_is_explicit_month_end_with_current_horizon(self):
        self.tables({"Pending stock": [["Code", "Expiry month", "Quantity", "Value"],
            ["001", "2026-06", 5, 50], ["002", "2026-07", 4, 40], ["003", "2026-03", 2, 20]]})
        caption = ('List Code, Expiry month, Quantity, Value from Pending stock; '
            'Calculate Days to expiry = DAYS(EOMONTH([Expiry month]&"-01",0),"2026-03-31"); '
            'Calculate Horizon days = DAYS("2026-06-30","2026-03-31"); '
            'where Days to expiry > 0; where [Days to expiry] <= [Horizon days]')
        self.assertEqual([["001", "2026-06", "5", "50"]], self.checked(self.compile(caption, ["Code", "Expiry month", "Quantity", "Value"]))["value"])

    def expiry_credit(self, *, incomplete=False, conflicting=False):
        self.tables({"Complete credit lines": [["Document", "Line", "Code", "Expiry", "Original quantity", "Gross credit", "Pending credit", "Line pending"],
            ["D1", "L1", "001", "2025-12-31", 10, 100, 40, 15],
            ["D1", "L2", "002", "2026-12-31", 20, 100, 41 if conflicting else 40, None if incomplete else 25]]})
        quantity = 'IF([Gross credit]=[Pending credit],[Original quantity],NA())'
        amount = 'IF([Lowest pending]=[Highest pending],IF([Document lines]=1,[Lowest pending],IF([Allocated total]=[Lowest pending],[Line pending],NA())),NA())'
        caption = ("List Code, Pending quantity, Allocable value from Complete credit lines; "
            "Calculate Document lines = COUNT(Line) per Document; Calculate Lowest pending = MIN(Pending credit) per Document; "
            "Calculate Highest pending = MAX(Pending credit) per Document; Calculate Allocated total = SUM(Line pending) per Document; "
            f"Calculate Pending quantity = {quantity}; Calculate Allocable value = {amount}; where Expiry before 2026-01-01")
        return self.compile(caption, ["Code", "Pending quantity", "Allocable value"])

    def test_pending_credit_allocation_includes_nonselected_document_lines(self):
        result = self.checked(self.expiry_credit(), "partial")
        self.assertEqual(1, len(result["value"]))
        self.assertEqual(("001", "15"), (result["value"][0][0], result["value"][0][2]))
        self.assertEqual(["E7"], [cell["cell"] for cell in result["unresolved_cells"]])
        for options in ({"incomplete": True}, {"conflicting": True}):
            with self.subTest(options=options):
                result = self.checked(self.expiry_credit(**options), "partial")
                self.assertEqual({"E7", "F7"}, {cell["cell"] for cell in result["unresolved_cells"]})
                self.assertEqual(["D7"], [write["cell"] for write in result["writes"]])

    def test_physical_pending_quantity_is_not_inferred_from_credit_money(self):
        self.tables({"Pending facts": [["Code", "Pending money", "Physical quantity", "Maker"], ["001", 100, None, None]]})
        result = self.checked(self.compile("List Code, Pending money, Physical quantity, Maker from Pending facts",
                                          ["Code", "Pending money", "Physical quantity", "Maker"]), "partial")
        self.assertEqual(["001", "100"], result["value"][0][:2])
        self.assertEqual({"F7", "G7"}, {cell["cell"] for cell in result["unresolved_cells"]})

    def test_actual_saved_expiry_report_keeps_known_allocation_and_unknown_quantity(self):
        task, context, plan, template = self.expiry_credit()
        app = Application(self.root / "application-data")
        self.addCleanup(app.shutdown)
        outcome = run_tasks(app.ledger, "stock-expiry-synthetic", plan, context, execute_task=execute_task, verify_task=verify_task)
        self.assertEqual("partial", outcome["status"], outcome)
        self.assertEqual({}, outcome["results"])
        self.assertTrue(valid_partial_result(next(iter(outcome["partial_results"].values()))))
        self.assertFalse(valid_result(next(iter(outcome["partial_results"].values()))))
        entries, writes, issues, summary = final_accountability(plan, template, outcome)
        self.assertGreater(summary["verified_cells"], 0)
        self.assertGreater(summary["unresolved_cells"], 0)
        annotations = [{"sheet": entry["sheet"], "cell": entry["cell"], "text": entry["status"].upper() + ": " + entry.get("reason", "Checked")}
                       for entry in entries if entry["status"] in {"verified", "unresolved"}]
        destination = self.root / "Current-expiry-PARTIAL.xlsx"
        app._publish_workbook("stock-expiry-synthetic", "", str(self.template_path), destination, writes, annotations, 4)
        verify_saved_report(self.template_path, destination, writes, annotations)
        book = load_workbook(destination, data_only=True)
        self.addCleanup(book.close)
        sheet = book["Moved stock review"]
        self.assertEqual(("001", None, 15), (sheet["D7"].value, sheet["E7"].value, sheet["F7"].value))
        self.assertTrue(sheet["E7"].comment.text.startswith("UNRESOLVED"))
        self.assertEqual("Retain original stock note", sheet["B3"].value)
        self.assertFalse(any(row["kind"] == "evidence.verified" for row in app.ledger.events("stock-expiry-synthetic")))


if __name__ == "__main__":
    unittest.main()
