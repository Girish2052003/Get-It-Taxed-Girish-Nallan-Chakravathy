"""Public review cannot lose or misrepresent the origin of partial and rejected cells."""
from copy import deepcopy
import itertools
import unittest
from unittest.mock import patch

from getittaxed.audit_review import _cell_evidence, _ledger_page


class ReviewReceipts(unittest.TestCase):
    def setUp(self):
        self.data = {"path": "private/nested/rows.xlsx", "sheet": "Supplies",
                     "selected_rows": [7, 7, *range(12, 24)], "excluded_rows": [6]}
        self.facts = {"inputs": [self.data], "selected_rows": [8], "operation": {"private": True}}
        self.sources = [{"name": "rows.xlsx", "sheet": "Supplies", "count": 14,
                         "first_rows": [7, 7, *range(12, 20)]}]

    def test_partial_subset_reports_observed_inputs_without_accepting_unknowns(self):
        known = {"sheet": "Report", "cell": "D3", "status": "verified", "task_id": "detail"}
        unknown = {**known, "cell": "E3", "status": "unresolved", "reason": "Missing field"}
        ledger = {"tasks": {"partial_results": {"detail": {"evidence": self.facts}}},
                  "cells": [known, unknown]}
        before = deepcopy(ledger)
        rows = _ledger_page(ledger, 0)["items"]
        self.assertEqual([r["sources"] for r in rows], [self.sources, self.sources])
        self.assertEqual([r["status"] for r in rows], ["verified", "unresolved"])
        self.assertEqual(rows[1]["reason"], "Missing field")
        self.assertNotIn("private", str(rows))
        self.assertEqual(before, ledger)

    def test_failure_inputs_require_the_exact_receipt_index_and_task(self):
        issues = [{"task_id": "a", "evidence": self.facts}, {"task_id": "b", "evidence": self.data}]
        for task, index, state in itertools.product(("a", "b", "c"), (0, 1, 2, -1), ("verified", "unresolved")):
            with self.subTest(task=task,index=index,state=state):
                cell = {"sheet":"Report", "cell":"A1", "task_id":task, "status":state,
                        "evidence_ref":f"tasks.issues[{index}].evidence"}
                rows = _ledger_page({"cells": [cell], "tasks": {"issues": issues}}, 0)["items"]
                matched = state == "unresolved" and (task, index) in {("a",0),("b",1)}
                self.assertEqual(rows[0]["sources"], self.sources if matched else [])

    def test_preserves_empty_selection_and_duplicate_source_rows(self):
        evidence = {"inputs": [self.data, {**self.data, "selected_rows": []}]}
        ledger = {"tasks":{"results":{"t":{"evidence":evidence}}},
                  "cells":[{"status":"preserved"}, {"status":"verified","task_id":"t"}]}
        lines = _ledger_page(ledger, 0)["items"]
        self.assertEqual(1, len(lines))
        self.assertEqual(lines[0]["sources"], [*self.sources, {**self.sources[0],"count":0,"first_rows":[]}])

    def test_pagination_does_not_repeat_a_cell_or_lose_the_last_cell(self):
        cells = [{"sheet":"Report","cell":f"A{i}","task_id":"t","status":"verified"} for i in range(1,82)]
        ledger = {"cells":cells,"tasks":{"partial_results":{"t":{"evidence":self.data}}}}
        with patch("getittaxed.audit_review._cell_evidence", wraps=_cell_evidence) as reader:
            pages = [_ledger_page(ledger, p) for p in range(3)]
            self.assertEqual(len(cells), reader.call_count)
        self.assertEqual([True,True,False], [p["more"] for p in pages])
        self.assertEqual([81]*3, [p["total"] for p in pages])
        self.assertEqual([c["cell"] for c in cells], [r["cell"] for p in pages for r in p["items"]])
        self.assertEqual(self.sources, pages[-1]["items"][-1]["sources"])
