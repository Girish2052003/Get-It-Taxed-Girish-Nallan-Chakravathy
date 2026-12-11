#!/usr/bin/env python3
"""Execute reviewed legacy credit/payment AST bodies on declared synthetic data.

This developer-only probe never imports the original application. The complete
source hash and each effective declaration must match the public AST inventory.
Only selected bodies and constants enter a temporary isolated five-second
subprocess. Public output contains hashes and synthetic observations, not the
private source, business literals, paths, discovery state or credentials.
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from inventory_legacy_engine import REVIEWED_CHARACTERIZATION_SOURCE, digest, symbol_id

ROOT = Path(__file__).resolve().parents[1]
FUNCTIONS = {
    "_ha_aging", "_ha_profiles", "_ha_cheques", "_credit_history", "_ledger_bank_evidence",
    "_ledger_charge_adjustments", "_ledger_narrated_returns", "_ledger_returns",
    "_payment_at_sample_end", "_ledger_months", "_ledger_epf", "_ledger_esic", "_ledger_gst",
    "_credit_timestamp", "_credit_date_range", "_credit_id", "_credit_normal_name", "_credit_record",
    "_ledger_num", "_ledger_date_value", "_ledger_cheque_id", "_ledger_sum", "_ledger_stat_rows", "_ledger_stat_total",
    "_lc_matches", "_lc_duration_matches", "_lc_date_bound", "_lc_text",
    "_ha_id", "_ha_key", "_ha_row", "_ha_col", "_ha_refs", "_ha_amount", "_src_norm", "_src_exact_key", "_ERPReturn",
}
CONSTANTS = {"_CREDIT_HISTORY_FILE", "_CREDIT_COVER", "_CREDIT_DECISIONS", "_CREDIT_SCOPE",
             "_HA_CHEQUE_FIELDS", "_HA_INSUFFICIENT", "_LC_NUMBER"}

IMPORTS = """
import calendar as _lc_calendar
import datetime
import json
import operator
import re
import re as _ledger_re
import sys
from collections import defaultdict
from datetime import date, datetime as _CreditTime, timedelta as _CreditDelta
from datetime import date as _ledger_date, datetime as _ledger_datetime, timedelta as _ledger_delta
from datetime import date as _SrcDay, datetime as _SrcDateTime
from decimal import Decimal, Decimal as _ledger_decimal, InvalidOperation as _ledger_invalid
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple as _LedgerTuple
_LC_CMP = {">":operator.gt, "<":operator.lt, ">=":operator.ge, "<=":operator.le, "=":operator.eq, "!=":operator.ne}
class _SrcCellError(tuple): pass
class _SrcMonthDate(datetime.datetime): pass
class _SrcMonthDay(datetime.date): pass
class _DNativeSources: pass
class SourceError(ValueError): pass
"""

DRIVER = r'''
executed_declarations=set()
def trace_declaration(frame,event,arg):
    if event=='call' and frame.f_code.co_filename==__file__ and frame.f_code.co_name in _REVIEWED_SYMBOLS:
        executed_declarations.add(_REVIEWED_SYMBOLS[frame.f_code.co_name])
sys.setprofile(trace_declaration)

def normalized(value):
    if isinstance(value, (date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, (Decimal, float)):
        return format(Decimal(str(value)).normalize(), 'f')
    if isinstance(value, dict):
        return {key: normalized(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalized(item) for item in value]
    return value

class Ann:
    def __init__(self, route='synthetic'):
        self.id, self.sheet = route, 'Synthetic report'
        self.data, self.formulas, self.issue_count, self.note_count = {}, {}, 0, 0
    def put(self, cell, value, evidence):
        self.data[cell] = (value, 'synthetic evidence')
    def formula(self, cell, text, value, evidence):
        self.put(cell, value, evidence)
        self.formulas[cell] = True
    def issue(self, *unused): self.issue_count += 1
    def note(self, *unused): self.note_count += 1
    def value(self, cell): return self.data.get(cell, (None,))[0]
    def capture(self, roles):
        return {'values': {role:self.value(cell) for role,cell in roles.items()},
                'unwritten_roles': [role for role,cell in roles.items() if cell not in self.data],
                'issues': self.issue_count}

class Scope:
    def __init__(self, start=date(2026,1,1), end=date(2026,3,31)):
        self.start,self.end=start,end
    def includes(self, value): return self.start <= _ledger_date_value(value) <= self.end

class Source:
    def __init__(self, **values):
        self.scope=Scope()
        self.period_end=self.scope.end
        self.files=[]
        self.unreadable=[]
        self.data={}
        self.headers={}
        self.policies={}
        self.__dict__.update(values)
    def ref(self, *unused): return 'synthetic current fact'
    def resolve(self, source, sheet, **unused):
        if getattr(self,'narrated',False) and unused.get('header_row')==6:
            raise SourceError('No eligible source in synthetic scenario')
        return Path('synthetic-export')
    def rows(self, source, sheet, *unused, **unused_keywords):
        if sheet in self.headers and unused and unused[0]==10:
            return [(10,self.headers[sheet])]
        return list(self.data.get(sheet,[]))
    def source_windows(self, *unused): return [(self.scope.start,self.scope.end)]
    def matches_entity(self, value): return value=='Synthetic entity'
    def statutory_exports(self, *unused): return [Path('synthetic-months')]
    def template_text(self, *args): return self.template_values.get(args[-1], 'Synthetic current rule')

class Report:
    branch='North'
    rel='Synthetic current source'
    def __init__(self, rows=()): self.rows=list(rows)
    def ref(self, *unused): return 'synthetic original row'
    def iterrows(self, *unused): return self.rows

def _report_scope(src): return src.scope
def _sample_start(src): return src.scope.start
def _ledger_check_metadata(*unused, **unused_keywords): return None
def _scope_date(value): return _ledger_date_value(value)
def _same_header_text(left,right): return ' '.join(str(left).casefold().split())==' '.join(str(right).casefold().split())
def _wletter(number):
    result=''
    while number:
        number,part=divmod(number-1,26)
        result=chr(65+part)+result
    return result
get_column_letter=_wletter
def _lc_criterion(src, route, cell):
    if hasattr(src,'age_rules'): return src.age_rules[cell]
    return getattr(src,'criterion',('>',Decimal('1'),None,'unit'))
def _ha_ledger(ix,src,ann): return src.ledgers
def _ha_customer_days(ix,src,ann): return src.master_days
def _ha_terms(ix,src,ann): return src.terms
def _v7_master_profiles(ix,src,ann): return src.profiles
def _v7_account_activity(ix,src,ann,branches): return src.activity
def _v7_closing_accounts(ix,src,ann,branches): return src.balances
def _hgp_ev(*unused): return 'synthetic original complete group'
def _ha_mark(*unused): return None
def _ha_select(ix,src,ann,*unused): return src.selected

observations={}
def age_case(missing=False, overdue=False):
    report=Report()
    end=date(2026,3,31)
    rows=[('001','Cedar sample','SB/older',date(2026,2,10),Decimal('100'),Decimal('80'),2,2),
          ('001','Cedar sample','CR/credit',date(2026,3,3),Decimal('-10'),Decimal('-10'),3,3),
          ('002','Birch sample','SB/boundary',date(2026,3,1),Decimal('40'),Decimal('40'),4,4)]
    key=('North','001','cedar sample')
    src=Source(ledgers=[(report,rows)],master_days={} if missing else {key:(30,'synthetic current master')},terms={},profiles={},
               age_rules={'A5':('>=',Decimal('30'),None,'day'),'A6':('>',Decimal('30'),None,'day')})
    src.scope.end=end; src.period_end=end
    if overdue:
        src.terms[('North','001','cedar sample','older',date(2026,2,10),Decimal('100'))]=(45,Decimal('2'),None,'synthetic dated terms',{Decimal('80')})
    ann=Ann(_ROUTES['overdue'] if overdue else _ROUTES['age_detail'])
    _ha_aging(SimpleNamespace(),src,ann)
    return ann.capture({'summary':'E5','customer':'A8','invoice':'C8','age':'E8','amount':'G8','credit_days':'H8','due':'I8'}
                       if not overdue else {'customer':'A8','credit_days':'D8','age':'E8','balance':'F8'})
observations['age_signed_credits_and_strict_boundary']=age_case()
observations['age_missing_terms_preserves_invoice']=age_case(missing=True)
observations['overdue_dated_terms_precede_master']=age_case(overdue=True)

def profile_case(limit='100', balance='150', threshold='25'):
    report=Report(); key=('001','cedar sample')
    vals={'code':'001','party':'Cedar sample','limit':limit,'discount':'2','days':'30','category':'Current'}
    src=Source(profiles={'North':(report,1,['key']*7,{'limit':2}, {key:(vals,2)})},
               activity={},balances={'North':{key:(Decimal(balance),'synthetic dated closing balance')}},
               criterion=('>',Decimal(threshold),None,'%'))
    ann=Ann(_ROUTES['limit_profile'])
    _ha_profiles(SimpleNamespace(),src,ann)
    return ann.capture({'customer':'A8','limit':'C8','balance':'G8','deviation':'H8'})
observations['limit_does_not_require_current_sales']=profile_case()
observations['limit_strict_boundary']=profile_case(balance='125')
observations['limit_zero_is_undefined']=profile_case(limit='0')

def history_case(mode='blocked'):
    src=Source()
    src.files=[SimpleNamespace(name=_CREDIT_HISTORY_FILE)]
    day=date(2026,2,1); prior=date(2025,12,1); credit=30
    if mode=='at_due_boundary': prior=date(2025,12,31); day=date(2026,1,30)
    covered=['Synthetic entity',src.scope.start,src.scope.end,_CREDIT_SCOPE,1,'Synthetic reviewer',src.scope.end,'Coverage-1']
    decision=['SB/current',datetime.datetime.combine(day,datetime.time(10)), '001','Cedar sample',Decimal('40'),Decimal('0'),
              'Snapshot-1',Decimal('10'),'SB/prior',prior,prior+_CreditDelta(days=credit),Decimal('10'),credit,
              date(2025,1,1),date(2026,12,31),'Contract-1','BLOCK',date(2025,1,1),date(2026,12,31),'Policy-1',
              None,None,None,None,None]
    if mode=='authorized_waiver':
        decision[20:25]=['Waiver-1',datetime.datetime.combine(day,datetime.time(9)),datetime.datetime.combine(day,datetime.time(11)),'Authorized reviewer','Evidence-1']
    if mode=='wrong_identity': decision[0]='SB/changed'
    if mode=='late_waiver':
        decision[20:25]=['Waiver-1',datetime.datetime.combine(day,datetime.time(11)),datetime.datetime.combine(day,datetime.time(12)),'Authorized reviewer','Evidence-1']
    src.data={'Coverage':[(2,covered)],'Decisions':[] if mode=='missing_decision' else [(2,decision)],
              'Sheet1':[(7,[None,day,'SB/current','Cedar sample',Decimal('40')])]}
    ann=Ann()
    try:
        accepted=_credit_history(src,ann)
    except ValueError:
        return {'rejected':True,'writes_before_rejection':len(ann.data)}
    result=ann.capture({'customer':'A8','credit_days':'D8','prior_age':'E8','before_bill_balance':'F8'})
    return {'rejected':False,'coverage_accepted':accepted,**result}
for case in ('blocked','at_due_boundary','authorized_waiver','wrong_identity','late_waiver','missing_decision'):
    observations['credit_history_'+case]=history_case(case)

def bank_case(mode='complete'):
    register={'1':('001','0007',date(2026,2,3),Decimal('80'))}
    row=['1','001','0007',date(2026,2,3),'80','Yes','2','Document-1']
    if mode=='wrong_identity': row[1]='1'
    src=Source(data={'Bank evidence':[] if mode=='missing' else [(4,row)]})
    try:
        _,_,result=_ledger_bank_evidence(src,register)
    except ValueError:
        return {'rejected':True}
    return {'rejected':False,'insufficient':result['1'][0],'collected':result['1'][1]}
for case in ('complete','wrong_identity','missing'):
    observations['bank_match_'+case]=bank_case(case)

def charge_case(mode='partial_collection'):
    day=date(2026,2,3)
    register={'17':_ERPReturn(7,'001','Cedar sample','7',None,day,Decimal('80'),Decimal('5'),'insufficient funds'),
              '18':_ERPReturn(8,'002','Birch sample','8',None,day,Decimal('40'),Decimal('0'),'signature differs')}
    first=['RQ/17',day,'001',None,'7',None,'5',None,date(2026,2,5),'Receipt-1','2']
    second=[None]*8+[date(2026,4,1),'Receipt-later','3']
    if mode=='wrong_identity': first[2]='1'
    if mode=='before_return': first[8]=date(2026,2,2)
    if mode=='fully_collected': second[8]=date(2026,3,1)
    src=Source(data={'LIST OF RETURN CHEQUE CHARGES':[(7,first),(8,second),(9,['Total',None,None,None,None,None,'5',None,None,None,None])]})
    ann=Ann()
    try: _ledger_charge_adjustments(src,ann,register,'synthetic register')
    except ValueError: return {'rejected':True,'writes_before_rejection':len(ann.data)}
    # The original body publishes a count statement, not an unpaid monetary
    # balance. Retain the count only; no source-specific sentence is published.
    match=re.match(r'(\d+) returned cheques across (\d+) customers',ann.value('A6'))
    return {'rejected':False,'no_collection_events':int(match[1]),'no_collection_accounts':int(match[2]),'issues':ann.issue_count}
for case in ('partial_collection','fully_collected','wrong_identity','before_return'):
    observations['charge_'+case]=charge_case(case)

def returns_case(mode='matched_bank'):
    src=Source(criterion=('>',Decimal('1'),None,'unit'))
    rows=[]; banks=[]
    for index,(code,amount,why) in enumerate((('001','80','Yes'),('001','40','Yes'),('002','20','No')),1):
        rows.append((6+index,[str(index),date(2026,2,1),f'check-{index}',code,'Cedar sample' if code=='001' else 'Birch sample',None,amount,date(2026,2,3),'0',None]))
        banks.append((3+index,[str(index),code,f'check-{index}',date(2026,2,3),amount,why,'0',f'Document-{index}']))
    src.data={'List of Returned Cheques':rows,'Bank evidence':banks if mode=='matched_bank' else []}
    src.template_values={'A5':'Return frequency greater than the current criterion'}
    ann=Ann()
    _ledger_returns(src,ann)
    return {**ann.capture({'customer':'A9','count':'C9','amount':'D9'}),
            'reasons_unconfirmed':getattr(ann,'unconfirmed_return_reasons',False)}
observations['returned_payment_matched_bank']=returns_case()
observations['returned_payment_missing_bank_is_unconfirmed']=returns_case('missing_bank')

def narrated_case(mode='complete'):
    src=Source(narrated=True,criterion=('>',Decimal('1'),None,'unit'))
    day=date(2026,2,3)
    rows=[(7,['1',date(2026,2,1),'0007','001','Cedar sample',None,'80',day,'17','5','insufficient funds',None,None]),
          (8,['2',date(2026,2,1),'0008','001','Cedar sample',None,'40',day,'18','0','insufficient funds',None,None]),
          (9,['Total',None,None,None,None,None,'120',None,None,'5',None,None,None])]
    if mode=='unknown_reason': rows[1][1][10]='unclassified synthetic reason'
    if mode=='bad_control': rows[2][1][6]='121'
    adjustments=[(7,['RQ/17',day,'001',None,'7',None,'5',None,date(2026,2,5),'Receipt-1','2']),
                 (8,['Total',None,None,None,None,None,'5',None,None,None,None])]
    src.data={'List of Returned Cheques':rows,'LIST OF RETURN CHEQUE CHARGES':adjustments}
    ann=Ann()
    try: _ledger_returns(src,ann)
    except ValueError: return {'rejected':True,'writes_before_rejection':len(ann.data)}
    return {'rejected':False,**ann.capture({'customer':'A9','count':'C9','amount':'D9'})}
for case in ('complete','unknown_reason','bad_control'):
    observations['narrated_returns_'+case]=narrated_case(case)

def dynamic_return_case(mode='complete'):
    keys=[_ha_key(names[0]) for names in _HA_CHEQUE_FIELDS]+[_ha_key('Serial Number'),_ha_key('Return Voucher Number'),_ha_key('Cheque Date')]
    day=date(2026,2,3)
    rows=[['001','Cedar sample',Decimal('80'),day,Decimal('5'),'insufficient funds','0007',1,'17',date(2026,2,1)],
          ['001','Cedar sample',Decimal('40'),date(2026,2,4),Decimal('0'),'insufficient funds','0008',2,'18',date(2026,2,1)],
          ['002','Birch sample',Decimal('20'),day,Decimal('0'),'signature differs','0009',3,'19',date(2026,2,1)]]
    if mode in ('identical_repeat','conflicting_event'):
        repeat=list(rows[0]);repeat[7]=99
        if mode=='conflicting_event': repeat[2]=Decimal('81')
        rows.append(repeat)
    if mode=='unknown_reason': rows[2][5]='unclassified synthetic reason'
    def selected(items,branch):
        total=[None]*len(keys);total[0]='Total';total[2]=sum(row[2] for row in items);total[4]=sum(row[4] for row in items)
        report=Report([(i+2,row) for i,row in enumerate(items+[total])]);report.branch=branch
        return report,1,keys
    tables=[selected(rows,'North')]
    if mode=='branch_separation': tables=[selected([rows[0]],'North'),selected([rows[1]],'South')]
    src=Source(selected=tables,criterion=('>',Decimal('1'),None,'unit'))
    ann=Ann();_ha_cheques(SimpleNamespace(),src,ann)
    return {**ann.capture({'customer':'A9','count':'C9','amount':'D9'}),'notes':ann.note_count}
for case in ('complete','identical_repeat','conflicting_event','unknown_reason','branch_separation'):
    observations['dynamic_returns_'+case]=dynamic_return_case(case)

def months_case(mode='complete'):
    src=Source()
    if mode=='partial_edges': src.scope=Scope(date(2026,1,15),date(2026,3,15)); src.period_end=src.scope.end
    src.data={'Synthetic monthly':[(2,[date(2026,1,1),'10']),(3,[date(2026,2,1),'20']),(4,[date(2026,3,1),'30'])]}
    if mode=='missing': src.data['Synthetic monthly'].pop(1)
    if mode=='duplicate': src.data['Synthetic monthly'].append((5,[date(2026,2,1),'20']))
    ann=Ann()
    try: rows,_=_ledger_months(src,ann,None,'Synthetic monthly',2,14,1,{},1,2)
    except ValueError: return {'rejected':True,'issues':ann.issue_count}
    return {'rejected':False,'months':[row[3] for row in rows],'issues':ann.issue_count}
for case in ('complete','partial_edges','missing','duplicate'):
    observations['statutory_months_'+case]=months_case(case)

# Monthly discovery/coverage is characterized above. The following financial
# bodies receive an already selected synthetic month through the declared
# adapter, so their arithmetic and payment-cutoff behavior are isolated.
_reviewed_months=_ledger_months
def _ledger_months(src,ann,*unused,**unused_keywords): return src.selected_months,'synthetic selected month'
def statutory_case(kind,mode='paid'):
    src=Source(); month=date(2026,2,1); payment=date(2026,3,10)
    if mode=='later': payment=date(2026,4,1)
    if mode=='missing': payment=None
    src.template_values={'C27':'Employer share @ 3.25%','D27':'Employee share @ 0.75%'}
    global STATIC
    STATIC={'Synthetic report':{'D27':'Synthetic unrelated original heading'}}
    if kind=='epf':
        row=[month,'1000','1000','1000','120','0','30','50','0','0','5','5','210','10','200',None,date(2026,3,15),payment,None]
        if mode=='contradictory': row[12]='211'
        roles={'wages':'B11','employee':'E11','payable':'I11','paid':'K11','difference':'L11','paid_on':'N11','delay':'O11'}
        function=_ledger_epf
    elif kind=='esic':
        row=[month,'1000','32.5','7.5','40','40','0',date(2026,3,15),payment,None,'Synthetic receipt']
        if mode=='contradictory': row[4]='41'
        src.headers={'ESIC':[None,None,'Employer share @ 3.25%','Employee share @ 0.75%']}
        roles={'wages':'B28','employer':'C28','employee':'D28','payable':'E28','paid':'F28','difference':'G28','paid_on':'I28','delay':'J28'}
        function=_ledger_esic
    else:
        row=[None,month,'100','0',None,'98','99']
        if mode=='contradictory': row[3]='1'
        roles={'books':'B47','return_one':'C47','return_two':'D47','difference_one':'E47','difference_two':'F47','return_difference':'G47'}
        function=_ledger_gst
    src.selected_months=[(Path('synthetic-months'),2,row,month)]
    ann=Ann()
    try: function(src,ann,Path('synthetic-months'))
    except ValueError: return {'rejected':True,'writes_before_rejection':len(ann.data)}
    return {'rejected':False,**ann.capture(roles)}
for kind in ('epf','esic'):
    for mode in ('paid','later','missing','contradictory'):
        observations['statutory_'+kind+'_'+mode]=statutory_case(kind,mode)
for mode in ('paid','contradictory'):
    observations['statutory_gst_'+mode]=statutory_case('gst',mode)
sys.setprofile(None)
print(json.dumps(normalized({'observations':observations,'executed_declarations':sorted(executed_declarations)}),sort_keys=True))
'''


def _routing_constants(selected):
    """Keep old dispatch literals in the private temporary probe, not the record."""
    def compared_value(test):
        return next(node.comparators[0].value for node in ast.walk(test)
                    if isinstance(node, ast.Compare) and isinstance(node.left, ast.Attribute)
                    and node.left.attr == "id" and len(node.comparators) == 1
                    and isinstance(node.comparators[0], ast.Constant))
    age = selected["_ha_aging"]
    detail = next(node for node in age.body if isinstance(node, ast.If)
                  and any(isinstance(item, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "summary_rule"
                                                             for target in item.targets) for item in node.body))
    terms = next(node.value for node in age.body if isinstance(node, ast.Assign)
                 and any(isinstance(target, ast.Name) and target.id == "terms" for target in node.targets))
    rule = next(node.value for node in selected["_ha_profiles"].body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "rule" for target in node.targets))
    return {"age_detail": compared_value(detail.test), "overdue": compared_value(terms.test),
            "limit_profile": compared_value(rule.test)}


def characterize(path, reviewed_inventory=None):
    reviewed_inventory = reviewed_inventory or json.loads((ROOT / "docs/specs/legacy-engine-inventory-v1.json").read_text())
    raw = Path(path).read_bytes()
    if digest(raw) != REVIEWED_CHARACTERIZATION_SOURCE or digest(raw) != reviewed_inventory["source_sha256"]:
        raise ValueError("The authorized private source differs from the reviewed version.")
    text = raw.decode("utf-8-sig")
    selected = {}
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in FUNCTIONS:
            selected[node.name] = node
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in CONSTANTS:
            selected[node.targets[0].id] = node
    if selected.keys() != FUNCTIONS | CONSTANTS:
        raise ValueError("A reviewed declaration or constant is absent.")
    effective = {item["symbol_sha256"]: item for item in reviewed_inventory["declarations"] if item["disposition"] == "effective_top_level"}
    anchors = []
    for name in sorted(FUNCTIONS):
        node = selected[name]
        fingerprint = digest(ast.dump(node, include_attributes=False))
        expected = effective[symbol_id(name)]
        if fingerprint != expected["ast_sha256"] or node.lineno != expected["line"]:
            raise ValueError("An effective financial declaration differs from the reviewed inventory.")
        anchors.append({"symbol_sha256": symbol_id(name), "ast_sha256": fingerprint, "line": node.lineno})
    constants = [{"symbol_sha256": symbol_id(name), "ast_sha256": digest(ast.dump(selected[name], include_attributes=False)),
                  "line": selected[name].lineno} for name in sorted(CONSTANTS)]
    slices = "\n\n".join(ast.get_source_segment(text, node) for node in sorted(selected.values(), key=lambda node: node.lineno))
    with tempfile.TemporaryDirectory(prefix="getittaxed-private-credit-review-") as temporary:
        module = Path(temporary) / "reviewed_credit_payments.py"
        module.write_text(IMPORTS + "\n" + slices + "\n_ROUTES=" + repr(_routing_constants(selected))
                          + "\n_REVIEWED_SYMBOLS=" + repr({name:symbol_id(name) for name in FUNCTIONS}) + "\n" + DRIVER, encoding="utf-8")
        executed = subprocess.run([sys.executable, "-I", str(module)], cwd=temporary, check=True,
                                  text=True, capture_output=True, timeout=5)
    observed = json.loads(executed.stdout)
    result = {"version": 1, "source_sha256": digest(raw), "inventory_sha256": reviewed_inventory["inventory_sha256"],
              "probe_sha256": digest(Path(__file__).read_bytes()), "anchors": anchors, "constant_anchors": constants,
              "executed_declarations": observed["executed_declarations"],
              "method": "Executed reviewed effective legacy AST bodies on declared synthetic rows in an isolated five-second subprocess.",
              "adapters": ["Synthetic source discovery and metadata already admitted to the declared scope",
                           "Synthetic current master, dated invoice terms, activity and closing-balance lookup inputs",
                           "Synthetic report recording and original dispatch selectors",
                           "Full monthly selection body tested separately before financial-body month adapter"],
              "limitations": ["Original filesystem discovery, native workbook readers, UI and provider code are not executed.",
                              "Historical credit coverage is an attestation; underlying record authenticity is not established.",
                              "Bank, charge and statutory examples use synthetic data only; no real client or legal liability is inferred.",
                              "This receipt is not a family-wide or complete legacy behavioral parity claim."],
              "observations": observed["observations"]}
    result["sha256"] = digest(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    result = characterize(arguments.source)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": "characterized", "cases": len(result["observations"]), "declarations": len(result["anchors"]),
                      "receipt_sha256": result["sha256"]}, sort_keys=True))


if __name__ == "__main__":
    main()
