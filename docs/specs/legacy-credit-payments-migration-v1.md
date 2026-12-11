# Credit and payment behavior: bounded migration evidence

This record covers selected effective credit, return-payment and statutory
reconciliation behavior from the authorized legacy reference. It combines
execution of original AST bodies with functional acceptance of the current
generic compiler, shared executor, independent verifier and workbook publisher.
It does not claim complete legacy parity or authenticate client evidence.

## Evidence and reproduction

The public [characterization receipt](legacy-credit-payments-characterization-v1.json)
contains 43 synthetic observations, 37 effective declaration anchors and seven
constant anchors. The complete private reference is pinned to SHA-256
`8ee4bc57dab6d7a536c9892997c8df67de72203081a7b4b73731c985d7925130`.
Every selected declaration is checked against the effective top-level declaration
in [the existing inventory](legacy-engine-inventory-v1.json). Overridden earlier
bodies are not substituted for the final effective implementations.

The probe runs only the reviewed slices and explicit synthetic adapters in a
temporary `python -I` subprocess with a five-second deadline. It does not import
the original application. Its public result includes source, inventory, probe,
AST and receipt hashes; it contains no private paths, source bodies, dispatch
literals, business identities or credentials. Actual call-frame tracing records
35 named reviewed functions entered during the cases. The remaining anchors are
the return-record tuple class and a date-bound helper whose branch was not
entered. This is entry coverage, not branch coverage.

The adapters admit synthetic source discovery/metadata, source scope, current
master/dated-term/activity/closing-balance lookups and report recording. The
original monthly-selection body is executed separately; the original financial
bodies then receive a declared selected-month adapter. The characterizer does
not establish original filesystem discovery or native-reader behavior.

`unwritten_roles` in the receipt means that the original routine did not write
that semantic output. It does not, by itself, mean a missing value: a frequency
screen with no qualifying account also has unwritten output roles. The scenario
and issue/rejection fields distinguish these cases.

Developer reproduction requires an explicitly supplied authorized copy:

```bash
python scripts/characterize_legacy_credit_payments.py "$REVIEWED_LEGACY_SOURCE" \
  --output /tmp/credit-payments-characterization.json
PYTHONPATH=engine GETITTAXED_REVIEWED_LEGACY_SOURCE="$REVIEWED_LEGACY_SOURCE" \
  python -m unittest engine.tests.test_legacy_credit_payment_recipes -v
```

The portable acceptance suite normally validates the public receipt and current
engine. It reruns the private original-body probe only when that explicit
environment variable is configured. No private source is needed for normal CI.

## Original-body observations

| Family | Executed boundaries | Observed behavior |
| --- | --- | --- |
| Invoice age and dated terms | Positive invoice versus signed credit, strict 30-day detail boundary, inclusive summary boundary, absent master terms, dated terms differing from current master | The selected old invoice is 49 days old with outstanding 80. The signed credit affects the signed account balance of 70 but not positive-invoice aging. Missing terms leave invoice identity, age and amount intact. Dated invoice terms of 45 days take precedence over a 30-day master value. |
| Credit limit | Closing balance 150 against limit 100 with no current sales; exact 25% boundary; zero limit | The final effective limit routine admits the 50% excess without requiring current sales, excludes the strict 25% boundary, and reports a zero-limit ratio as undefined. |
| Historical credit decisions | Before-bill balance, exact covered bill identity, due-day boundary, valid waiver, waiver issued after the bill, missing decision | A covered blocked bill with prior age 62 and credit term 30 produces the before-bill balance of 10. Due-day equality and a valid already-authorized waiver produce no exception row. Identity mismatch, late waiver and incomplete decision coverage reject before output. |
| Bank and charge evidence | Exact account/cheque/date/amount identity, missing bank evidence, receipt before return date, collection before and after the cutoff | `001` does not match `1`. Missing or mismatched bank rows reject. Charge receipts before the return date reject. A later receipt is excluded at the cutoff. The legacy charge summary counts events with no collection; it is not an unpaid monetary balance. |
| Return variants | Matched-bank variant, narrated-register fallback, dynamic headers, footer controls, identical repeated rows, conflicting event, unknown reason, branch separation | Known insufficient-funds events sum to 120 across two events. Identical repeats are deduplicated after physical footer reconciliation; a conflicting event is withheld. Unknown narrations remain issues. Accounts do not merge across branches. Missing matched bank evidence leaves the older variant explicitly unconfirmed. |
| Monthly completeness | Complete months, partial edge months, a missing month, duplicate same-file month | The original selection includes full months only. Partial edges are disclosed; missing required months and duplicate same-file months reject. It does not prorate partial months silently. |
| Contribution and payment status | Admitted components, contradictory total, current payment, later payment, missing payment | Wages and liabilities remain written when payment is outside the cutoff or absent. Paid amount, difference, payment date and delay remain unwritten. Contradictory components reject. One old routine writes two rate labels before rejecting; current atomic execution intentionally does not preserve such incidental writes. |
| Three-way return reconciliation | Books 100, first return 98, second return 99; conflicting excluded category | The pairwise differences are 2, 1 and -1. The original source-specific exclusion is observed, not installed as a universal current rule. |

All amounts, dates, rates, thresholds, names and identifiers in these examples
are synthetic. An original hard-coded contribution rate is evidence about the
old program, not a current legal rule or a new product default.

## Current functional acceptance

The tests in `engine/tests/test_legacy_credit_payment_recipes.py` create real
native spreadsheet tables under a renamed export, move requested output to D7
on a renamed report sheet, compile explicit current captions, execute the shared
finite operations and independently reconstruct their values and lineage.

The current tests exercise these capabilities:

1. A current positive-invoice population, `DAYS` age and an explicitly strict or
   inclusive boundary preserve the older invoice result without counting signed
   credit documents as positive invoices.
2. An absent dated credit term is a final-cell unknown. Invoice identity and
   outstanding amount remain independently verified; no zero-day term is
   invented.
3. A closing-balance credit-limit ratio uses the current fraction declaration
   and threshold. No current-sales prerequisite is introduced. A zero
   denominator used for selection remains an atomic failure.
4. An admitted historical decision is matched by exact composite bill/account
   identity before dated aging. A missing match cannot quietly remove the bill
   or supply a zero prior balance. The tested view is already attested; the
   engine does not create that attestation.
5. Returned-payment frequency and amount use the explicit current reason and
   group by both branch and account. A similarly numbered account at another branch
   cannot push an account over the threshold.
6. Charge receipts use exact composite voucher/account identity, typed date
   comparisons against the return date and the current reporting cutoff. A
   leading-zero identity mismatch cannot create a valid receipt match.
7. Current contribution formulas use rates stated in the current template.
   Changing the synthetic rates from 3.25% and 0.75% to 4% and 1% changes the
   computed amounts. There is no embedded legacy-rate fallback.
8. The exact cited expression `IF(..., value, NA())` marks a payment after the
   current cutoff as unavailable only at final projection. Wages, component
   amounts and liability remain known. A separately paid row remains complete.
9. A current component reconciliation using a stated tolerance is consumed
   before selection; a contradictory source total stops the calculation.
10. A supplied current required-month population is left-joined one-to-one to
    monthly liabilities. A missing month produces an explicit unresolved cell
    at that month's position, while known months remain available. Duplicate
    month identity fails cardinality. A partial set is never a fully verified
    financial result.
11. Three-way return differences use the current named fields and current
    population. No old jurisdictional or source-layout exclusion is silently
    applied.

The publication case uses the real scheduler and durable audit ledger, final
accountability, native workbook publisher and saved-package verifier. The saved
report retains numeric wages/component/liability values; future-payment and
difference cells are cleared and annotated `UNRESOLVED`. A genuinely paid row
retains its numeric payment and zero difference. The original unrelated template
annotation remains intact. The scheduler records a separate partial result and
emits no fully verified financial evidence event. Tampered unknown operands and
invented zero values fail independent result verification.

The published artifact is a temporary synthetic test output. No real client
report is created or modified by this acceptance suite.

## Explicit prerequisites and remaining exceptions

- **Historical completeness and authority:** a current full-period decision
  attestation, its authenticated scope, invoice count/identity, dated policies
  and authorized waivers are business inputs. Complete filesystem traversal does
  not prove historical record completeness or waiver authority. The current
  acceptance tests the calculation on an admitted decision view; it does not
  reconstruct or certify every original attestation workflow.
- **Customer changes:** the reviewed history body is a before-bill credit-policy
  decision routine. It is not a generic customer-master change-history engine.
  No such capability is claimed from this characterization.
- **Returns and charges:** the generic exact-join/grouping/date primitives are
  functional. New narration categories still need current classification
  evidence; register fee and receipt-collection status are distinct. These tests
  do not claim automatic admission of every original register layout, old
  footer convention, reason taxonomy or unmatched-bank workflow.
- **Monthly and legal scope:** the current required-month set and rates must be
  stated or admitted from current evidence. The test does not infer statutory
  deadlines, contribution law, full-month policy or jurisdictional exclusions.
- **Original control-flow differences:** the current partial-cell contract may
  retain independently reconstructed known months/fields while an old routine
  rejected a whole section. Unknowns remain explicit, the audit remains partial,
  and successful financial learning is withheld. This is a declared migration
  choice, not a claim of identical control flow.

These prerequisites preserve the distinction between an available finite
calculation and evidence sufficient to use it. Family-wide parity and complete
automatic interpretation of the old source-specific program remain outside
this bounded evidence.

## Validation performed

- Thirteen focused tests passed together with private-source reproduction
  enabled; all 43 original synthetic cases reproduced the committed receipt.
- Two additional focused tests passed for required-month absence/duplicates and
  contradictory component reconciliation.
- The branch grouping and return-reconciliation cases were rerun with actual
  `Branch` and `Period` output headings after the template parser was corrected
  to distinguish explicit requested output headings from scope key/value labels.
  Both passed. They no longer need renamed headings to avoid that false scope.
- The tests exercise the production compiler, shared execution and independent
  reconstruction; the publication test also verifies the saved XLSX package.

These are fifteen distinct focused tests. This record does not claim an
additional full-suite run, native Windows execution or complete release proof.
