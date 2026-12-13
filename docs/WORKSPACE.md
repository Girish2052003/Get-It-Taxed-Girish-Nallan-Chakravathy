# Using the business workspace in the 0.7.0 candidate

## Start with a business file

1. Open **Workspace**. A new profile starts in **Full Deterministic**, which needs no model or API key. Check your selected mode before starting.
2. Select a single file or a folder of related exports. Use named records or one clear header row with unique names in each table. Keep the output folder separate. [Additional file formats](specs/v07-snapshot-readers.md) have their own layout and validation rules.
3. Choose **Analyze**. Check the detected measure, fields, periods, warnings and total. If several amounts could answer the question, choose the measure explicitly. Review the date and group columns and apply any company and period filters before relying on the result.
4. Choose a breakdown to inspect its transactions. Counts of invoice numbers, line items and visits have different meanings. A coverage percentage needs a complete list of eligible areas. A target achievement percentage requires actual target data for the same scope.
5. For a comparison, use **Compare this quarter with the previous quarter**, or enter the two exact date ranges. Grouping by a named field can be requested with brackets, for example **Compare by [Service team]**. Choose a new Excel filename when exporting. Check the reopened values and their references before sharing them.

Two years is just an example. The calendar calculations can use more than a century of observations. The analysis works in memory and needs space for the selected rows, groups and evidence. Large unsupported populations must be partitioned with their coverage checked. A calculation check cannot determine whether a business export omitted transactions.

## Forecast and try a scenario

Select a date field and a measure that can be added over time. Ask **Forecast the next six months**. The forecast needs at least ten consecutive observations and can require more for the chosen settings. Missing periods require investigation. An absent observation does not establish zero activity.

Compare the historical series, the estimate and the hypothetical scenario. Model selection, interval calibration and the final chronological test use separate time ranges. The average absolute error shows how far predictions were from observed values in the test. Compare it with the last-observation baseline and check the reported interval coverage. A long projection can be calculated far beyond the observed history, but its accuracy is unknown. A scenario applies your assumptions and must never be treated as an observed amount.

A grouping column enables separate estimates and a check of whether the group forecasts can be added together. Incomplete groups remain visible. Use **Settings** to adjust the horizon, model, seasonal cycle, historical window, error metric, interval, simulation count or resource limits. When forecast tracking is enabled and learning is allowed, future runs compare new actuals with the retained forecast for that scope. If historical values changed, review the correction and clear the tracked forecast for that profile before starting a new comparison.

## Settings and privacy

Search for a setting by name or purpose. Check the factory and effective values. Profiles can inherit shared preferences and override them by mode and company. Profile scopes identify preferences. Select explicit data filters for financial scope. A saved company preference alone does not filter source rows.

Full deterministic keeps inference local without generative AI. Hybrid classifies supported questions locally and can ask the configured planner to resolve an unknown intent. Full agentic workspace routing needs an authorized planner. Its structured response can select an allowed operation. Financial calculations and forecast evaluation stay local. The audit planner has its own evidence retrieval and verification workflow. Local mode never automatically upgrades to a cloud endpoint.

Conversation history and tracking are opt-in. Clear them separately. Workspace backups exclude provider credentials, history and tracking permissions. Resetting workspace profiles leaves audited reports, learned knowledge, global provider configuration and credentials intact. Use the existing provider, learning and maintenance panels for their separate controls.

## Audit a changing master

1. Select the master directly or search a folder. When several candidates appear, select the intended workbook. Add separate, non-overlapping evidence folders if needed.
2. To clarify a text label or instruction, select its sheet and cell. Check the original text and the proposed replacement. Save a separate revised master of the same type. Start a new audit with that revision. Confirming a clarification never certifies a financial output.
3. Review the company, dates, source labels, scope and output columns. Pick a separate output location. Select the audit mode and run the audit.
4. Inspect the branch status, warnings, audit evidence and unresolved entries. Choose the run in History before asking about an annexure. A partial result still needs work. Check whether an issue is an unreadable source, a missing field, an unsupported instruction or a genuine ambiguity before changing any inputs.
5. For a verified branch, export a results register as CSV, JSON, DOCX or PDF. This carries the verified cell results and locations. Use the original workbook for layout and formulas. Unsupported text or formats must be corrected before export.

Scanned documents require a separate local review. OCR uses system-installed Tesseract and language data. Scanned PDFs also need Poppler. Compare words, coordinates and amounts to the original and correct any errors before confirming the new JSONL evidence file. OCR alone cannot verify amounts.

See the [acceptance procedure](specs/v07-acceptance.md) for what has to be tested before publication. A historical report for another period cannot prove the current figures.
