#!/usr/bin/env python3
"""Static private-reference inventory with an opt-in pinned characterization.

The default public record deliberately contains no source text, literals, paths,
function names, credentials or embedded libraries. Symbol digests let a reviewer
reproduce every decision against their authorized private copy. --private-names
is useful for a local review, but its output must stay outside the repository.
Inventory alone never executes source. --characterization-output runs only the
explicitly reviewed AST slices against synthetic inputs in a bounded subprocess.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


REFERENCE_VERSION = 1
REVIEWED_CHARACTERIZATION_SOURCE = "8ee4bc57dab6d7a536c9892997c8df67de72203081a7b4b73731c985d7925130"


def digest(value):
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def symbol_id(name):
    return digest("legacy-symbol-v1:" + name)


def category(name):
    low = name.casefold()
    if "ai_" in low or "aireview" in low:
        return "provider_translation"
    if any(word in low for word in ("desktop", "windowsdialog", "entry", "main")):
        return "standalone_interface"
    if "bundled_excel" in low:
        return "dependency_bootstrap"
    if any(word in low for word in ("unpack", "archive", "rar_tools")):
        return "archive_discovery"
    if any(word in low for word in ("cache", "digest", "fingerprint", "content_stamp", "integrity")):
        return "content_identity_cache"
    if any(word in low for word in ("compile", "_d8_", "_dc_", "_gexpr", "_g_num", "_g_threshold")):
        return "bounded_rule_language"
    if any(word in low for word in ("scope", "branch", "company", "period", "_date", "_month")):
        return "scope_identity_calendar"
    if any(word in low for word in ("template", "caption", "header", "layout", "_dt_", "_dn_")):
        return "template_discovery"
    if any(word in low for word in ("source", "catalog", "index", "_src_", "_dcat_", "_h1")):
        return "source_discovery"
    if any(word in low for word in ("write", "_w", "report", "render", "patch", "package")):
        return "workbook_publication"
    if any(word in low for word in ("verify", "reconcile", "control", "coverage", "_vformula")):
        return "verification_reconciliation"
    if any(word in low for word in ("calculate", "_dcalc_", "dresult", "_g_")):
        return "shared_operations"
    if any(low.startswith(prefix) for prefix in ("_stock", "_mid", "_credit", "_ledger", "_lc", "_ht", "_hs", "_ha", "_hgp", "_ob", "_mvn", "_expiry", "_v7", "rules", "h_")):
        return "domain_rule_semantics"
    return "coordination_utility"


def inventory(path, *, private_names=False):
    source = Path(path).read_bytes()
    tree = ast.parse(source.decode("utf-8-sig"))
    declarations, rebinding, definitions = [], [], defaultdict(list)
    bindings = {}
    top = {id(node) for node in tree.body}

    def walk(body, parent="", conditional=False):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qualified = parent + "." + node.name if parent else node.name
                key = symbol_id(qualified)
                entry = {"symbol_sha256": key, "kind": type(node).__name__,
                         "line": node.lineno, "end_line": node.end_lineno,
                         "ast_sha256": digest(ast.dump(node, include_attributes=False)),
                         "top_level": id(node) in top, "conditional": conditional,
                         "category": category(node.name),
                         "calls": sorted({symbol_id(child.func.id) for child in ast.walk(node)
                                          if isinstance(child, ast.Call) and isinstance(child.func, ast.Name)})}
                if private_names:
                    entry["private_symbol"] = qualified
                declarations.append(entry)
                definitions[key].append(entry)
                if not parent:
                    if conditional:
                        bindings.pop(node.name, None)
                    else:
                        bindings[node.name] = entry
                walk(node.body, qualified, conditional)
            elif isinstance(node, ast.Assign):
                value = node.value
                if isinstance(value, (ast.Name, ast.Attribute)):
                    def label(item):
                        return item.id if isinstance(item, ast.Name) else label(item.value) + "." + item.attr if isinstance(item, ast.Attribute) else "dynamic"
                    for target in node.targets:
                        if isinstance(target, (ast.Name, ast.Attribute)):
                            capture = {"line": node.lineno, "target_sha256": symbol_id(label(target)),
                                       "value_sha256": symbol_id(label(value)),
                                       "parent_sha256": symbol_id(parent), "conditional": conditional,
                                       "kind": "attribute_patch" if isinstance(target, ast.Attribute) else "alias_capture"}
                            bound = bindings.get(label(value)) if not parent and not conditional else None
                            if bound:
                                capture.update(captured_declaration_line=bound["line"], captured_ast_sha256=bound["ast_sha256"],
                                               resolution="unconditional_current_declaration")
                                bound.setdefault("retained_by_alias", []).append({"line": node.lineno, "target_sha256": symbol_id(label(target))})
                                bindings[label(target)] = bound
                            else:
                                capture["resolution"] = "runtime_or_external_binding_requires_review"
                                if not parent:
                                    bindings.pop(label(target), None)
                            rebinding.append(capture)
                elif not parent:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            bindings.pop(target.id, None)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and not parent:
                if isinstance(node.target, ast.Name):
                    bindings.pop(node.target.id, None)
            elif isinstance(node, (ast.Import, ast.ImportFrom)) and not parent:
                for alias in node.names:
                    bindings.pop(alias.asname or alias.name.split(".")[0], None)
            elif isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While, ast.Match)):
                for field in ("body", "orelse", "finalbody"):
                    walk(getattr(node, field, []), parent, True)
                for handler in getattr(node, "handlers", []):
                    walk(handler.body, parent, True)
                for case in getattr(node, "cases", []):
                    walk(case.body, parent, True)
    walk(tree.body)
    for key, entries in definitions.items():
        # A local declaration belongs to its enclosing generation; this label
        # does not pretend that every optional runtime branch was executed.
        for index, entry in enumerate(entries):
            entry["generation"] = index + 1
            entry["generations"] = len(entries)
            entry["disposition"] = ("conditional_runtime_binding" if entry["conditional"] else
                                    "effective_top_level" if entry["top_level"] and index == len(entries)-1 else
                                    "overridden_top_level" if entry["top_level"] else "nested_declaration")
    tops = [entry for entry in declarations if entry["top_level"]]
    result = {"version": REFERENCE_VERSION, "source_sha256": digest(source),
              "source_bytes": len(source), "physical_lines": len(source.splitlines()),
              "policy": "Static AST inspection only. No private source, literal, dependency payload or credential is published.",
              "counts": {"top_level_declarations": len(tops),
                         "effective_top_level_symbols": len({entry["symbol_sha256"] for entry in tops}),
                         "top_level_overrides": sum(entry["disposition"] == "overridden_top_level" for entry in tops),
                         "overridden_declarations_retained_by_alias": sum(entry["disposition"] == "overridden_top_level" and bool(entry.get("retained_by_alias")) for entry in tops),
                         "resolved_alias_captures": sum("captured_ast_sha256" in entry for entry in rebinding),
                         "all_declarations": len(declarations),
                         "alias_captures_and_attribute_patches": len(rebinding),
                         "categories": dict(sorted(Counter(entry["category"] for entry in tops).items()))},
              "binding_policy": "Last unconditional top-level declarations are recorded with every generation; aliases capture the declaration present at their assignment. Conditional, nested and external bindings remain marked for runtime review.",
              "declarations": declarations, "rebindings": rebinding,
              "unconditional_bindings": [{"binding_sha256": symbol_id(name), "declaration_line": entry["line"], "ast_sha256": entry["ast_sha256"]}
                                         for name, entry in sorted(bindings.items())]}
    result["inventory_sha256"] = digest(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return result


def characterize_private_reference(path, reviewed_inventory):
    """Run only a hash-pinned, reviewed set of effective legacy declarations.

    This is a developer characterization tool, never an application pathway.
    Exact AST slices stay in a private temporary directory and are removed.
    No original module top-level imports, globals, bootstrap, UI or provider code
    are executed. The driver contains only synthetic data and standard-library
    dependencies; its subprocess has a five-second deadline.
    """
    import subprocess
    import sys
    import tempfile

    raw = Path(path).read_bytes()
    if digest(raw) != REVIEWED_CHARACTERIZATION_SOURCE:
        raise ValueError("Pure-helper execution is restricted to the explicitly reviewed reference version")
    if digest(raw) != reviewed_inventory["source_sha256"]:
        raise ValueError("The private source differs from the reviewed AST inventory")
    tree = ast.parse(raw.decode("utf-8-sig"))
    names = {"_lc_matches", "_lc_date_bound", "_lc_duration_matches", "_scope_add_months",
             "_d8_key", "_dc_numeric", "_d8_number", "_d8_scope_date", "D8RuleError",
             "_ht_return_ratio", "_MvnClosingSummaryNotes"}
    constants = {"_DC_NUMBER", "_DC_N", "_D8_DATE_TOKEN"}
    selected = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names:
            selected[node.name] = node
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in constants:
            selected[node.targets[0].id] = node
    if set(selected) != names | constants:
        raise ValueError("A reviewed helper or constant is absent")
    effective = {item["symbol_sha256"]: item for item in reviewed_inventory["declarations"] if item["disposition"] == "effective_top_level"}
    anchors = []
    for name in sorted(names):
        expected = effective[symbol_id(name)]
        actual = digest(ast.dump(selected[name], include_attributes=False))
        if actual != expected["ast_sha256"]:
            raise ValueError("The effective helper differs from its reviewed AST")
        anchors.append({"symbol_sha256": symbol_id(name), "ast_sha256": actual, "line": selected[name].lineno})
    imports = """import calendar as _lc_calendar
import calendar as _scope_calendar
import calendar as _d8_calendar
import datetime
from datetime import date, date as _ScopeDate, date as _d8_date, datetime as _d8_datetime, timedelta as _d8_delta
from decimal import Decimal, Decimal as _d8_decimal, Decimal as _dc_decimal, Decimal as _MidDecimal
from collections import defaultdict
import re as _d8_re
import re as _dc_re
import unicodedata as _dc_ud
import operator
import json
from types import SimpleNamespace
_LC_CMP = {">":operator.gt, "<":operator.lt, ">=":operator.ge, "<=":operator.le, "=":operator.eq, "!=":operator.ne}
"""
    driver = """
observations = {}
values = [Decimal("46"), Decimal("47"), Decimal("48")]
observations["strict_threshold"] = [_lc_matches((">", Decimal("47"), None, "unit"), value) for value in values]
observations["inclusive_threshold"] = [_lc_matches((">=", Decimal("47"), None, "unit"), value) for value in values]
observations["inclusive_band"] = [_lc_matches(("range", Decimal("46"), Decimal("47"), "%"), value) for value in values]
observations["calendar_clamp"] = _lc_date_bound(date(2024, 1, 31), 1).isoformat()
observations["explicit_month_end"] = _scope_add_months(date(2024, 2, 29), 1).isoformat()
observations["duration_day_boundary"] = [_lc_duration_matches((">", Decimal("13"), None, "day"), date(2024, 3, 1), date(2024, 3, day)) for day in (13, 14, 15)]
observations["numeric_words"] = {value: _d8_number(value) for value in ("two hundred and forty seven", "twenty thirteen", "1.25 million", "-3.50")}
scope = SimpleNamespace(start=date(2024, 1, 1), end=date(2024, 3, 31), near_end=date(2024, 6, 30))
observations["relative_day"] = _d8_scope_date("13 days before period end", scope, set()).isoformat()
observations["relative_month"] = _d8_scope_date("1 month before period end", scope, set()).isoformat()
try:
    _d8_scope_date("02/03/2024", scope, set())
except D8RuleError as error:
    observations["ambiguous_date"] = error.code
else:
    observations["ambiguous_date"] = "unexpected_acceptance"

# The original final financial body runs with synthetic dependency adapters.
# Its source discovery is explicitly outside this characterization boundary.
def _lc_criterion(src, *unused):
    return (src.comparator, Decimal(src.threshold), None, "%")
def _ht_summary(index, src, notes, returned, **unused):
    return (src.returns if returned else src.sales), {"North"}
def _ht_accept_item_aliases(*unused):
    return {}
def _mid_groups(factory):
    return defaultdict(factory)
def _mvn_closing_valuation(index, src, notes, branch):
    return src.snapshots
def _mid_money(value):
    return str(value)
def _ht_write(ann, row, values, refs):
    ann.rows[row] = {"code":values[0], "sales":str(values[2]), "returns":str(values[3]), "stock":None}
class SyntheticAnn:
    id = "synthetic"
    def __init__(self):
        self.rows = {}; self.issues = 0
    def note(self, *unused):
        pass
    def issue(self, *unused):
        self.issues += 1
    def formula(self, cell, formula, value, refs):
        self.rows[int(''.join(c for c in cell if c.isdigit()))]["ratio"] = str(value)
    def put(self, cell, value, refs):
        if isinstance(value, Decimal):
            self.rows[int(''.join(c for c in cell if c.isdigit()))]["stock"] = str(value)
def observe_financial(sales, returns, stock, comparator=">", threshold="25"):
    identity = ("001", "Synthetic product", "Synthetic pack")
    record = lambda value: {"amount":Decimal(value), "ref":["synthetic current fact"]}
    src = SimpleNamespace(v7_rule_overrides={"closing_stock_basis":"sample-end"}, scope=SimpleNamespace(end=date(2026, 4, 30)),
        sales={("North",identity):record(sales)}, returns={("North",identity):record(returns)},
        snapshots={} if stock is None else {identity:(Decimal(stock),"synthetic exact-date stock")}, comparator=comparator, threshold=threshold)
    ann = SyntheticAnn()
    _ht_return_ratio(SimpleNamespace(branches=["North"]), src, ann)
    return {"rows":list(ann.rows.values()), "issue_count":ann.issues}
observations["original_financial_body"] = {
    "signed_ratio":observe_financial("240", "-72", "8"),
    "strict_boundary":observe_financial("240", "-60", "8"),
    "inclusive_boundary":observe_financial("240", "-60", "8", ">="),
    "missing_stock_preserves_known_columns":observe_financial("240", "-72", None),
    "zero_sales_withholds_undefined_ratio":observe_financial("0", "-72", "8")}
print(json.dumps(observations, sort_keys=True))
"""
    slices = "\n\n".join(ast.get_source_segment(raw.decode("utf-8-sig"), node) for node in sorted(selected.values(), key=lambda node: node.lineno))
    with tempfile.TemporaryDirectory(prefix="getittaxed-private-legacy-review-") as temporary:
        module = Path(temporary) / "reviewed_pure_helpers.py"
        module.write_text(imports + "\n" + slices + "\n" + driver, encoding="utf-8")
        process = subprocess.run([sys.executable, "-I", str(module)], cwd=temporary, text=True, capture_output=True, timeout=5, check=True)
    observed = json.loads(process.stdout)
    result = {"version": 1, "source_sha256": reviewed_inventory["source_sha256"], "inventory_sha256": reviewed_inventory["inventory_sha256"],
              "method": "Executed hash-pinned AST slices of reviewed effective legacy declarations in an isolated bounded subprocess.",
              "scope": "Nine pure declarations plus the final return-ratio body and its notes adapter. The financial body uses explicit synthetic discovery, identity and snapshot dependency adapters; original source discovery, other workflows and private business populations were not executed.",
              "anchors": anchors, "observations": observed}
    result["sha256"] = digest(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private-names", action="store_true")
    parser.add_argument("--characterization-output", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    record = inventory(args.source, private_names=args.private_names)
    args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if args.characterization_output:
        args.characterization_output.write_text(json.dumps(characterize_private_reference(args.source, record), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
