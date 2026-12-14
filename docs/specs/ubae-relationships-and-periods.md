# Business relationships and group comparisons

This supplement updates sections 1 through 8 of the [business analytics guide](ubae-acceptance.md). It covers template-free analysis through the existing workspace in all three modes. The arithmetic uses the selected records and reporting scope. The user still establishes the meaning of the fields and whether the supplied files cover the intended business.

## Follow a relationship through several files

Choose a folder containing a sales ledger with Customer and Amount, a customer list with Customer and Route key, and a territory list with Route key and Territory manager. Select Amount and leave the dimension empty to request all available breakdowns. Choose Territory manager to request just that dimension. The resolver can follow both links even if the territory file comes first.

[Input selection](../../engine/getittaxed/analytics_input.py) identifies compatible fact partitions, aligns their fields and applies the duplicate policy before adding attributes. Numeric labels such as distributor, manufacturer, supplier, account, brand, category, product segment, territory manager and identifier suffixes such as key or reference are excluded from automatic measure selection. An unambiguous amount role still takes priority. Multiple remaining candidates without an amount role require an explicit additive field. Numeric spelling alone cannot establish additivity. A master date needs an explicit date selection to serve as the event date.

The [relationship resolver](../../engine/getittaxed/analytics_relationships.py) applies these rules.

1. Every currently shared field participates in the key. Heading matching uses normalized names and the existing narrow role aliases. Key values preserve their reader-supplied types, case, punctuation, leading zeros and component boundaries.
2. Prefer the largest available composite key. Resolve ties by the normalized field names. A disconnected table or a nonunique partial key can wait for a new field from a verified unique match. Every step must introduce an attribute and each retained fact must have exactly one matching source row. Measured values cannot serve as keys.
3. Reject missing matches, unresolved or duplicate keys, redundant masters, disconnected cycles and unqualified reuse of one master row across company or branch identities. Apply checks to the retained population before filtering. The resolver cannot infer authorization for a shared global master. Recognized company, branch, currency and unit columns cannot be disabled or redirected to unrelated labels.
4. Check the original fact sequence and primitive values against their prior commitment. Rebuild the lookup index in reverse order, compare each linked value and row reference and check matched, unmatched and retained counts. Analysis stops on disagreement.

The response records each step in `sources`. The keys, their origins and added fields describe the path. Matched and unmatched count distinct master rows before filtering. Joined lines count retained facts. Each entry in `relationship_evidence` links one selected fact to its exact master row and step. See **Sources** and **Lookup evidence** in the [checked Excel export](../../engine/getittaxed/analytics_export.py).

This is a sequence of complete many-to-one matches. It does not infer a fact source for physical row counts mixed with unrelated masters, resolve many-to-many or effective-date joins, learn arbitrary synonyms, or establish that matching labels denote the intended entities. The resolver does not search alternate semantic interpretations. Review its chosen keys. Split ambiguous inputs or supply explicit headings when necessary.

## Count distinct returns

[Group calculations](../../engine/getittaxed/analytics.py) expose `return_documents` when the selected schema includes a return document role, for example Return document ID or Credit note number. A nonzero return amount or quantity marks a return. Distinct documents are scoped by the available company, branch and customer identities. Several lines on the same document contribute one document. An identical document label for a different customer counts separately.

The ID and at least one return measure must come from the original facts. All supplied return measures used for this decision must be numeric. Unknown measures, missing identities on a return, or an ID attached to an all-zero return make the count unavailable. The separate `return_lines` field counts nonzero return amounts. A quantity-only return can therefore add a document without adding a nonzero amount line.

## Trace each group's comparison

[Group comparisons](../../engine/getittaxed/analytics_windows.py) use the same [period boundaries](../../engine/getittaxed/analytics_periods.py) as the complete selected population. They cover daily, weekly, monthly, quarterly and annual changes, month, quarter, year and fiscal year to date, rolling windows of 7, 30 and 90 days, an optional rolling length and a custom pair of inclusive ranges. The latest selected observation anchors all groups. The engine cannot split observations reported only as whole months or years.

For each displayed group, `group_comparisons` contains one row per window with observations on at least one side. Each row has inclusive dates, both values and line counts, signed and absolute differences, percentage change, per-period contribution percentages and both source-reference lists. A group absent from both sides has no comparison row. Missing evidence stays unavailable. An observed zero is a value and cannot serve as a percentage denominator.

Contribution uses the full selected total for the corresponding window even when a ranking hides other groups. In the illustrative sales dashboard the leading product contributes 31.50% of current sales and 30.00% of prior sales. Its change is 31.25%. These are three different calculations. A rolling forecast calendar requires complete open-day coverage for each group's trailing window individually. Incomplete windows retain observed rows and amounts while withholding the unsupported comparison.

The checker reconstructs each side's membership and exact rational sum, changes and percentages. It also checks the existing inline monthly, yearly and custom fields. The **Group comparisons** and **Group evidence** worksheets preserve these results separately from the original **Evidence** worksheet, so all-period membership remains countable exactly once.

The extra matrix uses the active memory budget. The estimate charges 3,072 bytes per observed pair, 96 per member reference and four per label character. If an automatic all-dimension request exceeds this estimate, the entire extra matrix becomes unavailable with a warning and the regular breakdowns remain. If an explicitly selected dimension exceeds the budget, the analysis stops. Narrow the scope or increase the memory budget. This estimate covers the additional matrix only.

## Inspect running totals and adjacent changes

The **Time series** worksheet and `series_lineage` report cumulative value and cumulative line count in ascending calendar order. Selecting a dimension requests separate prefixes for each displayed group. Read them in `group_series`, **Group time series** and **Group time evidence**. The forecast grouping option can also request all groups for reconciliation, including groups beyond the displayed ranks.

The accumulation starts at the first included record after date, time, field and calendar exclusions. A partial first or last bucket contains only the observed rows inside those bounds. All records in the same period enter together, including tied timestamps and retained duplicates. The reverse verifier starts at the selected total, checks the final bucket and removes its exact rational amount and row count. It repeats that check through the earliest bucket and requires an empty remainder.

An unobserved period contributes no invented value. The next observed prefix still covers all selected records to that point. The gap count uses the active calendar, so an excluded holiday does not interrupt adjacent working days. The previous value and change fields are unavailable across a gap. A prior value of zero permits a difference and withholds percentage change. Overlapping rolling windows have no cumulative total because summing them would count some observations repeatedly.

The [running-total controls](../../engine/tests/test_analytics_running.py) replay inclusive timestamp cutoffs through the real workspace, check grouped Excel rows, alter intermediate amounts and evidence, test closures and rankings, and compare sparse observations two centuries apart.

## Executable checks

The [independent synthetic controls](../../engine/tests/test_analytics_discovery.py) cover all six orders of three lookups, a real workspace call joining Excel to CSV, composite identifiers, duplicate and disconnected masters, role overrides, return documents, altered source references and fact values, saved sheets, a 1,000-line integer ledger, ranked period shares, missing rolling days and memory limits. The [workspace diagnostic](../../scripts/test_financial_local_model.py) compares both regional years and their exact saved references against its separate sales CSV in deterministic, hybrid and agentic runs with a controlled local router. These tests do not establish live model quality or native dashboard parity.

From the repository root with the engine dependencies installed, run the focused suite.

```bash
PYTHONPATH="$PWD/engine:$PWD/engine/tests:$PWD" python -m unittest -v \
  test_analytics_discovery test_analytics_running test_analytics test_analytics_scope \
  scripts.test_financial_local_model.LocalFinancialDiagnostic.test_workspace_stock_sales_and_forecasts_through_three_modes \
  scripts.test_financial_local_model.LocalFinancialDiagnostic.test_workspace_rejects_tampered_exports_and_source
```

This evidence contributes to GIT-135, GIT-161 through GIT-164, GIT-166, GIT-172, GIT-175, GIT-178 through GIT-180, GIT-189, GIT-191, GIT-192 and GIT-198 within this workspace. The broader template compiler and arbitrary relational plans need their own evidence.
