# Observed rate comparisons and order shortfalls

These finite deterministic listings require a cited caption and complete physical
headings. They bind each source by its own report declaration, issuer, office
and printed interval. The engine reconstructs those bindings from current
inputs before accepting a result. Multiple competing exports or missing
selection operands withhold the table. The master repeat policy applies to
complete physical rows with their section context. Conflicting rates and
unknowns cannot silently disappear through an inferred deduplication rule.

## Bill lines

“List items by bill with selling rate below both retail price and purchase rate”
compares each reported sale rate with both observed benchmarks. Both inequalities
are strict. Quantity does not enter this test. Reported zero quantities are
preserved, and nonpositive quantities are separately identified in the evidence.
The comparison proves the observed rates only. It cannot certify purchase
invoices or establish a positive sale volume. The separate per-unit and total
variation cells remain unresolved unless the template states a convention.

To specify a signed difference, include both output headings and append both
sentences to the same bill caption. For example, a complete caption can read

> List items by bill with selling rate below both retail price and purchase rate.
> Variation per unit = selling rate minus purchase rate.
> Variation in value = quantity times variation per unit.

The subtraction must pair “selling rate” with “purchase rate”, “retail price”
or “retail rate” in either order. The second sentence must use the multiplication
shown above. The grammar ignores letter case and repeated whitespace. It accepts
an optional period after the original caption and at the end of the definition.
The intermediate period is required. No absolute value, currency conversion or
rounding convention is implied. Quantities retain their sign, including zero.
An incomplete clause, an extra directive, a competing variation instruction or
a formula in place of a caption or heading cannot authorize the calculation.
Separate fully declared tables on the same worksheet can use different rules.

Selection, repeat checks and observed rate fields retain the captured values.
Only after selection can a variation operand use the unique decimal at the
physical source cell's fixed precision. This requires an authenticated numeric
OOXML cell without a formula or format overrides, independent proof that both
spellings encode the same binary64 number, and preservation of the strict
inequality. The evidence records each changed operand with its address, raw XML
value, fixed decimal, format and common encoding. Other digits remain exact.
Execution and verification rebuild the operation from the original caption,
physical headings, scope and source columns, then evaluate the projections
independently. The observed-bill coverage notice still applies even when all
requested amounts are available.

## Batches

“Show products in the same batch with distinct prices” compares observations
within the same office, manufacturer, item, pack and batch. Text identities
are exact. Separate observations of numerically equal rates do not establish
a rate difference. Each surviving observation in a group with multiple rates
keeps its own price and quantity. A percentage variation requires an explicit
reference price and denominator. No lowest-rate or highest-rate convention is
inferred.

## Orders

A partial fulfilment caption followed by “List of orders not fulfilled –
20% to 80% listed” admits a current loss-of-order export. A separate coverage
notice preserves any unreplaced month placeholders. This establishes only
the observed reporting-period sample. It cannot establish an unknown date
range or complete fulfillment history.

The issued and lost quantities together must equal the order. The range is
inclusive on the exact lost quantity over positive ordered quantity. Two
separate calculations compare cross-products and exact rational numbers.
A reported percentage must agree on inclusion and pass a 0.0051 point
consistency check. Reported loss amounts must be within 0.005 of lost
quantity times sales rate. These screens allow for source rounding and
serialization. They do not adjust any value or permit rounding across
a selection boundary. Zero orders have no percentage. Slash-separated
dates need one interpretation consistent with every date and the declared
period. Missing averages, missing remarks and conflicting section and
detail party codes are explicit unknown cells.

## Verification

Run `PYTHONPATH=engine python -m unittest engine.tests.test_price_reports engine.tests.test_explicit_price_variation -v`.
The synthetic tests cover moved labels, renamed sources, scope isolation,
strict and inclusive boundaries, exact numeric comparisons, unrelated
template text, unsupported variations, ambiguous dates, contradictory
facts and deliberate changes to a plan or receipt. The saved workbook
test also checks the explicit unresolved-cell comment. No private source
files are needed to reproduce these tests.
