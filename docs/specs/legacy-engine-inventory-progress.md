# Deterministic migration progress

## Contract and scope

The v0.6 deterministic compiler produces the same version 1 task, source
relation, execution, evidence and publication contracts as the other modes. It
does not evaluate financial results itself and does not construct an agent or a
provider. `DeterministicPlanner.build(template, inventory, *, manifest=None,
scope=None)` accepts an independently reviewed requirement inventory without
rediscovering it. `build_from_inventory` is the equivalent explicit entry point.

Current captions, output headings, formatting, company, branch, dates, numeric
limits and unit declarations determine each compiled operation. Unknown clauses,
ambiguous bindings and incomplete destinations remain explicit unresolved
requirements or inventory issues. They do not become verified completion.

## Implemented and focused verification

Thirty-six synthetic end-to-end tests currently pass through the shared
executor and independent verification. They cover dynamic inclusive and strict
thresholds, current scope, transaction duplicates, split and renamed sources,
exact named measures, arithmetic projections, percentages, grouped measures,
typed joins, relative days, Boolean predicates, stable output sorting, physical
output gaps, explicit header interpretation, current formula dependencies,
approved memory, retained ML ranking, checkpoint integrity and zero agent calls.
Grouped derived calculations, chained joins, source metadata, inline heading
assignments, nullable/distinct counts, snapshot date basis and worker recovery
boundary checks are now included.

The compiler calls retained audit intelligence and approved memory through their
shared interfaces. Advice ranks candidate inspection; it does not select final
money, remove candidate sources or authorize field substitutions. Ambiguous
financial fields still block compilation.

## Private legacy evidence

The sanitized AST inventory records 718 top-level declarations, 673 unique
effective top-level symbols and 45 overridden declarations. It contains hashes,
source spans, categories and rebinding metadata, without raw private source,
embedded packages, credentials or business literals.

The original seven characterization tests established reviewed synthetic
contract expectations before compiler migration. These are shared evaluator
tests, not claims that the legacy program was executed. A separate
`legacy-engine-inventory-characterization-v1.json` receipt now records eleven
source-hash-pinned reviewed legacy declarations extracted into an isolated
temporary module: nine pure declarations plus the final return-ratio body and
its notes adapter. The financial body uses explicit synthetic source discovery,
identity and stock adapters. Observations cover comparator boundaries, signed
returns, undefined denominators, missing-stock withholding, calendar clamping,
duration bounds, numeric words and ambiguous dates. The complete original
application and its client-specific workflows have not been executed. This
receipt cannot certify all 673 effective symbols.

## Completion and remaining parity boundary

Every Boolean leaf is checked for current percentage-unit evidence. Retained
alias implementations are recorded with their captured declaration AST hashes.
The shared snapshot hunks in `relation_schema.py` and `relations.py` are left for
the root integration commit; the compiler commit contains only owned files.

`legacy-engine-inventory-migration-v1.md` documents the supported contract and
the remaining portable grammar and field-level partial-table gaps. Full legacy
behavioral parity remains unproven; unknown material requirements remain
explicit. The machine-readable migration record distinguishes inventory-only
declarations from original AST characterization.

Focused validation command:

```sh
GETITTAXED_REVIEWED_LEGACY_SOURCE=/authorized/private/reference.py \
  PYTHONPATH=engine .venv/bin/python -m unittest \
  engine.tests.test_deterministic_planner \
  engine.tests.test_deterministic_legacy_characterization
```

Result on 2026-12-11: **45 tests passed** (36 compiler/application-contract
cases and 9 legacy evidence cases), including actual regeneration against the
reviewed private reference. The focused run took 1.712 seconds. The ordinary
public-only run skips private receipt regeneration and still validates its
committed hash and anchors. `git diff --check` passed for the owned changes.

No remote push, merge, or release is performed by this workstream.
