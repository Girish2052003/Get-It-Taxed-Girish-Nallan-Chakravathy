"""Portable acceptance examples for the template-free business workspace."""
from __future__ import annotations

import csv
import hashlib
import json
import random
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed.analytics import analyze
from getittaxed.analytics_export import _verify
from getittaxed.analytics_periods import ratio


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "authorised"
        self.data.mkdir()

    def dump(self, text, name="a.csv"):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def analyze(self, **kw):
        return analyze({"source": str(self.data), **kw})

    def test_two_years_partitions_targets_and_customer_frequency(self):
        # The independent oracle uses integer pennies, not engine arithmetic.
        expected = 0
        for year in (2024, 2025):
            columns = ["Date", "Product", "Amount", "Qty", "Customer", "Invoice", "Salesperson", "Area", "Brand"]
            path = self.data / f"{year}.csv"
            if year == 2025:
                columns.reverse()
            with path.open("w", newline="", encoding="utf-8") as f:
                out = csv.DictWriter(f, fieldnames=columns)
                out.writeheader()
                for month in range(1, 13):
                    invoice = f"{year}{month:02}"
                    for product in ("One", "Two"):
                        cents = (year - 2023) * 10000 + month
                        expected += cents
                        out.writerow(dict(Date=f"{year}-{month:02}-10", Product=product, Amount=f"{cents//100}.{cents%100:02}",
                                          Qty=2, Customer="001", Invoice=invoice, Salesperson="Ada",
                                          Area="East" if product == "One" else "South", Brand="G"))
        self.dump("Salesperson,Target\nAda,9000\n", "new/bonus.csv")
        result = self.analyze(eligible_areas=["East", "South", "North", "West"])
        self.assertEqual(Decimal(result["total"]) * 100, expected)
        self.assertEqual(result["lines"], 48)
        self.assertEqual(len(result["series"]), 24)
        self.assertEqual(result["overview"]["invoices"], 24)
        self.assertEqual(result["overview"]["coverage_pct"], "50.00")
        self.assertIsNone(result["overview"]["occasions"])
        self.assertEqual(result["overview"]["invoices_per_customer"], "24.00")
        self.assertEqual(result["verification"]["passed"], True)
        self.assertEqual(result["sources"][-1]["joined_lines"], 48)
        row = next(r for r in result["rows"] if r["dimension"] == "Salesperson")
        self.assertEqual(row["target"], "9000")
        self.assertEqual(row["achievement_pct"], "80.03")
        self.assertEqual(row["lookup_evidence"], ["S3:2"])
        row = next(r for r in result["rows"] if r["dimension"] == "Product")
        self.assertEqual(row["lines"], 24)
        self.assertEqual(row["quantity"], "48")
        self.assertEqual(row["customers"], 1)
        self.assertEqual(row["areas"], 1)
        self.assertEqual(row["mom_current"], "200.12")
        self.assertEqual(row["mom_difference"], "0.01")
        self.assertEqual(row["yoy_difference"], "1200.00")
        self.assertEqual(row["contribution_pct"], "50.00")
        self.assertEqual(result["retention"][0]["retained"], 1)
        self.assertEqual(len(result["diagnostics"]["models"]), 3)
        self.assertEqual(result["series_lineage"][-1]["cumulative"], result["total"])
        self.assertEqual(result["diagnostics"]["models"][-1]["id"], "isolation_forest")
        json.dumps(result, allow_nan=False)

    def test_independent_integer_oracle_randomized_and_permuted_partitions(self):
        rng = random.Random(8228)
        records = [(rng.choice("abc"), rng.randint(-9999999, 9999999)) for _ in range(120)]
        def materialize(values, name):
            self.dump("Wing,Load\n" + "".join(f"{key},{Decimal(value)/1000}\n" for key, value in values), name)
        materialize(records, "set.csv")
        original = self.analyze()
        rng.shuffle(records)
        materialize(records[:30], "set.csv")
        materialize(records[30:], "deep/sub/another.csv")
        split = self.analyze()
        for result in (original, split):
            self.assertEqual(Fraction(result["total"]), Fraction(sum(n for k, n in records), 1000))
            self.assertEqual(result["lines"], len(records))
            for row in result["rows"]:
                expected = [n for k, n in records if k == row["group"]]
                self.assertEqual(Fraction(row["value"]), Fraction(sum(expected), 1000))
                self.assertEqual(row["lines"], len(expected))
        self.assertNotEqual(split["input_sha256"], original["input_sha256"])

    def test_calendar_clamping_fiscal_and_custom_century_spans(self):
        self.dump("Date,Expense\n1924-02-29,99\n2023-02-28,8\n2023-04-01,10\n2024-01-29,4\n"
                  "2024-01-30,5\n2024-02-29,6\n2124-02-29,12\n")
        result = self.analyze(end="2024-02-29", fiscal_month=4, rolling_days=11,
                              previous=["1924-02-29", "1924-02-29"], current=["2024-02-29", "2024-02-29"])
        windows = {item["period"]: item for item in result["comparisons"]}
        self.assertEqual(windows["Custom"]["difference"], "-93")
        self.assertEqual(windows["Custom"]["previous_evidence"], ["S1:2"])
        self.assertEqual(windows["YTD"]["previous_end"], "2023-02-28")
        self.assertEqual(windows["FYTD"]["current_start"], "2023-04-01")
        self.assertEqual(windows["FYTD"]["current"], "25")
        self.assertEqual(windows["MoM"]["previous"], "9")
        self.assertEqual(windows["MTD"]["previous"], "4")
        self.assertEqual(windows["Rolling 11d"]["current_start"], "2024-02-19")
        self.assertEqual(result["excluded"], ["S1:8"])
        self.assertEqual(self.analyze()["series"][-1]["date"], "2124-02-01")

    def test_template_free_unseen_schema_automatic_date_discovery_json(self):
        path = self.dump('[{"Run day":"1998-02-01","Fleet":"north","Mass":90.777},'
                         '{"Run day":"1998-02-02","Fleet":"west","Mass":109.223}]', "données.json")
        self.dump("irrelevant", "unreadable.zzz")
        result = self.analyze(source=str(path), frequency="weekly", metric="Mass", dimension="Fleet")
        self.assertEqual(result["sources"][0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(result["roles"]["date"], "Run day")
        self.assertEqual(result["series"][0]["date"], "1998-01-26")
        self.assertEqual(result["series"][1]["date"], "1998-02-02")
        self.assertEqual(result["statistics"]["mean"], "100.00")
        self.assertEqual(result["statistics"]["median"], "100.000")
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.analyze()

    def test_excel_and_csv_cross_format_master_relationship(self):
        workbook = Workbook()
        ws = workbook.active
        ws.title = "Observations"
        ws.append(["Date", "Amount", "Product", "Cost", "Return amount"])
        ws.append([date(2024, 6, 1), 200, "001", 50, 20])
        ws.append([date(2024, 7, 1), 100, "002", 75, 0])
        workbook.save(self.data / "inputs.xlsx")
        self.dump("Product,Territory manager\n001,A\n002,B\n", "mapping.csv")
        analysis = self.analyze(filters={"Territory manager": "A"})
        self.assertEqual(analysis["overview"]["gross_profit"], "150")
        self.assertEqual(analysis["overview"]["margin_pct"], "75.00")
        self.assertEqual(analysis["overview"]["return_lines"], 1)
        self.assertEqual(analysis["overview"]["return_to_sales_pct"], "10.00")
        self.assertEqual(analysis["series"][0]["date"], "2024-06-01")
        self.assertEqual(analysis["overview"]["lookup_evidence"], ["S2:2"])
        self.assertEqual(analysis["excluded"], ["S1:3"])
        self.assertIn("Territory manager", analysis["dimensions"])
        self.assertIn("001", {r["group"] for r in analysis["rows"]})

    def test_missing_and_zero_are_distinct(self):
        self.dump("Date,Salesman,Area,Amount\n2025-01-01,a,X,0\n2025-02-01,a,X,5")
        report = self.analyze()
        windows = {item["period"]: item for item in report["comparisons"]}
        self.assertIsNone(windows["MoM"]["change_pct"])
        self.assertIsNone(windows["DoD"]["previous"])
        self.assertEqual(windows["MoM"]["previous"], "0")
        self.assertEqual(windows["MoM"]["difference"], "5")
        for r in report["rows"]:
            self.assertIsNone(r["achievement_pct"])
            self.assertIsNone(r["coverage_pct"])
        self.dump("Date,Amount\n2025-01-01,\n2025-02-01,5")
        with self.assertRaisesRegex(ValueError, "amount"):
            self.analyze()

    def test_refuse_ambiguous_dates_unless_format_supplied(self):
        self.dump("Date,Amount\n04/05/2025,9\n")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.analyze()
        self.assertEqual(self.analyze(date_format="%d/%m/%Y")["series"][0]["date"], "2025-05-01")

    def test_no_mixed_currencies_or_contaminated_companies(self):
        self.dump("Company,Currency,Amount\nA,USD,100\nB,EUR,900")
        with self.assertRaisesRegex(ValueError, "currency"):
            self.analyze()
        self.assertEqual(self.analyze(filters={"Company": "A"})["total"], "100")
        self.dump("Company,Currency,Amount\nA,USD,100\nB,USD,900")
        with self.assertRaisesRegex(ValueError, "Multiple companies"):
            self.analyze()
        self.assertEqual(self.analyze(consolidate=True)["total"], "1000")

    def test_prevent_lookup_multiplication_or_disappearing_rows(self):
        self.dump("Product,Amount\nA,7\nB,8")
        self.dump("Product,Category\nA,one\nA,two", "products.csv")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.analyze()
        self.dump("Product,Category\nA,one\nC,two", "products.csv")
        with self.assertRaisesRegex(ValueError, "missing lookup key"):
            self.analyze()

    def test_duplicate_policy_keeps_distinct_events(self):
        self.dump("Transaction ID,Amount\n001,7\n002,7\n001,7")
        self.assertEqual(self.analyze()["lines"], 3)
        report = self.analyze(duplicates="exact")
        self.assertEqual(report["total"], "14")
        self.assertEqual(report["duplicates"], [{"ref": "S1:4", "original": "S1:2", "policy": "exact"}])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.analyze(duplicates="reject")

    def test_partial_sources_formula_caches_and_repeated_headers_fail_closed(self):
        self.dump("Product,Sales\nA,7\nProduct,Sales\nB,9")
        with self.assertRaisesRegex(ValueError, "structural"):
            self.analyze()
        workbook = Workbook()
        ws = workbook.active
        ws.append(["Product", "Amount"])
        ws.append(["A", "=2+3"])
        path = self.data / "computed.xlsx"
        workbook.save(path)
        with self.assertRaisesRegex(ValueError, "unavailable formulas"):
            self.analyze(source=str(path))

    def test_locale_numeric_strings_large_values_and_half_even(self):
        self.dump('Item;Amount\na;"12.345,89"\nb;"(12.345,88)"\n')
        self.assertEqual(self.analyze(decimal_separator=",")["total"], "0.01")
        self.dump("Item,Amount\na,999999999999999999999999999999999999.001\nb,0.999\n")
        self.assertEqual(self.analyze()["total"], "1000000000000000000000000000000000000.000")
        self.assertEqual(ratio(1, 8, 0), "12")
        self.assertEqual(ratio(3, 8, 0), "38")

    def test_learning_opt_out_and_modes_do_not_change_financial_measurements(self):
        self.dump("Date,Amount\n2025-01-01,9\n2025-02-01,8\n2025-03-01,7")
        expected = self.analyze(mode="deterministic")
        self.assertEqual(expected["diagnostics"]["status"], "advisory")
        for mode in ("deterministic", "hybrid", "agentic"):
            result = self.analyze(mode=mode, _learning={"enabled": False})
            self.assertEqual(result["diagnostics"]["status"], "disabled")
            for key in ("total", "series", "overview", "comparisons"):
                self.assertEqual(result[key], expected[key])
        self.assertEqual(self.analyze(_learning={"disabled_algorithms": ["cusum", "ewma"]})["diagnostics"]["models"], [])

    def test_export_reopens_literal_text_and_refuses_overwrite(self):
        source = self.dump('Item,Amount\n"=1+3",12.00\n"#N/A",0.0001\n')
        target = self.root / "analysis.xlsx"
        result = self.analyze(export_path=str(target))
        self.assertEqual(result["export_path"], str(target))
        book = load_workbook(target)
        self.addCleanup(book.close)
        self.assertEqual(book["Breakdowns"]["B2"].value, "=1+3")
        self.assertEqual(book["Breakdowns"]["B3"].value, "#N/A")
        self.assertEqual(book["Breakdowns"]["B2"].data_type, "s")
        self.assertEqual(book["Breakdowns"]["B3"].data_type, "s")
        self.assertIn("Evidence", book.sheetnames)
        before = target.read_bytes()
        with self.assertRaisesRegex(ValueError, "never replaced"):
            self.analyze(export_path=str(target))
        self.assertEqual(target.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "outside"):
            self.analyze(export_path=str(source.with_suffix(".xlsx")))

    def test_tampered_staged_export_is_never_published(self):
        self.dump("Item,Amount\na,9")
        target = self.root / "report.xlsx"
        def corrupt(path, expected):
            book = load_workbook(path)
            book["Breakdowns"]["B2"] = "modified"
            book.save(path)
            book.close()
            _verify(path, expected)
        with patch("getittaxed.analytics_export._verify", side_effect=corrupt):
            with self.assertRaisesRegex(ValueError, "readback"):
                self.analyze(export_path=str(target))
        self.assertFalse(target.exists())

    def test_lineage_mutation_fails_independent_reconciliation(self):
        from getittaxed.analytics import _groups
        self.dump("Item,Amount\na,9\nb,9")
        def tamper(*args, **kwargs):
            rows = _groups(*args, **kwargs)
            rows[0]["evidence"] = rows[1]["evidence"]
            return rows
        with patch("getittaxed.analytics._groups", side_effect=tamper):
            with self.assertRaisesRegex(ArithmeticError, "provenance"):
                self.analyze()

    def test_forecast_groups_keep_exact_dates_without_gap_fabrication(self):
        self.dump("Date,Department,Hours\n2024-01-01,a,6\n2024-02-01,b,3\n2024-03-01,a,0")
        report = self.analyze(dimension="Department", action="forecast")
        self.assertEqual(len(report["group_series"]), 2)
        group_a = next(g for g in report["group_series"] if g["group"] == "a")
        self.assertEqual(group_a["series"], [{"date": "2024-01-01", "value": "6"},
                                              {"date": "2024-03-01", "value": "0"}])
        self.assertEqual(self.analyze()["group_series"], [])

    def test_rank_top_bottom_ties(self):
        self.dump("Class,Hours\nz,9\na,9\nm,5\nx,0\ny,0")
        report = self.analyze(rank_limit=1)
        self.assertEqual([r["group"] for r in report["rows"]], ["a", "z"])
        self.assertEqual(report["ranking"][0]["omitted_total"], "5")
        report = self.analyze(rank_limit=1, rank_direction="bottom")
        self.assertEqual([r["group"] for r in report["rows"]], ["x", "y"])
        self.assertEqual(report["total"], "23")
        self.assertEqual(self.analyze(rank_limit=1, include_ties=False)["rows"][0]["group"], "a")
        with self.assertRaisesRegex(ValueError, "rank_limit"):
            self.analyze(rank_limit=0)

    def test_verified_pivot(self):
        self.dump("Region,Category,Sales\nN,A,5.3\nN,A,0.2\nS,A,4.7\nS,B,-2.1")
        report = self.analyze(dimension="Region", pivot="Category", rank_limit=1,
                              export_path=str(self.root / "pivot.xlsx"))
        self.assertEqual(report["pivot_totals"]["total"], "8.1")
        self.assertEqual(report["pivot_totals"]["rows"][1]["value"], "2.6")
        self.assertEqual(report["pivot_totals"]["columns"][0]["value"], "10.2")
        self.assertEqual(len(report["pivot_cells"]), 3)
        self.assertEqual(report["pivot_cells"][0]["evidence"], ["S1:2", "S1:3"])
        self.assertFalse(any(c["column"] == "B" and c["row"] == "N" for c in report["pivot_cells"]))
        with self.assertRaisesRegex(ValueError, "different"):
            self.analyze(dimension="Region", pivot="Region")

    def test_unpivot_coordinates(self):
        self.dump("Plant,2025-01,2025-02\na,100.3,25.30\nb,4,0")
        result = self.analyze(unpivot=["2025-02", "2025-01"], dimension="Plant", pivot="Category")
        self.assertEqual(result["lines"], 4)
        self.assertEqual(result["total"], "129.60")
        self.assertEqual(result["series"][0], {"date": "2025-01-01", "value": "104.3"})
        self.assertEqual(result["series_lineage"][0]["evidence"], ["S1:2:2", "S1:3:2"])
        self.assertEqual(result["pivot_cells"][0]["evidence"], ["S1:2:3"])
        self.assertEqual(result["sources"][0]["unpivot"]["result_rows"], 4)
        with self.assertRaisesRegex(ValueError, "unique"):
            self.analyze(unpivot=["2025-02", "2025-02"])
        self.dump("Node,Equipment,Labour\nA,0.1,0.2\nB,3,7")
        result = self.analyze(unpivot=["Equipment", "Labour"])
        self.assertEqual(result["total"], "10.3")
        self.assertEqual(result["series"], [])

    def test_currency_effective_rate(self):
        self.dump("Date,Currency,Amount\n2026-02-28,EUR,10\n2026-02-28,USD,3\n2026-03-01,USD,-2")
        rates = [{"from": "USD", "to": "EUR", "rate": "0.911", "date": "2026-02-28"},
                 {"from": "USD", "to": "EUR", "rate": "0.923", "date": "2026-03-01"}]
        report = self.analyze(currency_to="EUR", exchange_rates=rates)
        self.assertEqual(report["total"], "10.887")
        self.assertEqual(report["currency_conversions"][1]["converted"], "2.733")
        self.assertEqual(report["currency_conversions"][2]["rate_number"], 2)
        with self.assertRaisesRegex(ValueError, "effective"):
            self.analyze(currency_to="EUR", exchange_rates=rates[:1])
        for bad in ([*rates, rates[1]], [{**rates[0], "from": "EUR", "to": "USD"}, rates[1]],
                    [{**rates[0], "rate": "-1"}, rates[1]]):
            with self.assertRaisesRegex(ValueError, "direction"):
                self.analyze(currency_to="EUR", exchange_rates=bad)

    def test_weighted_average_and_nonadditive_inventory(self):
        self.dump("Product,Sales,Cost,Average Inventory,Stock Movement,Weight\na,40,30,20,-7,1\na,100,60,20,-3,3")
        report = self.analyze(weight_column="Weight")
        self.assertEqual(report["statistics"]["mean"], "70.00")
        self.assertEqual(report["statistics"]["weighted_mean"], "85.00")
        self.assertEqual(report["overview"]["weighted_sum"], "340")
        self.assertEqual(report["overview"]["weight_total"], "4")
        item = next(row for row in report["rows"] if row["dimension"] == "Product")
        self.assertEqual(item["inventory_turnover"], "4.50")
        self.assertEqual(item["stock_movement"], "-10")
        self.assertNotIn("Average Inventory", report["metrics"])
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            self.analyze(weight_column="Stock Movement")
        self.dump("Product,Sales,Weight\na,10,0\nb,12,0")
        self.assertIsNone(self.analyze(weight_column="Weight")["statistics"]["weighted_mean"])

    def test_conflicting_headings_and_decimal_basis(self):
        self.dump("Product,Sales,Revenue\na,10,19")
        with self.assertRaisesRegex(ValueError, "Several possible amounts"):
            self.analyze()
        self.assertEqual(self.analyze(metric="Revenue")["total"], "19")
        path = self.dump('[{"Hours":3.456}]', "mass.json")
        with self.assertRaisesRegex(ValueError, "stored radix"):
            self.analyze(source=str(path), decimal_separator=",")
