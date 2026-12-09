"""Deferred SOURCE discovery and explicit expected branches remain distinct."""

import copy
import csv
import tempfile
import unittest
from pathlib import Path

from getittaxed.contracts import PlanError, fingerprint
from getittaxed.planning import normalize_scope
from getittaxed.planning_schemas import INVENTORY_SCHEMA
from getittaxed.providers import _portable_schema, _validate_shape
from getittaxed.requirements import evidence_index
from getittaxed.service import discover_scopes
from getittaxed.sources import index_sources


class DeferredBranchInventory(unittest.TestCase):
    def test_changed_source_words_discover_current_branches_without_broadening_an_explicit_list(self):
        cases = [
            ("Entity code", "Office label", "Posting day", "Copper Supply", "Harbor", "Upland"),
            ("Organisation", "Service district", "Event date", "Willow Works", "Coast", "Valley"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            for number, (entity, branch_field, day, company, first, second) in enumerate(cases):
                with self.subTest(fields=(entity, branch_field, day), branches=(first, second)):
                    root = Path(temporary) / str(number)
                    source = root / "current-evidence"
                    source.mkdir(parents=True)
                    with (source / "fresh-export.csv").open("w", newline="", encoding="utf-8") as handle:
                        writer = csv.writer(handle)
                        writer.writerow([entity, branch_field, day])
                        writer.writerows([(company, first, "2027-02-02"), (company, second, "2027-03-03"),
                                          (company, "Outside period", "2026-03-03"),
                                          ("Other business", "Foreign location", "2027-02-02")])
                    inventory = index_sources(source, root / "cache")
                    sheet = "Renamed administration"
                    cells = [{"address": "G9", "value": company},
                             {"address": "K12", "value": "2027-01-01 to 2027-03-31"},
                             {"address": "F18", "value": f"Identify applicable {branch_field} from current source records."},
                             {"address": "H23", "value": f"Expected locations: {second}."}]
                    template = {"sha256": fingerprint(cells), "sheets": [{"name": sheet, "cells": cells}]}
                    evidence = evidence_index(template)
                    deferred = {"company": company, "branches": [], "period_start": "2027-01-01", "period_end": "2027-03-31",
                                "metadata": {"requirement_refs": [{"sheet": sheet, "cell": "G9"}, {"sheet": sheet, "cell": "F18"}],
                                             "period_refs": [{"sheet": sheet, "cell": "K12"}]}}
                    for schema in (INVENTORY_SCHEMA, _portable_schema(INVENTORY_SCHEMA)):
                        _validate_shape({"requirements": [], "scope": deferred, "issues": []}, schema)
                    normalized = normalize_scope(deferred, evidence)
                    self.assertEqual([], normalized["branches"])
                    task = {"id": "current-population", "kind": "aggregate", "sheet": sheet, "target": "M31",
                            "depends_on": [], "requirement_refs": [{"sheet": sheet, "cell": "F18", "text": cells[2]["value"]}],
                            "operation": {"type": "aggregate", "aggregate": "count",
                                "table_id": inventory["tables"][0]["id"],
                                "scope_fields": {"company": entity, "branch": branch_field, "date": day}}}
                    plan = {"version": 1, "template_sha256": template["sha256"], "scope": normalized,
                            "cells": [], "issues": [], "tasks": [task]}
                    issues = []
                    found = discover_scopes(plan, inventory, issues)
                    self.assertEqual({first, second}, {scope["branch"] for scope in found})
                    self.assertEqual([], issues)
                    expected = copy.deepcopy(deferred)
                    expected["branches"] = [second]
                    expected["metadata"]["requirement_refs"].append({"sheet": sheet, "cell": "H23"})
                    selected = normalize_scope(expected, evidence)
                    self.assertEqual([second], [scope["branch"] for scope in discover_scopes({**plan, "scope": selected}, inventory)])
                    # The other SOURCE branch is not an allowed template-cited
                    # expectation merely because its records can be discovered.
                    expected["branches"] = [first]
                    with self.assertRaisesRegex(PlanError, "matching original wording"):
                        normalize_scope(expected, evidence)


if __name__ == "__main__":
    unittest.main()
