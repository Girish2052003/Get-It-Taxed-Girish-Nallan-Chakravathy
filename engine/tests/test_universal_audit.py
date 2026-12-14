"""Contract regressions for dynamic scope, selection and independent saved reports.

All workbook data here is synthetic. The fixed seeds generate reproducible
populations, not fixtures selected from client evidence.
"""
import copy
from decimal import Decimal
import json
import os
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed import calendar_math as dates, execution, expressions, publication, sources, workbooks
from getittaxed.contracts import PlanError
from getittaxed.deterministic import DeterministicPlanner
from getittaxed.deterministic.language import parse_instruction, RuleError
from getittaxed.deterministic.source_binding import SourceBinder
from getittaxed.formula_functions import Area
from getittaxed.planning import normalize_scope
from getittaxed.requirements import evidence_index, task_satisfies_requirement


class ReportingCalendar(unittest.TestCase):
    def test_explicit_window_selects_the_correct_century_without_current_date(self):
        for anchor in (1900, 2000, 2100):
            for text in ("Apr'26 to Sep'26", "Apr-26 to Sep-26", "1-Apr’26 to 30-Sep-26"):
                with self.subTest(anchor=anchor, text=text):
                    value = dates.parse_period(text, window_start=anchor)
                    self.assertEqual((f"{anchor+26}-04-01", f"{anchor+26}-09-30"), (value["start"], value["end"]))
                    self.assertEqual("ambiguous", dates.parse_period(text)["status"])
        self.assertEqual("2100-02-28", dates.parse_period("Nov'99 to Feb'00", window_start=2060)["end"])
        self.assertEqual("invalid", dates.parse_period("Nov'99 to Feb'00", window_start=2000)["status"])

    def test_quarters_and_fiscal_periods_derive_actual_last_day(self):
        for text, first, last in (
            ("Q3 2126", "2126-07-01", "2126-09-30"),
            ("Period: Quarter 2 of 1926", "1926-04-01", "1926-06-30"),
            ("Calendar year 2000", "2000-01-01", "2000-12-31"),
            ("FY 2099-00 starting April", "2099-04-01", "2100-03-31"),
            ("Q4 FY 1999/2000 starting March", "1999-12-01", "2000-02-29"),
            ("Financial year starting 1 April 2026", "2026-04-01", "2027-03-31"),
            ("Q1 fiscal year starting December 2099", "2099-12-01", "2100-02-28"),
            ("FY 2028 starting 2 May 2028", "2028-05-02", "2029-05-01")):
            with self.subTest(text=text):
                actual = dates.parse_period(text)
                self.assertEqual((first, last), (actual["start"], actual["end"]), actual)
        for text in ("FY 2025-26", "Q5 2026", "Quarter 1 or Quarter 2 of 2026",
                     "FY 1999-01 starting May", "FY 2028 starting 31 February 2028"):
            self.assertNotEqual("resolved", dates.parse_period(text)["status"])
        for shift in (-1200, 1200):
            bound = {"base": "period_end", "months": shift}
            for verifier in (True, False):
                self.assertEqual(f"{2000+shift//12}-02-28",
                                 dates.resolve_date_bound(bound, {"period_end": "2000-02-29"}, independent=verifier))


class DynamicAudit(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.source = self.root / "read only evidence"
        self.source.mkdir()
        self.revision = 0

    def rows(self, rows, parts=1):
        for old in self.source.rglob("*.json"):
            old.unlink()
        for i in range(parts):
            path = self.source / f"move {i}" / f"slice {i}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(rows[i::parts]), encoding="utf-8")

    def build(self, caption, headings=(), settings=None, mastheads=()):
        self.revision += 1
        self.path = self.root / f"rev {self.revision}.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Signal observations"
        sheet["C4"] = caption + " in E13"
        for col, label in enumerate(headings, 5):
            sheet.cell(12, col, label)
        if settings:
            settings_sheet = book.create_sheet("Changed parameters")
            settings_sheet.sheet_state = "hidden"
            for address, value in settings.items():
                settings_sheet[address] = value
        for i, (company, period) in enumerate(mastheads):
            page = book.create_sheet(f"Summary {i}")
            page.cell(7+i, 4+i, company)
            page.cell(8+i, 4+i, "External Audit Report  " + period)
            for col, field in enumerate(("Company", "Item Code", "Quantity"), 2):
                page.cell(12+i, col, field)
        book.save(self.path)
        book.close()
        self.template = workbooks.inspect_template(self.path)
        inventory = sources.index_sources(self.source, self.root / "cache")
        self.assertFalse(inventory["errors"], inventory["errors"])
        self.plan = DeterministicPlanner(self.root / f"run{self.revision}").build(self.template, inventory)
        self.context = {"inventory": inventory, "scope": self.plan["scope"], "template_path": str(self.path),
                        "upstream": {}, "cell_input_policy": execution.build_cell_input_policy(self.plan, self.template)}
        self.task, = self.plan["tasks"]

    def checked(self):
        self.assertFalse(self.plan["issues"], self.plan["issues"])
        self.assertNotEqual("unresolved", self.task["kind"], self.task)
        result = execution.execute_task(self.task, self.context)
        self.assertEqual("computed", result["status"], result)
        check = execution.verify_task(self.task, result, self.context)
        self.assertTrue(check["passed"], check)
        report = self.root / f"report{self.revision}.xlsx"
        workbooks.write_report(self.path, report, result["writes"])
        publication.verify_saved_report(self.path, report, result["writes"], [])
        return result

    def test_century_mutation_rebinds_scoped_population_and_grounded_calendar(self):
        self.rows([{"Date": f"{year}-04-01", "Value": str(year), "Company": "Star", "Branch": "Transit"}
                   for year in (1926, 2026, 2126)] + [
                    {"Date": "2026-05-01", "Value": "10", "Company": "Starx", "Branch": "Transit"},
                    {"Date": "2026-05-01", "Value": "20", "Company": "Star", "Branch": "Transit 2"}])
        settings = {"F10": "Company: Star", "F11": "Branch: Transit", "G3": "Sample period", "H3": "Apr’26 to Jun’26"}
        self.build("Sum of Value", settings=settings)
        self.assertEqual("unresolved", self.task["kind"])
        for anchor in (1900, 2000, 2100):
            self.build("Compute sum of Value", settings={**settings, "H6": "Year window starts", "I6": anchor})
            scope = self.context["scope"]
            self.assertEqual(scope, normalize_scope(scope, evidence_index(self.template)))
            self.assertEqual(str(anchor+26), self.checked()["value"])
            tampered = copy.deepcopy(scope)
            tampered["metadata"]["period_refs"] = [ref for ref in scope["metadata"]["period_refs"] if ref["cell"] != "I6"]
            with self.assertRaises(PlanError):
                normalize_scope(tampered, evidence_index(self.template))

    def test_repeated_shifted_report_headers_resolve_optional_settings_but_cannot_override_conflicts(self):
        self.rows([{"Company": name, "Date": day, "Debt": value} for name, day, value in (
            ("Star", "1926-05-01", "30"), ("Stars", "1926-05-01", "84"), ("Star", "2026-05-01", "7"))])
        settings = {"F10": "Review parameters", "G10": "Value", "K10": "Guide",
                    "F11": "Company", "K11": "Company", "L11": "Enter a company in the value column.",
                    "F12": "Company aliases", "K12": "Period", "L12": "Enter any date such as Apr'27.",
                    "F13": "Sample period", "F14": "Sample start", "F15": "Sample end",
                    "F16": "Expected branches", "F17": "[End review parameters]"}
        entry = ("Star", "1926-04-01 to 1926-06-30")
        for edits in ({}, {"G11": "Star", "G13": "Q2 1926"}):
            self.build("Compute sum of Debt", settings={**settings, **edits}, mastheads=(entry, entry))
            scope = self.context["scope"]
            self.assertEqual(scope, normalize_scope(scope, evidence_index(self.template)))
            self.assertEqual("30", self.checked()["value"])
        for edits, second in (({}, ("Stars", entry[1])), ({}, ("Star", "1926-04-01 to 1926-05-31")),
                              ({"G11": "Stars"}, entry), ({"G14": "1926-04-02"}, entry)):
            self.build("Compute sum of Debt", settings={**settings, **edits}, mastheads=(entry, second))
            self.assertEqual("unresolved", self.task["kind"])
            self.assertIn("scope_ambiguous", {i["category"] for i in self.plan["issues"]})
        self.build("Sum of Debt", settings=settings, mastheads=(entry,))
        self.assertEqual("unresolved", self.task["kind"])

    def test_explicit_calendar_order_and_contradiction(self):
        self.rows([{"Date": d, "Amount": str(i+1)} for i, d in enumerate(("2025-02-01", "2025-01-02", "2025-01-03"))])
        for order, expected in (("DMY", "1"), ("MDY", "5")):
            self.build("Sum Amount", settings={"A1": "Period: 01/02/25 to 01/03/25", "C4": "Year window starts: 2000",
                                               "F3": "Period date order: " + order})
            self.assertEqual(self.context["scope"], normalize_scope(self.context["scope"], evidence_index(self.template)))
            self.assertEqual(expected, self.checked()["value"])
        self.build("Sum Amount", settings={"A1": "Period: 01/02/25 to 01/03/25", "C4": "Year window starts: 2000",
                                           "C6": "Year window starts: 1900", "F3": "Period date order: DMY"})
        self.assertEqual("unresolved", self.task["kind"])

    def test_verbs_and_comparator_mutations_cannot_turn_a_threshold_into_the_answer(self):
        self.rows([{"Value": "1.5", "Units": "12"}, {"Value": "2.5", "Units": "13"}, {"Value": "8", "Units": "14"}])
        for verb in ("Write", "Calculate", "Compute"):
            for operator, expected in ((">=", "10.5"), (">", "8"), ("<=", "4"), ("<", "1.5"), ("=", "2.5"),
                                       ("!=", "9.5"), ("<>", "9.5")):
                with self.subTest(verb=verb, operator=operator):
                    self.build(f"{verb} sum of Value where Units {operator} 13")
                    self.assertEqual("aggregate", self.task["kind"], self.task)
                    self.assertEqual(expected, self.checked()["value"])
                    if operator == ">=":
                        changed = copy.deepcopy(self.task)
                        changed["operation"]["filters"][0]["op"] = "gt"
                        self.assertFalse(task_satisfies_requirement(changed, self.plan["requirement_manifest"]["requirements"][0]))

    def test_boolean_not_binds_tighter_than_and_or(self):
        self.rows([{"Code": code, "Held": str(held), "Ready": str(ready), "Override": str(override)}
                   for code, held, ready, override in (("A",0,1,0), ("B",0,0,0), ("C",1,1,0), ("D",1,0,1))])
        self.build("List Code where not Held = 1 and Ready = 1 or Override = 1", ["Code"])
        self.assertEqual([["A"], ["D"]], self.checked()["value"])
        self.build("List Code where not (Held = 1 and Ready = 1) or Override = 1", ["Code"])
        self.assertEqual([["A"], ["B"], ["D"]], self.checked()["value"])

    def test_seeded_group_count_threshold_flips_only_newly_ineligible_groups(self):
        seed = 8913
        records = [{"Station": label, "Ticket": f"{i:04d}"} for label, count in
                   (("A", 25), ("B", 26), ("C", 50), ("D", 51), ("E", 1137)) for i in range(count)]
        for parts in (1, 3):
            random.Random(seed+parts).shuffle(records)
            self.rows(records, parts)
            for threshold in (25, 50):
                self.build("List Station, Visits; group by Station; Calculate Visits = Count(rows); "
                           f"having Visits > {threshold}; sort by Station ascending", ["Station", "Visits"])
                expected = [["D", "51"], ["E", "1137"]]
                if threshold == 25:
                    expected = [["B", "26"], ["C", "50"]] + expected
                result = self.checked()
                self.assertEqual(expected, result["value"])
                self.assertEqual(len(records), result["evidence"]["stages"][0]["selected_count"])
                saved = load_workbook(self.root / f"report{self.revision}.xlsx", data_only=True)
                self.assertEqual(expected, [[saved.active[f"E{i}"].value, str(saved.active[f"F{i}"].value)]
                                            for i in range(13, 13 + len(expected))])
                saved.close()

    def test_ranked_outputs_tie_rules_order_and_cutoff_are_bound_to_actual_text(self):
        self.rows([{"Item": label, "Weight": score} for label, score in (("A","2"),("B","30"),("C","2.0"),("D","-1"))])
        for direction, policy, expected in (("top","including",["B","A","C"]), ("top","excluding",["B","A"]),
                                            ("bottom","including",["D","A","C"]), ("bottom","excluding",["D","A"])):
            self.build(f"List Item, Weight; {direction} 2 by Weight {policy} ties", ["Item", "Weight"])
            result = self.checked()
            self.assertEqual(expected, [row[0] for row in result["value"]])
            self.assertEqual(4-len(expected), result["evidence"]["ranking"]["excluded"])
            for edit in ("remove", "limit", "direction", "ties"):
                bad = copy.deepcopy(self.task)
                op = bad["operation"]
                if edit == "remove":
                    del op["ranking"]
                elif edit == "limit":
                    op["ranking"]["count"] = 1
                elif edit == "direction":
                    op["order_by"][0]["direction"] = "desc" if direction == "bottom" else "asc"
                else:
                    op["ranking"]["include_ties"] = policy != "including"
                self.assertEqual("ungrounded_requirement", execution.execute_task(bad, self.context)["category"])

    def test_exact_repeats_reconcile_complete_rows_before_projecting_amounts(self):
        self.rows([{"Ticket": code, "Amount": "12.5"} for code in ("007", "007", "7", "008", "007")], parts=2)
        settings = {"F10": "Repeated source rows"}
        for value, expected in (("Remove exact repeats","37.5"), ("Keep all","62.5")):
            self.build("Sum of Amount", settings={**settings, "G10": value})
            result = self.checked()
            self.assertEqual(expected, result["value"])
            decisions = [d for table in result["evidence"]["source_repeats"] for d in table["decisions"]]
            self.assertEqual(2, len(decisions))
            self.assertEqual(decisions[0]["first"], decisions[1]["first"])
            changed = copy.deepcopy(result)
            changed["evidence"]["source_repeats"][0]["decisions"][0]["first"] = ["bogus",1]
            self.assertFalse(execution.verify_task(self.task, changed, self.context)["passed"])
            self.context["scope"]["metadata"]["source_row_policy"] = "review"
            self.assertEqual("ungrounded_requirement", execution.execute_task(self.task, self.context)["category"])
        self.build("Sum of Amount", settings={"J14":"Source duplicate policy: Review"})
        self.assertEqual("ambiguous", execution.execute_task(self.task, self.context)["category"])
        self.build("Sum of Amount")
        self.assertEqual("62.5", self.checked()["value"])

    def test_scalar_and_grouped_median_use_exact_unrounded_middle_pair(self):
        self.rows([{"Site": code, "Debt": value} for code, value in
                   (("A", "1.01"), ("A", "2.02"), ("B", "-8"), ("B", "0"), ("B", "4"))])
        self.build("Calculate median of Debt")
        self.assertEqual("1.01", self.checked()["value"])
        self.build("List Site, Center; group by Site; Calculate Center = MEDIAN(Debt); sort by Site ascending", ["Site","Center"])
        self.assertEqual([["A","1.515"],["B","0"]], self.checked()["value"])
        for title in ("Count distinct Site", "Count of Site"):
            self.build(title + " where Debt > 1000")
            self.assertEqual("0", self.checked()["value"])

    def test_current_mappings_cannot_be_overridden_by_memory_or_sibling_clauses(self):
        guidance = {"enabled": True, "hints": [{"trust": "user_approved", "labels": [
            {"mapping_kind": "field", "logical": "Funds", "physical": "Old"}]}]}
        binder = SourceBinder({}, {}, guidance=guidance)
        with self.assertRaises(RuleError):
            binder.bind_field("Funds", {"id": "test", "columns": ["Old"]}, {"Funds": "New"})
        for instruction in ("Sum Value; date field: Due; date field: Invoice",
                            "Sum Value; deduplicate by A; deduplicate by B",
                            "Sum Value; alias Cost = New; alias Cost = Old",
                            "Value: 25; where Code > 1", "Value: 1; Lookup Amount",
                            "Sum Value; round to 2 places down; round to 2 places half up"):
            with self.subTest(instruction=instruction), self.assertRaises(RuleError):
                parse_instruction(instruction)

    def test_effective_dated_join_binds_event_day_and_preserves_unmatched_evidence(self):
        instruction = ("List Event, Price from Events; inner join Tariffs on Zone = Band as exact many to one "
                       "as of [Date] valid from [Start] {} [Finish]")
        settings = {"F10": "Company: Star", "F11": "Period: Q1 2126"}

        def arrange(end="2126-02-28"):
            book = Workbook()
            book.remove(book.active)
            for title, rows in (
                ("Events", [["Company", "Zone", "Date", "Event"], ["Star", "A", "2126-03-01", "later"],
                            ["Star", "A", "2126-02-28", "earlier"], ["Star", "A", "2125-12-31", "outside"],
                            ["Star", "B", "2126-03-01", "other"]]),
                ("Tariffs", [["Company", "Band", "Start", "Finish", "Price"],
                             ["Star", "A", "2126-03-01", "9999-12-31", 3],
                             ["Star", "A", "1926-01-01", end, 2],
                             ["Else", "A", "2126-01-01", "2126-03-20", 10],
                             ["Star", "U", "2126-01-01", "2126-03-20", 7]])):
                sheet = book.create_sheet(title)
                for row in rows:
                    sheet.append(row)
                sheet.add_table(Table(displayName=title+"Data", ref=sheet.dimensions))
            book.save(self.source / "evidence.xlsx")
            book.close()

        arrange()
        for boundary, expected, unmatched in (("through", [["later","3"], ["earlier","2"]], [2]),
                                               ("until", [["later","3"]], [1,2])):
            self.build(instruction.format(boundary), ["Event", "Price"], settings)
            result = self.checked()
            self.assertEqual(expected, result["value"])
            self.assertEqual(unmatched, result["evidence"]["joins"][0]["unmatched_left"])
            changed = copy.deepcopy(self.task)
            changed["operation"]["relation"]["as_of"]["inclusive"] = boundary != "through"
            self.assertEqual("ungrounded_requirement", execution.execute_task(changed, self.context)["category"])
        for end, category in (("2126-03-01", "contradictory"), ("1925-12-31", "contradictory"), ("2126-02-29", "ambiguous")):
            arrange(end)
            self.build(instruction.format("through"), ["Event", "Price"], settings)
            self.assertEqual(category, execution.execute_task(self.task, self.context)["category"])

    def test_right_outer_join_preserves_right_input_order_and_unmatched_provenance(self):
        book = Workbook()
        book.remove(book.active)
        for title, rows in (("Fees",[["Code", "Fee"], ["001", 7], ["001", 9], ["008", 12]]),
                            ("Roster",[["Ticket", "Name"], ["002", "B"], ["001", "A"]])):
            sheet = book.create_sheet(title)
            for row in rows:
                sheet.append(row)
            sheet.add_table(Table(displayName=title+"Data", ref=sheet.dimensions))
        book.save(self.source / "new data.xlsx")
        book.close()
        self.build("List Ticket, Name from Fees; right join Roster on Code = Ticket as exact many to one", ["Ticket", "Name"])
        result = self.checked()
        self.assertEqual([["002", "B"], ["001", "A"], ["001", "A"]], result["value"])
        join = result["evidence"]["joins"][0]
        self.assertEqual(([2], [0], [[0,1],[1,1]]), (join["unmatched_left"], join["unmatched_right"], join["pairs"]))
        changed = copy.deepcopy(result)
        changed["evidence"]["joins"][0]["unmatched_right"] = []
        self.assertFalse(execution.verify_task(self.task, changed, self.context)["passed"])


class FinancialSchedules(unittest.TestCase):
    def test_amortization_and_declining_balance_have_exact_boundaries(self):
        examples = {"CUMPRINC(0.01,12,1000,1,12,0)": "-1000",
                    "CUMPRINC(0.01,12,1000,1,12,1)": "-1000",
                    "CUMIPMT(0.01,12,1000,1,1,0)": "-10",
                    "CUMIPMT(0.01,12,1000,1,1,1)": "0",
                    "ROUND(CUMIPMT(0.01,12,1000,1,6,0),4)": "-48.0138",
                    "ROUND(CUMIPMT(0.01,12,1000,1,6,1),4)": "-37.6374",
                    "ROUND(CUMPRINC(0.01,12,1000,3,7,1),4)": "-406.2301",
                    "DDB(1000,200,5,4)": "16", "DDB(1000,200,5,5)": "0",
                    "DDB(1000,200,1,1)": "800", "DDB(1000,200,5,1,1.5)": "300"}
        for evaluator in (expressions.evaluate, expressions.evaluate_independent):
            for formula, expected in examples.items():
                with self.subTest(formula=formula):
                    self.assertEqual(Decimal(expected), evaluator("="+formula, {}))
            for invalid in ("CUMIPMT(0,12,100,2,1,0)", "CUMPRINC(0.01,12,100,0,13,1)", "DDB(1000,10,10,11)"):
                with self.assertRaises(ValueError):
                    evaluator("="+invalid, {})

    @unittest.skipUnless(os.environ.get("GETITTAXED_NATIVE_CALC_ORACLE"), "Set the installed native calculation oracle")
    def test_amortization_and_depreciation_against_recalculated_native_workbook(self):
        formulas = [f"=ROUND({fn}(0.0075,120,17000,{start},{end},{timing}),6)"
                    for fn in ("CUMPRINC", "CUMIPMT") for timing in (0, 1)
                    for start, end in ((1,1),(1,12),(1,120),(12,13),(37,68),(88,120),(120,120))]
        formulas += [f"=ROUND(DDB(3700,287,8,{period},{factor}),6)"
                     for period in range(1,9) for factor in (1,1.5,2,4)]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            output = path / "recalculated"
            output.mkdir()
            book = Workbook()
            for formula in formulas:
                book.active.append([formula])
            source = path / "generated.xlsx"
            book.save(source)
            book.close()
            subprocess.run([os.environ["GETITTAXED_NATIVE_CALC_ORACLE"], "-env:UserInstallation="+(path/"profile").as_uri(),
                            "--headless", "--norestore", "--nodefault", "--nofirststartwizard", "--convert-to", "xlsx",
                            "--outdir", str(output), str(source)], capture_output=True, timeout=60, check=True)
            native = load_workbook(output/source.name, data_only=True)
            try:
                for i, formula in enumerate(formulas,1):
                    expected = Decimal(str(native.active.cell(i,1).value))
                    for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                        with self.subTest(formula=formula):
                            self.assertEqual(expected, evaluator(formula, {}))
            finally:
                native.close()


class NumericBandLookups(unittest.TestCase):
    def test_both_interpreters_reconstruct_match_bands_and_boundary_fallback(self):
        data = {"keys": Area((("1",), ("4",), ("10",))), "down": Area((("10",),("4",),("1",))),
                "costs": Area((("11",), ("44",), ("100",))), "table": Area((("1","11"),("4","44"),("10","100")))}
        for formula, expected in (("VLOOKUP(4.5,table,2,TRUE)", 44), ("VLOOKUP(1,table,2)", 11),
                                  ("MATCH(2,keys,1)", 1), ("MATCH(2,down,-1)", 2),
                                  ("XLOOKUP(7,keys,costs,-5,-1,2)", 44), ("XLOOKUP(7,keys,costs,-5,1,2)", 100),
                                  ("XLOOKUP(7,down,costs,-5,-1,-2)", 44), ("XLOOKUP(7,down,costs,-5,1,-2)", 11),
                                  ("XLOOKUP(7,keys,costs,-5,0,2)", -5), ("XLOOKUP(0,keys,costs,-5,-1,2)", -5),
                                  ("XLOOKUP(11,keys,costs,-5,1,2)", -5), ("XLOOKUP(3,down,costs,-5,-1)", 100),
                                  ("XLOOKUP(3,down,costs,-5,1)", 44)):
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(formula=formula):
                    self.assertEqual(Decimal(expected), evaluator("="+formula, data))
        for keys in (("1","7","2"), ("1","1","2"), ("2","1","0"), ("1","two","3")):
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.assertRaises(ValueError):
                    evaluator("=IFERROR(XLOOKUP(2,keys,costs,100,-1,2),0)",
                              {**data, "keys": Area(tuple((s,) for s in keys))})


if __name__ == "__main__":
    unittest.main()
