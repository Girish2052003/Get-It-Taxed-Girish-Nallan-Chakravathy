"""Lossless rich workbook pages and page-local reference admission."""
import copy
import json
import unittest

from getittaxed.contracts import PlanError, canonical, fingerprint
from getittaxed.planning_context import PlanningDocuments, expand_sheet_entry, sheet_records, wire_size
from getittaxed.template_references import TemplateReferences


class CompactPlanning(unittest.TestCase):
    def setUp(self):
        def style(i):
            return {"style": i, "number_format_style": i, "number_format": "0.00%" if i else "General",
                    "number_format_id": i, "number_format_status": "resolved", "number_format_source": "cell"}
        cells = [{"address": f"A{i}", "value": f"Revenue 海  {i}\n" if i % 4 else None,
                  "formula": None if i % 4 else f"=SUM(C{i}:F{i})", **style(i % 3)} for i in range(1, 150)]
        cells.extend({"address": f"B{i}", "value": None, "formula": None, **style(i % 8)}
                     for i in range(1, 921))
        self.sheet = {"name": "New template", "cells": cells, "number_format_defaults": {
            "rows": [{"row": i, "style": i % 4} for i in range(1, 20)],
            "columns": [{"min": i, "max": i+3, "style": i} for i in range(1, 12)]},
            "formatted_ranges": [{"columns": [i, i+2], **style(i)} for i in range(1, 14)],
            "instructions": [{"kind": "comment", "cell": "B7", "text": "Preserve  whitespace."}]}
        self.template = {"sheets": [self.sheet], "sha256": fingerprint(self.sheet)}

    def test_lossless_inverse_across_page_sizes_with_repeated_formats(self):
        original = list(sheet_records(self.sheet, TemplateReferences(self.template["sha256"])))
        for limit in (2048, 11000, 22000):
            docs = PlanningDocuments(self.template, {}, limit)
            pages = docs.docs["sheet:New template"]
            self.assertTrue(all(wire_size(page) <= limit for page in pages))
            self.assertLess(wire_size(pages), wire_size(original))
            decoded = [item for page in json.loads(json.dumps(pages)) for entry in page
                       for item in expand_sheet_entry(entry)]
            self.assertEqual(canonical(decoded), canonical(original))
        self.assertEqual(self.template["sha256"], fingerprint(self.sheet))

    def test_only_complete_delivered_originals_can_authorize_handles(self):
        docs = PlanningDocuments(self.template, {}, 2048)
        name = "sheet:New template"
        pages = [docs.read(name, i+1) for i in range(len(docs.docs[name]))]
        page = next(p for p in pages if any("fields" in entry and "ref_id" in entry["fields"]
                                            for entry in p["entries"]))
        record = next(r for entry in page["entries"] for r in expand_sheet_entry(entry) if "ref_id" in r)
        proposal = {"scope": {}, "requirements": [{"refs": [{"ref_id": record["ref_id"]}]}]}
        result = docs.resolve_inventory_references(proposal, [page], [])
        self.assertEqual(result["requirements"][0]["refs"][0]["cell"], record["cell"]["address"])
        with self.assertRaisesRegex(PlanError, "complete original"):
            docs.resolve_inventory_references(proposal, [p for p in pages if p is not page], [])
        changed = copy.deepcopy(page)
        next(e for e in changed["entries"] if "shared" in e)["shared"]["cell.style"] = 999
        with self.assertRaisesRegex(PlanError, "differs from"):
            docs.resolve_inventory_references(proposal, [changed], [])
