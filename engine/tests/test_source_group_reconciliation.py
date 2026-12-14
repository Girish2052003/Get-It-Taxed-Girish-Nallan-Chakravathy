"""Synthetic known-answer reconciliation without multiplying parent transactions."""
import copy
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table
from engine.tests.verified_output_case import VerifiedOutputCase
from getittaxed import execution
from getittaxed.relation_schema import relation_specs


class SourceGroupReconciliation(VerifiedOutputCase):
    def tables(self, populations):
        book = Workbook()
        book.remove(book.active)
        try:
            for index, (name, rows) in enumerate(populations.items()):
                sheet = book.create_sheet(name)
                for row in rows:
                    sheet.append(row)
                sheet.add_table(Table(displayName=f"Population{index}", ref=sheet.dimensions))
            book.save(self.source / "current-export.xlsx")
        finally:
            book.close()

    def report(self, caption, headings, expected):
        self.book.active["A1"] = caption + " starting at B7"
        for col, heading in enumerate(headings, 2):
            self.book.active.cell(6, col, heading)
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            rows = list(saved.active.iter_rows(min_row=7, min_col=2, max_col=len(headings)+1, values_only=True))
            self.assertCountEqual(expected, rows)
        finally:
            saved.close()

    def test_partial_and_complete_claims_reconcile_by_return_and_branch(self):
        self.tables({
            "Claims": [["Branch", "Claim", "Claimed"], ["North", "R01", 100], ["South", "R01", 40], ["North", "R02", 25]],
            "Credits": [["Credit branch", "Credit claim", "Credit ID", "Applied", "Posted"],
                        ["North", "R01", "C001", 30, "2026-03-01"],
                        ["North", "R01", "C002", 20, "2026-03-02"],
                        ["North", "R01", "C003", 20, "2026-03-02"],
                        ["North", "R01", "C004", 10, "2026-04-01"],
                        ["South", "R01", "C005", 40, "2026-03-03"],
                        ["North", "R02", "C006", 0, "2026-03-04"]]
        })
        headings = ["Branch", "Claim", "Claimed", "Credited", "Pending", "Credit count"]
        caption = ("List Branch, Claim, Claimed, Credited, Pending, Credit count from Claims; "
                   "left join Credits on Claim = Credit claim and Branch = Credit branch as exact one to one; "
                   "summarize source Credits by [Credit branch], [Credit claim]: [Credited] = SUM([Applied]), [Credit count] = COUNT(*); "
                   "where for Credits: Posted on or before 2026-03-31; Calculate Pending = [Claimed]-[Credited]")
        self.report(caption, headings, [("North", "R01", "100", 70, 30, 3), ("South", "R01", "40", 40, 0, 1),
                                       ("North", "R02", "25", 0, 25, 1)])
        task, = self.plan["tasks"]
        group, = [node for node in relation_specs(task["operation"]["relation"]) if node["type"] == "group"]
        self.assertEqual(["Credit branch", "Credit claim"], group["group_by"])
        # A numerically consistent but semantically different aggregation
        # cannot pass the current declared pre-join contract.
        changed = copy.deepcopy(task)
        stage, = [node for node in relation_specs(changed["operation"]["relation"]) if node["type"] == "group"]
        stage["measures"][0]["aggregate"] = "max"
        rejected = execution.execute_task(changed, self.context)
        self.assertEqual(("unresolved", "ungrounded_requirement", []),
                         (rejected["status"], rejected["category"], rejected["writes"]))
        for alteration in ("cutoff", "omit_filter", "deduplicate", "join_mode", "join_cardinality", "join_key"):
            with self.subTest(alteration=alteration):
                changed = copy.deepcopy(task)
                nodes = list(relation_specs(changed["operation"]["relation"]))
                selected = next(node for node in nodes if node.get("type") == "project" and node.get("filters"))
                join = next(node for node in nodes if node.get("type") == "join")
                if alteration == "cutoff":
                    selected["filters"][0]["op"] = "lt"
                elif alteration == "omit_filter":
                    selected["filters"] = []
                elif alteration == "deduplicate":
                    selected["deduplicate_by"] = ["Applied"]
                elif alteration == "join_mode":
                    join["how"] = "inner"
                elif alteration == "join_cardinality":
                    join["cardinality"] = "many_to_one"
                else:
                    join["on"][0]["type"] = "text"
                denied = execution.execute_task(changed, self.context)
                self.assertEqual(("unresolved", "ungrounded_requirement", []),
                                 (denied["status"], denied["category"], denied["writes"]))
        self.report(caption.replace("2026-03-31", "2026-04-01"), headings,
                    [("North", "R01", "100", 80, 20, 4), ("South", "R01", "40", 40, 0, 1),
                     ("North", "R02", "25", 0, 25, 1)])

    def test_two_independently_reduced_child_populations_do_not_cross_multiply(self):
        self.tables({
            "Bills": [["Bill", "Customer", "Face"], ["I001", "001", 100], ["I002", "002", 50]],
            "Payments": [["Payment bill", "Payment amount"], ["I001", 15], ["I001", 25], ["I002", 50]],
            "Credits": [["Credit bill", "Credit amount"], ["I001", 5], ["I001", 10], ["I002", 0]]
        })
        headings = ["Bill", "Customer", "Face", "Paid", "Adjusted", "Outstanding"]
        caption = ("List Bill, Customer, Face, Paid, Adjusted, Outstanding from Bills; "
                   "left join Payments on Bill = Payment bill as exact one to one; "
                   "left join Credits on Bill = Credit bill as exact one to one; "
                   "summarize source Payments by [Payment bill]: [Paid] = SUM([Payment amount]); "
                   "summarize source Credits by [Credit bill]: [Adjusted] = SUM([Credit amount]); "
                   "Calculate Outstanding = [Face]-[Paid]-[Adjusted]")
        self.report(caption, headings, [("I001", "001", "100", 40, 15, 45), ("I002", "002", "50", 50, 0, 0)])

    def test_absent_child_population_is_not_a_zero_credit(self):
        self.tables({
            "Claims": [["Claim", "Claimed"], ["R01", 100], ["R02", 70]],
            "Credits": [["Credit claim", "Applied"], ["R01", 30], ["R01", 20]]
        })
        headings = ["Claim", "Credited", "Pending"]
        self.book.active["A1"] = ("List Claim, Credited, Pending from Claims; "
                                 "left join Credits on Claim = Credit claim as exact one to one; "
                                 "summarize source Credits by [Credit claim]: [Credited] = SUM([Applied]); "
                                 "Calculate Pending = [Claimed]-[Credited] starting at B7")
        for col, heading in enumerate(headings, 2):
            self.book.active.cell(6, col, heading)
        task, = self.compile_plan()
        result = execution.execute_task(task, self.context)
        self.assertIn(result["status"], ("partial", "unresolved"), result)
        if result["status"] == "partial":
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
            self.assertNotIn("D8", {write["cell"] for write in result["writes"]})
            self.assertIn("D8", {item["cell"] for item in result["unresolved_cells"]})
        else:
            self.assertEqual([], result["writes"])
