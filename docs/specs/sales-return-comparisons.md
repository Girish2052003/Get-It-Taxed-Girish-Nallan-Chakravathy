# Sales return and dated stock comparisons

The deterministic planner recognizes two bounded schedules. Both require
current company, branch and report-period evidence. The source and template
may move or reorder their headings. The report title, complete headings,
selection rule and output location are checked again before verification.
Each listing carries a separate coverage issue. A sample does not establish
full-year completeness.

## Customer performance

A caption such as “Show clients whose sales returns are above 12.5% of sales
during the period” requests observed customer performance. The output needs
a code, customer, sales, return amount and percent, breakage/expiry amount
and percent, and due amount. An otherwise anonymous percent column belongs
to the immediately preceding measure. The input must declare a performance
report with those measures.

The engine compares numeric returns against positive numeric sales before
display rounding. It checks a printed percentage within half a hundredth
of one point of the exact result. It copies that original percentage.
A literal dash means unavailable. An unreported numerator or denominator
is counted separately in the evidence and never evaluated as zero. The
listing covers the rows with observed operands only. A missing numeric
balance or other unavailable output produces an explicit unresolved cell.
A conflicting customer identity or contradictory percentage stops the table.

## Item sales and returns

A sample pair of adjacent instructions is

> List products where absolute sales returns are more than 18% of sales.
>
> Compare by quantity. Use stock from the sales export date. Round percentage points half up to 2 decimal places.

Use the current amount or quantity basis, preferably in both measure headings.
A separate date instruction may specify the sales export date, period end or
an ISO calendar day. An unspecified review date cannot choose a snapshot.
Two-digit stock years must fall within the unambiguously anchored report
years. A requested period-end date must equal the observed sales stock date.
The transaction period remains the declared source interval in every case.

The current complete item sales and item return declarations each supply
a code, name, chosen measure and dated stock. Signed negative returns need
explicit absolute-value wording. Mixed signs require a separate reversal rule.
The quantity option uses the declared quantity field alone. Free quantities
are a distinct measure. Nonterminating displayed ratios require a declared
rounding rule.

Each side groups by exact item code within one office before the one-to-one
full join. Each group needs one consistent item name and one consistent
closing quantity. The selection uses exact amounts, including near a boundary
that rounds to the printed cutoff. Stock is never added across repeated
observations. Cross-report quantity or stock-date differences leave the closing
cell unresolved. Unmatched codes and nonpositive sales stay in the receipt.
The listing makes no claim to reconcile other reversal documents.

## Reproduction

Run `PYTHONPATH=engine python -m unittest engine.tests.test_sales_return_reports -v`.
Synthetic workbooks exercise the saved workbook, original captions and spacer
protection, long exact display values, mixed groups, missing values, zeros,
cross-office isolation, threshold changes, calendar conflicts and receipt
tampering. The coverage is finite and depends on these export conventions.

## Percentage display in saved return schedules

When the destination number format multiplies by 100, a verified return of
33.33 percentage points is saved as 0.3333. The displayed value is then
33.33%. The exact membership test and the requested rounding of the ratio
happen first. A plain number or an escaped percent symbol keeps the value in
percentage points. The report evidence records each converted address,
original points, stored fraction and actual format. An independent check
rebuilds each spelling and verifies the exact ratio before saving.

This conversion applies only to terminal return listings with a committed
template, a blank destination, a known unconditional percentage format and
no data validation on that worksheet. No dependent task can consume a newly
converted value. A conditional override, missing format evidence or ambiguous
unit still goes through the original publication checks.
