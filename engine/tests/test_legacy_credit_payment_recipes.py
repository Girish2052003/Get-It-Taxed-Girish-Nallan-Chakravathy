"""Reviewed legacy observations and current portable credit/payment execution.

The legacy probe runs selected, hash-pinned original bodies with declared
synthetic adapters. These current-engine cases instead compile explicit current
captions, bind moved native tables, reconstruct results independently and save a
real report. They do not authenticate an attestation or invent a statutory rate.
"""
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
RECEIPT = ROOT / "docs/specs/legacy-credit-payments-characterization-v1.json"


class ReviewedOriginalCreditPaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt = json.loads(RECEIPT.read_text())
        cls.observed = cls.receipt["observations"]

    def test_receipt_is_pinned_to_effective_original_bodies_and_probe(self):
        receipt = copy.deepcopy(self.receipt)
        claimed = receipt.pop("sha256")
        self.assertEqual(claimed, hashlib.sha256(json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
        inventory = json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
        self.assertEqual(inventory["source_sha256"], receipt["source_sha256"])
        self.assertEqual(inventory["inventory_sha256"], receipt["inventory_sha256"])
        self.assertEqual(sha256_file(ROOT / "scripts/characterize_legacy_credit_payments.py"), receipt["probe_sha256"])
        expected = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
        for anchor in receipt["anchors"]:
            self.assertEqual(anchor["ast_sha256"], expected[anchor["symbol_sha256"]]["ast_sha256"])
            self.assertEqual(anchor["line"], expected[anchor["symbol_sha256"]]["line"])
        self.assertTrue(set(receipt["executed_declarations"]) <= {anchor["symbol_sha256"] for anchor in receipt["anchors"]})
        self.assertGreaterEqual(len(receipt["executed_declarations"]), 30)
        self.assertEqual(43, len(receipt["observations"]))

    def test_original_credit_boundaries_and_historical_identity(self):
        observed = self.observed
        self.assertEqual({"summary": "120", "customer": "001", "invoice": "SB/older", "age": 49,
                          "amount": "80", "credit_days": 30, "due": "2026-03-12"}, observed["age_signed_credits_and_strict_boundary"]["values"])
        self.assertEqual(["credit_days", "due"], observed["age_missing_terms_preserves_invoice"]["unwritten_roles"])
        self.assertEqual((45, "70"), tuple(observed["overdue_dated_terms_precede_master"]["values"][key] for key in ("credit_days", "balance")))
        self.assertEqual("0.5", observed["limit_does_not_require_current_sales"]["values"]["deviation"])
        self.assertIsNone(observed["limit_strict_boundary"]["values"]["customer"])
        self.assertEqual(1, observed["limit_zero_is_undefined"]["issues"])
        self.assertEqual({"customer": "001", "credit_days": 30, "prior_age": 62, "before_bill_balance": "10"}, observed["credit_history_blocked"]["values"])
        for case in ("wrong_identity", "late_waiver", "missing_decision"):
            self.assertEqual({"rejected": True, "writes_before_rejection": 0}, observed["credit_history_" + case])
        for case in ("at_due_boundary", "authorized_waiver"):
            self.assertTrue(observed["credit_history_" + case]["coverage_accepted"])
            self.assertIsNone(observed["credit_history_" + case]["values"]["customer"])

    def test_original_payment_controls_deduplication_and_cutoff(self):
        observed = self.observed
        for case in ("wrong_identity", "missing"):
            self.assertTrue(observed["bank_match_" + case]["rejected"])
        for case in ("wrong_identity", "before_return"):
            self.assertTrue(observed["charge_" + case]["rejected"])
        self.assertEqual(observed["charge_partial_collection"], observed["charge_fully_collected"])
        self.assertEqual(1, observed["charge_partial_collection"]["no_collection_events"])
        for case in ("complete", "identical_repeat"):
            self.assertEqual({"customer": "001", "count": 2, "amount": "120"}, observed["dynamic_returns_" + case]["values"])
        self.assertEqual(2, observed["dynamic_returns_conflicting_event"]["issues"])
        self.assertIsNone(observed["dynamic_returns_branch_separation"]["values"]["customer"])
        self.assertTrue(observed["returned_payment_missing_bank_is_unconfirmed"]["reasons_unconfirmed"])
        self.assertTrue(observed["narrated_returns_bad_control"]["rejected"])
        for case in ("missing", "duplicate"):
            self.assertTrue(observed["statutory_months_" + case]["rejected"])
        self.assertEqual(["2026-02-01"], observed["statutory_months_partial_edges"]["months"])
        for kind, liability in (("epf", "210"), ("esic", "40")):
            self.assertEqual(liability, observed[f"statutory_{kind}_paid"]["values"]["payable"])
            for case in ("missing", "later"):
                result = observed[f"statutory_{kind}_{case}"]
                self.assertEqual(liability, result["values"]["payable"])
                self.assertEqual(["paid", "difference", "paid_on", "delay"], result["unwritten_roles"])
            self.assertTrue(observed[f"statutory_{kind}_contradictory"]["rejected"])
        self.assertEqual({"books": "100", "return_one": "98", "return_two": "99", "difference_one": "2",
                          "difference_two": "1", "return_difference": "-1"}, observed["statutory_gst_paid"]["values"])

    @unittest.skipUnless(os.environ.get("GETITTAXED_REVIEWED_LEGACY_SOURCE"), "Authorized private source was not configured")
    def test_reviewed_original_probe_reproduces_without_importing_private_application(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            spec = importlib.util.spec_from_file_location("reviewed_credit_probe", ROOT / "scripts/characterize_legacy_credit_payments.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertEqual(self.receipt, module.characterize(os.environ["GETITTAXED_REVIEWED_LEGACY_SOURCE"]))
        finally:
            sys.path.pop(0)


class CurrentCreditPaymentRecipes(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="portable-credit-payments-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "SOURCE"
        self.source.mkdir()
        self.template_path = self.root / "moved-current-template.xlsx"
        self.counter = 0

    def tables(self, tables):
        book = Workbook()
        book.remove(book.active)
        for number, (name, rows) in enumerate(tables.items()):
            sheet = book.create_sheet(name)
            for row in rows:
                sheet.append(row)
            sheet.add_table(Table(displayName=f"CurrentPopulation{number}", ref=sheet.dimensions))
        book.save(self.source / "renamed-current-export.xlsx")
        book.close()

    def compile(self, caption, headings):
        self.counter += 1
        book = Workbook()
        sheet = book.active
        sheet.title = "Moved review"
        sheet["A1"] = caption + " starting at D7"
        for column, heading in enumerate(headings, 4):
            sheet.cell(6, column, heading)
        sheet["B3"] = "Retain current template annotation"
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
        verdict = verify_task(task, result, context)
        self.assertTrue(verdict["passed"], verdict)
        return result

    def test_dated_invoice_age_uses_positive_invoice_population_and_strict_boundary(self):
        self.tables({"Invoices": [["Account", "Document", "Issued", "Gross", "Open amount", "Term days"],
            ["001", "S/older", "2026-02-10", 100, 80, 30],
            ["001", "C/credit", "2026-03-03", -10, -10, 30],
            ["002", "S/boundary", "2026-03-01", 40, 40, 30]]})
        headings = ["Account", "Document", "Age days", "Open amount", "Term days"]
        caption = ('List Account, Document, Age days, Open amount, Term days from Invoices; '
                   'Calculate Age days = DAYS("2026-03-31",[Issued]); where Gross > 0; where Age days > 30')
        result = self.checked(self.compile(caption, headings))
        self.assertEqual([["001", "S/older", "49", "80", "30"]], result["value"])
        self.assertEqual(49, json.loads(RECEIPT.read_text())["observations"]["age_signed_credits_and_strict_boundary"]["values"]["age"])
        result = self.checked(self.compile(caption.replace("Age days > 30", "Age days >= 30"), headings))
        self.assertEqual(["001", "002"], [row[0] for row in result["value"]])

    def test_missing_dated_term_preserves_invoice_amount_without_guessing_zero_days(self):
        self.tables({"Dated balances": [["Account", "Invoice", "Outstanding", "Credit days"], ["001", "S/older", 80, None]]})
        result = self.checked(self.compile("List Account, Invoice, Outstanding, Credit days from Dated balances",
                                          ["Account", "Invoice", "Outstanding", "Credit days"]), "partial")
        self.assertEqual(["001", "S/older", "80"], result["value"][0][:3])
        self.assertEqual(["G7"], [cell["cell"] for cell in result["unresolved_cells"]])
        self.assertNotIn("G7", {write["cell"] for write in result["writes"]})

    def test_credit_limit_uses_closing_balance_without_sales_and_current_threshold(self):
        self.tables({"Current limits": [["Account", "Limit", "Closing"], ["001", 100, 150], ["002", 100, 125]]})
        caption = ("List Account, Limit, Closing, Excess from Current limits; Calculate Excess = ([Closing]-[Limit])/[Limit]; "
                   "Excess is a fraction; where Closing > 0; where Excess > 25%")
        headings = ["Account", "Limit", "Closing", "Excess"]
        self.assertEqual([["001", "100", "150", "0.5"]], self.checked(self.compile(caption, headings))["value"])
        self.assertEqual(2, len(self.checked(self.compile(caption.replace("> 25%", ">= 25%"), headings))["value"]))
        self.tables({"Current limits": [["Account", "Limit", "Closing"], ["001", 0, 150]]})
        task, context, _, _ = self.compile(caption, headings)
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_admitted_history_requires_exact_matching_decision_before_aging(self):
        tables = {"Current bills": [["Bill", "Account", "Issued"], ["S/current", "001", "2026-02-01"]],
            "Attested decisions": [["Decision bill", "Decision account", "Prior day", "Term days", "Before balance", "Policy", "Waiver active"],
                                   ["S/current", "001", "2025-12-01", 30, 10, "BLOCK", "No"]]}
        self.tables(tables)
        caption = ('List Account, Term days, Prior age, Before balance from Current bills; '
            'left join Attested decisions on Bill = Decision bill and Account = Decision account as exact one to one; '
            'Calculate Prior age = DAYS([Issued],[Prior day]); where [Prior age] > [Term days]; '
            "where Policy = 'BLOCK'; where Waiver active = 'No'")
        headings = ["Account", "Term days", "Prior age", "Before balance"]
        self.assertEqual([["001", "30", "62", "10"]], self.checked(self.compile(caption, headings))["value"])
        tables["Attested decisions"][1][1] = "1"
        self.tables(tables)
        task, context, _, _ = self.compile(caption, headings)
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_return_groups_keep_branch_identity_and_require_current_reason(self):
        self.tables({"Returns": [["Branch", "Account", "Event", "Return amount", "Reason"],
            ["North", "001", "R/1", 80, "Insufficient"], ["North", "001", "R/2", 40, "Insufficient"],
            ["South", "001", "R/3", 20, "Insufficient"], ["North", "001", "R/4", 90, "Signature"]]})
        caption = ("List Branch, Account, Frequency, Returned from Returns; group by Branch, Account; "
            "Calculate Frequency = COUNT(Event); Calculate Returned = SUM(Return amount); "
            "where Reason = 'Insufficient'; having Frequency > 1")
        result = self.checked(self.compile(caption, ["Branch", "Account", "Frequency", "Returned"]))
        self.assertEqual([["North", "001", "2", "120"]], result["value"])

    def test_charge_receipt_exact_identity_and_current_date_cutoff(self):
        tables = {"Return events": [["Voucher", "Customer", "Returned", "Fee"], ["R/17", "001", "2026-02-03", 5]],
            "Receipts": [["Receipt voucher", "Receipt customer", "Paid on", "Collected"],
                         ["R/17", "001", "2026-02-05", 2], ["R/17", "001", "2026-04-01", 3]]}
        self.tables(tables)
        caption = ("List Customer, Collected from Return events; "
            "left join Receipts on Voucher = Receipt voucher and Customer = Receipt customer as exact one to many; "
            "where [Paid on] on or after [Returned]; where Paid on on or before 2026-03-31")
        self.assertEqual([["001", "2"]], self.checked(self.compile(caption, ["Customer", "Collected"]))["value"])
        tables["Receipts"][1][1] = "1"
        tables["Receipts"][2][1] = "1"
        self.tables(tables)
        task, context, _, _ = self.compile(caption, ["Customer", "Collected"])
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def statutory(self, *, changed_rates=False):
        self.tables({"Current payroll": [["Month", "Wage base", "Assessed due", "Paid", "Paid on"],
            ["2026-02", 1000, 40 if not changed_rates else 50, 40 if not changed_rates else 50, "2026-04-01"],
            ["2026-03", 1000, 40 if not changed_rates else 50, 40 if not changed_rates else 50, "2026-03-20"]]})
        employer, employee = ("4", "1") if changed_rates else ("3.25", "0.75")
        paid = 'IF(DAYS("2026-03-31",[Paid on])>=0,[Paid],NA())'
        difference = 'IF(DAYS("2026-03-31",[Paid on])>=0,[Assessed due]-[Paid],NA())'
        caption = (f"List Month, Base wages, Employer share, Employee share, Recorded due, Eligible paid, Difference from Current payroll; "
            f"Calculate Base wages as decimal = [Wage base]; Calculate Recorded due as decimal = [Assessed due]; "
            f"Calculate Employer share = [Wage base]*{employer}/100; Calculate Employee share = [Wage base]*{employee}/100; "
            f"Calculate Eligible paid = {paid}; Calculate Difference = {difference}")
        return self.compile(caption, ["Month", "Base wages", "Employer share", "Employee share", "Recorded due", "Eligible paid", "Difference"])

    def test_explicit_current_rates_and_cutoff_preserve_liability_but_not_future_payment(self):
        fixture = self.statutory()
        result = self.checked(fixture, "partial")
        self.assertTrue(valid_partial_result(result))
        self.assertFalse(valid_result(result))
        self.assertEqual(["2026-02", "1000", "32.5", "7.5", "40"], result["value"][0][:5])
        self.assertEqual(["2026-03", "1000", "32.5", "7.5", "40", "40", "0"], result["value"][1])
        self.assertEqual({"I7", "J7"}, {cell["cell"] for cell in result["unresolved_cells"]})
        changed = copy.deepcopy(result)
        changed["unresolved_cells"][0]["required_fields"] = ["Base wages"]
        self.assertFalse(verify_task(fixture[0], changed, fixture[1])["passed"])
        changed = copy.deepcopy(result)
        changed["value"][0][-2] = "0"
        self.assertFalse(verify_task(fixture[0], changed, fixture[1])["passed"])
        changed_rate = self.checked(self.statutory(changed_rates=True), "partial")
        self.assertEqual(["40", "10", "50"], changed_rate["value"][0][2:5])

    def test_saved_payment_report_is_partial_with_known_liability_and_cleared_unknown(self):
        task, context, plan, template = self.statutory()
        app = Application(self.root / "application-data")
        self.addCleanup(app.shutdown)
        outcome = run_tasks(app.ledger, "credit-payment-synthetic", plan, context, execute_task=execute_task, verify_task=verify_task)
        self.assertEqual("partial", outcome["status"], outcome)
        self.assertEqual({}, outcome["results"])
        self.assertEqual(1, len(outcome["partial_results"]))
        entries, writes, issues, summary = final_accountability(plan, template, outcome)
        self.assertGreater(summary["verified_cells"], 0)
        self.assertGreater(summary["unresolved_cells"], 0)
        destination = self.root / "Current-payments-PARTIAL.xlsx"
        annotations = [{"sheet": entry["sheet"], "cell": entry["cell"], "text": entry["status"].upper() + ": " + entry.get("reason", "Checked")}
                       for entry in entries if entry["status"] in {"verified", "unresolved"}]
        app._publish_workbook("credit-payment-synthetic", "", str(self.template_path), destination, writes, annotations, 4)
        verify_saved_report(self.template_path, destination, writes, annotations)
        book = load_workbook(destination, data_only=True)
        self.addCleanup(book.close)
        sheet = book["Moved review"]
        self.assertEqual((1000, 32.5, 7.5, 40, None, None), tuple(sheet[f"{column}7"].value for column in "EFGHIJ"))
        self.assertEqual((40, 0), (sheet["I8"].value, sheet["J8"].value))
        self.assertEqual("Retain current template annotation", sheet["B3"].value)
        self.assertTrue(sheet["I7"].comment.text.startswith("UNRESOLVED"))
        self.assertFalse(any(row["kind"] == "evidence.verified" for row in app.ledger.events("credit-payment-synthetic")))

    def test_explicit_required_months_expose_absence_and_reject_duplicate_months(self):
        tables = {"Required months": [["Expected month"], ["2026-01"], ["2026-02"], ["2026-03"]],
                  "Monthly liabilities": [["Reported month", "Liability"], ["2026-01", 10], ["2026-02", 20], ["2026-03", 30]]}
        caption = ("List Expected month, Liability from Required months; "
                   "left join Monthly liabilities on Expected month = Reported month as text one to one")
        headings = ["Expected month", "Liability"]
        self.tables(tables)
        self.assertEqual([["2026-01", "10"], ["2026-02", "20"], ["2026-03", "30"]], self.checked(self.compile(caption, headings))["value"])
        del tables["Monthly liabilities"][2]
        self.tables(tables)
        result = self.checked(self.compile(caption, headings), "partial")
        self.assertEqual([["2026-01", "10"], ["2026-03", "30"]], [result["value"][0], result["value"][2]])
        self.assertEqual("2026-02", result["value"][1][0])
        self.assertEqual(["E8"], [cell["cell"] for cell in result["unresolved_cells"]])
        tables["Monthly liabilities"].append(["2026-01", 10])
        self.tables(tables)
        task, context, _, _ = self.compile(caption, headings)
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_current_component_reconciliation_failure_cannot_pass_selection(self):
        tables = {"Current contributions": [["Month", "Wages", "Assessed"], ["2026-02", 1000, 40]]}
        caption = ('List Month, Assessed from Current contributions; '
            'Calculate Reconciled = IF(ABS([Assessed]-([Wages]*3.25/100+[Wages]*0.75/100))<=0.01,[Assessed],NA()); '
            'where Reconciled > 0')
        self.tables(tables)
        self.assertEqual([["2026-02", "40"]], self.checked(self.compile(caption, ["Month", "Assessed"]))["value"])
        tables["Current contributions"][1][2] = 41
        self.tables(tables)
        task, context, _, _ = self.compile(caption, ["Month", "Assessed"])
        result = execute_task(task, context)
        self.assertEqual(("unresolved", []), (result["status"], result["writes"]))

    def test_pairwise_return_reconciliation_uses_current_fields(self):
        self.tables({"Current reconciliations": [["Period", "Books", "Filed first", "Filed second"], ["2026-02", 100, 98, 99]]})
        caption = ("List Period, Books, Filed first, Filed second, Books less first, Books less second, First less second from Current reconciliations; "
            "Calculate Books less first = [Books]-[Filed first]; Calculate Books less second = [Books]-[Filed second]; "
            "Calculate First less second = [Filed first]-[Filed second]")
        result = self.checked(self.compile(caption, ["Period", "Books", "Filed first", "Filed second", "Books less first", "Books less second", "First less second"]))
        self.assertEqual([["2026-02", "100", "98", "99", "2", "1", "-1"]], result["value"])


if __name__ == "__main__":
    unittest.main()
