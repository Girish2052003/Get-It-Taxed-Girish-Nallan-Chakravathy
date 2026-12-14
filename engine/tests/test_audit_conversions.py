"""Independent exact conversion oracles and retained physical basis boundaries."""
import copy
from decimal import Decimal
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

from getittaxed import execution, expressions
from getittaxed.relation_schema import relation_specs
from engine.tests.verified_output_case import VerifiedOutputCase


class ConversionArithmetic(unittest.TestCase):
    def test_exact_unit_catalogue_and_dimension_boundaries(self):
        for quantity, unit, target, expected in (
                ("1250", "g", "kg", "1.25"), ("-350", "mg", "g", "-0.35"),
                ("2", "ft", "m", "0.6096"), ("12", "in", "ft", "1"),
                ("0.125", "m3", "L", "125"), ("3", "ha", "m2", "30000"),
                ("5400", "s", "h", "1.5"), ("100", "µg", "mg", "0.1")):
            formula = 'UNIT_CONVERT([Q], [U], "' + target + '")'
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.subTest(quantity=quantity, unit=unit, target=target, evaluator=evaluator.__name__):
                    self.assertEqual(Decimal(expected), evaluator(formula, {"Q": quantity, "U": unit}))
        for raw in ("L", "KG", "", "pallet"):
            for evaluator in (expressions.evaluate, expressions.evaluate_independent):
                with self.assertRaises(ValueError):
                    evaluator('UNIT_CONVERT([Q], [U], "kg")', {"Q": "10", "U": raw})

    def test_fx_pair_date_rate_and_same_currency_guards(self):
        expression = 'FX_CONVERT([A],[C],[R],[F],[T],[D],[S],[E],"EUR")'
        values = {"A": "100.25", "C": "USD", "R": "0.8", "F": "USD", "T": "EUR",
                  "D": "2026-03-31", "S": "2026-01-01", "E": "2026-03-31"}
        for evaluate in (expressions.evaluate, expressions.evaluate_independent):
            self.assertEqual(Decimal("80.20"), evaluate(expression, values))
            for change in ({"F": "GBP"}, {"T": "USD"}, {"R": "0"}, {"R": "-1"},
                           {"D": "2026-04-01"}, {"D": "2025-12-31"}, {"D": "2026-02-29"},
                           {"D": "2026-03-31T12:00:00"}, {"C": "usd"},
                           {"C": "EUR", "F": "EUR", "R": "0.99"}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    evaluate(expression, {**values, **change})
            self.assertEqual(Decimal("100.25"), evaluate(expression, {**values, "C": "EUR", "F": "EUR", "R": "1"}))
        for bad in ('=UNIT_CONVERT(A1,B1,"kg")', 'UNIT_CONVERT([Q],[Q],"kg")',
                    'UNIT_CONVERT([Q],[U],"KG")', 'FX_CONVERT([Q],[U],"EUR")'):
            with self.assertRaises(ValueError):
                expressions.inspect_expression(bad)


class VerifiedConversions(VerifiedOutputCase):
    def tables(self, populations):
        book = Workbook()
        book.remove(book.active)
        try:
            for index, (name, rows) in enumerate(populations.items()):
                sheet = book.create_sheet(name)
                for row in rows:
                    sheet.append(row)
                sheet.add_table(Table(displayName=f"Population{index}", ref=sheet.dimensions))
            book.save(self.source / "current-data.xlsx")
        finally:
            book.close()

    def fx_fixture(self, *, changed=False):
        self.tables({
            "Transactions": [["Event day", "Currency", "Amount"],
                             ["2026-03-31", "USD", "100.25"], ["2026-04-01", "USD", "100"],
                             ["2026-04-01", "GBP", "-20"], ["2026-04-01", "EUR", "1"]],
            "Rates": [["Rate base", "Rate quote", "Valid from", "Valid to", "Rate"],
                      ["USD", "EUR", "2026-01-01", "2026-03-31", "0.8"],
                      ["USD", "EUR", "2026-04-01", "2026-12-31", "0.9" if not changed else "0.95"],
                      ["GBP", "EUR", "2026-01-01", "2026-12-31", "1.2"],
                      ["EUR", "EUR", "2026-01-01", "2026-12-31", "1"]]
        })
        self.book.active["A1"] = (
            'Sum of FX_CONVERT([Amount], [Currency], [Rate], [Rate base], [Rate quote], '
            '[Event day], [Valid from], [Valid to], "EUR") from Transactions; '
            'left join Rates on Currency = Rate base as exact many to one as of [Event day] '
            'valid from [Valid from] through [Valid to] in C5')

    def test_dated_fx_join_converts_exact_population_and_rate_mutation(self):
        for changed, expected in ((False, 147.2), (True, 152.2)):
            self.fx_fixture(changed=changed)
            saved = load_workbook(self.checked_report(), data_only=True)
            try:
                self.assertEqual(expected, saved.active["C5"].value)
            finally:
                saved.close()
            task, = self.plan["tasks"]
            result = self.context["upstream"][task["id"]]
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
            forged = copy.deepcopy(task)
            nodes = list(relation_specs(forged["operation"]["relation"]))
            project = next(n for n in nodes if n["type"] == "project" and any(
                "FX_CONVERT" in c.get("expression", "") for c in n["columns"]))
            col = next(c for c in project["columns"] if "FX_CONVERT" in c.get("expression", ""))
            col["expression"] = col["expression"].replace('"EUR"', '"USD"')
            denied = execution.execute_task(forged, self.context)
            self.assertEqual(("unresolved", "ungrounded_requirement", []),
                             (denied["status"], denied["category"], denied["writes"]))
            forged = copy.deepcopy(task)
            join = next(n for n in relation_specs(forged["operation"]["relation"]) if n["type"] == "join")
            join["how"] = "inner"
            denied = execution.execute_task(forged, self.context)
            self.assertEqual(("unresolved", "ungrounded_requirement", []),
                             (denied["status"], denied["category"], denied["writes"]))

    def test_unit_conversion_survives_saved_output_and_keeps_raw_currency_guard(self):
        self.records([{"Code": "a", "Quantity": "1000", "Unit": "g", "Currency": "USD", "Amount": "10"},
                      {"Code": "b", "Quantity": "2", "Unit": "kg", "Currency": "EUR", "Amount": "5"}])
        self.book.active["A1"] = 'Sum of UNIT_CONVERT([Quantity], [Unit], "kg") in C5'
        saved = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual(3, saved.active["C5"].value)
        finally:
            saved.close()
        self.book.active["A1"] = "Sum of Amount in C5"
        task, = self.compile_plan()
        result = execution.execute_task(task, self.context)
        self.assertEqual(("unresolved", "ambiguous", []),
                         (result["status"], result["category"], result["writes"]))

    def test_converted_fields_cannot_mix_with_raw_values_or_different_targets(self):
        from getittaxed.audit_conversion import reduction_basis, expression_guard
        a = {"values": {"Q": "1"}, "conversion_basis": {"Q": {"kind": "measurement", "dimension": "mass", "unit": "kg"}}}
        b = {"values": {"Q": "1000"}, "conversion_basis": {"Q": {"kind": "measurement", "dimension": "mass", "unit": "g"}}}
        for records in ([a, b], [a, {"values": {"Q": "1"}}]):
            with self.assertRaisesRegex(ValueError, "mixes converted"):
                reduction_basis(records, "Q")
        with self.assertRaisesRegex(ValueError, "compatible-dimension"):
            expression_guard(a, "[Q]+1")
