"""Section labels need independent output evidence, not just typography."""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from getittaxed import requirements, workbooks
from getittaxed.deterministic.language import parse_instruction
from getittaxed.deterministic.template_semantics import discover


class SectionLabels(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fresh.xlsx"

    def worksheet(self, label, instruction="Count records where [Run length] is above 48 in cell {target}.",
                  *, row=6, col=3, width=3, gap=0, merge_left=True, merge_right=True, match_style=False,
                  extra=False, adjacent=False, target_slot=True, duplicate=False):
        wb = Workbook()
        tab = wb.active
        label_cell = tab.cell(row, col)
        if merge_left:
            tab.merge_cells(start_row=row, end_row=row, start_column=col, end_column=col+width-1)
        label_cell.value = label
        label_cell.font = Font(name="Cambria", bold=True)
        other = col + width + gap
        if merge_right:
            tab.merge_cells(start_row=row, end_row=row, start_column=other, end_column=other+6)
        action = tab.cell(row, other)
        action.font = Font(name="Cambria", bold=True) if match_style else Font(name="Calibri", italic=True)
        target = get_column_letter(other+3) + str(row+9)
        if instruction:
            action.value = instruction.format(target=target)
        if target_slot:
            tab[target].number_format = "#,##0.000"
        if adjacent:
            tab.cell(row+1, col).number_format = "0.00"
        if extra:
            tab.cell(row, other+8).value = "Another field"
        if duplicate:
            tab.cell(row+3, col).value = f"Minimum of [Run length] in {target}."
        wb.save(self.path)
        wb.close()
        return workbooks.inspect_template(self.path), target

    def test_caption_evidence_moves_with_both_bands_and_target(self):
        forms = ("Dispatch list", "Transport record", "Vehicle review", "Turnaround check",
                 "Cold store report", "Parts lookup")
        for i, label in enumerate(forms):
            with self.subTest(label=label):
                template, dest = self.worksheet(label, row=17*i+2, col=6*i+1, width=2*i+2)
                found = discover(template)
                self.assertFalse(found.issues)
                entry, = found.scope["metadata"]["report_context"]
                self.assertEqual(entry["label"]["text"], label)
                self.assertEqual(entry["target"], dest)
                self.assertEqual(set(entry["bands"]), set(template["sheets"][0]["merged_ranges"]))
                independent, = requirements.make_manifest(template, [])["requirements"]
                self.assertEqual(independent["refs"], [entry["instruction"]])
                self.assertEqual(independent["target"], dest)
                self.assertEqual(independent["predicates"], [{"field":"Run length", "op":"gt", "value":"48"}])
                self.assertEqual(found.intents["Sheet", dest]["aggregate"], "count")

    def test_decorative_or_ambiguous_pairs_are_unresolved(self):
        for edit in (dict(gap=1), dict(extra=True), dict(merge_right=False), dict(merge_left=False),
                     dict(match_style=True), dict(adjacent=True), dict(target_slot=False), dict(duplicate=True),
                     dict(instruction=None), dict(instruction="High-value lots"), dict(instruction="Count rows"),
                     dict(instruction="Use another worksheet in {target}."),
                     dict(instruction="Count rows where [Code] is missing in {target}.")):
            with self.subTest(edit=edit):
                template, _ = self.worksheet("Service list", **edit)
                found = discover(template)
                self.assertTrue(found.issues)
                self.assertNotIn("report_context", found.scope["metadata"])

    def test_instructions_and_exclusions_cannot_become_section_labels(self):
        for label in ("List", "List [Driver]", "Please list", "Do not list", "Review list",
                      "Prepare route list", "Never list", "Invoice list only", "Exclude list",
                      "List items in D80", "Top five list", "Audit vendor list", "Account list?",
                      "Notify list", "Conditional review", "Release report", "Retain list"):
            with self.subTest(label=label):
                template, _ = self.worksheet(label)
                found = discover(template)
                self.assertNotIn("report_context", found.scope["metadata"])
                self.assertTrue(found.issues or any(
                    req["refs"][0].get("cell") == "C6" for req in found.manifest["requirements"]))

    def test_true_listing_request_survives_adjacent_scalar(self):
        template, target = self.worksheet("List [Account], [Change] in B41")
        found = discover(template)
        self.assertNotIn("report_context", found.scope["metadata"])
        self.assertEqual(found.intents["Sheet", "B41"]["kind"], "table")
        self.assertEqual(found.intents["Sheet", target]["kind"], "aggregate")

    def test_inverted_predicate_cannot_authorize_the_caption(self):
        template, target = self.worksheet("Operator list")

        def faulty_parser(text, **kwargs):
            operation = parse_instruction(text, **kwargs)
            if operation.get("filters"):
                operation["filters"][0]["op"] = "lt"
            return operation

        with patch("getittaxed.deterministic.template_semantics.parse_instruction", faulty_parser):
            found = discover(template)
        self.assertEqual(found.intents["Sheet", target]["filters"][0]["op"], "lt")
        self.assertTrue(found.issues)
        self.assertNotIn("report_context", found.scope["metadata"])

    def test_empty_or_overwritten_destination_cannot_classify_a_title(self):
        template, target = self.worksheet("Payout list", "Maximum of [Allowance] at {target}.")
        context, = discover(template).scope["metadata"]["report_context"]
        self.assertEqual(context["metric"], "max")
        for replacement in ({"value": "Manual input"}, {"formula": "=21+21"}):
            edited = copy.deepcopy(template)
            next(cell for cell in edited["sheets"][0]["cells"] if cell["address"] == target).update(replacement)
            self.assertTrue(discover(edited).issues)


if __name__ == "__main__":
    unittest.main()
