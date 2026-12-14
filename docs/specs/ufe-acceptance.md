# Universal Forecasting Engine acceptance guide for 0.7.0

This guide follows the twelve sections of the forecasting specification. It distinguishes calculations reproduced on synthetic data from available controls, conditional uses and remaining gaps. Code paths are relative to the repository root. Unless otherwise specified, Python modules are under `engine/getittaxed/`.

**Verification scope.** The checks below covered the Python engine, the desktop's standard-input/output protocol and XLSX readback. Desktop controls were traced in source. Native UI interaction, real provider quality, accuracy on a particular organization's records and production deployment require separate evidence. Historical test scores do not guarantee future outcomes.

## 1. Introduce a Universal Forecasting Engine (UFE)

`workspace.run` in `workspace.py` resolves intent and settings, requests analysis and checks both `verified` and `verification.passed` before passing the analysis to the forecasting engine. The Python entry point `forecast.forecast` also accepts a list of dated values or a metric-keyed mapping. Caller-supplied values require independent provenance checks. They do not inherit source verification.

- **Discovery and relationships.** UBAE identifies candidate dates, measures and dimensions from supported files or folders. Resolve ambiguous columns, units, row grain, duplicates, conversions and time boundaries before forecasting. A folder may supply several compatible sources. This path does not learn a multivariate dependency graph.
- **Sales, financial, inventory, customer, operational, risk, demand and custom forecasts.** All share a numerical time-series path. Each run selects one measure, optionally partitioned by a dimension. Section 2 identifies additional inputs and missing domain logic.
- **ALIA and AICL.** AICL supplies fitted median regression and change detection. Preferences control learning, and optional tracking scores later actuals. Automatic promotion based on past tracking scores remains open.
- **AIUX.** The workspace displays observed data, estimates, error measures, scenarios, warnings and export controls. Alerts are in-session warnings. There is no demonstrated scheduled alert delivery.

## 2. What can we forecast?

The model accepts a regular sequence of numerical observations. Each row describes how to construct a suitable series and the boundary of the result. These are application mappings, not separate domain validation trials. For rates, probabilities, stock snapshots and balances, verify denominators and aggregation rules first. A sum of percentages or a sum of daily closing balances usually represents the wrong measure.

| Domain | Input and meaningful result | Additional evidence or open capability |
|---|---|---|
| Sales | Revenue, quantity or transaction counts by period | Derive growth from comparable values. Confirm transaction grain before counting. |
| Purchases | Procurement volume or expenditure with seasonal patterns | Contract commitments and supplier constraints require separate inputs. |
| Inventory | Demand plus stock on hand for next-period stockout simulation and a minimum order | Future stock levels and excess inventory require receipts, lead times and a stock-flow model. |
| Product demand | Units by item, brand or category | Sparse groups may be withheld. Recorded sales can understate unconstrained demand. |
| Customers | Purchase counts or a prepared frequency or retention measure | Cohorts and individual churn probabilities require separate modeling. |
| Salesmen | Period performance by salesperson | Provide targets separately. Threshold simulation applies to the selected overall series. |
| Areas | Demand, revenue or a prepared reach count by area | Distinct customers cannot be inferred by summing overlapping groups. |
| Branches | Performance or operating volumes by branch | Resource requirements need capacity and staffing assumptions. |
| Cash flow | Separate inflow and outflow series, or prepared net flow | No invoice-level settlement calendar. |
| Receivables | Collections or a prepared overdue balance per period | Changes in ageing and expected payment dates need additional logic. |
| Payables | Payment history or a prepared cash-requirement measure | Future contractual obligations require a dated schedule. |
| Expenses | Operating expenditure | Separate exceptional costs and expected policy changes when interpreting results. |
| Profitability | Prepared profit, cost or margin series and the operating profit simulator | Derive ratios from aligned numerator and denominator values. |
| Taxation | A historical tax-amount series | No prospective tax-rule evaluation or determination of amounts legally due. |
| Credit risk | An established late-payment or default indicator | No calibrated borrower-level default classifier or survival curve. |
| Suppliers | Delivery delays, procurement costs or a prepared reliability indicator | No automatic supplier-level probability model. |
| Returns | Return counts, amounts or a prepared percentage | Match sales and returns populations for any rate. |
| Stock expiry | Historical expiry loss or unsold exposure series | Lot-level expiry before sale requires shelf-life and allocation data. |
| Staffing | Workload or a prepared resource-demand series | No shift optimization or capacity constraints. |
| Budgeting | Utilization or expenditure against a threshold | The simulated fraction is below threshold. An overrun is a different event, particularly at equality. |
| Audit operations | Measured completion time or processing workload | Supply comparable duration or volume records. No job scheduler simulation. |
| Business risks | Measured indicators, outlier dates, change signals and threshold sensitivity | These signals do not establish cause or predict a specific event with certainty. |
| Custom variables | A dated numeric series, with sufficient consecutive observations | Check units, bounds and meaning. General models may produce negative estimates or values outside a valid percentage range. |

**Physical row workload.** Select `Count of rows` with duplicate retention, a date field and a frequency. Each selected detail row contributes one unit. Distinct rows with identical values are still separate pieces of work. A physical row need not correspond to a unique transaction, customer or stock unit. Unpivoting and conflicting source headings block this metric. Confirm explicit consolidation for multiple companies. A period without observed rows remains missing and cannot supply a zero.

Only verified analytics can supply `metric_type=physical_row_count`. The forecasting engine matches each observed count to the number of unique source row references for its period. Reuse across periods is allowed only in consecutive overlapping windows within the declared rolling length. A manual series remains signed even if its label matches the built-in metric or all its observed values are positive.

## 3. Forecasting should be interactive like ChatGPT

In the workspace, choose the source, metric, date field and optional dimension. An example Ask request is `Forecast the next six months metric [Units] by [Product]`. To exercise a controlled assumption, use `What if sales decrease by 20% over the next six months?` with the desired metric selected. Check the resolved settings after each request. Ask recognizes explicit durations, quoted or bracketed column names and simple percentage changes. The Forecast button uses the selected controls directly. Neither path establishes arbitrary natural-language financial reasoning.

| Concept item | Available behavior and limit |
|---|---|
| What to forecast, duration and dimensions | Select a measure, period frequency, number of periods and grouping. Review each group's evidence status. |
| Latest observed value and projected value in six months | Read the last observed row and sixth monthly estimate. Dates, units and frequency must match the comparison. |
| Lower, expected and higher | Forecast rows contain `lower`, `value` and `upper`. A proportional scenario is separate. Bounds are uncertainty estimates, not three business assumptions. |
| Historical and projected displays | Tables support paging, detail inspection and optional magnitude bars. A continuous shaded confidence ribbon and an arbitrary chart editor are unverified. |
| Change and comparisons | Historical comparisons belong to the analytics response. For projected change, compute 100 × (estimate − latest) / latest when the denominator is meaningful and nonzero. No dedicated projected-change tile is assumed. |
| Products, customers, salespeople, branches and losses | Repeat the analysis by dimension, inspect groups and apply thresholds in a selected scope. Automated cross-domain prioritization of every loss is open. |

The illustrative currency figures in the concept are examples, not model targets. `MainWindow.Workspace.cs`, `MainWindow.WorkspaceOptions.cs` and `MainWindow.WorkspaceResults.cs` under `desktop/GetItTaxed.Desktop/` provide the controls and results.

**Comparison periods.** `analytics_periods.py` anchors to the latest selected observation. It supplies DoD, WoW, MoM, QoQ, YoY, MTD, QTD, YTD, FYTD, rolling 7/30/90 days, a custom rolling length, and explicit inclusive `current` and `previous` ISO date pairs. Current calendar periods can be incomplete. Compare the returned boundaries and row counts. A missing window has no observed total and a zero prior denominator has no percentage change. This comparison does not change the chronological holdout design.

## 4. Maximum machine learning integration

`forecast_models.MODELS` is the callable registry. Admission uses the **earliest training prefix** after reserving selection, calibration and evaluation windows. Global validation requires four training points even if a particular method can fit fewer. Ties use the registry order below.

| Model ID | Implementation | Earliest prefix and other conditions |
|---|---|---|
| `naive` | Last observed value | 1, mandatory comparator |
| `seasonal` | Repeats the last seasonal cycle | 2 and a complete configured cycle of at least two periods |
| `moving_average` | Fixed mean of recent observations | 3, uses up to `moving_window` |
| `trend` | Ordinary least squares on centered time | 4 |
| `holt` | Damped additive Holt trend | 5, fixed smoothing and damping parameters |
| `sba` | Syntetos–Boylan intermittent demand approximation | 6, nonnegative, at least one zero and two positive occurrences |
| `ridge` | Regularized, bounded AR(1) around the training mean | 8, learning enabled |
| `quantile_regression` | Fitted AICL median regression on time | 10, learning enabled and sufficient ML window |
| `neural` | Five lags, two trained tanh hidden layers of six and three units, linear output | 64, learning enabled and sufficient ML window |

| Requested family | Coverage and outstanding methods |
|---|---|
| Statistical forecasting | Holt trend is available. ARIMA, SARIMA, SARIMAX, general ETS selection and seasonal Holt-Winters are absent from this registry. |
| Baseline models | Naive, seasonal naive and moving average. |
| Regression | Linear trend and ridge autoregression. Polynomial, Lasso and Elastic Net are absent. |
| Ensemble learning | Equal-weight mean of the top two or three eligible trials. Random Forest, Extra Trees and Gradient Boosting are absent. |
| Advanced boosting | XGBoost, LightGBM and CatBoost are absent. |
| Intermittent demand | SBA is available. Original Croston and TSB are absent. |
| Deep learning | Portable lag network. LSTM, GRU, TCN, N-BEATS and N-HiTS are absent. |
| Transformer forecasting | Temporal Fusion Transformer and PatchTST are absent. |
| Probabilistic forecasting | Median quantile regression, empirical error ranges and residual simulation. No Bayesian model. |
| Multivariate forecasting | No VAR or dynamic regression with external predictors. |
| Hierarchical forecasting | Bottom-up sums and differences from direct forecasts. No top-down allocation or general reconciliation optimizer. |
| Online learning | Refit at each origin and on rerun, with optional outcome scores. No persistent incremental weight updates. |
| Risk prediction | Median absolute deviation outliers, Page-Hinkley and simulated thresholds. No classification or survival model in UFE. |
| Scenario simulation | Seeded residual Monte Carlo and explicit sensitivities. No joint simulation of correlated variables. |

A registry entry elsewhere in the application does not establish a callable forecasting adapter. The local candidate selector uses availability, overrides, evidence and resource limits. Hardware-specific benchmarking and automatic algorithm deployment remain open.

## 5. How the engine chooses the best algorithm

| Step | Evidence in `forecast.py` and related modules |
|---|---|
| 1. Understand the dataset | Verify the UBAE series and selected measure. Examine `sources`, `series_lineage`, scope and unit. Confirm comparable complete periods, especially the first and last. |
| 2. Evaluate data quality | `_series` sorts dates and rejects duplicates, irregular dates, blanks and missing periods. It preserves genuine zeros. `_diagnostics` flags values more than five median absolute deviations from the median and retains them. |
| 3. Understand historical behavior | Inspect drift per period, zero count, seasonal lag MAE after two cycles and optional Page-Hinkley change dates. These are descriptive signals. The default cycle follows frequency. |
| 4. Select candidate algorithms | `candidates` inspects the earliest prefix and exclusions. `skipped` gives reasons. The naive comparator is mandatory. A requested unavailable model cannot silently fall back. |
| 5. Train and backtest | Each rolling fit receives the earlier prefix or trailing window. Selection, calibration and holdout use disjoint targets. A later fit may use a previously evaluated actual once its date has passed. Calibration never reaches holdout targets. |
| 6. Select or combine qualified models | Rank common one-step errors by total absolute or squared loss. Auto chooses the lowest. Ensemble takes up to three, requiring two. Manual still evaluates naive. Resource checks constrain runs. Stability, uncertainty and cost do not form a joint ranking score. |
| 7. Generate validated forecasts | Lock members, calibrate, evaluate by lead, then refit on available history. Examine `trials`, `backtest.by_lead`, `interval` and `warnings`. Underperforming naive triggers a warning. A specified `max_mae` rejects excess one-step holdout MAE on the overall series. |
| 8. Learn from actual outcomes | `forecast_evidence.check_previous` verifies the prior receipt, scope and unchanged historical prefix, then scores newly observed forecast dates. A repeated unchanged run has zero new windows. These scores do not automatically promote a model. |

**Worked example.** With 24 consecutive monthly points and automatic windows, the first fit has 13 observations. Four targets select the model, four calibrate it and three test it. The neural candidate is ineligible. A six-month forecast extends beyond the three tested leads. Read the per-lead sample count alongside its score.

**Intervals.** For a lead with `m` calibration residuals at requested coverage `p`, use the absolute error at one-based rank `ceil(p × (m + 1))` when available. Otherwise the one-step radius uses the largest observed one-step error. Longer unsupported leads use that one-step radius multiplied by the square root of the lead. At 90% and four residuals the requested rank is five, so the approximate-range warning matters. `empirical_through` and `tested_through` are different limits. Zero calibration error can produce identical bounds. Holdout coverage compares each original observation to the rounded interval a reader would see for its prediction. A coarse display precision can collapse a narrow range even when the calibration radius is positive.

**Count bounds.** For physical row counts only, the engine applies a zero minimum to point estimates during model selection, calibration, evaluation and projection, including grouped estimates. Means can be fractional. It intersects displayed ranges with the nonnegative domain and measures held-out coverage using the same displayed precision. Proportional scenarios preserve this minimum. Signed residuals still measure errors, while simulated counts are floored at zero. Inspect `settings.minimum`, `interval.lower_bounds_limited_to_zero` and, for threshold simulations, `decisions.simulation.draws_limited_to_zero`. This support constraint gives no extra coverage guarantee. Stock reorder calculations require a separate demand measure.

**Independent checks.** `forecast_evidence.verify_scores` reconstructs dated targets, training cutoffs, naive values, MAE, signed bias and the RMSE rounding bounds with rational arithmetic for each evaluated lead. This verifies scoring of the recorded forecasts. It does not supply a second independent implementation of every fitted model. The neural and AICL regression paths use floating point. Output rounding uses decimal half-even.

**Groups.** `_group_forecasts` compares each dimension's historical totals and source-row multiplicities against the full selected series. A missing key, incomplete history or rejected group can withhold the bottom-up total. Only complete partitions receive summed estimates with a difference from the direct forecast. Never sum different dimensions together. Overall scenario inputs, prior forecasts and `max_mae` are excluded from child requests.

## 6. What-if analysis and decision intelligence

`forecast_decisions.py` separates a proportional shock, a profit calculation and one-period risk simulation. The profit simulator assumes fixed selling prices and mix, with procurement quantities proportional to sales volume. It checks projected operating profit independently using fractions.

| Worked example | Baseline | Volume +15%, unit cost +5%, expenses unchanged |
|---|---:|---:|
| Revenue | 1,000,000 | 1,150,000 |
| Procurement | 600,000 | 724,500 |
| Operating expenses | 200,000 | 200,000 |
| Operating profit | 200,000 | 225,500 |
| Operating margin | 20.00% | 19.61% |

The exact profit change is **12.75%**. Set the changes to zero to reproduce the baseline. A zero baseline profit or zero projected revenue leaves the corresponding ratio undefined.

| Decision question | How to exercise it or identify the gap |
|---|---|
| Sales decrease by 20% | `scenario_pct=-20` scales estimates and bounds. Use `profit_scenario.volume_pct=-20` for the separate profit calculation. |
| Supplier prices increase by 10% | `profit_scenario.unit_cost_pct=10` with all three baseline amounts. |
| Customers pay 30 days later | Requires dated receivables and a cash-flow timing model. A proportional shock cannot represent this delay. |
| Products expire before sale | Lot quantities, expiry dates and depletion rules are missing from the simulator. |
| Inventory to purchase next month | Supply a monthly demand series, `stock_on_hand` and `service_level`. The order uses an empirical demand quantile less current stock, floored at zero and rounded upward. Assumes immediate supply and no other movements. |
| Branches miss targets | Select one branch via filters, then set `risk_threshold`. The result is a simulated fraction strictly below that threshold in the next period. Repeat for other branches. |
| Reduce operating expenses | Enter a negative `profit_scenario.expense_pct`. Reductions greater than 100% are rejected. |

The seeded simulation adds signed one-step calibration residuals sampled with replacement to the next estimate. A large draw count cannot create additional historical evidence. Threshold and inventory simulations use the original forecast. Applying a percentage shock does not automatically change their inputs.

## 7. All three execution modes must support forecasting

| Capability | Deterministic | Partial Agentic (`hybrid`) | Full Agentic (`agentic`) |
|---|---|---|---|
| Forecasting models | Local registry | Same | Same |
| Statistical analysis | Local diagnostics | Same | Same |
| Deep learning | Eligible seeded network | Same | Same |
| Automatic model selection | Chronological loss | Same | Same |
| Backtesting | Rolling origins | Same | Same |
| Prediction intervals | Empirical or marked approximate | Same | Same |
| What-if simulation | Explicit assumptions | Same | Same |
| ALIA integration | Opt-in outcome tracking | Same policy | Same policy |
| AICL integration | Eligible median regression and drift adapter | Same | Same |
| Generative AI assistance | No provider | Routes locally for recognized actions, can request help with ambiguous intent | Planner classification for forecasts, error on unavailability or conflict |
| Independent evaluation | Required scoring checks | Required | Required |

`workspace._route` limits planner participation to intent classification using the supplied question and requested operation. The engine executes the calculations. Unrestricted generated analysis, model design and autonomous promotion are not established. The mode probe below used a local scripted classifier, so it tests routing behavior without evaluating language-model interpretation quality.

## 8. Additional forecasting settings

The profile schema is in `workspace_catalog.py` and `workspace_settings.py`. `workspace.run` applies settings and request overrides, then applies recognized Ask edits. Learning and memory policy come from the intelligence configuration. Request-only fields differ from persistent settings.

| Category | Defaults and controls | Limits |
|---|---|---|
| Forecast duration | `frequency=auto`, `horizon=0`. Set each independently. | A positive horizon is a number of output periods. Calendar range, available history, memory and training time can restrict it. |
| Model selection | `forecast_model=auto`, named model or ensemble | Request key `model`. Eligible methods only. |
| Training | `training_window=0` uses available history. `moving_window=3`, `ml_window=256`, `epochs=5`, `training_budget_seconds=120` | Training window at least four when specified. No unattended retraining schedule. |
| Evaluation | `error_metric=mae` or `rmse`. Zero profile windows select automatic behavior. Optional request `max_mae` | Explicit selection, calibration and holdout windows are 2–256. The profile converts zero selection and calibration to omitted fields. |
| Uncertainty | `confidence_pct=90` in profile, fractional `confidence` in requests. `service_level` defaults to 0.95 | Requested coverage can exceed available calibration evidence. |
| Seasonality | `season_length=0` selects the calendar cycle. A positive override supplies the number of periods in one cycle. | The earliest training fold must contain a complete cycle to admit the seasonal baseline. Lag comparisons are descriptive. |
| Data preparation | Metric, dates, filters, dimensions, duplicate handling, conversion and source transformation choices | Missing periods stop forecasting. Outliers remain. No automatic imputation or fitted transformation search. |
| Hardware | `max_memory_mb` from learning preferences, run timeout and training deadline | Estimated memory guard, no dedicated GPU fitting or CPU/concurrency optimizer for UFE. |
| Scenarios | `scenario_pct=0`, `simulations=1000`, `seed=17`, risk and profit inputs per request | 1–100,000 draws. No general optimization solver. |
| Learning | `track_forecasts=false`. Requires available storage, enabled learning and auto-learning | Clearing tracked forecasts is separate from clearing history. Opt-out excludes ridge, neural, quantile regression, drift and prior comparison. |
| Reporting | `show_charts=true`, tables, warnings, explicit XLSX export | Recalculate with current inputs before export. No scheduled push notification check. |
| Configuration | Factory defaults, global, mode and company profiles, individual and category resets | Effective settings apply to new requests. Some parameters are per-run only. |

For `n` observations the automatic selection window is `max(2, min(12, floor(n/5)))`, calibration uses the same rule capped at 24, and holdout uses `max(2, min(12, floor(n/8)))`. Four earlier observations must remain. At default settings the shortest qualifying series has ten observations.

### Forecast calendars and granularity

`forecast_calendar.py` provides the period grid for both analytics and forecasting. In the workspace, choose the measure and frequency separately from the number of future periods. The engine can recommend a frequency from observation times and a horizon from the length of the eligible history. Explicit choices take precedence. Check the returned frequency, horizon, calendar, missing ranges and warnings.

| Frequency | Period construction | Default seasonal cycle |
|---|---|---|
| `minutely`, `hourly` | Starts of recorded calendar minutes or hours | One day, respectively 1,440 or 24 periods |
| `daily`, `rolling` | A date or a trailing sum ending on that date | Number of open weekdays |
| `weekly`, `fortnightly` | Monday start. The default fortnight starts on the Monday containing the first eligible observation. An explicit `interval_anchor` can set fortnight alignment. | 52 or 26 periods |
| `monthly` | First day of each calendar month | 12 periods |
| `quarterly`, `half_yearly` | Three or six months aligned to `fiscal_month`, default January | Four or two periods |
| `yearly`, `financial_year` | Calendar year from January or year starting in the declared fiscal month | No assumed annual series cycle |
| `custom` | Positive `interval_size` with `interval_unit` or an explicit sequence of `custom_boundaries` | A whole cycle where the regular stride divides the standard cycle. Otherwise choose a lag explicitly. |
| `auto` | Detect repeated clock steps, weekdays, whole-day gaps, matching calendar dates or month ends. Irregular event times receive an aggregation recommendation. | Resolved frequency |

The automatic horizon starts at one future period per four observed periods, rounded down with a minimum of one. For a seasonal calendar the recommendation spans at most one default cycle. The remaining explicit boundary grid can shorten it further. This is a planning recommendation. A long request does not increase the number of independent test observations. The direct application interface accepts counts within the number of minutes representable by the underlying Gregorian calendar. The desktop uses 32-bit period counts. Both check applicable calendar, timing and memory limits before publishing. A century of minute estimates can exceed the available memory budget.

**Working dates and clocks.** `working_days` uses ISO weekday numbers 1 through 7 for Monday through Sunday. All seven are open by default. Supply `holidays` as ISO dates. Day and clock steps skip closures. Week and month boundaries remain civil dates. The source population identifies excluded rows. Possible holidays, recurring weekdays and possible fiscal starts are clues for review. They do not authorize omitting actual rows. Use a single local wall clock or a consistent explicit UTC offset. Different offsets, mixed timezone awareness and uncompensated daylight-saving transitions need normalization before use.

**Custom intervals.** Use minute, hour, day, week, month, quarter or year as the unit. For a 15-minute grid, choose `custom`, `interval_size=15` and `interval_unit=minute`. A fixed grid can use an ISO `interval_anchor`. Without it, custom subday aggregation starts at local midnight of the earliest eligible date. A detected regular custom clock can preserve the first observed minute. For a variable calendar, supply a strictly increasing list of date or timestamp edges. Each period includes its start and excludes its end. Include every future edge and the exclusive end of the last projected period. Values are totals per period. Unequal durations can affect comparability.

**Evidence limits.** The workspace forms a dated series from supported source rows and keeps the original timestamps and references in analytics. Disjoint periods use their start labels. Complete trailing totals use the ending open date and `rolling_days`, default seven. Overlap induces correlated errors. A missing open date interrupts the window. An incomplete latest window or unreconciled rolling group cannot issue a projection. For a single direct rolling call, supply ungrouped daily totals. For other direct calls supply one observation per requested period. A manual series cannot establish its own provenance. Missing dates are never inserted with a default value.

**Simultaneous requests.** Choose multiple `frequencies` or supply `multiresolution=true`. Set `resolution_horizons` to override the count for a named resolution. Each admitted resolution independently fits its chronological windows and reports errors and ranges. The first successful frequency provides the primary display. Check `multiresolution.skipped` for rejected requests. Only complete child intervals contribute reconciled point sums. Crossing boundaries, partial history and overlapping rolling windows limit reconciliation. Direct model uncertainty does not describe the joint distribution of child estimates. The forecast workbook includes the effective calendar, forecast rows, dated holdouts and any applicable resolution reports.

**Partly observed final period.** For a single source aggregation or simultaneous coarser estimates, suppose the last complete month is December and finer observations continue through mid-January. The monthly fit ends in December and displays February first. Selection, calibration, evaluation, threshold simulation and grouped projections use lead two. A one-period gap between consecutive target sets prevents later outcomes from influencing model choice or calibration at an earlier forecast origin. With automatic windows this case needs at least 13 complete observations. Inspect `evaluation.selection_end`, `evaluation.calibration_end`, `evaluation.first_lead` and `interval.first_lead_radius`. Uncalibrated later leads use the lead-two radius scaled by the square root of the lead divided by two. The skipped period has unknown stock movements, so it cannot support a reorder recommendation. A single source aggregation keeps the original analytical totals visible. Its forecast history, source references and group fits exclude detected incomplete boundary periods. Compare the forecast history against the analytics view. A caller-supplied series still declares one value per period except for a direct rolling request. Neither missing events within a period nor the completeness of a supplied period total can be established solely from its date label. Run `test_forecast_source_boundaries.py` for the monthly mutation, closed business weeks, overlapping clock windows and the exclusive end of custom grids.

## 9. Our new complete architecture

| Component | Runtime responsibility and boundary |
|---|---|
| AIUX | Desktop input, profile controls, conversational routing, results, warnings and export. |
| Universal Audit Engine | Audit execution and report review stay separate from projection records. |
| UBAE | Source discovery, schema interpretation, selected relationships, exact totals and dated lineage. |
| UFE | Eligibility, selection, calibration, evaluation, forecasting and group reconciliation. |
| Decision Intelligence | Sensitivity, threshold and inventory calculations under stated assumptions. |
| ALIA | Opt-in persistence and later-outcome comparison within scope. No demonstrated autonomous model promotion. |
| AICL | Algorithm registry adapters used by learning-enabled runs. |
| Three execution modes | Deterministic, hybrid and agentic routing followed by the same local numerical path. |
| Universal data infrastructure | Source hashes, exact checks on observed aggregates, series references and independent score checks. Original records must still be reviewed for completeness. |
| Persistent infrastructure | Profile settings, optional history, provider credentials managed separately, tracked forecast receipts and exported reports. The forecast fits are recreated on demand. A general persistent fitted-model cache is unverified. |

## 10. Our application should answer four fundamental business questions

| Question | Where to look | Interpretation |
|---|---|---|
| 01. What happened? | Analytics overview, rows, series and comparisons | Historical observations in the chosen scope. |
| 02. Why did it happen? | Group differences, outlier dates, lag errors and drift diagnostics | Investigative leads. Correlation does not establish cause. |
| 03. What might happen next? | Forecast, tested leads, bounds, baseline scores and warnings | Conditional estimates. Inspect out-of-sample performance before interpreting a long horizon. |
| 04. What should we do about it? | Hypothetical results, profit sensitivity, target risk and order estimates | Decision support under assumptions. No automatic purchasing, trading or filing action. |
| Can we independently verify this information? | Source-row references, date cutoffs, model trials, prior commitments, rational score checks and XLSX readback | Verify the specified checks individually. A receipt hash detects changes relative to a trusted copy. It does not authenticate the original author or guarantee accuracy. |

## 11. Our non-negotiable principles

- **Separate observed, estimated and hypothetical values.** Inspect `observed`, `predictions`, `scenario` and `decisions`. The receipt sets `forecast_is_audit_evidence=false`. XLSX uses distinct Observed, Forecast and, when populated, Hypothetical sheets. Do not feed forecasts back as independently observed transactions.
- **Abstain when evidence fails.** `insufficient_evidence`, `invalid`, `rejected` and `failed` responses carry no predictions. A successful aggregate can coexist with unresolved groups. Review `groups`, `bottom_up`, `skipped` and `warnings` before relying on coverage.
- **Verify what can be tested.** Check source, scope, series and receipt hashes, model members, trial losses, seeds, windows and rounding. The XLSX export writes literal text, reopens and compares sheets and rows and refuses an existing filename. Preserve a trusted receipt separately to check subsequent changes.
- **Distinguish calendar reach from predictive evidence.** Annual history from 1926 through 2026 can project through 2126. A separate 1,200-month history test generates 1,200 future months. The protocol case below uses 24 months to exercise a century of output dates. Only three rolling one-step holdouts are available there. This does not establish 100-year forecast accuracy or support for reverse-time forecasting.

## 12. Our expanded development roadmap

| Component | Current evidence and remaining work |
|---|---|
| Universal Audit Engine | Existing audit path. This guide checks forecast separation, not the complete audit specification. |
| Three execution modes | Forecast protocol exercised in all three with an authored local classifier. Evaluate real providers separately. |
| ALIA | Restart, scope isolation and actual-outcome scoring tested in deterministic mode. Automatic model promotion remains open. |
| AICL | Fitted quantile model and drift detection exercised. Additional candidate families remain open. |
| AIUX — Intelligent UI | Workspace input and results traced in code. Native usability and full conversational breadth need separate assessment. |
| Universal Settings | Schema, opt-out and scoped controls present. Retraining schedules and some persistent controls remain open. |
| UBAE — Business Analytics | Verified dated handoff and group reconciliation exercised. Domain-specific population checks remain essential. |
| UFE — Universal Forecasting | Nine models, ensemble, chronological scoring and interval bounds exercised. Additional families and external validation remain open. |
| What-if Simulation Engine | Profit, stock, threshold and proportional scenarios tested. Delayed collections and lot expiry are open. |
| Decision Intelligence Engine | Bounded decision support. General optimization and validated prescriptions remain open. |

## Reproduce the acceptance evidence

From the repository root, use a Python 3.12 environment with the dependencies in `engine/requirements.txt`. These commands use a POSIX shell and temporarily generated data. The protocol checks require loopback networking.

```sh
export PYTHONPATH="$PWD/engine:$PWD"
python -B -m unittest -v engine.tests.test_forecast engine.tests.test_forecast_feedback engine.tests.test_forecast_counts engine.tests.test_workspace_discovery
```

The core verification run completed **26 tests**, including 14 core forecasts, one restart and feedback test, four physical count tests and seven workspace discovery and configuration tests. The following references identify the checks most relevant to each claim.

| Evidence | Test method in `engine/tests/test_forecast.py` unless stated |
|---|---|
| Mode parity and exact trend | `test_exact_ols_and_residuals_identical_across_modes` |
| Chronology and leakage probes | `test_chronological_embargo_between_selection_calibration_and_holdout` and `test_no_model_receives_a_future_point` |
| Independent scoring and tampering | `test_seeded_randomized_oracle_permutation_and_tamper` |
| Bounds and acceptance threshold | `test_uncertainty_bounds_and_manual_rejection` |
| Count support, error calibration, group scenarios, export, refusals and signed controls | `test_forecast_counts.py` |
| Model execution, ensemble and opt-out | `test_real_bundled_models_and_ensemble` and `test_disabling_learning_or_specific_models_prevents_execution` |
| Calendar and resource rejection | `test_calendar_century_both_directions_period_boundaries_and_budget` |
| Profit and simulated decisions | `test_scenario_profit_independent_calculation_and_bootstrap` |
| Prior receipt integrity and restart | `test_actual_outcomes_scope_protection_and_tamper` and `test_forecast_feedback.py` → `test_scoped_previous_predictions_and_no_replay_after_restart` |
| Invalid and sparse inputs | `test_missing_duplicate_irregular_and_unsupported_are_not_zero` |
| UBAE handoff and workbook readback | `test_verified_analytics_to_xlsx_literal_text_and_no_overwrite` |
| Group completeness and conflicting totals | `test_group_forecasts_reconcile_and_incomplete_groups_withhold_totals` and `test_duplicate_group_or_changed_historical_total_rejected` |

Run the calendar supplement in the same shell.

```sh
python -B -m unittest -v engine.tests.test_forecast_calendar engine.tests.test_analytics_temporal engine.tests.test_multiresolution engine.tests.test_workspace_periods
```

`test_forecast_calendar.py` exercises the following requests in each execution mode through the application protocol. These are synthetic linear examples with exactly known outcomes. The controlled provider tests routing. It supplies no forecast values. The checks include date labels, selected frequency, output count, held-out errors, receipt integrity and final point estimates. Additional tests cover the independent workday oracle, a century in each direction, holiday boundaries, custom clocks and grids, month ends, explicit fiscal alignment, signed and count windows, later outcome comparison, saved workbook readback, mixed clock refusal and unsupported precision.

| Measure | Observed history | Requested projection |
|---|---:|---:|
| Sales | 90 daily observations | Next 90 days |
| Collections | 26 weekly observations | Next 26 weeks |
| Expenses | 60 monthly observations | Next five years |

Run the following probe in the same shell. `scripts/universal_acceptance.py` supplies a temporary application host, a loopback intent fixture and a generated business dataset. Its independently tallied monthly observations check the measured series and month-over-month comparison.

```sh
python -B - <<'PY'
from tempfile import TemporaryDirectory
from pathlib import Path
from scripts.universal_acceptance import business_cases, configure, host, local_provider, MODES

with TemporaryDirectory() as root:
    for case in business_cases(Path(root), 700):
        print(case["mode"], case["predictions"], case["through"],
              case["backtests"], case["provider_requests"])

with TemporaryDirectory() as root, local_provider() as (port, observed), host(Path(root)/"state") as call:
    configure(call, port, learning=True)
    observed["action"] = "forecast"
    source = Path(root)/"series.csv"
    amounts = [4, 0, 0, 8, 1, 0, 3, 0, 0, 2, 0, 0]
    source.write_text("Date,Units\n" + "".join(
        f"{2010+i//12}-{1+i%12:02}-01,{amounts[i%12]}\n" for i in range(120)), encoding="utf-8")
    outputs = []
    for mode in MODES:
        result = call("workspace.run", mode=mode, action="forecast",
                      source=str(source), metric="Units", model="neural",
                      prompt="Forecast Units monthly", horizon=6, epochs=1,
                      risk_threshold="1", scenario_pct="-20", seed=17)
        f = result["forecast"]
        assert f["status"] == "ok" and f["model"] == "neural", f["summary"]
        assert f["verification"]["passed"] and f["diagnostics"]["page_hinkley"]["status"] == "ok"
        assert len(f["scenario"]) == len(f["predictions"]) == 6
        outputs.append((f["predictions"], f["decisions"], f["backtest"]))
        print(mode, result["routing"]["method"], f["backtest"]["windows"])
    assert outputs[0] == outputs[1] == outputs[2]
PY
```

| Mode | Monthly predictions through 2126-12-01 | One-step holdouts | Classifier calls across analysis and forecast | Neural probe routing | Neural one-step holdouts |
|---|---:|---:|---:|---|---:|
| Deterministic | 1,200 | 3 | 0 | Local | 12 |
| Partial Agentic | 1,200 | 3 | 0 | Local | 12 |
| Full Agentic | 1,200 | 3 | 2 | Agent classification | 12 |

For the seeded 120-month probe the prediction arrays, decision outputs and backtest records matched across all three modes. This comparison checks the same model on the same inputs in one runtime. It does not establish identical numerical behavior on every hardware platform.

### Source sign conventions and calendar questions

For original ledgers, select the amount and its explicit debit or credit convention for this source. The chosen convention changes the forecast scope. Each verified workbook includes the original markers and their signed values. The forecast receipt binds this evidence by its digest. A standalone series without original markers cannot be relabeled as checked debit or credit postings. The regression module is `test_forecast_signs.py`.

The local question parser distinguishes **every 15 minutes for two hours** (eight future intervals) from **every two weeks for 26 periods** (26 future intervals). A **rolling 7-day total for the next four weeks** requests 28 daily points. Use the calendar panel for nonuniform boundaries and simultaneous schedules with independent period counts. Exact conversion between a number of days and a calendar month requires boundaries. Ambiguous conversions are rejected.
