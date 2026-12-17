"""A historical formula may guide a choice, never confer authority on its own."""
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from getittaxed.workspace_clarify import clarify
from getittaxed.workbooks import digest_file

COLUMNS = ["Product", "Quantity", "Bill no", "Batch", "Selling rate", "Retail price", "Purchase rate",
           "Customer", "Product code", "Date", "Pack", "Variation in value", "Variation per unit"]
CAPTION = "Show items per invoice with selling rate below both retail price and purchase rate."


class PriorFormulaHints(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.template = self.root / "master.xlsx"
        self.report = self.root / "past.xlsx"
        master = Workbook()
        master.active.append([CAPTION])
        master.active.append(COLUMNS)
        master.save(self.template)
        master.close()

    def historical(self, changes=None, duplicate=False):
        prior = Workbook()
        tab = prior.active
        tab.title = "Old quarter"
        tab["A1"] = "Example"
        # Shift the table, swap the quantity and product, allow unrelated extra columns.
        tab.append([None, COLUMNS[1], COLUMNS[0], *COLUMNS[2:], "Branch"])
        for n in range(3, 7):
            tab.append([None, 42, "Private name", "ID", "A", 5, 12, 8, "Private party", "7", "Date", "Unit",
                        f"=$N{n} * $B{n}", f"=F${n} - H{n}", "Other"])
        for cell, value in (changes or {}).items():
            tab[cell] = value
        if duplicate:
            prior.copy_worksheet(tab)
        prior.save(self.report)
        prior.close()

    def choices(self, ref=True):
        return clarify(None, {"template_path": str(self.template), "action": "choices",
                              **({"reference_path": str(self.report)} if ref else {})})["choices"]

    def test_only_a_matching_choice_has_evidence_and_neither_file_is_changed(self):
        self.historical()
        files = [self.template, self.report]
        hashes = list(map(digest_file, files))
        base = self.choices(False)
        choices = self.choices()
        self.assertEqual(len(base), 4)
        match, = [c for c in choices if c.get("reference_rows")]
        self.assertEqual(match["label"], "Selling rate minus purchase rate")
        self.assertEqual(match["reference_rows"], 4)
        self.assertEqual(match["reference_sha256"], hashes[1])
        self.assertNotIn("Private", str(choices))
        self.assertEqual([c["instruction"] for c in base], [c["instruction"] for c in choices])
        self.assertEqual(hashes, list(map(digest_file, files)))

    def test_direction_and_reference_are_read_from_current_formulas(self):
        self.historical({f"N{n}": f"=G{n}-F{n}" for n in range(3, 7)})
        match, = [c for c in self.choices() if c.get("reference_rows")]
        self.assertEqual(match["label"], "Retail price minus selling rate")

    def test_no_hint_for_ambiguous_partial_external_or_unrelated_rows(self):
        base = self.choices(False)
        for changes in ({"M4": None}, {"N6": "=H6-F6"}, {"N4": "=F5-H5"}, {"M4": "=B4+N4"},
                        {"N3": "=[Old]Sheet1!F3-H3"}, {"N4": 4}, {"G2": "Selling rate"},
                        {"M5": "=N5 * B5 + 2"}, {"N4": "=F4-$$H4"}):
            with self.subTest(change=changes):
                self.historical(changes)
                self.assertEqual(self.choices(), base)
        self.historical(duplicate=True)
        self.assertEqual(self.choices(), base)
