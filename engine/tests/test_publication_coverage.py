"""Independent checks for the final workbook population and branch accounting."""
import copy
from itertools import product
import unittest

from getittaxed import publication
from getittaxed.contracts import PlanError
from getittaxed.guided_results import delivery_rows


class CheckedWorkbookCoverage(unittest.TestCase):
    def setUp(self):
        self.target = {"sheet": "Totals", "cell": "D4"}
        self.entry = {**self.target, "kind": "output", "status": "verified"}
        self.write = {**self.target, "kind": "value", "value": "0"}

    def test_absence_is_not_a_checked_blank_or_a_last_write_wins_choice(self):
        for entries, writes in (([self.entry], []), ([self.entry, self.entry], [self.write]),
                                ([self.entry], [self.write, {**self.write, "value": 55}])):
            with self.subTest(entries=entries, writes=writes), self.assertRaises(PlanError):
                delivery_rows(entries, writes)
        for value in (0, False, None, "", "0.00"):
            projected = delivery_rows([self.entry], [{**self.write, "value": value}])
            self.assertEqual(value, projected[0][3])
            self.assertIs(type(value), type(projected[0][3]))

    def test_one_output_state_per_cell_and_no_unaccounted_write(self):
        states = ("verified", "unresolved", "no_matching_records")
        for a, b in product(states, repeat=2):
            entries = [{**self.entry, "status": state} for state in (a, b)]
            with self.subTest(a=a, b=b), self.assertRaises(PlanError):
                delivery_rows(entries, [self.write])
        for extra in ({"sheet": "Another"}, {"cell": "D5"}):
            with self.subTest(extra=extra), self.assertRaises(PlanError):
                delivery_rows([self.entry], [self.write, {**self.write, **extra}])
        # An unresolved cell outside the authorized table can be left untouched.
        self.assertEqual(None, delivery_rows([{**self.entry, "status": "unresolved"}], [])[0][3])

    def test_partial_and_disputed_outputs_cannot_enter_the_filled_count(self):
        for status, value in product(("verified", "unresolved", "no_matching_records"),
                                     ("", None, False, 0, "0.01", "-1")):
            for formula in (True, False):
                write = ({**self.write, "kind": "formula", "value": "=1-1", "cached_value": value}
                         if formula else {**self.write, "value": value})
                projected = delivery_rows([{**self.entry, "status": status}], [write])
                self.assertEqual(value if status == "verified" else None, projected[0][3])

    def test_branch_population_exhaustive(self):
        for verified, unknown, empty, preserved in product(range(3), repeat=4):
            requested = verified + unknown + empty
            for bad_required, bad_total in product((-1, 0, 1), repeat=2):
                counts = dict(verified_cells=verified, unresolved_cells=unknown, no_matching_cells=empty,
                              preserved_cells=preserved, required_cells=requested+bad_required,
                              accounted_cells=requested+preserved+bad_total)
                expected = bool(requested and not unknown and not bad_required and not bad_total)
                self.assertEqual(expected, publication.complete_counts(counts), counts)

    def test_exact_branch_population_even_if_an_issue_list_is_empty(self):
        good = {"index": 0, "report": "A.xlsx", "status": "verified", "issues": [],
                "summary": dict(accounted_cells=4, preserved_cells=2, verified_cells=1,
                                required_cells=2, no_matching_cells=1, unresolved_cells=0)}
        other = {**good, "index": 1, "report": "B.xlsx"}
        self.assertTrue(publication.complete_reports([other, good], 2))
        self.assertFalse(publication.complete_reports([], 0))
        self.assertFalse(publication.complete_reports([good], 2))
        for key, bad in (("index", 0), ("index", 2), ("report", "A.xlsx"), ("report", None),
                         ("status", "partial"), ("status", "failed"), ("status", "waiting"),
                         ("issues", [{"category": "missing"}])):
            self.assertFalse(publication.complete_reports([good, {**other, key: bad}], 2), (key, bad))
        for field in good["summary"]:
            for bad in (True, -1, 0.1, "1", None):
                changed = copy.deepcopy(good)
                changed["summary"][field] = bad
                self.assertFalse(publication.complete_reports([changed, other], 2), (field, bad))
