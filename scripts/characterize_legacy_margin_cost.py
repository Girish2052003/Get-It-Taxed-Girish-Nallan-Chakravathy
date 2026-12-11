#!/usr/bin/env python3
"""Run pinned effective legacy margin/cost bodies on declared synthetic facts.

This developer probe executes selected original AST slices, never the original
application or source discovery. Original private bodies exist only in the
temporary isolated subprocess. Public observations contain synthetic values,
AST/source/probe hashes and explicit scope limits.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from inventory_legacy_engine import REVIEWED_CHARACTERIZATION_SOURCE, digest, symbol_id

ROOT = Path(__file__).resolve().parents[1]
FUNCTIONS = {"_v7_margin_bill_costs", "_hgp_margin_items", "_v7_margin_pack", "_v7_margin_pack_match", "_v7_margin_summary",
    "_mvn_margin_bridge_records", "_mvn_margin_record_bridge", "_hgp_at", "_hgp_head", "_hgp_key", "_hgp_num", "_hgp_opt",
    "_hgp_rows", "_hgp_ev", "_src_norm", "_src_exact_key", "_SrcSeen", "_ledger_num", "_ledger_date_value", "_h1norm", "_lc_matches"}

IMPORTS = """
import collections
from datetime import date, datetime as _ledger_datetime, date as _ledger_date, timedelta as _ledger_delta
from datetime import datetime as _SrcDateTime, date as _SrcDay
from decimal import Decimal, Decimal as _ledger_decimal, InvalidOperation as _ledger_invalid
import json
import operator
from pathlib import Path
import pickle as _src_pickle
import re
import sqlite3 as _src_sqlite
import sys
import unicodedata as _h1unicode
_LC_CMP={'>':operator.gt,'<':operator.lt,'>=':operator.ge,'<=':operator.le,'=':operator.eq,'!=':operator.ne}
class _SrcCellError(tuple): pass
class _SrcMonthDate(_SrcDateTime): pass
class _SrcMonthDay(date): pass
"""

DRIVER = r'''
entered=set()
def trace_declaration(frame,event,arg):
    if event=='call' and frame.f_code.co_filename==__file__ and frame.f_code.co_name in _REVIEWED_SYMBOLS:
        entered.add(_REVIEWED_SYMBOLS[frame.f_code.co_name])
sys.setprofile(trace_declaration)

def normalized(value):
    if isinstance(value,date):return value.isoformat()
    if isinstance(value,(Decimal,float)):return format(Decimal(str(value)).normalize(),'f')
    if isinstance(value,dict):return {str(k):normalized(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [normalized(v) for v in value]
    return value

class Scope:
    start,end=date(2026,1,1),date(2026,3,31)
    def matches_company(self,name):return name=='Synthetic company'
class Source:
    def __init__(self):self.scope=Scope();self.used=set();self.criterion=('>',Decimal('25'),None,'%');self.missing_returns=False
class Report:
    def __init__(self,title,headers,rows,*,label='one',branch='North'):
        self.title,self.top,self.rows=title,[headers],list(enumerate(rows,2))
        self.branch,self.company=branch,'Synthetic company'
        self.start,self.end=date(2026,1,1),date(2026,3,31)
        self.rel,self.sheet='Synthetic export '+label,'Synthetic input'
        self.path=Path('synthetic-'+label+'.xlsx')
    def iterrows(self,*unused,**unused_keywords):return list(self.rows)
    def ref(self,*unused):return 'synthetic original evidence'
class Index:
    def __init__(self,reports,*,alternate_branch=False):self.reports=reports;self.alternate_branch=alternate_branch
    def find_reports(self,branch=None,title=None):
        return [r for r in self.reports if (self.alternate_branch or branch is None or r.branch==branch) and (title is None or r.title==title)]

def _hgp_pick(index,src,branch,title,**unused):
    if src.missing_returns and title=='ALL ITEM SALES RETURN':raise ValueError('Synthetic return population was not supplied')
    selected=index.find_reports(branch=branch,title=title)
    if not selected:raise ValueError('No admitted synthetic population for this declared role')
    return selected
def _lc_criterion(src,*unused):return src.criterion
def _wletter(number):
    output=''
    while number:
        number,part=divmod(number-1,26);output=chr(65+part)+output
    return output

SUMMARY=['S.NO.','BARCODE','ITEM NAME','PACK','QTY.','F.QTY.','AMOUNT','COST']
BILLS=['Date','Bill No.','Qty.','F.Qty.','Cost','Item Name','Item Code','Pack','Party Name','Batch']
CLAIMS=['Item Code','Item Name','Date','Invoice No.','Party Name','Batch','Pack','Qty','Free Qty','Unit Cost','Cost Amount']
def summary(rows,*,returned=False,direct=False,label='summary'):
    headers=list(SUMMARY)
    if direct:headers+=['Batch','Rate']
    total=sum((Decimal(str(row[6])) for row in rows if row[6] not in (None,'')),Decimal(0))
    footer=['Total',None,None,None,None,None,total,None]+([None,None] if direct else [])
    return Report('ALL ITEM SALES RETURN' if returned else 'ALL ITEM SALES',headers,[*rows,footer],label=label)
def normal_summary():return [1,'001','Item A','10 tab',8,2,100,999]
def normal_bill():return [date(2026,2,1),'Invoice-1',8,2,6,'Item A','INTERNAL-A','10 tabs','Customer sample','Batch-1']
def normal_claim():return ['001','Item A',date(2026,2,1),'Invoice-1','Customer sample','Batch-1','10 tablets',8,2,6,60]
def note_counts(notes):return {'issue_notes':sum(not isinstance(note,tuple) for note in notes),'information_notes':sum(isinstance(note,tuple) for note in notes)}
def capture_selected(selected,notes):
    keys=['code','item','pack','gross_unit_revenue','unit_cost','gross_margin','net_sales']
    return {'rows':[dict(zip(keys,row)) for row,evidence in selected],**note_counts(notes)}

observations={}
def margin_case(mode='invoice_weighted'):
    src=Source();sale=normal_summary();sales=[sale]
    bill1=normal_bill();bill1[2:5]=[2,0,4]
    bill2=normal_bill();bill2[1]='Invoice-2';bill2[2:5]=[6,2,Decimal('6.5')]
    bills=[bill1,bill2];direct=False
    return_rows=[[1,'001','Item A','10 tab',1,0,10,None]]
    if mode=='identical_bill_repeat':bills.append(list(bill1))
    if mode=='summary_requires_duplicate_restore':
        bills.append(list(bill1));sale[4:7]=[10,2,120]
    if mode=='separate_paid_free_mismatch':bill2[2:4]=[5,3]
    if mode=='summary_cost_without_bill':bills=[]
    if mode=='missing_bill_cost':bill2[4]=None
    if mode=='negative_unit_cost':
        bills=[normal_bill()];bills[0][4]=-1
    if mode=='ambiguous_bill_population':
        bills=[normal_bill(),normal_bill()];bills[1][6]='INTERNAL-B';bills[1][1]='Invoice-2'
    if mode=='shared_bill_owner':
        other=list(sale);other[0]=2;other[1]='002';sales.append(other);bills=[normal_bill()]
    if mode=='explicit_batch_basis':
        direct=True;sales=[[1,'001','Item A','10 tab',2,0,20,4,'B1',10],
                          [2,'001','Item A','10 tab',6,2,80,Decimal('6.5'),'B2',10]];bills=[]
    if mode=='missing_returns':src.missing_returns=True
    if mode=='net_zero':return_rows[0][6]=100
    if mode=='net_negative':return_rows[0][6]=120
    if mode=='missing_revenue':sale[6]=None
    if mode=='zero_units':sale[4:6]=[0,0]
    if mode=='zero_revenue':sale[6]=0
    if mode=='strict_threshold':src.criterion=('>',Decimal('40'),None,'%')
    if mode=='inclusive_threshold':src.criterion=('>=',Decimal('40'),None,'%')
    if mode=='blank_free_quantity':
        sale[4:7]=[8,None,80];bills=[normal_bill()];bills[0][3]=None;return_rows=[]
    reports=[summary(sales,direct=direct),summary(return_rows,returned=True,label='returns')]
    if bills:reports.append(Report('ITEM - BILL WISE SALES',BILLS,bills,label='bills'))
    selected,notes=_hgp_margin_items(Index(reports),src,'North')
    return capture_selected(selected,notes)
for case in ('invoice_weighted','identical_bill_repeat','summary_requires_duplicate_restore','separate_paid_free_mismatch',
             'summary_cost_without_bill','missing_bill_cost','ambiguous_bill_population','shared_bill_owner','explicit_batch_basis',
             'missing_returns','net_zero','net_negative','missing_revenue','zero_units','zero_revenue','negative_unit_cost',
             'strict_threshold','inclusive_threshold','blank_free_quantity'):
    observations['margin_'+case]=margin_case(case)

def summary_case(mode='positive_return_convention'):
    returned=mode in ('positive_return_convention','negative_return_convention')
    rows=[[1,'001','Item A','10 tab',8,2,100,999],[2,'002','Item B','10 tab',1,0,-10,999]] if returned else [normal_summary()]
    if mode=='negative_return_convention':rows[0][6]=-100;rows[1][6]=10
    if mode=='missing_revenue':rows[0][6]=None
    if mode=='identical_summary_repeat':rows.append(list(rows[0]))
    report=summary(rows,returned=returned)
    if mode=='bad_footer':report.rows[-1][1][6]+=1
    title='ALL ITEM SALES RETURN' if returned else 'ALL ITEM SALES'
    groups,notes=_v7_margin_summary(Index([report]),Source(),'North',title,returned=returned)
    return {'groups':[{'code':g['code'],'paid':g['paid'],'free':g['free'],'amount':g['amount'],'amount_valid':g['amount_valid'],
                       'sales_batch_cost_basis':g['batch_basis'] if not returned else None} for g in groups.values()],**note_counts(notes)}
for case in ('positive_return_convention','negative_return_convention','missing_revenue','identical_summary_repeat','bad_footer'):
    observations['summary_'+case]=summary_case(case)

packs=[('numeric_only','10','10 tablets'),('unit_alias','10 tabs','10 tablets'),('different_count','10 tab','20 tab'),
       ('different_unit','10 g','10 ml'),('no_mass_conversion','1000 mg','1 g'),('legacy_generic_unit','10 s','10 mg'),
       ('literal_equal','Large carton','large carton'),('empty_is_unknown','','10 tab')]
for name,left,right in packs:
    observations['pack_'+name]={'left':_v7_margin_pack(left),'right':_v7_margin_pack(right),'matches':_v7_margin_pack_match(left,right)}

def bridge_case(mode='complete'):
    src=Source();sale=normal_summary();sale[3]='Large carton'
    bill=normal_bill();claim=normal_claim();claim_rows=[claim];bill_rows=[bill]
    company='Synthetic company';branch='North';start,end=date(2026,1,1),date(2026,3,31)
    if mode=='identical_claim_repeat':claim_rows.append(list(claim))
    if mode=='conflicting_claim_code':
        other=list(claim);other[0]='002';claim_rows.append(other)
    if mode=='leading_zero_code_mismatch':claim[0]='1'
    if mode=='wrong_invoice':claim[3]='Other invoice'
    if mode=='wrong_customer':claim[4]='Other customer'
    if mode=='wrong_batch':claim[5]='Other batch'
    if mode=='wrong_date':claim[2]=date(2026,2,2)
    if mode=='wrong_paid_free':claim[7:9]=[7,3]
    if mode=='wrong_pack':claim[6]='20 tablets'
    if mode=='wrong_unit_cost':claim[9]=Decimal('6.000002');claim[10]=Decimal('60.00002')
    if mode=='accepted_cost_tolerance':claim[9]=Decimal('6.0000005');claim[10]=Decimal('60.000005')
    if mode=='bad_cost_amount':claim[10]=61
    if mode=='wrong_company':company='Other synthetic company'
    if mode=='wrong_branch':branch='South'
    if mode=='outside_export_period':start,end=date(2026,3,1),date(2026,3,31)
    if mode=='nonunique_reverse_bridge':
        other=list(bill);other[6]='INTERNAL-B';bill_rows.append(other)
    claim_report=Report('CLAIM_ITEMS_SOLD_ON_LOSS',CLAIMS,claim_rows,label='claims',branch=branch)
    claim_report.company=company;claim_report.start,claim_report.end=start,end
    reports=[summary([sale]),summary([],returned=True,label='returns'),
             Report('ITEM - BILL WISE SALES',BILLS,bill_rows,label='bills'),claim_report]
    index=Index(reports,alternate_branch=mode=='wrong_branch')
    records,record_notes=_mvn_margin_bridge_records(index,src,'North',{'item a'})
    costs,cost_notes=_v7_margin_bill_costs(index,src,'North',{'item a'})
    selected,notes=_hgp_margin_items(index,src,'North')
    return {'admitted_transaction_records':sum(len(v) for v in records.values()),
        'cost_populations':len(costs),'linked_summary_codes':sorted({key[0] for g in costs.values() for key in g.get('explicit_code_bridges',{})}),
        **capture_selected(selected,notes)}
for case in ('complete','identical_claim_repeat','conflicting_claim_code','leading_zero_code_mismatch','wrong_invoice',
             'wrong_customer','wrong_batch','wrong_date','wrong_paid_free','wrong_pack','wrong_unit_cost','accepted_cost_tolerance',
             'bad_cost_amount','wrong_company','wrong_branch','outside_export_period','nonunique_reverse_bridge'):
    observations['bridge_'+case]=bridge_case(case)

sys.setprofile(None)
print(json.dumps(normalized({'observations':observations,'executed_declarations':sorted(entered)}),sort_keys=True))
'''


def characterize(path, inventory=None):
    inventory = inventory or json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
    raw = Path(path).read_bytes()
    if digest(raw) != REVIEWED_CHARACTERIZATION_SOURCE or digest(raw) != inventory["source_sha256"]:
        raise ValueError("The authorized source differs from the reviewed private reference.")
    text = raw.decode("utf-8-sig")
    selected = {}
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in FUNCTIONS:
            selected[node.name] = node
    if selected.keys() != FUNCTIONS:
        raise ValueError("A reviewed margin declaration is absent.")
    effective = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
    anchors = []
    for name in sorted(FUNCTIONS):
        node = selected[name]
        fingerprint = digest(ast.dump(node, include_attributes=False))
        expected = effective[symbol_id(name)]
        if (fingerprint, node.lineno) != (expected["ast_sha256"], expected["line"]):
            raise ValueError("A margin declaration differs from the effective reviewed AST.")
        anchors.append({"symbol_sha256": symbol_id(name), "ast_sha256": fingerprint, "line": node.lineno})
    bodies = "\n\n".join(ast.get_source_segment(text, node) for node in sorted(selected.values(), key=lambda node: node.lineno))
    with tempfile.TemporaryDirectory(prefix="getittaxed-private-margin-review-") as temporary:
        module = Path(temporary) / "reviewed_margin.py"
        module.write_text(IMPORTS + "\n" + bodies + "\n_REVIEWED_SYMBOLS=" + repr({name: symbol_id(name) for name in FUNCTIONS})
                          + "\n" + DRIVER, encoding="utf-8")
        process = subprocess.run([sys.executable, "-I", str(module)], cwd=temporary, check=True, capture_output=True, text=True, timeout=5)
    observed = json.loads(process.stdout)
    result = {"version": 1, "source_sha256": digest(raw), "inventory_sha256": inventory["inventory_sha256"],
        "probe_sha256": digest(Path(__file__).read_bytes()), "anchors": anchors,
        "executed_declarations": observed["executed_declarations"],
        "method": "Executed pinned final effective margin/cost AST bodies and portable dependencies with explicit synthetic adapters in an isolated five-second subprocess.",
        "adapters": ["Synthetic report-role discovery and admitted summary/invoice scope; no original filesystem discovery",
                     "Synthetic current margin criterion; original comparator executes",
                     "Synthetic source references; original layout/row parsing, controls, deduplication and transaction bridge guards execute"],
        "limitations": ["The original index, report discovery, source authentication and period completeness admission are not executed.",
                        "Call entry coverage is not branch coverage or complete legacy parity.",
                        "Legacy name/quantity population inference and numeric-pack compatibility are observed, not approved as new implicit financial authority.",
                        "Legacy blank optional quantities are characterized separately; current inputs must state their zero/unknown meaning.",
                        "All financial values and identities are synthetic; no client report or actual transaction is evaluated."],
        "observations": observed["observations"]}
    result["sha256"] = digest(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = characterize(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "characterized", "cases": len(result["observations"]), "declarations": len(result["anchors"]),
                      "called": len(result["executed_declarations"]), "receipt_sha256": result["sha256"]}, sort_keys=True))


if __name__ == "__main__":
    main()
