# Universal Business Analytics Engine acceptance guide for 0.7.0

A user can select a file or folder, choose **Analyze** and obtain a source-backed report without a master workbook. The strongest end-to-end evidence here covers two years of synthetic sales data, three workspace modes and saved Excel files. A separate template-driven workflow remains available for audits.

This guide follows the nine sections of the business analytics specification. **Tested** means the named regression exercises the stated example. **Conditional** means a result needs particular fields, scope or an explicit selection. **Open** identifies a stronger claim without sufficient implementation or acceptance evidence. The response flag `verified` concerns arithmetic and membership of the selected records. It does not certify the business meaning of a field, the completeness of a company's exports or a deployed installer.

## 1. Sales requirements and observed results

The [analytics tests](../../engine/tests/test_analytics.py) include `test_two_years_partitions_targets_and_customer_frequency`. It builds two CSV partitions with different column order, two products per invoice, a separate target file and a supplied eligible-area list. The [sidecar acceptance test](../../engine/tests/test_universal_acceptance.py) calls [business_cases](../../scripts/universal_acceptance.py) on a second, independently calculated fixture. These fixtures have different quantities and denominators.

| Requested outcome | Evidence and boundary |
| --- | --- |
| Read two years and combine dumps | Tested with 24 monthly observations, 48 detail lines and a nested lookup. Compatible complete schemas can be reordered. Review duplicate warnings for overlapping periods. |
| Sales lines, total amount and quantity per item | Tested with 24 lines and 48 units per product in the first fixture. The second fixture independently compares each product total in integer cents and checks 72 units overall. |
| Purchase frequency and distinct customers per product | Tested with 24 invoices for one customer, one distinct customer per product and no inferred visits. See §7 for identity rules. |
| Area coverage | Tested with two areas out of four eligible areas, yielding 50.00%. Without the supplied universe the percentage is unavailable. |
| Salesperson achievement | Tested with a target of 9,000 joined to 48 lines once per fact. The target counts once at seller grain, yielding 80.03%. |
| Current versus previous month and year | Tested product differences of 0.01 and 1,200.00. See §6 for elapsed versus full periods. |
| Product, customer, salesperson and area breakdowns | Conditional on identifiable source columns. Return all eligible breakdowns by leaving the dimension blank, or request a specific heading. |
| Automatic generation from sales dumps alone | Conditional. A missing target, occasion ID, eligible population, cost or inventory basis limits the available outputs. Confirm ambiguous measures and relationships. |
| Dedicated interactive dashboard | Windows workspace controls, tables, bar charts and exports are implemented. Pixel-level agreement, accessibility, large-data responsiveness and parity on each packaged desktop remain open. |

## 2. Calculation primitives and verification

[Input processing](../../engine/getittaxed/analytics_input.py), [analytics calculations](../../engine/getittaxed/analytics.py), [calendar arithmetic](../../engine/getittaxed/analytics_periods.py) and [transformations](../../engine/getittaxed/analytics_transforms.py) implement the following contracts.

| Operation | Code and observable result | Regression in test_analytics.py |
| --- | --- | --- |
| SUM, COUNT, GROUP BY | `total`, `_facts`, `_groups` and `_reconcile` compare group counts, membership, source references and sums against reverse-order exact rational reconstruction. | `test_independent_integer_oracle_randomized_and_permuted_partitions` |
| COUNT DISTINCT | `_distinct` counts complete IDs in context. Missing identifiers can make the count unavailable. | `test_two_years_partitions_targets_and_customer_frequency` |
| MIN, MAX, AVERAGE and distribution | `statistics` includes minimum, maximum, arithmetic mean, median and optional weighted mean. Weights must be nonnegative and complete. Zero mass leaves the mean undefined. | `test_weighted_average_and_nonadditive_inventory`, `test_template_free_unseen_schema_automatic_date_discovery_json` |
| UNION and JOIN | `combine` aligns complete fact schemas. `_join` requires a unique lookup key, one match per fact and matching linked values. Source metadata records unused lookup keys. | `test_prevent_lookup_multiplication_or_disappearing_rows`, `test_excel_and_csv_cross_format_master_relationship` |
| Date and field filters | `scope` applies exact field equality and inclusive date bounds. It records excluded references and rejects an empty selection. | `test_refuse_ambiguous_dates_unless_format_supplied` |
| Arithmetic expressions | Defined ratios cover growth, achievement and contribution. Decimal sums and rounded ratios are checked against fractions. | `test_locale_numeric_strings_large_values_and_half_even` |
| Provenance and independent checks | Source IDs map to file hashes, sheets and physical rows. Group references link to contributing facts and lookup rows. The verifier rejects changed lineage. | `test_lineage_mutation_fails_independent_reconciliation` |
| Ranking and reshaping | Top or bottom ranks can include boundary ties. Pivot counts and both margins reconcile. Unpivot preserves source row and column coordinates. | `test_rank_top_bottom_ties`, `test_verified_pivot`, `test_unpivot_coordinates` |

The [relational audit API](relational-api.md) also supports declared calculations and staged joins. [Relationship tests](../../engine/tests/test_relation_stages.py) and [portable operation tests](../../engine/tests/test_deterministic_portable_operations.py) exercise that path. The template-free workspace exposes a bounded set of operations. Arbitrary audit expressions and general join plans are outside its automatic discovery contract.

## 3. Business data, discovery and analytical methods

A request to `workspace.run` selects `action=analytics`, a source and optionally a metric, dimension and scope. [Workspace routing](../../engine/getittaxed/workspace.py) passes supported fields to a separate worker. The reader snapshots the selected source and checks inventory integrity. A single chosen file does not pull in sibling files. A folder with unreadable inputs, unresolved structure, repeated headers or unavailable formulas can stop analysis. See `test_partial_sources_formula_caches_and_repeated_headers_fail_closed`.

For a single ordinary Excel report with title rows, [report layout checks](../../engine/getittaxed/analytics_layout.py) can establish a contiguous body. Each banner must span the report, a heading row must identify usable columns and a final total must contain same-column SUM ranges covering every detail row. The reader independently checks worksheet XML and numeric operands. Formula caches never supply amounts. Conflicting scope declarations, subtotals within detail, gaps, ambiguous structures and combinations with other tables are refused. Review **Report structure** for original banners, headings, footers and unbound columns. [Report tests](../../engine/tests/test_analytics_layout.py) exercise these conditions.

To count retained physical lines, select `Count of rows`. The built-in measure counts each retained detail line once, including exact repeats, without needing a numeric source field. It requires the retain policy. A collision with an actual column name, unpivot or currency conversion stops this operation. Invoice, visit and transaction identities still require their own keys.

| Input family | Supported use | What still requires evidence |
| --- | --- | --- |
| Sales | Additive revenue, quantity, invoices, comparisons and seller targets | Gross versus net basis, event identity, returns sign and target period |
| Purchases | Select the purchase value or quantity and group by vendor, item or other heading | No dedicated purchasing lifecycle, matching of purchase orders to receipts, or supplier performance model is demonstrated. |
| Inventory | Sum signed movement and calculate product turnover under §4 | Stock balances across dates must not be added as movement. A valuation method cannot be inferred. |
| Expenses | Select an additive expense field and compare time windows or categories. The calendar regression uses an Expense column. | Classification and accrual rules need a declared basis. |
| Customers | Count identified customers and compare observed activity or enrich facts with a keyed master. | A list of names alone cannot establish visits, inactivity or revenue. |
| Targets | Enrich facts with a unique lookup and supply the true target grain. | A target-only file supplies no actual sales. |

**Discovery.** `roles_for` uses normalized headings, known aliases and explicit role mappings. `_eligible` detects complete numeric candidates and excludes recognized identifiers. The default measure favors the amount role. Review the selected measure before accepting an automatically chosen numeric column. A uniquely parseable date column can be inferred. `_mapping` matches normalized headings plus limited role aliases for quantity and seller. The many-to-one lookup uses shared keys. Arbitrary semantic reconciliation, many-to-many inference and automatic recognition of every new business concept remain open.

**Methods.** Descriptive and statistical summaries, comparative windows, multidimensional groups, pivots, ranked views and cumulative historical series use the observed records. Advisory diagnostics offer EWMA and CUSUM from three observations and isolation forest from six, subject to learning settings and algorithm availability. Scores identify observations for review. They do not establish causes or fraud. Predictive analysis uses the separate [forecast worker](../../engine/getittaxed/forecast.py) and [forecast tests](../../engine/tests/test_forecast.py). Chronological validation and intervals cannot guarantee future accuracy.

## 4. Dimension-by-dimension acceptance

The result contains `overview`, `rows`, `comparisons`, `series`, `retention`, `diagnostics`, `sources` and the selected policy. The [group calculations](../../engine/getittaxed/analytics.py) operate on one additive metric at a time. A dimension can be discovered without a special business role. The cross-format regression joins an unfamiliar Territory manager heading, and the sidecar test preserves Delivery Channel. Distributor and Product Segment can use the same heading-based grouping. Their business meanings require review.

| Dimension | Available outcome | Limits and interpretation |
| --- | --- | --- |
| Product | Quantity, value, lines, distinct transactions and customers, growth, contribution and rank | A transaction count requires an identifier. A line count is always a physical record count after selection. |
| Customer | Spend, distinct invoices and occasions, repeat invoices, last activity and inactive days | Repeat invoices count distinct invoices after the first for each complete customer identity within its company and branch. Missing identity components withhold the count. Inactivity uses the last selected observation as the reference date. Retention uses customer overlap for MoM, YoY and custom windows with both populations observed. |
| Salesperson | Revenue, quantity, distinct customers, value per active day, target and achievement | Productivity here measures value per observed active day. It does not measure hours worked or assigned opportunities. |
| Area | Distribution, customers reached, growth, distinct areas and conditional coverage | Customer penetration against an eligible customer universe remains open. Geographic boundaries and mapping are not inferred. |
| Branch | Group value, contribution, rank and selected comparisons | Reused branch labels can combine across companies under consolidation. Filter the company when separation matters. |
| Company | Per-company breakdowns and an explicitly requested combined total with an overall trend | Multiple companies require filtering or `consolidate=true`. No intercompany elimination occurs in this analytics calculation. |
| Manufacturer | Group value, contribution and comparisons for a supplied heading | Manufacturer identity and product hierarchies need input evidence. |
| Brand | Growth, quantity, rank and share of the selected dump | Popularity is a chosen observed proxy. External market share requires market data. |
| Category | Value, contribution and category-by-product pivot | A product mix requires a product key and an explicit pivot for cross-tabulation. |
| Invoice | Distinct invoices, invoices per customer, value per invoice and line count | A reused invoice label can combine groups. Review company, branch and customer keys. |
| Time | One source-backed series per analysis and optional group histories. The forecast worker also accepts multiple resolutions. | See §6 for calendar scope, unsupported finer detail and missing observations. |
| Profitability | Gross profit equals selected sales less total line cost. Margin divides profit by sales. | Cost must be an additive line total. Unit cost alone is insufficient. |
| Returns | Return quantity, return amount, nonzero return lines and return value divided by sales | Return lines count observations, not distinct return documents. Preserve the source sign convention. |
| Inventory | Stock movement and product cost divided by average inventory | Turnover requires one complete product identity within one company and branch, a consistent positive average inventory, cost and an unrestricted full dump. No stock history is reconstructed. |

## 5. Interactive dashboard and workbook example

In the Windows workspace select a source, verify the metric and date column, leave the dimension blank and choose **Analyze**. Use **Change breakdown** to inspect products, customers, sellers and areas. Check source identities, warnings, excluded rows and period evidence before using **Recalculate and export analysis**. Recalculation reads the current source, so compare the input hash if the files may have changed.

[Workspace request construction](../../desktop/GetItTaxed.Desktop/MainWindow.Workspace.cs), [advanced options](../../desktop/GetItTaxed.Desktop/MainWindow.WorkspaceOptions.cs) and [result rendering](../../desktop/GetItTaxed.Desktop/MainWindow.WorkspaceResults.cs) show the controls and chart behavior. [Desktop integration checks](../../desktop/GetItTaxed.Desktop/MainWindow.WorkspaceIntegration.cs) are a separate native test surface.

The conceptual dashboard's four product amounts give 800,000 in the previous year and 1,000,000 in the current year, a 25% increase. Current-year contributions are 31.5%, 21%, 19.5% and 28%. Full-dump contribution uses the full selected denominator. Select only the current year for that share calculation, and keep both years in scope when calculating YoY. The first product grows exactly 31.25%. At one decimal place the engine's half-even policy produces 31.2%, whereas the illustration shows 31.3%. The illustrative line and customer counts require underlying transactions.

[Excel export](../../engine/getittaxed/analytics_export.py) writes exact amounts as text, conditional result tabs and an Evidence sheet. It reopens staged content and rejects changes, overwrite attempts and unsafe destinations. See `test_export_reopens_literal_text_and_refuses_overwrite` and `test_tampered_staged_export_is_never_published`.

## 6. Automatic period comparisons

[Period generation](../../engine/getittaxed/analytics_periods.py) anchors comparisons at the latest selected observation. All boundaries are inclusive. Filters run before comparisons, so filtering away the earlier year removes its baseline.

| Comparison | Current and previous windows |
| --- | --- |
| DoD | Anchor day and preceding day |
| WoW | Monday through anchor and the entire preceding Monday–Sunday week |
| MoM, QoQ, YoY | Current calendar month, quarter or year through anchor and the entire preceding period |
| MTD, QTD, YTD | Same period starts, with the previous end shifted back one, three or twelve months |
| FYTD | Configured fiscal start month through anchor and the equivalent prior-year interval |
| Rolling | Latest 7, 30 and 90 days plus optional positive `rolling_days`, each compared with the immediately preceding equal-length interval. Rolling series use open days for these comparisons. Other series use calendar days. |
| Custom | Two explicit inclusive ISO date pairs, `current` and `previous` |
| Comparable elapsed periods | Use MTD for equivalent prior-month days. Month-end shifts clamp to the last available day. |

Each overall comparison provides both values, signed and absolute differences, percentage change, boundaries, line counts and references for both populations. Group rows include MoM, YoY and custom figures. The other windows and separate per-window group references are unavailable on those rows. Missing observations give an unavailable value. A zero baseline preserves the difference and leaves percentage change undefined.

`test_calendar_clamping_fiscal_and_custom_century_spans` checks observed dates in 1924, 2024 and 2124, leap-day clamping, April fiscal start and a custom 11-day window. The sidecar test checks 1,200 future monthly forecast periods through December 2126. These examples exercise both century directions without asserting complete historical coverage or prediction reliability.

### Historical series, business calendars and timestamp evidence

The workspace starts with `frequency=auto`. The [shared calendar](../../engine/getittaxed/forecast_calendar.py) infers spacing from distinct timestamps, aligned days of the month, month ends and observed gaps. An explicit frequency takes precedence for a single series. A direct analytics API call without a frequency retains the monthly default, or yearly for an explicit source year. A simultaneous forecast uses an automatically resolved source series and passes its observations to the [resolution checks](../../engine/getittaxed/multiresolution.py). Review the [forecast acceptance guide](ufe-acceptance.md) for forecast horizons, backtesting and reconciliation.

| Choice | Interpretation and controls |
| --- | --- |
| `minutely`, `hourly` | Preserve local clock time and label each bucket by its start. Supply ISO timestamps or a four-digit-year `date_format`. All selected timestamps must use a consistent explicit UTC offset or one local wall clock. Mixed offsets and inferred daylight-saving transitions are unsupported. |
| `daily`, `weekly`, `fortnightly` | Civil dates, Monday-based weeks and consecutive two-week intervals. An explicit `interval_anchor` can set the fortnight boundary. |
| `monthly`, `quarterly`, `half_yearly`, `yearly`, `financial_year` | Calendar months and years. Quarter, half-year and financial-year boundaries use `fiscal_month` from 1 through 12. Repeated non-January annual starts can suggest a fiscal month. Confirm that basis before relying on it. |
| `custom` | Supply a positive `interval_size`, an `interval_unit` such as minute, hour, day, week, month, quarter or year and optionally an aligned `interval_anchor`. Alternatively give strictly increasing `custom_boundaries` including a final exclusive end. The history must fit these boundaries. |
| `rolling` | Each point sums the last `rolling_days` open dates through its label. A gap resets the window. Only fully observed windows appear. An independently filtered comparison checks the latest complete window and row references. An incomplete interval exposes the observed subtotal separately and withholds its full value and percentage change. Overlap makes their sum unsuitable as a grand total. The overall total counts each selected source line once. The engine estimates membership storage before expanding repeated evidence and refuses an over-budget result. |
| Business calendar | `working_days` lists ISO weekdays 1 through 7, Monday first. `holidays` lists explicit ISO dates. Review omitted event rows in **Calendar exclusions**. An already aggregated month or year cannot be divided into open and closed dates. |

[Observation parsing](../../engine/getittaxed/analytics_clock.py) preserves original date text, precision, source reference and local time. For a typed Excel midnight, [workbook checks](../../engine/getittaxed/analytics_native_clock.py) require a time-bearing cell style and a matching stored serial and epoch. Date-only cells cannot provide subday detail. A month or year label, including an unpivoted heading, denotes a whole source period. The engine refuses finer intervals, partial date filters and custom windows that would divide it. Automatic comparisons requiring such a split are withheld, as are active-day rates and exact-day currency conversion when the underlying day is unknown.

The [temporal profile](../../engine/getittaxed/analytics_temporal.py) reports suggested and selected frequencies separately. It records repeated timestamps, irregular spacing, merged instants and gaps between the first and last observed buckets. The **Original observations**, **Source gaps**, **Missing intervals** and **Unobserved dates** sheets preserve applicable evidence. Even when monthly totals conceal a missing week, the gap remains visible at the suggested source frequency. A missing observation stays unknown. An explicit zero remains an observation.

Weekdays with at least four opportunities and 75% observed coverage can suggest working days. Repeated absences on supported weekdays can flag possible closures. These suggestions never exclude records. Seasonal candidates require two cycles and a reduction of at least 20% in absolute error relative to a one-period lag over the same pairs. Open gaps withhold that comparison. These descriptive signals cannot establish holiday causes, fiscal policy, complete trading hours or future accuracy.

[Temporal regressions](../../engine/tests/test_analytics_temporal.py) exercise 90 daily observations, 26 weekly collections and 60 monthly periods in reverse order. They also cover missing weeks behind monthly totals, explicit dates across 200 years, minute intervals, fractional seconds, fixed offsets, native Excel midnight, fiscal boundaries, sparse and overlapping windows, repeated physical lines, grouped coverage, closed-day exclusions and saved evidence readback.

## 7. Financial interpretation and negative cases

- **Achievement** uses actual sales divided by target times 100. Only seller groups using the amount metric qualify. The default assumes one target per seller across the selected dump. Supply `target_grain` for repeated goals such as months. Missing, conflicting or nonpositive goals, mixed company or branch groups, missing seller identities, date restrictions, calendar exclusions, non-seller filters and converted amounts withhold this result.
- **Coverage** uses unique observed area labels divided by the unique supplied `eligible_areas`. A served area outside the list raises an error. Verify that the list is complete for the relevant scope. The `coverage_served` and `coverage_eligible` fields count area labels. The distinct `areas` count also distinguishes companies and branches sharing a label.
- **Frequency** separates lines, transaction IDs, invoice IDs and occasion IDs. Distinct identifiers include available company and branch context. Invoices and occasions also include customer context. A ten-line invoice alone cannot establish ten visits.
- **Units and currencies** require a consistent basis. A quantity-based weight or unfamiliar measure needs one nonblank unit when a unit field is present. Bind an unfamiliar monetary field to the amount role to calculate across products with different quantity units. Mixed quantity totals are withheld. Direct positive exchange rates must match the transaction date and direction. Conversion affects the selected amount and withholds margins, return-value ratios and targets. Review `test_currency_effective_rate` and `test_no_mixed_currencies_or_contaminated_companies`.
- **Duplicate policy** defaults to retaining exact repeats with warnings. `exact` removes identical complete records before enrichment and `reject` stops the run. Review `test_duplicate_policy_keeps_distinct_events` and `test_missing_and_zero_are_distinct`.

The [scope regressions](../../engine/tests/test_analytics_scope.py) check reused customer labels, repeated invoice lines, whitespace-only identities, missing or mixed units, zero denominators, closed dates, signed differences and independently verified trailing totals.

### Explicit debit and credit conventions

Use `accounting_sign` only for an original, additive monetary field. The default `reject` retains ordinary numeric signs and parentheses-based negatives and refuses recognized debit or credit markings without a declared convention. With `debit_positive`, a debit increases the selected total and a credit decreases it. With `credit_positive`, those directions reverse.

The [accounting parser](../../engine/getittaxed/analytics_accounting.py) requires exactly one direction per retained fact before filtering. Put `DR`, `CR`, `Debit` or `Credit` before or after the amount, or use one companion field such as `Dr/Cr` or `Debit/Credit`. Explicit indicator headings also support D and C. A type or direction field containing a full marker must identify every fact consistently. Matching explicit signs and parentheses apply once. For example, under `debit_positive`, both `Cr 25` and `(25) Cr` yield −25. A literal `+25 Cr` conflicts with that convention and stops the operation.

Unknown, repeated, mixed or missing markers stop the run. Joined indicators, identifier fields, unpivoted amounts and physical row counts cannot acquire this convention. Choose a separate verified monetary field when a source stores debit and credit amounts in different columns. No implicit netting is performed. The chosen policy applies solely to the selected measure. The engine withholds margins and achievement and checks every signed amount against an independently reconstructed fraction before exchange conversion. The [accounting tests](../../engine/tests/test_analytics_accounting.py) exercise both directions, conflicting signs, exact decimals, identifier preservation, duplicate report headings, tamper rejection and actual forecast input. The **Accounting signs** worksheet links original literals and directions to source rows in analytical and forecast exports. Context-free audit calculations continue to require unambiguous numeric inputs.

## 8. Three execution modes

| Capability | Deterministic | Partial Agentic / hybrid | Full Agentic / agentic |
| --- | --- | --- | --- |
| Ingestion and dimension discovery | Local reader, rules and role overrides | Same | Same |
| Financial and statistical calculations | Shared decimal calculations and rational checks | Same | Same |
| Independent verification | Selected records and scoped arithmetic | Same | Same |
| Interactive results and Excel | Shared result schema and exporter | Same | Same |
| ALIA and AICL | Shared settings and optional registry diagnostics | Same | Same |
| Generative assistance | No provider routing | Local for understood operations, optional classification for unclear requests | Provider classifies the requested action, with explicit failure if unavailable |

The [routing code](../../engine/getittaxed/workspace.py) restricts the provider request to the operation and user question. Explicit field controls or quoted and bracketed names resolve against source headings. ML-assisted schema interpretation, autonomous agentic investigation of relationships and comprehensive ALIA learning for analytics remain open. The same numbers require identical selected inputs, role bindings, definitions and scope. Company preferences alone do not filter data.

`test_learning_opt_out_and_modes_do_not_change_financial_measurements` checks the calculation layer. `test_template_free_sales_and_century_forecasts_through_sidecar` runs the real host in all three modes using a controlled local provider. It checks amounts against a separate cents ledger, source hashes and row references, monthly outputs, Excel files and routing. A controlled provider cannot establish production model quality.

## 9. Release evidence and reproduction

From the repository root in an isolated Python 3.12 environment, run the following commands in a POSIX shell. The sidecar test needs local loopback networking.

```bash
python -m pip install -r engine/requirements.txt -r engine/requirements-dev.txt
export PYTHONPATH="$PWD/engine:$PWD/engine/tests:$PWD"
python -m unittest -v test_analytics test_analytics_layout test_analytics_temporal test_analytics_accounting test_analytics_scope \
  test_universal_acceptance.UniversalAcceptanceTests.test_template_free_sales_and_century_forecasts_through_sidecar \
  test_forecast
```

The candidate source run completed **81 tests** in this selection. These covered 23 core analytics regressions, eight report-layout regressions, 16 temporal regressions, nine accounting regressions, ten scope regressions, one three-mode sidecar case and 14 forecast regressions. For separate evidence on the existing audit infrastructure, run the following additional tests.

```bash
python -m unittest -v test_relation_stages test_deterministic_portable_operations \
  test_three_mode_application test_workspace_discovery
```

The application exposes template-driven audit and template-free analytics through distinct operations. A user can run both on the same business evidence. A single automatically reconciled audit-plus-analytics report, every arbitrary dump, all native platform behaviors and installed release parity require additional acceptance evidence. Preserve the build identity, source hashes, field mappings, policy, output hashes and exact test outcomes when evaluating a release.
