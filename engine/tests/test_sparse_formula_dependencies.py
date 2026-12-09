"""Formula ownership follows emitted table columns, not their containing band."""
import copy
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook

from getittaxed.planning import attach_formula_dependencies
from getittaxed.workbooks import inspect_template


class SparseFormulaDependencies(unittest.TestCase):
    def test_spacer_is_static_and_an_interleaved_table_keeps_its_own_formula_dependency(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "template.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.title = "Current layout"
            sheet["D5"] = 7
            sheet["H1"] = "=E5"
            sheet["H2"] = "=D5"
            book.save(path)
            book.close()
            template = inspect_template(path)
            first = {"id": "first-table", "sheet": sheet.title, "target": "B4", "kind": "table", "depends_on": [],
                     "requirement_refs": [], "operation": {"type": "table", "table_id": "current-population",
                     "columns": [{"heading": field, "field": field} for field in ("Code", "Units", "Rate")],
                     "column_offsets": [0, 1, 3], "include_headers": False}}
            second = {"id": "spacer-table", "sheet": sheet.title, "target": "D4", "kind": "table", "depends_on": [],
                      "requirement_refs": [], "operation": {"type": "table", "table_id": "another-population",
                      "columns": [{"heading": "Independent amount", "field": "Amount"}], "include_headers": False}}
            for other in (None, second):
                with self.subTest(interleaved_table=other is not None):
                    plan = {"tasks": [copy.deepcopy(first), *([copy.deepcopy(other)] if other else [])],
                            "cells": [{"sheet": sheet.title, "cell": "D5", "kind": "static", "reason": "Existing original value"}]}
                    attach_formula_dependencies(plan, template)
                    formulas = {task["target"]: task for task in plan["tasks"] if task["target"].startswith("H")}
                    self.assertEqual("expression", formulas["H1"]["kind"], formulas["H1"])
                    self.assertEqual(["first-table"], formulas["H1"]["depends_on"])
                    self.assertEqual({"task": "first-table", "sheet": sheet.title, "cell": "E5"},
                                     formulas["H1"]["operation"]["variables"]["v0"])
                    self.assertEqual("expression", formulas["H2"]["kind"], formulas["H2"])
                    self.assertEqual(["spacer-table"] if other else [], formulas["H2"]["depends_on"])
                    if not other:
                        self.assertEqual({}, formulas["H2"]["operation"]["variables"])


if __name__ == "__main__":
    unittest.main()
