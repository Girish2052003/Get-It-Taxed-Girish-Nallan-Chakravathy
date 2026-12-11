"""Renamed synthetic identity references use the shared, verified relation core."""
from __future__ import annotations

import copy
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from getittaxed import contracts, execution, sources
from engine.tests.source_layout_fixture import source_header


class IdentityConsensusTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "source"
        self.data.mkdir()
        self.template = self.root / "current.xlsx"
        self.caption = (
            "Match exact text code, item name and pack. Normalize item names and packs by LOWER(TRIM(value)); "
            "retain leading zeros in text codes. Manufacturer references must agree after case and whitespace "
            "normalization; retain the first source literal name and every corroborating source. "
            "Use only references effective on or before 2026-04-30 from the active issuer and branch. "
            "Show requested code, quantity and manufacturer. A missing or conflicting manufacturer is unresolved."
        )
        layout = "Every source export starts with the column heading row; exclude that explicitly bound structural row."
        workbook = Workbook()
        workbook.active.title = "Review"
        workbook.active["A1"], workbook.active["A2"] = self.caption, layout
        workbook.save(self.template)
        workbook.close()
        self.refs = [{"sheet": "Review", "cell": "A1", "text": self.caption},
                     {"sheet": "Review", "cell": "A2", "text": layout}]
        self.layouts = {}
        self.requests = [["001", "Synthetic product", "Box", "12"], ["002", "Another product", "Tray", "7"]]
        self.reference_rows = [["001", "SYNTHETIC  PRODUCT", "BOX", "Example Works", "Synthetic issuer", "North", "2026-04-30"],
                               ["001", "Synthetic product", "Box", "example   WORKS", "Synthetic issuer", "North", "2026-04-30"],
                               ["002", "Another product", "Tray", "Other Works", "Synthetic issuer", "North", "2026-04-29"]]

    def source(self, name, columns, rows):
        self.layouts[name] = columns
        with (self.data / name).open("w", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerows([columns, *rows])

    def prepare(self):
        self.source("requests.csv", ["Requested code", "Description", "Unit pack", "Units", "Requested issuer", "Requested branch"],
                    [[*row, "Synthetic issuer", "North"] for row in self.requests])
        self.source("references.csv", ["Article", "Product", "Size", "Maker", "Issuer", "Location", "Effective"], self.reference_rows)
        inventory = sources.index_sources(self.data, self.root / "evidence")
        self.tables = {table["path"]: table for table in inventory["tables"]}
        self.context = {"inventory": inventory, "scope": {"company": "Synthetic issuer", "branch": "North"},
                        "template_path": str(self.template)}

    def leaf(self, filename, fields, **options):
        return {"type": "source", "table_id": self.tables[filename]["id"],
                "header": source_header(self.layouts[filename], self.refs[1]), "fields": fields, **options}

    def task(self):
        request = self.leaf("requests.csv", {"Code": "Requested code", "Name": "Description", "Pack": "Unit pack", "Quantity": "Units",
            "RequestedIssuer": "Requested issuer", "RequestedBranch": "Requested branch"},
            scope_fields={"company": "RequestedIssuer", "branch": "RequestedBranch"})
        reference = self.leaf("references.csv", {"RefCode": "Article", "RefName": "Product", "RefPack": "Size",
            "Manufacturer": "Maker", "AuditIssuer": "Issuer", "Branch": "Location", "Date": "Effective"},
            scope_fields={"company": "AuditIssuer", "branch": "Branch"})
        # The projection retains identity and literal data while applying a
        # current, explicitly cited reference cutoff. It does not infer a rate.
        reference = {"type": "project", "input": reference,
            "filters": [{"field": "Date", "op": "le", "value": "2026-04-30", "value_type": "date"}],
            "columns": [{"heading": "RefCode", "field": "RefCode", "value_type": "text"},
                        {"heading": "RefName", "expression": "LOWER(TRIM([RefName]))", "value_type": "text"},
                        {"heading": "RefPack", "expression": "LOWER(TRIM([RefPack]))", "value_type": "text"},
                        {"heading": "Manufacturer", "field": "Manufacturer", "value_type": "text"}]}
        request = {"type": "project", "input": request,
            "columns": [{"heading": "Code", "field": "Code", "value_type": "text"},
                        {"heading": "Name", "expression": "LOWER(TRIM([Name]))", "value_type": "text"},
                        {"heading": "Pack", "expression": "LOWER(TRIM([Pack]))", "value_type": "text"},
                        {"heading": "Quantity", "field": "Quantity", "value_type": "decimal"}]}
        consensus = {"type": "group", "input": reference, "group_by": ["RefCode", "RefName", "RefPack"], "partial_measure_contract": 1,
                     "measures": [{"heading": "Manufacturer", "aggregate": "single", "field": "Manufacturer",
                                   "value_type": "text", "comparison": "case_whitespace"}]}
        relation = {"type": "join", "left": request, "right": consensus, "how": "left", "cardinality": "many_to_one",
                    "on": [{"left": left, "right": right, "type": "text"}
                           for left, right in (("Code", "RefCode"), ("Name", "RefName"), ("Pack", "RefPack"))]}
        return {"id": "identity", "sheet": "Review", "target": "B3", "kind": "table", "depends_on": [],
                "requirement_refs": self.refs, "operation": {"type": "table", "relation": relation, "partial_output_contract": 1,
                    "include_headers": False, "columns": [{"heading": "Code", "field": "Code"},
                        {"heading": "Quantity", "field": "Quantity", "value_type": "decimal"},
                        {"heading": "Manufacturer", "field": "Manufacturer", "value_type": "text"}]}}

    def execute(self, expected_status):
        task = self.task()
        result = execution.execute_task(task, self.context)
        self.assertEqual(expected_status, result["status"], {key: result.get(key) for key in ("status", "category", "reason", "value")})
        self.assertTrue(execution.verify_task(task, result, self.context)["passed"], result)
        self.assertTrue((contracts.valid_partial_result if expected_status == "partial" else contracts.valid_result)(result))
        return task, result

    def test_exact_consensus_retains_literal_and_all_corroborating_rows(self):
        self.prepare()
        task, result = self.execute("computed")
        self.assertEqual([["001", "12", "Example Works"], ["002", "7", "Other Works"]], result["value"])
        self.assertEqual(3, len(result["evidence"]["selected_rows"][0]))
        with patch("getittaxed.relations.join_pairs", side_effect=AssertionError("Execution path must not verify itself")), \
             patch("getittaxed.relation_stages.group_rows", side_effect=AssertionError("Execution path must not verify itself")):
            self.assertTrue(execution.verify_task(task, result, self.context)["passed"])
        forged = copy.deepcopy(result)
        forged["evidence"]["selected_rows"][0].pop()
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_disagreement_withholds_only_disputed_manufacturer_and_keeps_good_identity(self):
        self.reference_rows[1][3] = "Conflicting Works"
        self.prepare()
        task, result = self.execute("partial")
        self.assertEqual(["D3"], [cell["cell"] for cell in result["unresolved_cells"]])
        self.assertEqual([["002", "7", "Other Works"]], result["value"][1:])
        known = {write["cell"]: write["value"] for write in result["writes"]}
        self.assertEqual({"B3": "001", "C3": "12", "B4": "002", "C4": "7", "D4": "Other Works"}, known)
        forged = copy.deepcopy(result)
        forged["unresolved_cells"][0]["reason"] = "An unsupported substitute explanation"
        self.assertFalse(execution.verify_task(task, forged, self.context)["passed"])

    def test_foreign_issuer_branch_and_future_rows_cannot_vote_in_consensus(self):
        for field, value in ((4, "Other issuer"), (5, "South"), (6, "2026-05-01")):
            row = self.reference_rows[0].copy()
            row[3], row[field] = "Unrelated manufacturer", value
            self.reference_rows.append(row)
        self.prepare()
        _, result = self.execute("computed")
        self.assertEqual("Example Works", result["value"][0][2])
        self.assertEqual(3, len(result["evidence"]["selected_rows"][0]))
        reference_stage = next(stage for stage in result["evidence"]["stages"]
                               if stage.get("type") == "project" and "excluded_rows" in stage)
        self.assertEqual(1, sum(len(rows) for rows in reference_stage["excluded_rows"].values()))

    def test_leading_zero_and_pack_are_identity_not_fuzzy_hints(self):
        self.requests = [["1", "Synthetic product", "Box", "12"], ["001", "Synthetic product", "Box of 10", "4"]]
        self.prepare()
        _, result = self.execute("partial")
        self.assertEqual({"D3", "D4"}, {cell["cell"] for cell in result["unresolved_cells"]})
        self.assertEqual(4, len(result["writes"]))

    def test_private_characterization_is_pinned_and_contains_only_synthetic_observations(self):
        root = Path(__file__).resolve().parents[2]
        value = json.loads((root / "docs/specs/legacy-identity-characterization-v1.json").read_text())
        claimed = value.pop("sha256")
        actual = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(claimed, actual)
        self.assertEqual(18, value["case_count"])
        self.assertTrue(value["passed"] and all(case["passed"] for case in value["cases"].values()))
        self.assertEqual(7, len(value["anchors"]))
        self.assertEqual("8ee4bc57dab6d7a536c9892997c8df67de72203081a7b4b73731c985d7925130", value["source_sha256"])


if __name__ == "__main__":
    unittest.main()
