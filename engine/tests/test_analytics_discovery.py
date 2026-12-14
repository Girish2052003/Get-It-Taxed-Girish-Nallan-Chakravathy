"""Independent business-ledger controls for relationships and period breakdowns."""
from __future__ import annotations

import csv
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

from getittaxed import analytics_relationships, analytics_windows
from getittaxed.analytics import analyze
from scripts.universal_acceptance import configure, host


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.export = self.root / "analysis.xlsx"

    def write(self, text, name="observations.csv"):
        (self.source / name).write_text(text, encoding="utf-8")

    def report(self, **params):
        return analyze({"source": str(self.source), **params})

    def test_three_step_dimension_discovery_does_not_depend_on_file_order(self):
        self.write("Customer,Amount,Quantity\n001,8.10,2\n002,0.12,3\n001,8.10,2\n1,-1.00,1\n")
        masters = ("Customer,Route key\n001,ab\n002,a\n1,c\n099,d\n",
                   "Route key,Office code\nab,001\na,011\nc,001\nd,999\n",
                   "Office code,Territory manager\n001,0001\n011,0002\n999,0003\n")
        for order in permutations(masters):
            with self.subTest(order=order):
                for i, rows in enumerate(order):
                    self.write(rows, f"{i}.csv")
                result = self.report()
                self.assertIn("Territory manager", result["dimensions"])
                groups = {r["group"]: (r["lines"], Fraction(r["value"])*100, r["quantity"])
                          for r in result["rows"] if r["dimension"] == "Territory manager"}
                self.assertEqual(groups, {"0001": (3, 1520, "5"), "0002": (1, 12, "3")})
                self.assertEqual(result["lines"], 4)
                ordered = sorted((s for s in result["sources"] if s["kind"] == "lookup"), key=lambda s: s["step"])
                self.assertEqual([s["matched"] for s in ordered], [3, 3, 2])
                self.assertEqual([s["unmatched"] for s in ordered], [1, 1, 1])
                self.assertEqual(ordered[2]["inputs"]["Office code"], ordered[1]["id"])
                # Audit each link through independently read physical row positions.
                positions = ((2, 2, 2), (3, 3, 3), (2, 2, 2), (4, 4, 2))
                observed = [(r["fact_row"], r["matched_row"]) for r in result["relationship_evidence"]]
                self.assertEqual(observed, [(f"S4:{n}", f"{s['id']}:{p}")
                                            for n, chain in enumerate(positions, 2)
                                            for s, p in zip(ordered, chain, strict=True)])

    def test_composite_scope_and_filtered_join_survive_real_workspace_and_excel(self):
        self.write("Company,Customer,Amount\nN,001,3\nN,002,40\nS,001,100\nS,002,88\n")
        self.write("Company,Route,Dealer\nN,1,North A\nN,2,North B\nS,1,South A\nS,2,South B\n", "a.csv")
        book = Workbook()
        for row in (["Customer", "Company", "Route"], ["001", "N", "1"], ["002", "N", "2"],
                    ["001", "S", "2"], ["002", "S", "1"]):
            book.active.append(row)
        book.save(self.source / "z.xlsx")
        book.close()
        with host(self.root / "app") as call:
            configure(call)
            reply = call("workspace.run", action="analytics", source=str(self.source), dimension="Dealer",
                         filters={"Company": "S"}, export_path=str(self.export), mode="deterministic")
        result = reply["analytics"]
        self.assertEqual(result["total"], "188")
        self.assertEqual([(r["group"], r["value"]) for r in result["rows"]], [("South B", "100"), ("South A", "88")])
        self.assertEqual(result["sources"][0]["keys"], {"Company": "Company", "Route": "Route"})
        self.assertEqual(result["excluded"], ["S2:2", "S2:3"])
        saved = load_workbook(self.export, read_only=True)
        self.addCleanup(saved.close)
        self.assertEqual(list(saved["Lookup evidence"].values)[1:],
                         [("S2:4", "1", "S3", "S3:4"), ("S2:4", "2", "S1", "S1:5"),
                          ("S2:5", "1", "S3", "S3:5"), ("S2:5", "2", "S1", "S1:4")])

    def test_master_tuples_preserve_leading_zeros_case_and_boundaries(self):
        self.write("A key,B key,Amount\n1,23,10\n12,3,7\n01,23,6\nAb,c,2\nab,c,0.005\n")
        self.write("B key,A key,Zone name\n23,01,Z\n23,1,A\n3,12,B\nc,ab,C\nc,Ab,D\n", "master.csv")
        report = self.report(dimension="Zone name")
        self.assertEqual({row["group"]: Decimal(row["value"]) for row in report["rows"]},
                         {"Z": 6, "A": 10, "B": 7, "C": Decimal(".005"), "D": 2})

    def test_disconnected_cycles_and_ambiguous_masters_cannot_publish(self):
        self.write("Customer,Amount\n001,9\n002,9\n")
        self.write("Route,Dealer\n1,A\n2,B\n", "a.csv")
        cases = (("Office,Route\n1,1\n2,2\n", "keyed relationship"),
                 ("Customer,Route\n001,1\n001,2\n", "duplicate"),
                 ("Customer,Route\n001,1\n002,4\n", "missing lookup key"))
        for table, reason in cases:
            self.write(table, "b.csv")
            with self.assertRaisesRegex(ValueError, reason):
                self.report(export_path=str(self.export))
            self.assertFalse(self.export.exists())

    def test_unscoped_master_cannot_bridge_distinct_business_identities(self):
        self.write("Customer,Region\n001,West\n", "master.csv")
        for field in ("Company", "Branch"):
            self.write(f"{field},Customer,Amount\nA,001,4\nB,001,3\n")
            with self.assertRaisesRegex(ValueError, "ambiguous company or branch"):
                self.report(consolidate=True)

    def test_disabling_discovered_scope_does_not_authorize_mixed_totals(self):
        self.write("Company,Branch,Quantity,Unit,Currency,Amount,Flag\nA,X,4,kg,EUR,50,N\nB,Y,1,lb,USD,3,N\n")
        for field in ("currency", "company", "branch", "unit"):
            for replacement in (None, "Flag"):
                with self.assertRaisesRegex(ValueError, "recognized " + field):
                    self.report(roles={field: replacement}, metric="Quantity", consolidate=True)
        filtered = self.report(filters={"Company": "A", "Unit": "kg"}, metric="Quantity")
        self.assertEqual(filtered["total"], "4")

    def test_numeric_identifiers_are_dimensions_and_ambiguous_measures_require_selection(self):
        self.write("Distributor,Brand,Product Segment,Carrier key,Freight,Tax\n001,121,031,999,1.30,0.4\n")
        with self.assertRaisesRegex(ValueError, "Multiple numeric measures"):
            self.report()
        out = self.report(metric="Freight")
        self.assertEqual(out["metrics"], ["Freight", "Tax"])
        self.assertEqual([row["group"] for row in out["rows"]], ["001", "121", "031", "999"])

    def test_inferred_master_date_is_not_a_fact_date(self):
        self.write("Product,Amount\nA,2\nB,2\n")
        self.write("Product,Date\nA,2003-02-01\nB,2004-01-02\n", "master.csv")
        self.assertEqual(self.report()["series"], [])
        self.assertEqual(self.report(date_column="Date")["series"][0]["date"], "2003-02-01")
        self.write("Product,First observed\nA,2003-02-01\nB,2004-01-02\n", "master.csv")
        self.assertEqual(self.report()["comparisons"], [])
        self.assertRaisesRegex(ValueError, "date column", self.report, start="2024-01-01")

    def test_return_documents_distinguish_scoped_duplicates_from_return_lines(self):
        text = ("Branch,Customer,Amount,Returns,Return qty,Return document\n"
                "East,007,100,0,0,\nEast,007,0,20,1,A\nEast,007,0,10,2,A\n"
                "East,008,0,0,1,A\nWest,007,0,5,1,A\n")
        self.write(text)
        report = self.report(dimension="Branch")
        self.assertEqual(report["overview"]["return_documents"], 3)
        self.assertEqual(report["overview"]["return_value"], "35")
        self.assertEqual(report["overview"]["return_quantity"], "5")
        self.assertEqual(report["overview"]["return_to_sales_pct"], "35.00")
        self.assertEqual({row["group"]: row["return_documents"] for row in report["rows"]},
                         {"East": 2, "West": 1})
        for ambiguous in (text.replace("20,1,A", "20,1,"), text.replace("100,0,0,", "100,0,0,A"),
                          text.replace("20,1,A", "20,,A"), text.replace("East,008", "East,")):
            self.write(ambiguous)
            self.assertIsNone(self.report()["overview"]["return_documents"])

    def test_mutated_master_evidence_fails_before_publication(self):
        self.write("Product,Amount\nA,2\nB,2\n")
        self.write("Product,Channel\nA,Shop\nB,Online\n", "channels.csv")
        apply = analytics_relationships._apply

        def tamper(base, *args):
            apply(base, *args)
            base.records[0].links[0] = base.records[1].links[0]

        with patch.object(analytics_relationships, "_apply", tamper):
            with self.assertRaisesRegex(ArithmeticError, "lookup evidence"):
                self.report(export_path=str(self.export))
        self.assertFalse(self.export.exists())

    def test_mutated_fact_amount_after_lookup_fails_before_publication(self):
        self.write("Product,Amount\nA,7.50\n")
        self.write("Product,Classification\nA,alpha\n", "master.csv")
        apply = analytics_relationships._apply

        def tamper(base, *args):
            apply(base, *args)
            base.records[0].fields["Amount"] = "7.51"

        with patch.object(analytics_relationships, "_apply", tamper):
            with self.assertRaisesRegex(ArithmeticError, "original fact values"):
                self.report(export_path=str(self.export))
        self.assertFalse(self.export.exists())

    def test_over_budget_comparisons_are_unavailable_never_truncated(self):
        self.write("Date,Buyer,Amount\n" + "".join(f"2026-03-01,Id-{i},10\n" for i in range(60)))
        report = self.report(max_memory_mb=1)
        self.assertIsNone(report["group_comparisons"])
        self.assertTrue(any("memory budget" in warning for warning in report["warnings"]))
        self.assertEqual(len(report["rows"]), 60)
        self.assertRaisesRegex(ValueError, "memory budget", self.report, max_memory_mb=1, dimension="Buyer")
        self.assertEqual(len(self.report(max_memory_mb=8)["group_comparisons"]), 60*12)

    def test_period_shares_use_full_year_totals_after_ranking_and_survive_export(self):
        # Fictional dashboard in UBAE section 5, in whole currency units.
        prior = (240000, 180000, 220000, 160000)
        current = (315000, 210000, 195000, 280000)
        self.write("Date,Product,Amount\n" + "".join(
            f"{year}-12-31,{product},{value}\n"
            for year, amounts in ((2025, prior), (2026, current))
            for product, value in zip("ABCD", amounts, strict=True)))
        result = self.report(dimension="Product", rank_limit=1, export_path=str(self.export))
        groups = [g for g in result["group_comparisons"] if g["period"] == "YoY"]
        self.assertEqual(len(groups), 1)
        self.assertEqual((groups[0]["group"], groups[0]["current"], groups[0]["previous"]), ("A", "315000", "240000"))
        self.assertEqual((groups[0]["current_contribution_pct"], groups[0]["previous_contribution_pct"],
                          groups[0]["change_pct"]), ("31.50", "30.00", "31.25"))
        self.assertEqual((groups[0]["current_evidence"], groups[0]["previous_evidence"]), (["S1:6"], ["S1:2"]))
        book = load_workbook(self.export, read_only=True)
        self.addCleanup(book.close)
        data = iter(book["Group comparisons"].values)
        headers = next(data)
        saved = next(dict(zip(headers, row, strict=True)) for row in data if row[3] == "YoY")
        self.assertEqual(saved["Current contribution pct"], "31.50")
        self.assertIn(("Product", "A", "False", "YoY", "previous", "S1:2"), list(book["Group evidence"].values))
        all_groups = self.report()["group_comparisons"]
        self.assertEqual({row["group"]: row["current_contribution_pct"] for row in all_groups if row["period"] == "YoY"},
                         dict(zip("ABCD", ("31.50", "21.00", "19.50", "28.00"), strict=True)))

    def test_every_elapsed_and_rolling_window_matches_independent_daily_ledger(self):
        records = []
        anchor = date(2024, 2, 29)
        for i in range(500):
            for product, cents in (("x", 1 + i), ("y", -i)):
                records.append((anchor - timedelta(days=i), product, cents))
        with (self.source / "transactions.csv").open("w", newline="", encoding="utf-8") as stream:
            out = csv.writer(stream)
            out.writerow(["Date", "Supplier", "Amount"])
            out.writerows((str(d), key, str(Decimal(cents)/100)) for d, key, cents in records)
        result = self.report(dimension="Supplier", fiscal_month=4, rolling_days=11,
                             current=["2024-02-04", "2024-02-08"], previous=["2024-01-03", "2024-01-05"])
        groups = result["group_comparisons"]
        expected_names = {"DoD","WoW","MoM","QoQ","YoY","MTD","QTD","YTD","FYTD","Custom",
                          "Rolling 7d","Rolling 11d","Rolling 30d","Rolling 90d"}
        self.assertEqual({g["period"] for g in groups}, expected_names)
        self.assertEqual(len(groups), 2 * len(expected_names))
        for g in groups:
            if g["period"] == "FYTD":
                self.assertEqual((g["current_start"], g["previous_end"]), ("2023-04-01", "2023-02-28"))
            for side in ("current", "previous"):
                start, end = (date.fromisoformat(g[side + suffix]) for suffix in ("_start", "_end"))
                selected = [(i, cents) for i, (d, key, cents) in enumerate(records, 2)
                            if start <= d <= end and key == g["group"]]
                self.assertEqual(g[side + "_evidence"], [f"S1:{i}" for i, _ in selected])
                self.assertEqual(Fraction(g[side]) * 100, sum(value for _, value in selected))

    def test_missing_group_days_cannot_inherit_aggregate_rolling_coverage(self):
        self.write("Date,Item,Amount\n2024-01-01,a,4\n2024-01-02,b,1\n2024-01-03,a,0\n2024-01-04,a,7\n")
        result = self.report(frequency="rolling", rolling_days=2)
        row = next(r for r in result["group_comparisons"] if r["period"] == "Rolling 2d" and r["group"] == "a")
        self.assertEqual((row["current"], row["previous_observed_sum"], row["previous_days"]), ("7", "4", 1))
        self.assertEqual((row["previous"], row["change_pct"], row["previous_contribution_pct"]), (None, None, None))
        self.assertEqual(row["previous_evidence"], ["S1:2"])

    def test_verified_group_comparison_rejects_replaced_row_reference(self):
        self.write("Date,Product,Amount\n2024-03-01,x,7\n2024-04-01,x,7\n")
        comparison = analytics_windows.comparison

        def wrong(*args, **kwargs):
            result = comparison(*args, **kwargs)
            if result["period"] == "QoQ":
                result["current_evidence"] = result["previous_evidence"]
            return result

        with patch.object(analytics_windows, "comparison", wrong):
            with self.assertRaisesRegex(ArithmeticError, "row membership"):
                self.report(export_path=str(self.export))
        self.assertFalse(self.export.exists())


if __name__ == "__main__":
    unittest.main()
