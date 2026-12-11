"""Calendar, checked worksheet functions, and on-disk evidence navigation."""
import calendar
import copy
from datetime import date
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from lxml import etree as ET
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, to_excel
from openpyxl.worksheet.datavalidation import DataValidation

from getittaxed import calendar_math as dates
from getittaxed import execution, expressions, workbooks
from getittaxed.formula_functions import Area, Scalar
from getittaxed.workbook_notes import evidence_target


class CalendarTests(unittest.TestCase):
    def test_explicit_and_inferred_periods_preserve_literal_evidence(self):
        for text, start, end in (
            ("Apr'26–Jun 2026", "2026-04-01", "2026-06-30"),
            ("1-Apr-2026 to 30-Sep-26", "2026-04-01", "2026-09-30"),
            ("January 2024 through February", "2024-01-01", "2024-02-29"),
            ("Nov to Feb 2024", "2023-11-01", "2024-02-29"),
            ("2024-05-01 to 2024-05-02", "2024-05-01", "2024-05-02"),
            ("1/4/26 to 30/9/2026", "2026-04-01", "2026-09-30"),
            ("2026-04 to 2026-09", "2026-04-01", "2026-09-30"),
        ):
            with self.subTest(text=text):
                p = dates.parse_period("Reporting period: " + text + ".")
                self.assertEqual(("resolved", start, end, text), (p["status"], p["start"], p["end"], p["evidence"]))

    def test_ambiguity_malformed_dates_and_reversed_explicit_years(self):
        for text, expected in (
            ("March to May", "ambiguous"), ("1/2/26 to 3/4/26", "ambiguous"),
            ("31/1/26 to 12/31/26", "ambiguous"), ("2026-05-01 to 2026-04-30", "invalid"),
            ("1-Dec-2026 to 28-Feb-26", "invalid"), ("1-Dec-26 to 28-Feb-26", "ambiguous"),
            ("2026-02-29", "invalid"),
            ("00-Feb-26", "invalid"), ("Apr 2026 to TBD", "invalid"), ("ledger", "unrecognized"),
            ("Jan 2024 to Feb 2024 or Sep 2024 to Dec 2024", "ambiguous"),
        ):
            with self.subTest(text=text):
                p = dates.parse_period(text)
                self.assertEqual(expected, p["status"])
                self.assertIsNone(p["start"])
                self.assertIsNone(p["end"])

    def test_calendar_offsets_mutate_with_operand_and_cover_gregorian_cycle(self):
        scope = {"period_end": "2023-11-30"}
        self.assertEqual("2024-02-29", dates.resolve_date_bound({"base": "period_end", "months": 3}, scope))
        self.assertEqual("2024-03-30", dates.resolve_date_bound({"base": "period_end", "months": 4}, scope))
        self.assertEqual("2024-03-31", dates.add_months("2024-02-29", 1, True))
        self.assertEqual("2023-12-29", dates.add_months("2024-02-29", -2))
        for year in range(2000, 2400):
            expected = date(year, 2, 29 if calendar.isleap(year) else 28).isoformat()
            for independent in (False, True):
                actual = dates.resolve_date_bound({"base": "period_start", "months": 1},
                                                  {"period_start": f"{year}-01-31"}, independent=independent)
                self.assertEqual(expected, actual)
        with patch.object(calendar, "monthrange", return_value=(0, 27)):
            bound = {"base": "period_end", "months": 3}
            self.assertNotEqual(dates.resolve_date_bound(bound, scope), dates.resolve_date_bound(bound, scope, independent=True))
        for v in ({"base": "period_end", "months": True}, {"base": "custom"}, {"base": "period_start"},
                  {"base": "period_end", "end_of_month": "false"}):
            for independent in (False, True):
                with self.subTest(bound=v, independent=independent), self.assertRaises(ValueError):
                    dates.resolve_date_bound(v, scope, independent=independent)

    def test_exact_day_offsets_keep_distinct_calendar_and_type_contracts(self):
        # Day bounds are supported separately from month arithmetic. Ninety
        # days after November 30 is not the same bound as three calendar months.
        for start, offset, expected in (
            ("2023-11-30", 90, "2024-02-28"),
            ("2024-02-28", 1, "2024-02-29"),
            ("2024-03-01", -1, "2024-02-29"),
            ("2100-02-28", 1, "2100-03-01"),
            ("2024-02-29", 0, "2024-02-29"),
        ):
            for independent in (False, True):
                with self.subTest(start=start, offset=offset, independent=independent):
                    self.assertEqual(expected, dates.resolve_date_bound(
                        {"base": "period_end", "days": offset}, {"period_end": start},
                        independent=independent))
        for invalid in ({"days": True}, {"days": "90"}, {"days": 1.5},
                        {"days": 3650001}, {"days": -3650001},
                        {"days": 90, "months": 0}, {"days": 90, "end_of_month": False}):
            for independent in (False, True):
                with self.subTest(bound=invalid, independent=independent), self.assertRaises(ValueError):
                    dates.resolve_date_bound({"base": "period_end", **invalid},
                                             {"period_end": "2023-11-30"}, independent=independent)


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.texts = Area(tuple((Scalar("text", x),) for x in ("K", "k", "Q", "Z")))
        self.values = Area((("1.1",), ("2.2",), ("3.3",), ("7.7",)))
        self.table = Area(tuple((row[0], money[0]) for row, money in zip(self.texts.rows, self.values.rows)))
        self.vars = {"labels": self.texts, "money": self.values, "table": self.table}

    def test_known_answers_for_both_engines(self):
        for formula, expected in (
            ('=SUMIF(labels,"k",money)', Decimal("3.3")),
            ('=SUMIFS(money,labels,"*k",money,">1.5")', Decimal("2.2")),
            ('=COUNTIFS(money,">1",money,"<4")', Decimal(3)),
            ('=COUNTIF(labels,"Q")', Decimal(1)),
            ('=SUMIF(labels,"?k",money)', Decimal(0)),
            ('=AVERAGE(money)', Decimal("3.575")),
            ('=PRODUCT(1.2,3.4)', Decimal("4.08")),
            ('=COUNT(table)+COUNTA(table)', Decimal(12)),
            ('=VLOOKUP("K",table,2,FALSE)', Decimal("1.1")),
            ('=MATCH("q",labels,0)', Decimal(3)),
            ('=_xlfn.XLOOKUP("K",labels,money)', Decimal("1.1")),
            ('=XLOOKUP("A",labels,money,"Missing")', "Missing"),
            ('=INDEX(table,3,2)', Decimal("3.3")),
            ('=IF(AND(NOT(FALSE),OR(TRUE,FALSE)),UPPER(TRIM(" a  b  ")) & RIGHT("cde",2),1/0)', "A Bde"),
            ('=EXACT(LEFT("Abc",2),MID("!Abc",2,2))', True),
            ('=LOWER("AB")="aB"', True),
            ('=DAY(EOMONTH(DATE(2024,1,1),1))', Decimal(29)),
            ('=YEAR(EDATE("2024-02-29",-3))', Decimal(2023)),
            ('=DAYS(DATE(2024,3,1),DATE(2024,2,28))', Decimal(2)),
            ('=HLOOKUP(1.1,table,2,0)', Decimal("2.2")),
        ):
            with self.subTest(formula=formula):
                for engine in (expressions.evaluate, expressions.evaluate_independent):
                    self.assertEqual(expected, engine(formula, self.vars))

    def test_unknowns_types_shapes_and_unsupported_excel_forms(self):
        for formula in ('=SUM(missing)', '=INDEX(table,2)', '=VLOOKUP("K",table,2,TRUE)',
                        '=MATCH("K",labels,1)', '=COUNTIFS(labels,"k",table,">2")',
                        '=SUMIF(labels,">?k",money)', '=SUM(money*2)', '=DAY(60)',
                        '=XLOOKUP("absent",labels,money)', '=AVERAGE("three")',
                        '=SUM(1,2)+LEFT("007",2)', '=NOT(3)', '=DAYS(3.2,2)'):
            with self.subTest(formula=formula):
                for engine in (expressions.evaluate, expressions.evaluate_independent):
                    with self.assertRaises(ValueError):
                        engine(formula, self.vars)
        self.assertEqual("007", expressions.evaluate('=IF(EXACT(x,"007"),x,"no")', {"x": Scalar("s", "007")}))

    def test_both_workbook_epochs_reference_openpyxl_conversion(self):
        for epoch, reference in (("1900", CALENDAR_WINDOWS_1900), ("1904", CALENDAR_MAC_1904)):
            for day in (date(2000, 2, 29), date(2100, 3, 1), date(2037, 12, 31)):
                formula = f"=DATE({day.year},{day.month},{day.day})"
                for engine in (expressions.evaluate, expressions.evaluate_independent):
                    self.assertEqual(Decimal(int(to_excel(day, epoch=reference))), engine(formula, {}, date_system=epoch))

    def test_stored_formula_reads_typed_ranges_and_requires_verified_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "book.xlsx")
            out = Path(temp, "report.xlsx")
            book = Workbook()
            sheet = book.active
            sheet.title = "Summary"
            data = book.create_sheet("Other's")
            for row in (("007", 3), ("07", 100), ("007", 5)):
                data.append(row)
            formula = '=SUMIF(\'Other\'\'s\'!A1:A3,"007",\'Other\'\'s\'!B1:B3)'
            # Use a nonnumeric lookup key to avoid Excel COUNTIF's implicit text-number coercion.
            data["A1"], data["A3"] = "K", "K"
            formula = formula.replace('"007"', '"K"')
            sheet["A1"] = formula
            book.save(path)
            task = {"id": "total", "kind": "expression", "sheet": sheet.title, "target": "A1",
                    "operation": {"excel_formula": formula}, "depends_on": ["verified"]}
            upstream = {"status": "computed", "value": "13",
                        "writes": [{"sheet": data.title, "cell": "B3", "value": "13", "value_type": "decimal", "kind": "value"}]}
            context = {"scope": {}, "template_path": str(path), "upstream": {"verified": upstream}}
            result = execution.execute_task(task, context)
            self.assertEqual("16", result["value"], result)
            self.assertTrue(execution.verify_task(task, result, context)["passed"])
            forged = copy.deepcopy(result)
            forged["writes"][0]["cached_value"] = "777"
            self.assertFalse(execution.verify_task(task, forged, context)["passed"])
            self.assertEqual(6, len(result["evidence"]["references"]))
            workbooks.write_report(path, out, upstream["writes"] + result["writes"])
            self.assertEqual(formula, load_workbook(out)["Summary"]["A1"].value)
            self.assertEqual(16, load_workbook(out, data_only=True)["Summary"]["A1"].value)
            upstream["status"] = "unresolved"
            blocked = execution.execute_task(task, context)
            self.assertEqual("dependency_blocked", blocked["category"])


class NoteTests(unittest.TestCase):
    def test_reopened_report_notes_usable_links_exact_values_and_original_parts(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "original.xlsx")
            out = Path(temp, "report.xlsx")
            actual_source = Path(temp, "records with spaces.csv")
            actual_source.write_text("a\n1\n")
            book = Workbook()
            sheet = book.active
            sheet.title = "Amounts"
            sheet["A1"] = "Total"
            sheet["B2"] = 777
            sheet["B2"].comment = Comment("Original instruction", "Auditor")
            sheet["B2"].fill = PatternFill("solid", fgColor="FFAABB")
            sheet["C2"] = 50
            sheet["D2"] = 70
            sheet["D2"].hyperlink = "https://example.com/original"
            sheet["E2"] = "=C2*2"
            book.create_sheet("Appendix").sheet_state = "hidden"
            book.save(path)
            with zipfile.ZipFile(path, "a") as z:
                z.writestr("customXml/private.xml", b"<extra/>")
            original = path.read_bytes()
            notes = [{"sheet": sheet.title, "cell": c, "text": '=Explanation & <literal>', "hyperlink": actual_source.as_uri()}
                     for c in ("B2", "C2", "D2", "E2")]
            writes = [{"sheet": sheet.title, "cell": "B2", "value": None, "kind": "value"},
                      {"sheet": sheet.title, "cell": "E2", "value": "=C2*2", "kind": "formula"}]
            info = workbooks.write_report(path, out, writes, notes)
            self.assertEqual((2, 4), (info["writes"], info["annotations"]))
            reopened = load_workbook(out)
            cells = reopened[sheet.title]
            self.assertEqual(["Amounts", "Appendix"], reopened.sheetnames)
            self.assertEqual("hidden", reopened["Appendix"].sheet_state)
            self.assertIsNone(cells["B2"].value)
            self.assertIsNone(load_workbook(out, data_only=True)[sheet.title]["E2"].value)
            self.assertEqual("=C2*2", cells["E2"].value)
            self.assertIn("Original instruction", cells["B2"].comment.text)
            self.assertIn("=Explanation & <literal>", cells["B2"].comment.text)
            self.assertEqual("00FFAABB", cells["B2"].fill.fgColor.rgb)
            self.assertEqual("Total", cells["A1"].value)
            self.assertEqual(50, cells["C2"].value)
            self.assertEqual(actual_source.as_uri(), cells["C2"].hyperlink.target)
            self.assertEqual("https://example.com/original", cells["D2"].hyperlink.target)
            self.assertEqual(original, path.read_bytes())
            with zipfile.ZipFile(out) as z, zipfile.ZipFile(path) as old:
                for part in ("xl/worksheets/sheet2.xml", "xl/styles.xml", "customXml/private.xml"):
                    self.assertEqual(old.read(part), z.read(part))
                shapes = workbooks.xml(z, next(n for n in z.namelist() if n.endswith(".vml")))
                self.assertEqual(3, len([s for s in shapes if s.get("href") == actual_source.as_uri()]))
            saved = out.read_bytes()
            for link in ("javascript:alert(1)", "//network/notes.csv", "file://evil/notes.csv",
                         "file:bad.csv", "../run.cmd", "mailto:a@example.com", "=HYPERLINK()", "a%00.csv",
                         "file:///C:/test.csv:evil.csv", "https://u:pw@example.com/x"):
                with self.subTest(link=link), self.assertRaises(ValueError):
                    workbooks.write_report(path, out, writes, [{**notes[0], "hyperlink": link}])
                self.assertEqual(saved, out.read_bytes())
            self.assertEqual("evidence.html#result-2", evidence_target("evidence.html#result-2"))
            remote = "https://example.com/data/a%2Fb?q=entry%26value#note"
            self.assertEqual(remote, evidence_target(remote))

    def test_validation_text_and_plain_drawing_text_are_citable(self):
        with tempfile.TemporaryDirectory() as temp:
            original = Path(temp, "before.xlsx")
            path = Path(temp, "draw.xlsx")
            book = Workbook()
            sheet = book.active
            rule = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
            rule.prompt = "Check retained records."
            rule.add("D4:D8")
            sheet.add_data_validation(rule)
            book.save(original)
            dr = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
            art = "http://schemas.openxmlformats.org/drawingml/2006/main"
            rel = "http://schemas.openxmlformats.org/package/2006/relationships"
            with zipfile.ZipFile(original) as src, zipfile.ZipFile(path, "w") as dst:
                for item in src.infolist():
                    raw = src.read(item)
                    if item.filename == "xl/worksheets/sheet1.xml":
                        node = ET.fromstring(raw)
                        ET.SubElement(node, workbooks.tag("drawing"), {"{" + workbooks.REL + "}id": "rDraw"})
                        raw = ET.tostring(node)
                    dst.writestr(item, raw)
                dst.writestr("xl/worksheets/_rels/sheet1.xml.rels", f'<Relationships xmlns="{rel}"><Relationship Id="rDraw" Type="{workbooks.REL}/drawing" Target="../drawings/note.xml"/></Relationships>')
                dst.writestr("xl/drawings/note.xml", f'<wsDr xmlns="{dr}" xmlns:a="{art}"><oneCellAnchor><from><col>3</col><row>3</row></from><sp><txBody><a:p><a:r><a:t>Review all amounts.</a:t></a:r></a:p></txBody></sp></oneCellAnchor></wsDr>')
            inv = workbooks.inspect_template(path)
            self.assertEqual([], inv["metadata"]["unsupported"])
            snap = inv["sheets"][0]
            self.assertEqual(["Yes", "No"], snap["data_validations"][0]["allowed_values"])
            self.assertEqual({("D4", "Review all amounts."), ("D4", "Check retained records.")},
                             {(i["cell"], i["text"]) for i in snap["instructions"]})


if __name__ == "__main__":
    unittest.main()
