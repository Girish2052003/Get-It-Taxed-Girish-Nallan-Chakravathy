# Deterministic revision planning

GIT-269 applies to successive deterministic runs in one application session. Save an edited workbook or updated sources at their original locations, then start a **new** audit in the same workspace. Resuming an interrupted audit retains its original commitments.

## What changes

The worker discovers the complete requirements and captures current evidence before it looks for reusable compiler work. The previous run must have reached verified status in the same workspace, learning namespace, mode, configuration and application session. An automatic worker recommendation can vary between runs without changing the compiler inputs. Each run keeps its own measured limit. The worker checks an HMAC over the prior planning fragments, prior plan digest, run identity and configuration digest. The random key stays in process memory. An invalid, stale, unavailable or oversized cache results in fresh compilation.

A rule change invalidates its task. The planner follows prior dependency edges forward to invalidate dependent expressions and formulas, including references to removed outputs. New owners, changed static operands, effective formatting, scope, aliases, names and current source memberships participate in invalidation. A new matching partition can change the population even if every old source remains unchanged.

For a simple one-field aggregate, the planner rechecks the field against every current table. It can ignore an unrelated data change only where the binder still rejects that field. Compound rules, named populations, joins and ambiguous source selections conservatively depend on the complete catalogue. Workbooks with dynamic tabular outputs rebind formulas to account for changing output extents.

The retained fragments precede dependency repair. Every run repeats grounding, mapping, structural validation, execution, independent verification and saved report checks. The cache never supplies prior financial results. Inspect `deterministic-revision.json` in the run directory to see the prior run, direct changes, removed tasks, recompiled and reused task IDs and the plan digest.

## Named filter parameters

For example, write `Sum of Units where Units > named cell MinimumUnits in C4` and define `MinimumUnits` in Excel as a reference to one fixed numeric input. You can also use `named range` or `defined name`. The output sheet's local definition takes precedence over a workbook definition. The plan retains the definition chain, source address and observed value. Edits to the definition, referenced value or effective number format invalidate the affected operation and its dependents.

The compiler rejects relative names, multiple cells, external workbooks, cycles, formulas and unverified output placeholders as fixed numeric inputs. A percentage-formatted bound requires explicit fraction units on the compared field. The revision tests change a cutoff from 25 to 50, reopen each saved report and check both the strict comparison and a dependent formula.

## Scope of verification

Run `python -m unittest engine.tests.test_revision_planning` with the engine on the Python module path. The suite compares selectively recompiled plans to fresh compilation, exercises mutations and cycles, checks tampered artifacts and opens reports from two real worker invocations. Cross-session, imported, hybrid and agentic plans use their existing planning paths. These tests establish bounded evidence for GIT-269. They do not prove global minimality for arbitrary models or source semantics.

## Where an unresolved instruction belongs

A formatted empty cell next to unfamiliar wording does not establish a destination. When a caption fails to parse and has no explicit address or output marker, the planner records the caption, its modifiers and the adjacent candidate as unresolved. None can supply a verified input. The planner spends no repair attempts on an inferred task for that blank. Another rule that claims the same cell creates a conflict, regardless of worksheet order.

Explicit addresses and marked outputs still get accountable tasks. A supported scalar instruction can still use a single adjacent destination. The distinction preserves formatting, prevents a formula from silently reading a disputed cell as zero and keeps unresolved instructions visible during review. See the adjacency and caption cases in `engine/tests/test_deterministic_planner.py`.
