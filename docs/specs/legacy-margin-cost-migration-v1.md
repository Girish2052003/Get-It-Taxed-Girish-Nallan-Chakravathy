# Weighted margin and cost identity: bounded migration evidence

This family combines the execution of reviewed original bodies with current
template-to-plan acceptance through the production compiler, shared executor,
independent verifier and workbook publisher. It covers finite arithmetic and
identity behavior given admitted current evidence. It does not import the private
application or install its report titles, business identities or pack defaults.

## Original observations

[The characterization receipt](legacy-margin-cost-characterization-v1.json)
contains 49 synthetic scenarios, 21 final effective declaration anchors and
20 named function entries observed by call tracing. All seven primary reviewed
margin/cost bodies are exercised. Each AST anchor is checked against the pinned
inventory before a selected temporary module runs under `python -I` with a
five-second deadline. Discovery, current scope and report recording adapters are
explicit. The public receipt contains hashes and synthetic observations, not
private source bodies, paths, credentials or business populations.

The observed original rules include:

- Deduplicate identical complete invoice rows before reconciling paid and free
  quantities separately. A duplicate cannot be restored to make an item summary
  appear to reconcile; equal delivered totals with swapped paid/free components
  do not prove the same population.
- Weight unit cost by delivered paid plus free quantity. The denominator for
  realized gross sales rate and cost rate is that same delivered quantity. The
  margin denominator remains positive gross sales, while signed returns affect
  a separately reported net-sales value.
- An item-summary `COST` value alone does not establish historical weighted
  cost. A direct item/batch/rate population can establish its explicit cost
  basis; a list or base price is not a substitute.
- Missing returns preserve a proved gross margin and leave net sales unavailable.
  Zero or negative net sales do not replace the gross-sales denominator. Positive
  delivered units and gross revenue are required; finite negative cost is not
  automatically prohibited.
- A transaction bridge checks the same date, invoice, item, customer, batch,
  separate paid/free quantities, compatible pack and unit cost. Its optional
  cost-amount control also reconciles. Explicit code mapping must be unique in
  both directions and retain the complete invoice population.

The old program also admits numeric-only pack counts, a printed unit wildcard,
blank optional free quantity as zero, fixed ERP aliases and fixed small monetary
tolerances. Those observations explain the legacy behavior. They are **not**
installed as universal current authority: current requirements must establish
identity/conversion, zero policy, aliases and tolerance.

## Current functional acceptance

`engine/tests/test_legacy_margin_cost_recipes.py` creates renamed native tables
and a current template whose seven requested outputs begin at D7. The source
columns and dataset names are current synthetic facts; no filename selects a
financial recipe.

The primary example has gross sales of 200, paid quantity 8 and free quantity 2.
Two distinct invoice lines deliver two units at cost 7 and eight at cost 17. The
weighted cost is 150, gross unit rate 20, cost unit rate 15 and gross margin 0.25.
The unweighted mean cost 12 is explicitly incorrect for this population.
Signed returns of -240 produce net sales of -40 without altering that margin.
An unrelated item-summary cost of 999 is not selected. Exact duplicate policy
retains the two distinct lines and removes only a repeated complete fact.

Hidden named control measures feed those seven requested outputs without adding
columns to the template. The tests change the current threshold from strict to
inclusive at 25%, reject separate paid/free mismatches and verify that duplicates
are never reinstated to satisfy a control. A current positive-revenue condition
is applied before evaluating excluded zero-denominator derived expressions.
Negative cost remains signed unless the current requirement says otherwise.

Numeric expression operands inside grouped reductions use the existing bounded
arithmetic evaluators. Missing raw numeric inputs withhold only that group's
measure when no eligibility condition consumes it; known sibling values and good
groups remain. Unknown selection, ordering, key or later aggregate inputs remain
atomic failures. Numeric literals inside the grouped expression are grounded to
the actual current template. A changed ungrounded literal is rejected.

Aggregate rounding is applied once after reduction. Two exact row costs of
0.005 sum to 0.01 under final two-place half-up rounding. The different result
0.02 requires an explicit current `SUM(ROUND(..., 2))` row expression. The
independent evaluator checks both cases. Unsupported or nonterminating row
arithmetic without a declared row rounding rule remains unresolved.

The exact transaction-bridge fixture uses three current datasets. It joins
printed code and item identity to the current bridge, then matches every
invoice/customer/batch/date/paid/free key against the cost population. Current
source-specific issuer, branch and date predicates exclude foreign or future
references before joining. Explicit per-source complete-record duplicate keys
operate before cardinality checks. Partitioned distinct counts establish one
internal population per printed identity and one external owner per internal
population before the final grouped report.

Nine bridge variants cover the complete case, exact repeats, foreign/future
rows, wrong party, unproved pack, bad unit cost, bad amount control, two internal
populations and two external owners. Only the first three produce the proved
margin. The template supplies the tested cost tolerance 0.000001 and amount
tolerance 0.02; neither value is a compiler default. The displayed summary pack
description is preserved, and no arithmetic unit conversion is inferred from it.

The saved-report test runs the real scheduler and durable ledger, final
accountability, native workbook publisher and saved-package verifier. With
missing returns, six known output cells survive, the net-sales cell is cleared
and annotated `UNRESOLVED`, and an unrelated template annotation is retained.
The separate partial receipt is not a valid complete financial result, cannot
feed a downstream task and emits no fully verified financial learning event.

## Evidence prerequisites and deliberate differences

The current population must be complete for the requested period and identity.
Source capture proves the admitted bytes and rows; it does not certify external
business completeness or determine which conflicting report is authoritative.
An exact current crosswalk or explicitly authorized normalization is needed when
identifiers or units differ. Legacy inferred name/pack choices and numeric-only
pack wildcards are not permission to guess a current match.

The current compiler can compose partitioned controls and grouped measures,
explicit source filters and duplicate policies, exact joins and numeric
expressions. It cannot infer an unstated tolerance, currency conversion, pack
conversion, missing free quantity or historical cost. A missing cost that affects
requested margin eligibility blocks the task; an unfiltered request can retain
independently proved sibling cells with an explicit unknown cost/margin.

This closes the finite margin/cost family given those inputs. It does not certify
all original source-discovery branches, historical client layouts or future
wording. The central record therefore keeps universal legacy behavioral parity
false while recording the implemented portable capability contract separately.

## Reproduction

```bash
PYTHONPATH=engine GETITTAXED_REVIEWED_LEGACY_SOURCE="$REVIEWED_LEGACY_SOURCE" \
  python -m unittest engine.tests.test_legacy_margin_cost_characterization \
  engine.tests.test_legacy_margin_cost_recipes
```

The original-source reproduction is optional when no explicitly authorized path
is supplied. Normal CI validates the committed receipt and runs the current
compiler/execution/publication fixtures. Every workbook produced by these tests
is temporary synthetic output; no client report is changed.
