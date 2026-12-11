#!/usr/bin/env python3
"""Read-only AST inventory of a private reference; never imports or executes it.

The default public record deliberately contains no source text, literals, paths,
function names, credentials or embedded libraries. Symbol digests let a reviewer
reproduce every decision against their authorized private copy. --private-names
is useful for a local review, but its output must stay outside the repository.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


REFERENCE_VERSION = 1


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
                walk(node.body, qualified, conditional)
            elif isinstance(node, ast.Assign):
                value = node.value
                if isinstance(value, (ast.Name, ast.Attribute)):
                    def label(item):
                        return item.id if isinstance(item, ast.Name) else label(item.value) + "." + item.attr if isinstance(item, ast.Attribute) else "dynamic"
                    for target in node.targets:
                        if isinstance(target, (ast.Name, ast.Attribute)):
                            rebinding.append({"line": node.lineno, "target_sha256": symbol_id(label(target)),
                                              "value_sha256": symbol_id(label(value)),
                                              "parent_sha256": symbol_id(parent), "conditional": conditional,
                                              "kind": "attribute_patch" if isinstance(target, ast.Attribute) else "alias_capture"})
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
                         "all_declarations": len(declarations),
                         "alias_captures_and_attribute_patches": len(rebinding),
                         "categories": dict(sorted(Counter(entry["category"] for entry in tops).items()))},
              "declarations": declarations, "rebindings": rebinding}
    result["inventory_sha256"] = digest(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private-names", action="store_true")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(inventory(args.source, private_names=args.private_names), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
