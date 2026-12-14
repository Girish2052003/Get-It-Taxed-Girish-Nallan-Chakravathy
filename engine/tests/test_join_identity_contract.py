"""Cross-check declared composite identities against independent Python set and pair oracles."""
import copy
from itertools import product

from openpyxl import load_workbook

from engine.tests.verified_output_case import VerifiedOutputCase
from getittaxed import execution, sources, publication, workbooks


class CompositeIdentity(VerifiedOutputCase):
    def join(self, left, right, cardinality, how="inner", distinct=False):
        self.records([dict(Key=k, Division=d, Receipt=f"L{i}") for i, (k, d) in enumerate(left)], "first.json")
        self.records([dict(Code=k, Site=d, Note=f"R{i}") for i, (k, d) in enumerate(right)], "second.json")
        inv = sources.index_sources(self.source, self.root / "tables")
        self.assertEqual([], inv["errors"])
        tables = {t["path"]: t["id"] for t in inv["tables"]}
        scope = {"scope": {}, "inventory": inv, "template_path": str(self.master)}
        relation = {"type": "join", "how": how, "cardinality": cardinality,
                    "on": [{"left": "Key", "right": "Code", "type": "text"},
                           {"left": "Division", "right": "Site", "type": "text"}],
                    "left": {"type": "source", "table_id": tables["first.json"]},
                    "right": {"type": "source", "table_id": tables["second.json"]}}
        op = {"relation": relation, "columns": [{"heading": k, "field": k} for k in ("Key", "Division")],
              "include_headers": False}
        wording = f"List Key and Division using {how} join on Key = Code and Division = Site as text {cardinality}."
        if distinct:
            op["deduplicate_by"] = ["Key", "Division"]
            wording += " Deduplicate by Key and Division."
        self.book.active["A1"] = wording
        self.book.save(self.master)
        task = {"id": "result", "sheet": "Sheet", "target": "B3", "kind": "table", "operation": op,
                "depends_on": [], "requirement_refs": [dict(sheet="Sheet", cell="A1", text=wording)]}
        result = execution.execute_task(task, scope)
        if result["status"] == "computed":
            self.assertTrue(execution.verify_task(task, result, scope)["passed"])
            forged = copy.deepcopy(result)
            forged["evidence"]["joins"][0]["pairs"].pop()
            self.assertFalse(execution.verify_task(task, forged, scope)["passed"])
        return result

    def test_all_declared_cardinalities_both_sides_and_exact_pair_population(self):
        for nl, nr, left_bound, right_bound in product((1, 2), (1, 3), ("one", "many"), ("one", "many")):
            cardinality = left_bound + "_to_" + right_bound
            with self.subTest(left=nl, right=nr, cardinality=cardinality):
                left = [("01", "X")] * nl + [("01", "Y"), ("1", "X"), ("08", "Z")]
                right = [("01", "X")] * nr + [("01", "Y"), ("1", "X"), ("09", "Z")]
                result = self.join(left, right, cardinality)
                if (left_bound == "one" and nl > 1) or (right_bound == "one" and nr > 1):
                    self.assertEqual(("unresolved", "contradictory", []),
                                     (result["status"], result["category"], result["writes"]))
                    continue
                self.assertEqual("computed", result["status"], result)
                expected = [[i,j] for i,x in enumerate(left) for j,y in enumerate(right) if x == y]
                proof, = result["evidence"]["joins"]
                self.assertEqual(expected, proof["pairs"])
                self.assertEqual([len(left)-1], proof["unmatched_left"])
                self.assertEqual([len(right)-1], proof["unmatched_right"])
                self.assertEqual([list(left[i]) for i,j in expected], result["value"])

    def test_intersection_and_difference_saved_with_distinct_keys_and_missing_key_refusal(self):
        left = [("01", "A"), ("01", "B"), ("01", "A"), ("1", "A"), ("03", "C"), ("03", "C")]
        right = [("01", "A"), ("01", "A"), ("1", "A"), ("03", "D")]
        for how, oracle in (("semi", set(left) & set(right)), ("anti", set(left) - set(right))):
            result = self.join(left, right, "many_to_many", how, True)
            self.assertEqual("computed", result["status"], result)
            self.assertEqual(1, len(result["evidence"]["excluded_rows"]["duplicate"]))
            saved_path = self.root / f"{how}.xlsx"
            workbooks.write_report(self.master, saved_path, result["writes"])
            publication.verify_saved_report(self.master, saved_path, result["writes"], [])
            saved = load_workbook(saved_path, data_only=True)
            try:
                self.assertCountEqual(oracle, list(saved.active.iter_rows(min_row=3, min_col=2, values_only=True)))
            finally:
                saved.close()
            for incomplete in ("", None):
                for a,b in ((left + [("01", incomplete)], right), (left, right + [(incomplete, "B")])):
                    negative = self.join(a, b, "many_to_many", how, True)
                    self.assertEqual(("unresolved", "missing", []),
                                     (negative["status"], negative["category"], negative["writes"]))

    def test_standalone_composite_distinct_preserves_zeros_and_requires_the_entire_key(self):
        page = self.book.active
        page["A1"] = "List Key, Division; deduplicate by Key, Division starting at C6"
        page["C5"], page["D5"] = "Key", "Division"
        rows = [dict(Key="01", Division="A", Extra="X"), dict(Key="01", Division="B", Extra="X"),
                dict(Key="1", Division="A", Extra="X"), dict(Key="01", Division="A", Extra="Y")]
        self.records(rows)
        report = load_workbook(self.checked_report(), data_only=True)
        try:
            self.assertEqual([("01", "A"), ("01", "B"), ("1", "A")],
                             list(report.active.iter_rows(min_row=6, min_col=3, values_only=True)))
        finally:
            report.close()
        for unknown in (None, ""):
            self.records(rows + [dict(Key="1", Division=unknown, Extra="Y")])
            task, = self.compile_plan()
            negative = execution.execute_task(task, self.context)
            self.assertEqual(("unresolved", "missing", []),
                             (negative["status"], negative["category"], negative["writes"]))
