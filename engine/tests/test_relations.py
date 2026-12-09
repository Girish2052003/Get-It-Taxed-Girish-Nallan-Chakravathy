import copy
import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import contracts, execution, sources
from openpyxl import Workbook
from engine.tests.source_layout_fixture import source_header, with_headers
from getittaxed.relation_schema import relation_specs, schema_family_id


class RelationCases(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "source"
        self.data.mkdir()
        self.book = self.root / "template.xlsx"
        self.layouts = {}
        self.requirement("List groups whose sum exceeds 100. Use the same calendar month plus 3 months.")

    def requirement(self, statement):
        book = Workbook()
        book.active.title = "Report"
        book.active["A1"] = statement
        layout = "Source exports use a column heading row and any explicitly bound preceding report title, company or period metadata. Exclude only those declared structural rows."
        book.active["A2"] = layout
        book.save(self.book)
        self.header_ref = {"sheet": "Report", "cell": "A2", "text": layout}
        self.refs = [{"sheet": "Report", "cell": "A1", "text": statement}, self.header_ref]

    def source(self, name, columns, *rows, header_row=1):
        authored = [columns, *rows]
        self.layouts[name] = source_header(authored[header_row - 1], self.header_ref, row=header_row,
            preamble=[{"row": number, "mode": "header",
                       "cells": [{"column": column, "value": value} for column, value in enumerate(values, 1)
                                 if value is not None and value != ""]}
                      for number, values in enumerate(authored[:header_row - 1], 1)])
        with (self.data / name).open("w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows([columns, *rows])

    def index(self, **scope):
        inv = sources.index_sources(self.data, self.root / "index")
        self.ctx = {"scope": scope, "inventory": inv, "template_path": str(self.book)}
        self.tables = {t["path"]: t for t in inv["tables"]}

    def leaf(self, filename, **fields):
        return {
            "type": "source",
            "table_id": self.tables[filename]["id"],
            "header": copy.deepcopy(self.layouts[filename]),
            **({"fields": fields} if fields else {}),
        }

    def run_query(self, kind, op, ok=True):
        declarations = {}
        if "table_id" in op:
            table = next(t for t in self.tables.values() if t["id"] == op["table_id"])
            declarations[table["id"]] = self.layouts[table["path"]]
        for node in relation_specs(op.get("relation")):
            if node["type"] != "family" or "header" in node:
                continue
            layouts = {contracts.canonical({k: v for k, v in self.layouts[table["path"]].items() if k != "requirement"})
                       for table in self.tables.values() if schema_family_id(table) == node["family_id"]}
            import json
            declarations[node["family_id"]] = {"layouts": [json.loads(value) for value in sorted(layouts)],
                                                "requirement": self.header_ref}
        operation = with_headers(op, declarations) if declarations else copy.deepcopy(op)
        task = {
            "id": "test",
            "sheet": "Report",
            "target": "B3",
            "kind": kind,
            "depends_on": [],
            "requirement_refs": self.refs,
            "operation": operation,
        }
        result = execution.execute_task(task, self.ctx)
        if ok:
            self.assertEqual("computed", result["status"], result)
            proof = execution.verify_task(task, result, self.ctx)
            self.assertTrue(proof["passed"], proof)
            self.assertTrue(contracts.valid_result(result), result)
        else:
            self.assertEqual("unresolved", result["status"], result)
        return task, result

    def test_population_omission_rejected_and_explicit_family_or_union_reconciles(self):
        self.source("a.csv", ["ID", "Value"], ["001", "100"])
        self.source("b.csv", ["Value", "ID"], ["200", "002"])
        self.index()
        op = {"aggregate": "sum", "field": "Value", "table_id": self.tables["a.csv"]["id"]}
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        del op["table_id"]
        op["relation"] = {"type": "union", "inputs": [self.leaf("a.csv"), self.leaf("b.csv")]}
        task, result = self.run_query("aggregate", op)
        self.assertEqual("300", result["value"])
        self.assertNotEqual(*result["evidence"]["selected_rows"])
        for field in ("inputs", "selected_rows", "source_count"):
            forged = copy.deepcopy(result)
            forged["evidence"][field] = []
            self.assertFalse(execution.verify_task(task, forged, self.ctx)["passed"])
        from getittaxed.relations import schema_family_id

        op["relation"] = {"type": "family", "family_id": schema_family_id(self.tables["a.csv"])}
        self.assertEqual("300", self.run_query("aggregate", op)[1]["value"])

    def test_renamed_union_scope_keyed_dedup_having_and_empty_groups(self):
        self.source("one.csv", ["Dept", "Key", "Qty"], ["A", "01", "60"], ["A", "02", "40"])
        self.source(
            "two.csv", ["q", "unit", "code"], ["110", "A", "03"], ["60", "A", "01"], ["500", "B", "07"]
        )
        self.index(branch="Alpha", branch_aliases=["A"])
        rel = {
            "type": "union",
            "inputs": [
                self.leaf("one.csv", location="Dept", code="Key", amount="Qty"),
                self.leaf("two.csv", location="unit", code="code", amount="q"),
            ],
            "types": {"code": "text", "amount": "decimal"},
        }
        op = {
            "relation": rel,
            "scope_fields": {"branch": "location"},
            "aggregate": "sum",
            "field": "amount",
            "group_by": ["location"],
            "deduplicate_by": ["code"],
            "having": [{"field": "$aggregate", "op": "gt", "value": "100"}],
        }
        _, result = self.run_query("aggregate", op)
        self.assertEqual([["location", "sum"], ["A", "210"]], result["value"])
        self.assertEqual(1, len(result["evidence"]["excluded_rows"]["duplicate"]))
        op["having"][0]["op"] = "lt"
        op["include_headers"] = False
        _task, result = self.run_query("aggregate", op)
        self.assertEqual([], result["value"])
        self.assertEqual("no_matching_records", result["outcome"])
        self.assertEqual(3, result["evidence"]["matching_records"])
        op["having"][0]["value"] = "7000"
        self.assertEqual("ungrounded_requirement", self.run_query("aggregate", op, False)[1]["category"])

    def test_join_pairs_multiplicity_identity_and_unmatched_rows(self):
        self.source("left.csv", ["Identity", "Quantity"], ["01", "2"], ["01", "3"], ["08", "1"])
        self.source("right.csv", ["Key", "Rate"], ["01", "7"], ["09", "1"])
        self.index()
        rel = {
            "type": "join",
            "left": self.leaf("left.csv"),
            "right": self.leaf("right.csv"),
            "how": "inner",
            "cardinality": "many_to_one",
            "on": [{"left": "Identity", "right": "Key", "type": "text"}],
        }
        op = {"relation": rel, "aggregate": "count"}
        for how, amount in [("inner", 2), ("left", 3), ("full", 4), ("semi", 2), ("anti", 1)]:
            rel["how"] = how
            task, result = self.run_query("aggregate", op)
            self.assertEqual(str(amount), result["value"])
            join = result["evidence"]["joins"][0]
            self.assertEqual(
                (2, 1, 1), (len(join["pairs"]), len(join["unmatched_left"]), len(join["unmatched_right"]))
            )
            forged = copy.deepcopy(result)
            forged["evidence"]["joins"][0]["pairs"].pop()
            self.assertFalse(execution.verify_task(task, forged, self.ctx)["passed"])
        rel["how"] = "inner"
        rel["cardinality"] = "one_to_one"
        self.assertEqual("contradictory", self.run_query("aggregate", op, False)[1]["category"])
        self.source("right.csv", ["Key", "Rate"], ["01", "7"], ["01", "9"])
        self.index()
        rel["right"] = self.leaf("right.csv")
        rel["cardinality"] = "many_to_many"
        self.ctx["settings"] = {"relation_max_rows": 3}
        self.assertEqual("resource_limit", self.run_query("aggregate", op, False)[1]["category"])

    def test_join_scope_proof_and_independent_reconstruction(self):
        self.source("l.csv", ["Dept", "ID", "Amount"], ["W", "1", "80"], ["E", "1", "60"])
        self.source("r.csv", ["Region", "ID", "Rate"], ["West", "01", "2"], ["E", "01", "5"])
        self.index(branch="West", branch_aliases=["W"])
        left = self.leaf("l.csv", L="Dept", a="ID", net="Amount")
        right = self.leaf("r.csv", R="Region", b="ID", rate="Rate")
        left["scope_fields"] = {"branch": "L"}
        right["scope_fields"] = {"branch": "R"}
        relation = {
            "type": "join",
            "how": "inner",
            "left": left,
            "right": right,
            "cardinality": "one_to_one",
            "on": [{"left": "a", "right": "b", "type": "decimal"}],
        }
        op = {"relation": relation, "columns": [{"heading": "Product", "expression": "[net]*[rate]"}]}
        task, result = self.run_query("table", op)
        self.assertEqual([["Product"], ["160"]], result["value"])
        with (
            patch("getittaxed.relations.join_pairs", side_effect=AssertionError),
            patch.object(execution, "choose", side_effect=AssertionError),
        ):
            self.assertTrue(execution.verify_task(task, result, self.ctx)["passed"])
        del right["scope_fields"]
        self.assertEqual("ambiguous", self.run_query("table", op, False)[1]["category"])

    def test_legacy_grouped_empty_population_is_valid_tabular_output(self):
        self.source("l.csv", ["Name", "Price"], ["cat", "1"])
        self.index()
        op = {
            "table_id": self.tables["l.csv"]["id"],
            "group_by": ["Name"],
            "aggregate": "count",
            "filters": [{"field": "Name", "op": "eq", "value": "dog"}],
            "include_headers": False,
        }
        _, result = self.run_query("aggregate", op)
        self.assertEqual([], result["writes"])
        self.assertTrue(contracts.query_is_tabular(op))
        self.assertEqual(2, contracts.query_output_width(op))

    def test_metadata_scope_preamble_folder_interval_and_as_of(self):
        for folder, opening, amount in (
            ("West", "Northwind", "105"),
            ("East", "Northwind", "801"),
            ("Else", "Another", "910"),
        ):
            (self.data / folder).mkdir()
            self.source(
                folder + "/rows.csv",
                [opening],
                ["FROM:01-Apr-26 TO:30-Sep-2026"],
                ["Company", "Amount"],
                ["Different manufacturer", amount],
                header_row=3,
            )
        self.index(company="Northwind", branch="West", period_start="2026-04-01", period_end="2026-09-30")
        from getittaxed.relations import query_scope_inputs, schema_family_id

        family = {
            "type": "family",
            "family_id": schema_family_id(self.tables["West/rows.csv"]),
            "scope_evidence": {
                "company": {"kind": "preamble", "row": 1, "column": 1},
                "branch": {"kind": "path_component", "index": 0},
                "date": {"kind": "preamble", "row": 2, "column": 1, "mode": "interval"},
            },
        }
        op = {"relation": family, "aggregate": "sum", "field": "Amount"}
        bindings = query_scope_inputs(op, self.ctx["inventory"])
        self.assertEqual({"West", "East", "Else"}, {x["scope_values"]["branch"] for x in bindings})
        _task, result = self.run_query("aggregate", op)
        self.assertEqual("105", result["value"])
        self.assertEqual([4, 4, 4], [t["row_count"] for t in result["evidence"]["inputs"]])
        self.assertEqual([4], next(t for t in result["evidence"]["inputs"] if t["path"] == "West/rows.csv")["selected_rows"])
        self.ctx["scope"]["period_start"] = "2026-05-01"
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        for path in self.data.rglob("rows.csv"):
            path.write_text(path.read_text().replace("FROM:01-Apr-26 TO:30-Sep-2026", "AS ON:30-Sep-2026"))
            self.layouts[path.relative_to(self.data).as_posix()]["preamble"][1]["cells"][0]["value"] = "AS ON:30-Sep-2026"
        self.index(company="Northwind", branch="West", period_start="2026-05-01", period_end="2026-09-30")
        family["scope_evidence"]["date"]["mode"] = "as_of_end"
        self.assertEqual("105", self.run_query("aggregate", op)[1]["value"])
        self.ctx["scope"]["period_end"] = "2026-10-01"
        self.assertEqual("missing", self.run_query("aggregate", op, False)[1]["category"])

    def test_classification_requires_actual_distinguishing_labels_and_this_requirement(self):
        self.source("a.csv", ["Outbound orders"], ["ID", "Value"], ["1", "100"], header_row=2)
        self.source("b.csv", ["Return credits"], ["ID", "Value"], ["1", "200"], header_row=2)
        self.index()
        self.requirement("Calculate the total Value of Outbound orders.")
        rule = {
            "table_id": self.tables["b.csv"]["id"],
            "reason": "different_dataset",
            "requirement": self.refs[0],
            "selected": {
                "table_id": self.tables["a.csv"]["id"],
                "kind": "preamble",
                "value": "Outbound orders",
            },
            "candidate": {"kind": "preamble", "value": "Return credits"},
        }
        op = {
            "table_id": self.tables["a.csv"]["id"],
            "field": "Value",
            "aggregate": "sum",
            "population_exclusions": [rule],
        }
        task, result = self.run_query("aggregate", op)
        self.assertEqual("100", result["value"])
        self.assertEqual(1, len(result["evidence"]["population_exclusions"]))
        rule["candidate"]["value"] = "Invented"
        self.assertEqual("ungrounded_requirement", self.run_query("aggregate", op, False)[1]["category"])
        rule["selected"].update(kind="header", value="Value")
        rule["candidate"].update(kind="header", value="ID")
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        forged = copy.deepcopy(self.ctx)
        forged["inventory"]["tables"][0]["metadata"]["preamble"][0]["values"][0] = "Forged"
        self.assertFalse(execution.verify_task(task, result, forged)["passed"])

    def test_multiple_measures_and_offset_grounding(self):
        self.source(
            "r.csv",
            ["Unit", "Day", "Date", "Qty"],
            ["a", "2026-04-01", "2026-04-01", "10"],
            ["a", "2026-04-02", "2026-07-01", "31"],
            ["b", "2026-04-03", "2026-08-03", "7"],
        )
        self.index(period_start="2026-04-01", period_end="2026-09-30")
        self.requirement(
            "Keep groups with count greater than 1. Check dates through three months after period start."
        )
        op = {
            "table_id": self.tables["r.csv"]["id"],
            "scope_fields": {"date": "Day"},
            "group_by": ["Unit"],
            "measures": [
                {"heading": "n", "aggregate": "count"},
                {"heading": "total", "aggregate": "sum", "field": "Qty"},
            ],
            "having": [{"field": "n", "op": "gt", "value": "1"}],
            "filters": [
                {
                    "field": "Date",
                    "op": "le",
                    "value_type": "date",
                    "value": {"base": "period_start", "months": 3},
                }
            ],
        }
        _task, result = self.run_query("aggregate", op)
        self.assertEqual([["Unit", "n", "total"], ["a", "2", "41"]], result["value"])
        self.assertEqual(3, contracts.query_output_width(op))
        self.requirement("Keep groups with count greater than 1. Check 3 invoices.")
        self.assertEqual("ungrounded_requirement", self.run_query("aggregate", op, False)[1]["category"])

    def test_changed_heading_omission_excess_duplicate_union_and_known_outer_null(self):
        self.source("first.csv", ["Serial", "Net"], ["1", "100"])
        self.source("second.csv", ["Serial", "Total"], ["5", "200"])
        self.index()
        op = {"table_id": self.tables["first.csv"]["id"], "aggregate": "sum", "field": "Net"}
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        left, right = (
            self.leaf("first.csv", a="Serial", net="Net"),
            self.leaf("second.csv", b="Serial", value="Total"),
        )
        op = {"relation": {"type": "union", "inputs": [left, left]}, "aggregate": "count"}
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        op = {
            "relation": {
                "type": "join",
                "left": left,
                "right": right,
                "how": "left",
                "cardinality": "one_to_one",
                "on": [{"left": "a", "right": "b", "type": "text"}],
            },
            "columns": [{"heading": "ref", "field": "b", "nullable": True}],
            "include_headers": False,
        }
        self.assertEqual([[None]], self.run_query("table", op)[1]["value"])
        del op["columns"][0]["nullable"]
        self.assertEqual("missing", self.run_query("table", op, False)[1]["category"])

    def test_verifier_rejects_wrong_count_index_and_altered_column_maps(self):
        self.source("first.csv", ["Code", "Qty"], ["a", "1"], ["b", "9"])
        self.index()
        op = {"relation": self.leaf("first.csv", C="Code", N="Qty"), "aggregate": "count"}
        task, result = self.run_query("aggregate", op)
        forged = copy.deepcopy(result)
        forged["writes"][0]["value"] = forged["value"] = "1"
        self.assertFalse(execution.verify_task(task, forged, self.ctx)["passed"])
        self.tables["first.csv"]["row_count"] += 1
        self.assertFalse(execution.verify_task(task, result, self.ctx)["passed"])
        self.tables["first.csv"]["row_count"] -= 1
        self.tables["first.csv"]["metadata"]["column_positions"] = {"Code": 2, "Qty": 1}
        self.assertFalse(execution.verify_task(task, result, self.ctx)["passed"])

    def test_interval_partition_gap_and_covering_union(self):
        for name, end in (("a.csv", "2026-03-31"), ("b.csv", "2026-06-30")):
            start = "2026-01-01" if name == "a.csv" else "2026-04-02"
            self.source(name, [f"{start} to {end}"], ["Key", "Amount"], [name, "120"], header_row=2)
        self.index(period_start="2026-01-01", period_end="2026-06-30")
        from getittaxed.relations import schema_family_id

        family = {
            "type": "family",
            "family_id": schema_family_id(self.tables["a.csv"]),
            "scope_evidence": {"date": {"kind": "preamble", "row": 1, "column": 1, "mode": "interval"}},
        }
        op = {"aggregate": "sum", "field": "Amount", "relation": family}
        self.assertIn("uncovered", self.run_query("aggregate", op, False)[1]["reason"])
        path = self.data / "b.csv"
        path.write_text(path.read_text().replace("2026-04-02", "2026-04-01"))
        self.layouts["b.csv"]["preamble"][0]["cells"][0]["value"] = "2026-04-01 to 2026-06-30"
        self.index(period_start="2026-01-01", period_end="2026-06-30")
        self.assertEqual("240", self.run_query("aggregate", op)[1]["value"])

    def test_real_indexed_catalog_family_scales_without_repeating_plan_fields(self):
        for i in range(64):
            self.source(f"shard-{i:02}.csv", ["Record", "Value"], ["001", "10.50"])
        self.index()
        from getittaxed.relations import schema_family_id, verify_catalog

        self.ctx["verified_catalog_sha256"] = verify_catalog(self.ctx["inventory"])
        family = {"type": "family", "family_id": schema_family_id(self.tables["shard-00.csv"])}
        op = {"relation": family, "aggregate": "sum", "field": "Value"}
        task, result = self.run_query("aggregate", op)
        self.assertEqual("672", result["value"])
        self.assertEqual(64, len({refs[0][0] for refs in result["evidence"]["selected_rows"]}))
        self.ctx["inventory"]["tables"].pop()
        self.assertFalse(execution.verify_task(task, result, self.ctx)["passed"])

    def test_numeric_literals_in_unanchored_template_instructions(self):
        from getittaxed.contracts import fingerprint

        note = {"kind": "header", "text": "Keep groups over 8", "part": "xl/worksheets/sheet1.xml"}
        template = {"sheets": [{"name": "Report", "cells": [], "instructions": [note]}]}
        op = {
            "table_id": "fixture",
            "group_by": ["Store"],
            "aggregate": "count",
            "having": [{"field": "$aggregate", "op": "gt", "value": "8"}],
        }
        task = {
            "kind": "aggregate",
            "operation": op,
            "requirement_refs": [
                {"sheet": "Report", "instruction_id": fingerprint(note), "text": note["text"]}
            ],
        }
        execution.validate_task_grounding(task, template_cells=execution.grounding_cells(template))
        task["requirement_refs"][0]["text"] = "Keep groups over 18"
        with self.assertRaises(ValueError):
            execution.validate_task_grounding(task, template_cells=execution.grounding_cells(template))

    def test_cited_detail_identifier_can_reconcile_uncertain_summary_rows_only(self):
        book = Workbook()
        for row in (
            ["Export of entries"],
            ["Description", "Invoice", "Value"],
            ["ordinary", "B1", 17],
            ["ordinary", "B2", 31],
            ["Total", None, 70],
        ):
            book.active.append(row)
        book.save(self.data / "grouped.xlsx")
        self.layouts["grouped.xlsx"] = source_header(["Description", "Invoice", "Value"], self.header_ref, row=2,
            preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Export of entries"}]}])
        self.index()
        self.requirement("Count detail entries with an Invoice; omit summary lines with blank Invoice.")
        rule = {"fields": ["Invoice"], "exclude_roles": ["ambiguous_summary"], "requirement": self.refs[0]}
        leaf = self.leaf("grouped.xlsx")
        op = {"relation": leaf, "aggregate": "sum", "field": "Value"}
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        leaf["detail_key"] = rule
        task, result = self.run_query("aggregate", op)
        self.assertEqual("48", result["value"])
        trace = result["evidence"]["inputs"][0]["detail_key_exclusions"]
        self.assertEqual(
            [(5, "ambiguous_summary", {"Invoice": None})], [(r["row"], r["role"], r["key"]) for r in trace]
        )
        forged = copy.deepcopy(result)
        forged["evidence"]["inputs"][0]["detail_key_exclusions"] = []
        self.assertFalse(execution.verify_task(task, forged, self.ctx)["passed"])
        self.requirement("Count detail entries.")
        rule["requirement"] = self.refs[0]
        self.assertEqual("ungrounded_requirement", self.run_query("aggregate", op, False)[1]["category"])
        self.requirement("Include only detail rows with an Invoice ID.")
        rule["requirement"] = self.refs[0]
        book.active["B4"] = None
        book.save(self.data / "grouped.xlsx")
        self.index()
        leaf["table_id"] = self.tables["grouped.xlsx"]["id"]
        self.assertEqual("missing", self.run_query("aggregate", op, False)[1]["category"])

    def test_multiple_active_branches_or_unbounded_sidecar_cannot_hide_scope_gap(self):
        for folder in ("East", "West"):
            (self.data / folder).mkdir()
            self.source(
                folder + "/window.csv", ["2026-01-01 to 2026-01-31"], ["ID", "Amount"], ["first", "100"], header_row=2
            )
        self.index(branches=["East", "West"])
        from getittaxed.relations import schema_family_id

        family = {
            "type": "family",
            "family_id": schema_family_id(self.tables["East/window.csv"]),
            "scope_evidence": {"branch": {"kind": "path_component", "index": 0}},
        }
        op = {"relation": family, "aggregate": "count"}
        self.assertEqual("ambiguous", self.run_query("aggregate", op, False)[1]["category"])
        self.index(branch="East", period_start="2026-01-01", period_end="2026-02-28")
        self.source("East/sidecar.csv", ["2026-02-28"], ["ID", "Amount"], ["second", "200"], header_row=2)
        self.index(branch="East", period_start="2026-01-01", period_end="2026-02-28")
        inputs = []
        for path in self.tables:
            leaf = self.leaf(path)
            mode = "as_of" if "sidecar" in path else "interval"
            leaf["scope_evidence"] = {
                "branch": {"kind": "path_component", "index": 0},
                "date": {"kind": "preamble", "row": 1, "column": 1, "mode": mode},
            }
            inputs.append(leaf)
        op["relation"] = {"type": "union", "inputs": inputs}
        self.assertIn("uncovered", self.run_query("aggregate", op, False)[1]["reason"])
