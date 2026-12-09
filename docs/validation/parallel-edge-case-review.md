# Parallel integration review: prefix and century boundaries

Base: 4e982ba1bafed5bbad62df25cd42997079437cba, the combined Windows/Linux candidate.
This is a complementary patch, not a replacement of the other agent's source
or strict century handling. It supersedes the overlapping production portion of
the earlier independent mixed-heading proposal (PR #2) when using this base.

A singleton prefix could make the earlier candidate-selection function fall back
to a title even when the first multi-cell row is a mixed transaction/heading
candidate. Retain all of these rows, and mark the earlier uncertain sections as
ambiguous rather than silently counting them or excluding their values. Preserve
the combined branch's broader value recognition and exact header_candidate
metadata. Use a distinct extraction revision so existing caches do not conceal
this changed classification. Other source reader revisions must be reconciled
when integration occurs.

For date ranges with an explicit four-digit anchor and adjacent abbreviated
99/00 year tokens, the century boundary does not require the month/day order
to wrap around. Correct the rollover in either direction of abbreviation.
Preserve the combined branch's strict refusal to infer a century from a lone
two-digit year, two abbreviated years or the system date. Do not restore the
fixed legacy pivot.

Local validation used exact copies of the combined source_grid.py and
calendar_math.py (verified Git blob identities) and the existing coordinate/range
helpers. Six targeted tests produced 44 failing assertions/subtests on the base
and all six passed after this patch, including 40 century rollover cases from
1600 through 2500. This is an isolated source-level check, not a full engine,
native deployment, or actual financial audit acceptance result.

Genuinely ambiguous records still require a grounded classification path.
The patch does not treat an unresolved heading as a verified transaction.
