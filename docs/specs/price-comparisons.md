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
invoices or establish a positive sale volume. Neither benchmark establishes
the requested sign or variation convention. The separate per-unit and total
variation cells remain unresolved.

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

Run `PYTHONPATH=engine python -m unittest engine.tests.test_price_reports -v`.
The synthetic tests cover moved labels, renamed sources, scope isolation,
strict and inclusive boundaries, exact numeric comparisons, unrelated
template text, unsupported variations, ambiguous dates, contradictory
facts and deliberate changes to a plan or receipt. The saved workbook
test also checks the explicit unresolved-cell comment. No private source
files are needed to reproduce these tests.
