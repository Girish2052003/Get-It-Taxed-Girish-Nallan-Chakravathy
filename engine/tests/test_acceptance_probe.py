import importlib.util
import tempfile
import unittest
from pathlib import Path

from getittaxed import relations, sources
from openpyxl import Workbook
from engine.tests.source_layout_fixture import source_header

script = Path(__file__).resolve().parents[2] / "scripts" / "acceptance_probe.py"
spec = importlib.util.spec_from_file_location("acceptance_probe", script)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class IndependentProbeTests(unittest.TestCase):
    def test_exact_xml_aggregate_headings_row_membership_and_independent_oracle(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "sources"
            source.mkdir()
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.title = "Stock"
            for row in (
                ["Entry register"],
                ["Ref", "Category", "Quantity"],
                ["a", "bin", "0.10"],
                ["b", "bin", "0.20"],
                [None, "Total", "99.5"],
            ):
                worksheet.append(row)
            workbook.save(source / "rows.xlsx")
            template = Workbook()
            text = "Group by category. Each detail row must have a Ref. Omit summary rows with a blank Ref."
            template.active["A1"] = text
            layout = "The Entry register title and Ref, Category, Quantity heading row are structural source rows."
            template.active["A2"] = layout
            template.save(base / "check.xlsx")
            inventory = sources.index_sources(source, base / "cache")
            ref = {"sheet": "Sheet", "cell": "A1", "text": text}
            header_ref = {"sheet": "Sheet", "cell": "A2", "text": layout}
            measures = [
                {"heading": "N", "aggregate": "count"},
                {"heading": "Units", "aggregate": "sum", "field": "Q"},
            ]
            op = {
                "relation": {
                    "type": "source",
                    "table_id": inventory["tables"][0]["id"],
                    "header": source_header(["Ref", "Category", "Quantity"], header_ref, row=2,
                        preamble=[{"row": 1, "mode": "header", "cells": [{"column": 1, "value": "Entry register"}]}]),
                    "fields": {"Ref": "Ref", "K": "Category", "Q": "Quantity"},
                    "detail_key": {
                        "fields": ["Ref"],
                        "requirement": ref,
                        "exclude_roles": ["ambiguous_summary"],
                    },
                },
                "group_by": ["K"],
                "measures": measures,
            }
            task = {
                "id": "measure",
                "target": "B4",
                "sheet": "Sheet",
                "depends_on": [],
                "kind": "aggregate",
                "operation": op,
                "requirement_refs": [ref, header_ref],
            }
            oracle = {
                "sources": [
                    {
                        "path": "rows.xlsx",
                        "sheet": "Stock",
                        "header_row": 2,
                        "fields": {"Ref": "Ref", "K": "Category", "Q": "Quantity"},
                        "cells": [{"cell": "A1", "text": "Entry register"}],
                    }
                ],
                "required_fields": ["Ref"],
                "group_by": ["K"],
                "measures": measures,
                "skip_labeled_totals": {"label_field": "K", "labels": ["Total"], "blank_fields": ["Ref"]},
            }
            context = {
                "inventory": inventory,
                "verified_catalog_sha256": relations.verify_catalog(inventory),
                "scope": {},
                "template_path": str(base / "check.xlsx"),
            }
            case = {"id": "detail", "task": task, "oracle": oracle}
            report = probe.compare(case, context)
            self.assertTrue(report["passed"], report)
            self.assertEqual((2, 1), (report["oracle_records"], report["oracle_groups"]))
            # A different raw worksheet range cannot inherit the engine's success.
            oracle["sources"][0]["last_row"] = 3
            report = probe.compare(case, context)
            self.assertTrue(report["verified"])
            self.assertFalse(report["physical_row_hash_membership_match"])
            self.assertFalse(report["values_match"])
