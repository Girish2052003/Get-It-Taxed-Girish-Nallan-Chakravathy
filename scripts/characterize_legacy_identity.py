#!/usr/bin/env python3
"""Characterize reviewed private identity lookup code using synthetic populations.

Only the selected, hash-pinned declarations run. The old application module,
embedded packages, provider hooks and business data never execute or enter git.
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


NAMES = {"_expiry_company_literal", "_expiry_company_code", "_expiry_company_identity",
         "_expiry_company_reference_layout", "_ExpiryCompanyLookup", "_ob_cell", "_hs_key"}

IMPORTS = '''import re
import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
def get_column_letter(index):
    value = ''
    while index:
        index, tail = divmod(index - 1, 26)
        value = chr(65 + tail) + value
    return value
'''

DRIVER = r'''
END = date(2026, 4, 30)
HEADINGS = ['Item code', 'Item name', 'Pack', 'Manufacturer']
class Report:
    def __init__(self, number, rows, *, branch='North', company='Synthetic issuer',
                 asof=END, end=None, headings=None, title='Item reference'):
        self.branch, self.company, self.asof, self.end = branch, company, asof, end
        self.path = 'synthetic-reference-' + str(number)
        self.rel, self.sheet, self.title = self.path, 'Facts', title
        self.top = [headings if headings is not None else HEADINGS]
        self.rows = rows
    def iterrows(self, start):
        return enumerate(self.rows, start)
    def ref(self, location):
        return self.path + '::Facts!' + str(location)
class Notes:
    def __init__(self):
        self.notes, self.issues = [], []
    def note(self, message):
        self.notes.append(message)
    def issue(self, message):
        self.issues.append(message)
def observe(reports, query=('001', 'Synthetic product', 'Box'), repeat=False):
    scope = SimpleNamespace(end=END, matches_company=lambda value: value == 'Synthetic issuer')
    src, ann = SimpleNamespace(scope=scope, used=set()), Notes()
    # Deliberately broad index: the original lookup must recheck issuer/branch.
    lookup = _ExpiryCompanyLookup(SimpleNamespace(find_reports=lambda **unused: reports), src, ann, 'North')
    value, refs, error = lookup.resolve(*query)
    if repeat:
        lookup.resolve(*query)
    return {'value': value, 'references': refs.split(' | ') if refs else [],
            'error': 'conflicting' if error and error.startswith('conflicting') else 'missing' if error else None,
            'used': sorted(src.used), 'notes': len(ann.notes), 'issues': len(ann.issues)}
row = lambda company, code='001', pack='Box': [code, 'Synthetic product', pack, company]
cases = {}
def check(name, actual, expected):
    if any(actual.get(key) != value for key, value in expected.items()):
        raise AssertionError((name, actual, expected))
    cases[name] = {'passed': True, 'observed': actual, 'expected': expected}
check('same_identity_agreement_retains_both_sources',
      observe([Report(1, [row('  Example Works  ')]), Report(2, [row('example   WORKS')])]),
      {'value': 'Example Works', 'error': None, 'used': ['synthetic-reference-1', 'synthetic-reference-2'],
       'references': ['synthetic-reference-1::Facts!D2', 'synthetic-reference-2::Facts!D2'], 'notes': 0})
check('disagreement_does_not_choose_first_source',
      observe([Report(1, [row('Example Works')]), Report(2, [row('Another Works')])]),
      {'value': None, 'error': 'conflicting', 'used': []})
check('issuer_and_branch_rechecked_after_index_filter',
      observe([Report(1, [row('Wrong branch')], branch='South'),
               Report(2, [row('Wrong issuer')], company='Another issuer'), Report(3, [row('Right')])]),
      {'value': 'Right', 'used': ['synthetic-reference-3'], 'error': None})
check('future_snapshot_excluded', observe([Report(1, [row('Future')], asof=date(2026, 5, 1))]),
      {'value': None, 'error': 'missing', 'used': [], 'notes': 1})
check('future_period_end_excluded', observe([Report(1, [row('Future')], end=date(2026, 5, 1))]),
      {'value': None, 'error': 'missing', 'used': [], 'notes': 1})
check('historical_reference_is_qualified_once_per_source',
      observe([Report(1, [row('Historical')], asof=date(2026, 3, 31))], repeat=True),
      {'value': 'Historical', 'notes': 1, 'error': None})
check('undated_reference_is_qualified', observe([Report(1, [row('Undated')], asof=None)]),
      {'value': 'Undated', 'notes': 1, 'error': None})
check('leading_zero_text_identity_preserved', observe([Report(1, [row('Wrong', code='1')])]),
      {'value': None, 'error': 'missing'})
check('native_numeric_identity_matches_integer_spelling',
      observe([Report(1, [row('Right', code=Decimal('1.0'))])], ('1', 'Synthetic product', 'Box')),
      {'value': 'Right', 'error': None})
check('decimal_text_identity_not_reinterpreted',
      observe([Report(1, [row('Wrong', code='1.0')])], ('1', 'Synthetic product', 'Box')),
      {'value': None, 'error': 'missing'})
check('pack_identity_not_guessed', observe([Report(1, [row('Wrong', pack='Box of 10')])]),
      {'value': None, 'error': 'missing'})
check('missing_identity_does_not_match', observe([Report(1, [row('Wrong', code=None)])], (None, 'Synthetic product', 'Box')),
      {'value': None, 'error': 'missing'})
check('supplier_is_not_manufacturer', observe([Report(1, [row('Supplier')], headings=[*HEADINGS[:3], 'Supplier'])]),
      {'value': None, 'error': 'missing', 'used': []})
check('ambiguous_manufacturer_headers_do_not_choose_a_column',
      observe([Report(1, [[*row('One'), 'Two']], headings=[*HEADINGS, 'Company'])]),
      {'value': None, 'error': 'missing', 'issues': 1})
check('unrecognized_reference_layout_does_not_guess',
      observe([Report(1, [row('Wrong')], title='Unrelated movement log')]),
      {'value': None, 'error': 'missing'})
check('case_and_whitespace_only_identity_normalization',
      observe([Report(1, [row('Exact supplied trunc.', code='001', pack='  bOx ')])], ('001', '  SYNTHETIC   product ', 'BOX')),
      {'value': 'Exact supplied trunc.', 'error': None})
check('missing_manufacturer_not_replaced_by_zero', observe([Report(1, [row(' ')])]),
      {'value': None, 'error': 'missing'})
invalid_codes = [None, True, False, float('nan'), float('inf'), Decimal('NaN')]
check('invalid_identity_values_abstain', {'values': [_expiry_company_code(value) for value in invalid_codes]},
      {'values': [''] * len(invalid_codes)})
print(json.dumps(cases, sort_keys=True))
'''


def characterize(source: Path, inventory: dict) -> dict:
    raw = source.read_bytes()
    if digest(raw) != REVIEWED_CHARACTERIZATION_SOURCE or inventory.get("source_sha256") != digest(raw):
        raise ValueError("The private source must match the explicitly reviewed inventory")
    text = raw.decode("utf-8-sig")
    selected = {node.name: node for node in ast.parse(text).body
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in NAMES}
    if set(selected) != NAMES:
        raise ValueError("The reviewed identity declarations are incomplete")
    effective = {row["symbol_sha256"]: row for row in inventory["declarations"]
                 if row["disposition"] == "effective_top_level"}
    anchors = []
    for name, node in sorted(selected.items()):
        signature = digest(ast.dump(node, include_attributes=False))
        if effective[symbol_id(name)]["ast_sha256"] != signature:
            raise ValueError("A selected declaration is not the reviewed final effective body")
        anchors.append({"symbol_sha256": symbol_id(name), "ast_sha256": signature, "line": node.lineno})
    slices = "\n\n".join(ast.get_source_segment(text, node)
                          for node in sorted(selected.values(), key=lambda node: node.lineno))
    with tempfile.TemporaryDirectory(prefix="getittaxed-private-identity-review-") as temporary:
        module = Path(temporary) / "reviewed_identity.py"
        module.write_text(IMPORTS + "\n" + slices + "\n" + DRIVER, encoding="utf-8")
        result = subprocess.run([sys.executable, "-I", str(module)], cwd=temporary,
                                capture_output=True, text=True, timeout=5, check=True)
    cases = json.loads(result.stdout)
    receipt = {"schema_version": 1, "family": "exact_identity_and_lookup_consensus", "passed": True,
               "source_sha256": digest(raw), "inventory_sha256": inventory["inventory_sha256"],
               "method": "Executed seven final effective hash-pinned AST declarations with synthetic report/index/annotation adapters in an isolated five-second subprocess.",
               "boundary": "Legacy fixed report-title/header aliases are characterized, not imported as universal rules. Replacement bindings must come from the current template or approved compatible memory. No original top-level bootstrap, private population, provider or installed application was executed.",
               "anchors": anchors, "case_count": len(cases), "cases": cases}
    receipt["sha256"] = digest(json.dumps(receipt, sort_keys=True, separators=(",", ":")))
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--inventory", type=Path, default=Path(__file__).resolve().parents[1] / "docs/specs/legacy-engine-inventory-v1.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = characterize(args.source, json.loads(args.inventory.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "case_count": result["case_count"], "sha256": result["sha256"]}))
