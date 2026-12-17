# Sales returns and promotion quantities in 0.9.0

## What to check

For an item return percentage, check which of these questions the report asks.

* **Amount** compares the money returned with the money sold.
* **Quantity** compares the number of units returned with the number sold.

These can select different products. Choose a closing stock date too. A stock
figure printed after the audit period cannot stand in for the period-end
balance.

Open **Clarify a template instruction in a new copy** and choose **Find
calculation choices**. A local assistant with the corresponding permission
can also request proposals through `workspace.clarify` with `action=choices`.
Check the full text before saving a separate master. Run a fresh audit with
that copy. The original workbook stays intact.

For example, the following wording explicitly chooses a comparison and the
date of the stock observation.

> Show items where sales returns are above 18% of sales. Compare by amount.
> Use stock from the sales export date. Use absolute returns. Preserve long
> amounts as text. Round percentage points half up to 3 decimal places.

## Rules and evidence

| Requirement | Behaviour | Executable check |
|---|---|---|
| Current instructions govern the sign | Negative returns require an absolute return instruction. A mixture of positive and negative returns needs separate evidence about reversals. | `test_signed_returns_need_a_reviewed_choice_and_style_is_only_a_suggestion` |
| Keep selection exact | The threshold uses the full ratio before rounding. For a plain percentage format on the first output row, the editor can propose the displayed precision. Only approved wording authorizes rounding. | `test_rounded_output_does_not_change_membership_or_relabel_mixed_bases`, `test_literal_percent_and_general_never_suggest_a_precision` |
| Preserve monetary precision | With an explicit text instruction, sales and return totals exceeding Excel's 15 significant digits can be display text in blank General or Text cells. This requires a terminal report with no workbook formulas or sheet validations. The receipt identifies affected cells. Never sum those displayed columns in Excel. | `test_exact_amount_presentation_preserves_aggregate_and_checks_authority` |
| Reconcile promotion quantities | After applying the current scope and repeat policy, check every sold quantity against the cited threshold. Check eligible row identities and order, including equal-valued rows. The verifier uses rational comparisons. New receipts record counts below, on and above the threshold and the selected range in `quantity_reconciliation`. An empty result has no minimum or maximum. | `test_quantity_boundary_duplicate_and_source_row_identity`, `test_source_rows_and_exact_repeats_are_not_a_narrative_accounting_total` |

Each new promotion listing also compares the exported difference value with
the selling rate multiplied by difference units. Look for `difference_value_review`
in the quantity receipt. It counts exact disagreements and missing inputs, and
points to the first largest gap by its one-based position in the listing.
The calculation preserves the export and cannot confirm the accounting rule.
The test `test_difference_value_comparison_never_overwrites_or_approves_the_amount`
checks both independent arithmetic paths.

Unmatched items, missing exports, conflicting stock observations and missing
promotion categories remain separate review items. Observed lines cannot
prove the total for unprovided categories. A sample period alone cannot
establish a full year. A partial result is still partial.

Run the focused checks from the repository root with `engine` on
`PYTHONPATH`.

```sh
python -m unittest engine.tests.test_sales_return_reports engine.tests.test_universal_audit_scheme
```
