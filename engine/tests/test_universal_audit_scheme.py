"""Synthetic source rows test exact repeats and quantity threshold accounting."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from getittaxed import execution, service, sources, workbooks
from getittaxed.deterministic import DeterministicPlanner
from openpyxl import Workbook, load_workbook


class SchemeReports(unittest.TestCase):
    def test_difference_value_comparison_never_overwrites_or_approves_the_amount(self):
        from getittaxed.scheme_reports import compare_difference_values
        rows = [{"values": dict(rate=rate, difference=units, difference_value=amount)}
                for rate, units, amount in (("4.25", "-2", "-8.50"), ("1.10", "3", "3.00"),
                                           ("5.00", "1", ""), ("2E-50", "1", "1E-50"))]
        original = copy.deepcopy(rows)
        summary = compare_difference_values(rows, False)
        self.assertEqual(compare_difference_values(rows, True), summary)
        self.assertEqual((summary["compared"], summary["unavailable"], summary["unequal"]), (3, 1, 2))
        self.assertEqual(summary["largest_gap"], "0.3")
        self.assertEqual(summary["largest_gap_listing_position"], 2)
        self.assertFalse(summary["accounting_rule_confirmed"])
        self.assertIsNone(compare_difference_values([], True)["largest_gap"])
        self.assertEqual(rows, original)

    def test_quantity_boundary_duplicate_and_source_row_identity(self):
        from getittaxed.scheme_reports import reconcile_quantities
        from getittaxed.relation_schema import RelationError
        rows = [{"values": {"sold": value}, "refs": [["source", i]], "evidence": {}}
                for i, value in enumerate(("9.99", "10.0", "10.01", "10.01"))]
        predicate = {"field": "sold", "op": "ge", "value": "10", "value_type": "decimal"}
        for verify in (True, False):
            proof = reconcile_quantities(rows, rows[1:], predicate, verify)
            self.assertEqual((proof["listed"], proof["equal"], proof["below"]), (3, 1, 1))
            for bad in (rows[2:], rows, [rows[1], rows[2], rows[2]], rows[1:] + rows[2:]):
                with self.assertRaises(RelationError):
                    reconcile_quantities(rows, bad, predicate, verify)
            empty = reconcile_quantities(rows, [], {**predicate, "value": "12"}, verify)
            self.assertEqual((empty["lowest_listed"], empty["highest_listed"]), (None, None))

    def test_source_rows_and_exact_repeats_are_not_a_narrative_accounting_total(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            columns = [
                "Date",
                "Item code",
                "Item",
                "Pack",
                "Bill no",
                "Party Name",
                "Batch",
                "Qty",
                "Free",
                "Sale rate",
                "Actual scheme",
                "Actual Diff.SCM",
                "Diff Amount",
            ]

            def save(path, rows):
                book = Workbook()
                for row in rows:
                    book.active.append(row)
                book.save(path)
                book.close()

            template = root / "plan.xlsx"
            save(
                template,
                [
                    ["Company: Wave"],
                    ["Period: Q1 2126"],
                    ["Repeated source rows", "Remove exact repeats"],
                    ["Total value of invalid scheme products issued as scheme"],
                    ["Sale quantity above 30 units shown below"],
                    columns,
                ],
            )
            for i in [1, 2]:
                save(
                    source / f"source{i}.xlsx",
                    [
                        ["Wave"],
                        ["Branch: Harbor"],
                        ["Invalid scheme issued"],
                        ["Date : 01-Jan-26 To : 31-Mar-26"],
                        [],
                        columns,
                        ["2126-02-01", "C", "Alpha", "box", "001", "Name", "B", 31, 3, 7, "5+1", 1, 7],
                        ["2126-02-02", "C", "Alpha", "box", str(i), "Name", "B", 30, 3, 7, "5+1", 1, 7],
                    ],
                )
            snapshot = workbooks.inspect_template(template)
            inv = sources.index_sources(source, root / "cache")
            plan = DeterministicPlanner(root / "run").build(snapshot, inv)
            (task,) = plan["tasks"]
            self.assertEqual("table", task["kind"], task["operation"].get("reason"))
            self.assertTrue(any("accounting total" in issue["reason"] for issue in plan["issues"]))
            ctx = {
                "template_path": str(template),
                "inventory": inv,
                "upstream": {},
                "cell_input_policy": execution.build_cell_input_policy(plan, snapshot),
            }
            ctx["scope"] = service.discover_scopes(plan, inv, context=ctx)[0]
            result = execution.execute_task(task, ctx)
            self.assertEqual("computed", result["status"], result.get("reason"))
            self.assertEqual(13, len(result["writes"]))
            self.assertTrue(execution.verify_task(task, result, ctx)["passed"])
            proof = result["evidence"]["quantity_reconciliation"]
            self.assertEqual([proof[k] for k in ("observed_rows", "below", "equal", "above", "listed")],
                             [3, 0, 2, 1, 1])
            self.assertEqual(proof["lowest_listed"], "31")
            self.assertEqual(proof["difference_value_review"]["compared"], 1)
            self.assertEqual(proof["difference_value_review"]["unequal"], 0)
            proof["lowest_listed"] = "33"
            self.assertFalse(execution.verify_task(task, result, ctx)["passed"])
            old = copy.deepcopy(task)
            old["operation"].pop("quantity_reconciliation")
            prior = execution.execute_task(old, ctx)
            self.assertNotIn("quantity_reconciliation", prior["evidence"])
            self.assertTrue(execution.verify_task(old, prior, ctx)["passed"])
            task["operation"]["filters"][0]["op"] = "ge"
            self.assertEqual("ungrounded_requirement", execution.execute_task(task, ctx)["category"])

            book = load_workbook(template)
            book.active["M7"].number_format = "0.00"
            book.save(template)
            book.close()
            for path in source.glob("*.xlsx"):
                book = load_workbook(path)
                book.active["M7"] = "7.000000000000001"
                book.save(path)
                book.close()
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "getittaxed",
                    "run",
                    "--mode",
                    "deterministic",
                    "--data-dir",
                    str(root / "state"),
                    "--source",
                    str(source),
                    "--template",
                    str(template),
                    "--output",
                    str(root / "output"),
                ],
                capture_output=True,
                timeout=60,
            )
            run = json.loads(next((root / "state").glob("runs/*/run.json")).read_text())
            self.assertEqual("partial", run["status"])
            self.assertTrue(any("significant" in i.get("reason", "") for i in run["issues"]), run["issues"][:4])
            saved = load_workbook(run["reports"][0], data_only=True)
            self.assertEqual("001", saved.active["E7"].value)
            self.assertIsNone(saved.active["M7"].value)
            self.assertEqual(12, run["summary"]["verified_cells"])
            saved.close()
