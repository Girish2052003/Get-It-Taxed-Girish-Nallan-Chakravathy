#!/usr/bin/env python3
"""Bounded original-body stock/expiry observations on declared synthetic data.

No original application import, business data or source discovery is executed.
The source and final effective declarations are pinned before selected slices
enter a temporary isolated five-second subprocess. Public output contains only
hashes, synthetic observations and explicit adapter/coverage declarations.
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
FUNCTIONS = {
    "_hs_nonmoving", "_hs_slow", "_hs_hold", "_stock_physical", "_mid_batch_values",
    "_hs_adjustment_data", "_ob_expired", "_mvn_closing_valuation",
    "_stock_num", "_stock_present_quantity", "_stock_day", "_stock_extract", "_stock_threshold",
    "_stock_match", "_stock_read_rule", "_stock_words", "_stock_write", "_stock_total", "_stock_unclassified",
    "_mid_num", "_mid_fields", "_mid_warnings", "_hs_get", "_hs_key", "_hs_cell", "_hs_find", "_hs_header", "_hs_ref",
    "_ht_product", "_ht_name", "_ob_number", "_ob_cell", "_scope_date", "_scope_clean", "_scope_month_parts",
    "_scope_month_edge", "_scope_transaction_date", "_scope_expiry_date", "_scope_add_months", "_dn_expiry_horizon",
    "_src_exact_key", "_src_coverage_gaps", "_StockRepeat", "_SrcSeen", "_repeat_policy", "_repeat_help",
    "_v7_aj_key", "_v7_aj_code", "_v7_aj_normal", "_v7_aj_label", "_v7_aj_relabel_groups", "_v7_source_timing",
}
CONSTANTS = {"_STOCK_COMPARE", "_STOCK_NUMBER", "_SCOPE_MONTHS"}

IMPORTS = """
import calendar as _scope_calendar
import collections
from collections import defaultdict as _inventory_groups, defaultdict as _mid_groups
import datetime
from datetime import date, date as _stock_date, date as _ScopeDate, date as _SrcDay
from datetime import datetime as _stock_datetime, datetime as _ScopeDateTime, datetime as _SrcDateTime, timedelta as _SrcDelta
from decimal import Decimal, Decimal as _StockDecimal, Decimal as _MidDecimal, InvalidOperation as _MidInvalid
import json
import json as _v7_adjustment_json
import operator
from pathlib import Path
import pickle as _src_pickle
import re
import re as _stock_re
import re as _scope_re
import sqlite3 as _src_sqlite
import sys
from types import SimpleNamespace
import unicodedata as _scope_unicode
_LC_CMP = {'>':operator.gt, '<':operator.lt, '>=':operator.ge, '<=':operator.le, '=':operator.eq, '!=':operator.ne}
class SourceError(ValueError): pass
class _SrcCellError(tuple): pass
class _SrcMonthDate(datetime.datetime): pass
class _SrcMonthDay(datetime.date): pass
"""

DRIVER = r'''
entered=set()
def trace_declaration(frame,event,arg):
    if event=='call' and frame.f_code.co_filename==__file__ and frame.f_code.co_name in _REVIEWED_SYMBOLS:
        entered.add(_REVIEWED_SYMBOLS[frame.f_code.co_name])
sys.setprofile(trace_declaration)

def normalized(value):
    if isinstance(value,(date,datetime.datetime)): return value.isoformat()
    if isinstance(value,(Decimal,float)): return format(Decimal(str(value)).normalize(),'f')
    if isinstance(value,dict): return {str(k):normalized(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [normalized(v) for v in value]
    return value

class Ann:
    def __init__(self,route='synthetic'):
        self.id,self.sheet=route,'Synthetic report'
        self.data,self.formulas={},{}
        self.issues,self.notes=0,0
    def put(self,cell,value,*unused): self.data[cell]=value
    def formula(self,cell,formula,value,*unused): self.put(cell,value);self.formulas[cell]=True
    def issue(self,*unused): self.issues+=1
    def note(self,*unused): self.notes+=1
    def capture(self,roles,identity='B'):
        rows=[]
        for number in range(8,40):
            if identity+str(number) in self.data:
                rows.append({role:self.data.get(column+str(number)) for role,column in roles.items()})
        return {'rows':rows,'issues':self.issues,'notes':self.notes}

class Scope:
    def __init__(self,start=date(2026,1,1),end=date(2026,3,31)):
        self.start,self.end=start,end
        self.company='Synthetic company'
        self.repeat_rows='remove exact repeats'
    def matches_company(self,company): return company==self.company

class Report:
    def __init__(self,headers,rows,*,branch='North',asof=date(2026,3,31),label='one'):
        self.top=[headers];self.rows=[(n+2,row) for n,row in enumerate(rows)]
        self.branch,self.asof=branch,asof
        self.start,self.end=date(2026,1,1),date(2026,3,31)
        self.company='Synthetic company'
        self.path=Path('synthetic-'+label+'.xlsx');self.rel='Synthetic export '+label
        self.title='Synthetic source';self.sheet='Synthetic input'
    def iterrows(self,*unused,**unused_keywords): return list(self.rows)
    def ref(self,*unused): return 'synthetic original source row'

class Index:
    def __init__(self,reports): self.reports=reports;self.branches=list(dict.fromkeys(r.branch for r in reports)) or ['North']
    def find_reports(self,branch=None): return [r for r in self.reports if branch is None or r.branch==branch]

class Source:
    def __init__(self,**values):
        self.scope=Scope();self.period_end=self.scope.end;self.used=set();self.caption='Synthetic current rule'
        self.__dict__.update(values)
    def ref(self,*unused): return 'synthetic source evidence'

def get_column_letter(number):
    value=''
    while number:
        number,part=divmod(number-1,26);value=chr(65+part)+value
    return value
def _hs_reports(index,branch,*unused,**options):
    return [(r,(1,{_hs_key(h):n for n,h in enumerate(r.top[0])})) for r in index.find_reports(branch)
            if 'when' not in options or options['when'](r)]
def _stock_caption(src,ann,*unused): return src.caption
def _stock_scope_caption(src,identity,cell,text): return text
def _hs_printed_generation(report): return None
def _stock_sample(src): return src.scope
def _stock_source_dates(src,*unused): return [src.system_day]
def _stock_cell(src,source,sheet,row,column):
    if (row,column)==(4,11): return 'Physical count'
    if (row,column)==(3,10): return 'Physical count date'
    if (row,column)==(3,11): return src.count_day
    raise AssertionError('Undeclared synthetic cell')
def _stock_detail(src,source,sheet,header,*unused): return src.count_rows if header==4 else src.system_rows
def _mvn_closing_header(report): return 1,{'code':0,'name':1,'pack':2,'batch':3,'quantity':4}
def _ob_supplier_expiry_header(report): return 1,report.expiry_columns,True
def _ob_header(*unused): return None
class _ExpiryCompanyLookup:
    def __init__(self,*unused): pass
    def resolve(self,*unused): return None,None,'Synthetic admitted lookup has no unique manufacturer identity'

observations={}
def nonmoving_case(mode='complete'):
    headers=['Company','Code','Product Description','Pack','Cl Qty','Rate','Value','Last Pur. Date','Days']
    rows=[['Synthetic company','001','Item A','Box',8,10,80,date(2026,2,10),999],
          ['Synthetic company','002','Item B','Box',4,10,40,date(2026,3,1),999],
          ['Synthetic company','003','Item C','Box',0,10,0,date(2026,1,1),999]]
    if mode=='missing_purchase': rows[0][7]=None
    if mode=='missing_quantity': rows[0][4]=None
    if mode=='future_purchase': rows[0][7]=date(2026,4,1)
    if mode=='identical_repeat': rows.append(list(rows[0]))
    if mode=='signed_quantity': rows[0][4]=-2;rows[0][6]=-20
    src=Source(caption='List of stock items without sale from 2026-01-01')
    if mode=='strict_age': src.caption='Non-moving items from the export with more than 30 days since last purchase'
    report=Report(headers,rows);ann=Ann();_hs_nonmoving(Index([report]),src,ann)
    return ann.capture({'code':'B','quantity':'E','value':'G','purchase':'H','age':'I'})
for case in ('complete','missing_purchase','missing_quantity','future_purchase','identical_repeat','signed_quantity','strict_age'):
    observations['nonmoving_'+case]=nonmoving_case(case)

def slow_case(mode='complete'):
    headers=['Company','Item Name','Batch','Pack','Bal.Qty','Sale Qty','%','Cl. Value','Last Pur.Date']
    rows=[['Synthetic company','Item A','B1','Box',10,1,5,100,date(2026,2,1)],
          ['Synthetic company','Item B','B2','Box',10,1,10,100,date(2026,2,1)],
          ['Synthetic company','Item C','B3','Box',10,1,5,100,date(2026,3,1)]]
    if mode=='missing_outputs': rows[0][2]=None;rows[0][5]=None
    if mode=='missing_eligibility': rows[0][6]=None
    rule='less than 10 percent' if mode!='broader_than_export' else 'more than 0 percent'
    src=Source(caption='Stock with sales '+rule+' and a last purchase before 2026-03-01')
    ann=Ann();_hs_slow(Index([Report(headers,rows)]),src,ann)
    return ann.capture({'item':'B','batch':'C','quantity':'E','sales':'F','percent_points':'G','value':'H'})
for case in ('complete','missing_outputs','missing_eligibility','broader_than_export'):
    observations['slow_'+case]=slow_case(case)

def hold_case(mode='strict_month'):
    headers=['Date','Company','Item Code','Item Name','Pack','Batch','Expiry','Qty','Remarks']
    rows=[[date(2026,2,28),'Synthetic company','001','Item A','Box','B1','2026-12',3,'Observed'],
          [date(2026,2,27),'Synthetic company','002','Item B','Box','B2','2026-12',4,'Observed']]
    if mode=='distinct_rows_same_batch':
        other=list(rows[1]);other[7]=7;rows.append(other);rows.append(list(rows[1]))
    if mode=='future_start': rows[0][0]=date(2026,4,1)
    src=Source(caption='Hold batches '+('at least 1 month' if mode=='inclusive_month' else 'more than 1 month'))
    ann=Ann();_hs_hold(Index([Report(headers,rows)]),src,ann)
    return ann.capture({'start':'A','code':'C','batch':'F','quantity':'H','age_days':'J'},'C')
for case in ('strict_month','inclusive_month','distinct_rows_same_batch','future_start'):
    observations['hold_'+case]=hold_case(case)
observations['calendar_forward_edges']={'february_end':_scope_add_months(date(2026,2,28),1),
    'january_non_end':_scope_add_months(date(2026,1,30),1),'leap_end':_scope_add_months(date(2024,2,29),1)}

def physical_case(mode='aligned'):
    count=['Manufacturer','Rack A','001','Item A',None,None,None,None,None,None,8]
    ledger=[None,'Manufacturer','Rack A','001',None,None,None,None,None,6]
    src=Source(count_day=date(2026,3,31),system_day=date(2026,3,31),count_rows=[(5,count)],system_rows=[(7,ledger)])
    if mode=='date_mismatch': src.count_day=date(2026,3,30)
    if mode=='missing_count_date': src.count_day=None
    if mode=='missing_count': count[10]=None
    if mode=='ambiguous_system': src.system_rows.append((8,list(ledger)))
    if mode=='different_racks':
        other=list(ledger);other[2]='Rack B';other[9]=9;src.system_rows.append((8,other))
    ann=Ann();_stock_physical(src,ann)
    return ann.capture({'code':'A','physical':'C','system':'D','variance':'E'},'A')
for case in ('aligned','date_mismatch','missing_count_date','missing_count','ambiguous_system','different_racks'):
    observations['physical_'+case]=physical_case(case)

def batch_case(mode='complete'):
    rows=[['Synthetic company','Item A','Box',2,'B1',80],['Synthetic company','Item A','Box',3,'B1',100],
          ['Synthetic company','Item A','Box',4,'B1',100],['Synthetic company','Item A','Unit',2,'B1',60],
          ['Other synthetic company','Item A','Box',2,'B1',40]]
    if mode=='zero_denominator': rows[0][5]=-10;rows[1][5]=0;rows[2][5]=0
    if mode=='missing_identity': rows[1][4]=None;rows[2][4]=None
    if mode=='missing_rate': rows[1][5]=None;rows[2][5]=None
    ann=Ann();_mid_batch_values(ann,list(enumerate(rows,2)),lambda unused:'synthetic source row')
    return ann.capture({'company':'A','item':'B','pack':'C','quantity':'D','batch':'E','rate':'F','variation':'G'})
for case in ('complete','zero_denominator','missing_identity','missing_rate'):
    observations['batch_'+case]=batch_case(case)

def adjustment_case(mode='complete'):
    headers=['Date','Trn No','Item Code','Item Name','Pack','Short','Excess','Short Value','Excess Value']
    row=[date(2026,2,1),'T1','001','Item A','Box',-2,0,6,0]
    rows=[row]
    if mode in ('remove_repeat','count_each','review_repeat'): rows.append(list(row))
    if mode=='missing_value': row[7]=None
    if mode=='distinct_codes':
        other=list(row);other[2]='1';rows.append(other)
    total=[None]*len(headers);total[0]='Total';total[7]=sum(r[7] or 0 for r in rows);total[8]=0
    if mode=='bad_control': total[7]+=1
    reports=[Report(headers,rows+[total])]
    if mode=='conflicting_layout':
        changed=list(headers);changed[7]='Sale Rate Short';changed[8]='Sale Rate Excess'
        reports.append(Report(changed,rows+[total],label='other-layout'))
    if mode=='coverage_gap': reports[0].start=date(2026,2,1)
    src=Source()
    if mode=='review_repeat': src.scope.repeat_rows='review'
    groups,totals,notes,issues,refs,repeats=_hs_adjustment_data(Index(reports),src,count_repeats=mode=='count_each')
    return {'groups':[{'code':g['code'],'branch':g['branch'],'count':g['count'],'short_quantity':g['short_qty'],
                      'short_value':g['short_value'],'short_count':g['short_count']} for g in groups.values()],
            'totals':totals,'issues':len(issues),'repeats':repeats}
for case in ('complete','remove_repeat','count_each','review_repeat','missing_value','distinct_codes','bad_control','conflicting_layout','coverage_gap'):
    observations['adjustment_'+case]=adjustment_case(case)

def closing_case(mode='complete'):
    headers=['Item Code','Item Name','Pack','Batch','Quantity']
    rows=[['001','Item A','Box','B1',8],['001','Item A','Box','B2',-2],['002','Item B','Box','B3',4]]
    if mode=='identical_repeat': rows.append(list(rows[0]))
    if mode=='missing_quantity': rows[1][4]=None
    if mode=='missing_identity': rows[1][0]=None
    if mode=='distinct_code': rows[1][0]='1'
    report=Report(headers,rows);report.title='Valuation of closing stocks'
    reports=[report]
    if mode in ('same_snapshot','conflicting_snapshot'):
        other_rows=[list(row) for row in reversed(rows)]
        if mode=='conflicting_snapshot': other_rows[0][4]=5
        other=Report(headers,other_rows,label='second');other.title=report.title;reports.append(other)
    if mode=='wrong_date': report.asof=date(2026,3,30)
    src=Source();ann=Ann();result=_mvn_closing_valuation(Index(reports),src,ann,'North')
    return {'balances':[{'code':key[0],'name':key[1],'pack':key[2],'quantity':value[0]} for key,value in sorted(result.items())],
            'issues':ann.issues,'notes':ann.notes}
for case in ('complete','identical_repeat','missing_quantity','missing_identity','distinct_code','same_snapshot','conflicting_snapshot','wrong_date'):
    observations['closing_'+case]=closing_case(case)

def expiry_case(mode='physical'):
    keys=['company','code','item','pack','batch','expiry','rate','qty','amount','doc','docday','docpending','docgross','grossqty','grossvalue']
    headers=['Company','Item Code','Item Name','Pack','Batch','Expiry','Rate','Pending Qty','Amount','Document','Document date','Document pending','Document gross','Original quantity','Original value']
    row=['Synthetic company','001','Item A','Box','B1','2025-12',10,5,50,'D1',date(2025,12,1),None,None,None,None]
    rows=[row];src=Source();near=mode.startswith('near_')
    if mode not in ('physical','missing_company','near_month_edge','near_outside'):
        row[7]=None;row[8]=None;row[11:15]=[100,100,10,100]
        if mode!='claims_without_declared_basis': src.v7_rule_overrides={'expiry_pending_basis':'supplier-credit-claims'}
        if mode in ('partly_settled','multi_item_unallocated','complete_line_allocation','incomplete_line_allocation','conflicting_pending'):
            row[11]=40
        if mode in ('multi_item_unallocated','complete_line_allocation','incomplete_line_allocation','conflicting_pending'):
            other=list(row);other[1]='002';other[2]='Item B';other[5]='2026-12';rows.append(other)
            if mode in ('complete_line_allocation','incomplete_line_allocation','conflicting_pending'):
                headers[8]='Pending amount';row[8]=15;other[8]=25
            if mode=='incomplete_line_allocation': other[8]=None
            if mode=='conflicting_pending': other[11]=41
    if mode=='missing_company': row[0]=None
    if near:
        row[5]='2026-06' if mode=='near_month_edge' else '2026-07'
        src.caption='List of stock expiring within next 3 months'
    report=Report(headers,rows);report.expiry_columns=dict(zip(keys,range(len(keys))))
    if mode not in ('physical','missing_company','near_month_edge','near_outside'):
        report.expiry_columns['qty']=None
    ann=Ann(_ROUTES['near'] if near else _ROUTES['expired'])
    _ob_expired(Index([report]),src,ann)
    return ann.capture({'company':'A','code':'B','expiry':'F','rate':'G','quantity':'H','value':'I'})
for case in ('physical','missing_company','fully_pending','partly_settled','claims_without_declared_basis',
             'multi_item_unallocated','complete_line_allocation','incomplete_line_allocation','conflicting_pending','near_month_edge','near_outside'):
    observations['expiry_'+case]=expiry_case(case)

sys.setprofile(None)
print(json.dumps(normalized({'observations':observations,'executed_declarations':sorted(entered)}),sort_keys=True))
'''


def routing(selected):
    body = selected["_ob_expired"].body
    horizon = next(node.value for node in body if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == "horizon" for target in node.targets))
    expired = next(node for node in body if isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                   and isinstance(node.test.left, ast.Attribute) and node.test.left.attr == "id")
    return {"near": horizon.test.comparators[0].value, "expired": expired.test.comparators[0].value}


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
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in CONSTANTS:
            selected[node.targets[0].id] = node
    if selected.keys() != FUNCTIONS | CONSTANTS:
        raise ValueError("A reviewed stock declaration is absent.")
    effective = {item["symbol_sha256"]: item for item in inventory["declarations"] if item["disposition"] == "effective_top_level"}
    anchors = []
    for name in sorted(FUNCTIONS):
        node = selected[name]
        fingerprint = digest(ast.dump(node, include_attributes=False))
        expected = effective[symbol_id(name)]
        if (fingerprint, node.lineno) != (expected["ast_sha256"], expected["line"]):
            raise ValueError("A stock declaration differs from the effective reviewed AST.")
        anchors.append({"symbol_sha256": symbol_id(name), "ast_sha256": fingerprint, "line": node.lineno})
    constants = [{"symbol_sha256": symbol_id(name), "ast_sha256": digest(ast.dump(selected[name], include_attributes=False)),
                  "line": selected[name].lineno} for name in sorted(CONSTANTS)]
    bodies = "\n\n".join(ast.get_source_segment(text, node) for node in sorted(selected.values(), key=lambda node: node.lineno))
    with tempfile.TemporaryDirectory(prefix="getittaxed-private-stock-review-") as temporary:
        module = Path(temporary) / "reviewed_stock.py"
        module.write_text(IMPORTS + "\n" + bodies + "\n_ROUTES=" + repr(routing(selected))
                          + "\n_REVIEWED_SYMBOLS=" + repr({name: symbol_id(name) for name in FUNCTIONS}) + "\n" + DRIVER, encoding="utf-8")
        process = subprocess.run([sys.executable, "-I", str(module)], cwd=temporary, check=True, capture_output=True, text=True, timeout=5)
    observed = json.loads(process.stdout)
    result = {"version": 1, "source_sha256": digest(raw), "inventory_sha256": inventory["inventory_sha256"],
              "probe_sha256": digest(Path(__file__).read_bytes()), "anchors": anchors, "constant_anchors": constants,
              "executed_declarations": observed["executed_declarations"],
              "method": "Executed pinned final effective stock/expiry AST bodies with explicit synthetic adapters in an isolated five-second subprocess.",
              "adapters": ["Synthetic report discovery, admitted scope, headings and physical count observation metadata",
                           "Synthetic current caption text and source report recording",
                           "Absent manufacturer lookup reported explicitly; independent identity family covers actual consensus lookup"],
              "limitations": ["Original filesystem discovery, native readers, company authentication and source coverage admission are not executed.",
                              "Call entry coverage is not branch coverage or complete legacy parity.",
                              "Prefiltered source lists cannot prove a broader requested population.",
                              "Supplier credit balances do not independently establish physical return quantities.",
                              "All dates, quantities, names and rates are synthetic; no client report is evaluated."],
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
