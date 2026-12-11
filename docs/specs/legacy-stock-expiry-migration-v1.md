# Stock, expiry and batch behavior: bounded migration evidence

This record combines execution of eight reviewed effective legacy routines with
current generic compiler/executor acceptance. It covers nonmoving and slow stock,
hold duration, physical count variance, batch prices, adjustments, closing stock
and supplier expiry balances. It does not claim complete legacy parity or
automatic admission of every old report format.

## Original-body evidence

The [public characterization receipt](legacy-stock-expiry-characterization-v1.json)
contains 54 synthetic scenarios and anchors 52 effective declarations plus three
constants to the reviewed original AST inventory. The private source is pinned
to SHA-256
`8ee4bc57dab6d7a536c9892997c8df67de72203081a7b4b73731c985d7925130`.
Only the selected bodies and constants are executed in a temporary `python -I`
subprocess with a five-second deadline. Actual call-frame tracing records 50
named reviewed functions entered. The remaining declaration anchors are the
original repeat-tracker classes; their named methods are not reported as
top-level function entry counts.

The probe admits synthetic report discovery, source scope, column layouts and
physical count observation metadata through explicit adapters. It executes the
original row handling, numeric/date parsing, comparisons, reductions, control
checks, repeat trackers and allocation logic. Source timing is checked by the
reviewed body; the synthetic report generation-date adapter has no additional
date. Missing manufacturer lookup is represented explicitly as unavailable;
the separately reviewed identity family covers actual consensus lookup.

No original application import or filesystem discovery is executed. The public
receipt contains no private paths, source bodies, dispatch identifiers,
credentials or client data. Call entry coverage does not establish branch
coverage. All quantities, dates, rates, companies and item identifiers are
synthetic.

| Family | Original cases executed | Observed boundary |
| --- | --- | --- |
| Nonmoving stock | Complete rows, missing purchase date, missing quantity, future purchase, identical repeat, signed quantity, strict age | Ages are recomputed at the sample end. A missing purchase date can leave known nonzero quantity/value intact when age is not an eligibility condition. A missing quantity is not zero. Negative nonzero balances remain signed. A strict 30-day rule excludes exactly 30 days. |
| Slow stock | Complete eligibility, missing batch/sales, missing eligibility percentage, broader requested comparison | An admitted source percentage can establish eligibility while sales quantity and batch remain unavailable. Missing eligibility cannot be guessed. A broader condition over a prefiltered export remains a coverage issue. |
| Held batches | Strict/inclusive month duration, distinct quantities in one batch, exact repeat, future start, month-end edges | Duration is evaluated by adding months to the held date, then comparing with the review date. The original preserves month ends: February 28 plus one month is March 31. Distinct complete source rows remain separate even when batch identity repeats. |
| Physical counts | Aligned dates, different count date, absent count date/count, ambiguous system match, different racks | The count and system values may be independently available while variance is withheld for mismatched dates. Rack identity resolves otherwise repeated item codes. An ambiguous ledger match is not selected arbitrarily. |
| Batch price comparison | Full company/item/pack/batch identity, missing identity/rate, zero comparison rate | Only groups with multiple distinct rates are displayed. The comparison uses the group's lowest rate and each row's own denominator. Company and pack differences do not merge. A zero denominator remains unavailable. |
| Stock adjustments | Signed values, exact-repeat removal, explicit count-each policy, unresolved repeat policy, absent value, distinct codes, bad footer, conflicting overlapping layouts, coverage gap | ERP shortage value follows its quantity sign. Exact `001` and `1` codes remain separate. Physical footer totals and deduplicated included values are distinct controls. Conflicting overlapping transaction layouts are excluded; missing coverage remains an issue. |
| Closing valuation | Signed batches, exact repeats, unknown quantity/identity, distinct codes, equivalent or conflicting snapshots, wrong snapshot day | Signed batch quantities sum to the item balance. Missing quantity withholds that item only; missing item identity prevents exact population balances. Identical complete snapshots can use one copy; differing snapshots on the same day are not added. Another date is not substituted. |
| Expiry and pending credits | Physical pending balance, missing manufacturer, fully/partly pending credit, undeclared credit basis, complete/incomplete/conflicting line allocations, month-edge horizon | A partly settled credit does not establish a remaining item quantity. Per-item pending values require reconciliation against every line of the complete document, including lines outside the expiry selection. Month-only expiry means the last day of the month. Supplier identity does not establish manufacturer identity. |

One original branch displays original document quantities while also reporting
that credit claims do not prove physical stock. The replacement acceptance does
not adopt that inference: a physical pending quantity stays unknown unless
current physical evidence establishes it. Similarly, original partial summaries
may report a total of available values with an issue. Such a subtotal is not
treated as a fully verified complete financial result.

## Current functional acceptance

`engine/tests/test_legacy_stock_expiry_recipes.py` creates renamed native source
tables and a moved current template with output at D7. Every accepted result
passes both execution and independent reconstruction. The current captions
state their calculation, population, duplicate policy, units and date rules.
No source filename or old hard-coded instruction is installed as financial
authority.

The production paths exercised are:

1. **Nonmoving fields:** signed nonzero stock remains known when the last
   purchase date is unavailable. Reusing the unavailable age in selection stops
   the whole calculation rather than silently dropping the record.
2. **Slow eligibility:** a current percentage-point declaration and purchase
   date select the supported row; missing batch and sales fields remain final
   unknowns. No sales quantity is reconstructed from a percentage alone.
3. **Calendar hold:** strict and inclusive forward month comparisons use an
   explicit `preserving month ends` policy. Removing that phrase uses the
   separately declared clamp policy, producing the different February boundary
   deliberately. A future hold start is excluded. Complete-row deduplication
   retains distinct quantities in the same batch.
4. **Physical variance:** exact item/rack matching preserves the correct
   system quantity. A current cited `IF(DAYS(...)=0, difference, NA())` leaves
   variance unknown when observation dates differ. Ambiguous cardinality fails
   before output.
5. **Batch rates:** partitioned `MIN` and distinct-count measures use company,
   item, pack and lot. The current row's own rate remains the denominator.
   Because the current caption explicitly asks for a ratio on each row, the
   minimum-rate row displays a verified zero; the original left that presentation
   cell unwritten. This is a declared current instruction, not a legacy-blank
   equivalence claim.
6. **Adjustments:** the current expression states the shortage sign rule.
   Explicit complete-record duplicate keys distinguish counting each source
   occurrence from removing exact repeats. Leading-zero item codes stay distinct.
7. **Closing groups:** a missing numeric value makes only that group's quantity
   measure unknown. Its independently supported value measure and another
   group's quantity remain available. Consuming the unknown quantity in
   `having` still fails atomically. A separate complete-key test verifies
   signed totals and exact-repeat removal.
8. **Expiry month:** a current expression builds the first day of a supplied
   `YYYY-MM` month and applies `EOMONTH`. The current start/horizon comparison
   includes June 30 and excludes July and the sample-end month without a
   day-count approximation.
9. **Credit allocation:** window measures examine all lines in each document
   before the expiry filter. Minimum/maximum pending balances establish
   consistency; complete line allocations must sum to the document pending
   amount. An unselected line with a missing amount or conflicting document
   balance prevents a falsely verified allocation for the selected expired
   line. Partial settlement leaves quantity unknown.
10. **Physical evidence and manufacturer:** money and a supplier claim are not
    substitutes for physical quantity or maker identity. Missing current fields
    remain explicit final-cell unknowns while the proved monetary value survives.

The saved-report test runs the real scheduler and durable ledger, final
accountability, native workbook publisher and saved-package verifier. The
resulting synthetic XLSX contains code `001`, a numeric independently allocated
value of 15, and a cleared pending-quantity cell annotated `UNRESOLVED`. An
unrelated original template note survives. The task has a separate partial
receipt; it is not a valid complete result and emits no fully verified financial
evidence event. Unknown-lineage tampering fails independent verification.

## Admission boundaries and declared differences

- An approved source population remains a prerequisite. A prefiltered
  nonmoving/slow export does not prove a broader all-stock query. The original
  warning is recorded; the current tests do not infer missing stock populations.
- The closing-stock arithmetic is tested against an explicitly approved current
  population. Automatically deciding which of conflicting same-day exports is
  authoritative is not established by these cases. No rule adds different
  snapshots merely because their dates match.
- Source scope, historical coverage, count observation metadata and printed
  footer authenticity are business-evidence admission questions. Native table
  boundaries prove file population, not those external facts. The original
  coverage/footer behavior is characterized separately from the current
  admitted-source arithmetic.
- Unknown values cannot be consumed as duplicate keys, group identities,
  selection conditions, order keys, join keys or fully verified downstream
  inputs. A missing numeric measure is preserved only when its group and row
  population are independently established. The exact-repeat acceptance uses
  complete keys; it does not equate two missing financial operands.
- Allocation requires complete document-level facts, not only expiry-selected
  rows. Document pending money and physical quantity remain separate concepts.
- Original per-row omission and partial financial writes are not reproduced as
  silent success. The current contract records explicit unknown positions and
  reasons, keeps the audit partial and withholds successful financial learning.

These are finite tested operator combinations and documented prerequisites.
They do not certify every legacy layout, source-reader variant, narrative
classification, manufacturer mapping or future stock report.

## Reproduction

```bash
python scripts/characterize_legacy_stock_expiry.py "$REVIEWED_LEGACY_SOURCE" \
  --output /tmp/stock-expiry-characterization.json
PYTHONPATH=engine GETITTAXED_REVIEWED_LEGACY_SOURCE="$REVIEWED_LEGACY_SOURCE" \
  python -m unittest engine.tests.test_legacy_stock_expiry_recipes -v
```

The private-source reproduction test is optional when no explicitly authorized
path is supplied; normal CI checks the public commitments and runs the current
production-engine acceptance. The saved workbook is temporary synthetic test
output. No client file is changed.

## Validation performed

All seventeen tests in this focused family passed together with private-source
reproduction enabled, reproducing all 54 original synthetic cases. The twelve
current-engine tests include independent reconstruction and the actual saved
XLSX publication case; the other five check the original receipt, behavioral
boundaries and reproduction. The unit/window pass-through cases also exposed
and now cover the compiler's explicit field-availability propagation contract.
No additional complete-engine run or native release proof is claimed here.
