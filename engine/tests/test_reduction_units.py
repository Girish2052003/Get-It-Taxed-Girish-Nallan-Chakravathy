"""Currency must follow the physical row through field selection and reduction."""
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook
from getittaxed import execution as ev, sources, workbooks, publication
from getittaxed.deterministic import DeterministicPlanner


class ReductionUnits(unittest.TestCase):
    def test_scoped_replay_refuses_cross_currency_total_but_preserves_requested_filter(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            folder = root / "incoming"
            folder.mkdir()
            (folder/"in.json").write_text(json.dumps([
                {"Amount":10,"Currency":"USD"},{"Amount":50,"Currency":"EUR"}]))
            inventory = sources.index_sources(folder, root/"store")
            for n, (rule, amount) in enumerate([("Sum of Amount",None), ('Sum of Amount where Currency = "EUR"', 50),
                                                ("Count of rows",2)]):
                book = Workbook()
                book.active["B2"] = rule + " in D11"
                path = root / "master.xlsx"
                book.save(path)
                book.close()
                template = workbooks.inspect_template(path)
                plan = DeterministicPlanner(root/str(n)).build(template,inventory)
                task, = plan["tasks"]
                context = {"scope":plan["scope"],"inventory":inventory,"template_path":str(path),"upstream":{},
                           "cell_input_policy":ev.build_cell_input_policy(plan, template)}
                result = ev.execute_task(task, context)
                if amount is None:
                    self.assertNotEqual("computed",result["status"])
                    self.assertIn("currenc",result["reason"].lower())
                    self.assertFalse(result.get("writes"))
                    continue
                self.assertEqual("computed",result["status"],result)
                self.assertTrue(ev.verify_task(task,result,context)["passed"])
                out = root/("report"+str(n)+".xlsx")
                workbooks.write_report(path,out,result["writes"])
                publication.verify_saved_report(path,out,result["writes"],[])
                reopened = load_workbook(out,data_only=True)
                self.assertEqual(amount,reopened.active["D11"].value)
                reopened.close()

    def test_currency_context_after_projection_grouping_and_duplicates(self):
        from getittaxed import relation_stages
        records = [{"row":i,"refs":[["t",i]],"values":{"Value":"7","Group":"X","Currency Code":currency},
                    "evidence":{}} for i,currency in enumerate(("EUR","USD"), 1)]
        for select in (ev.choose, ev.reconstruct_selection):
            selected, dropped = select(records, [], {"deduplicate_by":["Value"]})
            self.assertEqual(2,len(selected))
            self.assertFalse(dropped)
        for reduce in (ev.aggregate,ev.independently_total):
            for name in ("sum","min","max","average","median"):
                spec = {"aggregate":name,"field":"Value"}
                with self.assertRaisesRegex(ev.EvidenceError,"currenc"):
                    reduce(records,spec)
                with self.assertRaisesRegex(ev.EvidenceError,"currenc"):
                    reduce([records[0],{"values":{"Value":"3"}}],spec)
            self.assertEqual("2",reduce(records,{"aggregate":"count"}))
            with self.assertRaisesRegex(ev.EvidenceError,"currenc"):
                reduce([{"values":{"Value":"3","currency":""}}],spec)
        for group in (relation_stages.group_rows,relation_stages.reconstruct_groups):
            spec={"type":"group","group_by":["Group"],
                  "measures":[{"heading":"Combined","aggregate":"sum","field":"Value"}]}
            with self.assertRaisesRegex(ev.EvidenceError,"currenc"):
                group(records,spec,{},100)
            spec["group_by"]=["Currency Code"]
            grouped,_=group(records,spec,{},100)
            self.assertEqual(2,len(grouped))
            with self.assertRaisesRegex(ev.EvidenceError,"currenc"):
                ev.aggregate(grouped,{"aggregate":"sum","field":"Combined"})

    def test_fraction_needs_real_scaling_when_a_literal_percent_would_be_printed(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"master.xlsx"
            book = Workbook()
            for col, code in enumerate((r'0.00\%', '0"%"', '0.00%', '0.00_%', 'General'),1):
                book.active.cell(1,col).number_format = code
            book.save(path)
            book.close()
            template=workbooks.inspect_template(path)
            for cell,blocked in zip("ABCDE",(True,True,False,False,False)):
                write={"sheet":"Sheet","cell":cell+"1","kind":"value","value_type":"decimal",
                       "unit":"fraction","value":"0.32"}
                self.assertEqual(blocked,bool(workbooks.number_format_issues(template,[write])),cell)

    def test_accounting_negatives_do_not_reverse_math_or_assume_credit_policy(self):
        from getittaxed import expressions
        from getittaxed.numeric_literals import parse_number_literal, numeric_occurrences
        from getittaxed.deterministic.language import number_literal
        from decimal import Decimal
        for raw, expected in (("(123.45)","-123.45"),("(1,234.50)","-1234.50"),
                              ("(12,34,567.10)","-1234567.10")):
            self.assertEqual(expected,parse_number_literal(raw))
            self.assertEqual(Decimal(expected),ev.number(raw))
            self.assertEqual([Decimal(expected)], [x[2] for x in numeric_occurrences(raw)])
            for evaluate in (expressions.evaluate, expressions.evaluate_independent):
                self.assertEqual(Decimal(expected),evaluate('=VALUE("'+raw+'")',{}))
        for bad in ("(1,23)", "(−1)", "(-1)", "(+1)", "(1) Dr", "200 Cr", "((3))"):
            self.assertIsNone(parse_number_literal(bad))
            with self.assertRaises(ev.EvidenceError):
                ev.number(bad)
        self.assertIsNone(number_literal("(3)"))
        self.assertEqual(3,expressions.evaluate("=(3)",{}))
