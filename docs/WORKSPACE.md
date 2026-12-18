# Use the workspace in Get It Taxed 0.7.1

Open **Workspace** to ask about data or review a past audit. To start a new audit from a template, choose **New audit**. To find reports or resume work, open **Audit history**. If the menu is hidden, choose **Menu** or press **Ctrl+F6**.

Press **Ctrl+K** and type the name of a page or a task. Try “forecast”, “reports” or “font”. Press **Enter** to open the first result. On a small screen, press **Esc** to close the menu and return to what you were typing.

On Windows, choose **Back**, press **Alt+Left** or use the Back button on your mouse to return to the previous page. If the guide or the full-screen menu is open, Back closes it first. Your work stays open. Use **Ctrl+Z** to undo typing in an editable field.

Choose **Refresh** or press **Ctrl+R** to check for saved changes and audit progress. You can keep typing while the app checks. Refresh leaves the current result in place. If you have changed a file and want new figures, choose **Analyze** again.

## Ask your first question

1. Choose **Add file** for a spreadsheet or **Add folder** for related exports. Check the name above the question box.
2. Choose **Local rules** to work without a model or API key. Type “Count rows” or choose the matching suggestion. You can edit a suggestion before sending.
3. Choose **Send** or press Enter. To start a new line, press Shift+Enter.
4. Check the result and the rows it includes. Each row counts once, even if it repeats an earlier row. To ask about another file, choose **Remove** and add the new one.

For a previous audit, choose **Review audits** and select a run. Ask about open issues or the evidence behind a result. Choose **Remove** to return to questions about files.

## Start with a business file

1. Use named records or one clear header row with unique names in each table. Keep the output folder separate. [Additional file formats](specs/v07-snapshot-readers.md) have their own layout and validation rules.
2. After adding a file or folder, choose **Analyze**. Check which numbers the app used, the dates, warnings and total.
3. To pick an amount or group yourself, open **Data options** and expand **Columns and filters**. If the file contains several dates, check **Event date**. Review any company and period filters before relying on the result.
4. Choose a breakdown to inspect its transactions. Counts of invoice numbers, line items and visits have different meanings. A coverage percentage needs a complete list of eligible areas. A target achievement percentage requires actual target data for the same scope.
5. For a comparison, use **Compare this quarter with the previous quarter**, or enter both date ranges under **Data options** and **Compare two periods**. Grouping by a named field can be requested with brackets, for example **Compare by [Service team]**. Choose a new Excel filename when exporting. Check the reopened values and their references before sharing them.

For a ledger with debit and credit indicators, select the amount and choose **Debit is positive** or **Credit is positive** under **DR / CR amounts**. Confirm that the convention applies to this entire source before calculating. Changing the source clears this choice. Keep the original text with the signed results for review.

Two years is just an example. The calendar calculations can use more than a century of observations. The analysis works in memory and needs space for the selected rows, groups and evidence. Large unsupported populations must be partitioned with their coverage checked. A calculation check cannot determine whether a business export omitted transactions.

## Forecast and try a scenario

Add a dated file and choose **Forecast**. To change the time range, open **Data options** and expand **Forecast settings**. Use **Output frequency** to choose how often to show a result. Enter the number of **Periods ahead** or leave it at zero for an automatic choice. Try **Forecast daily sales for the next 90 days**, **Forecast weekly collections for 26 weeks** or **Forecast monthly expenses for five years**. For several frequencies, inspect each model’s test errors, calendar, available history and the totals for fully covered intervals. An incomplete week or month can prevent reconciliation. Verify any suggested holiday or fiscal calendar against the business calendar.

Use a dated source at least as detailed as the requested result. Monthly totals cannot reveal historical daily sales. The engine can decline a forecast when coverage, model evidence or available memory is insufficient. Read the [forecast boundaries](specs/ufe-acceptance.md) before relying on a long horizon.

Select a date field and a measure that can be added over time. Ask **Forecast the next six months**. The forecast needs at least ten consecutive observations and can require more for the chosen settings. Missing periods require investigation. An absent observation does not establish zero activity.

Compare the historical series, the estimate and the hypothetical scenario. Model selection, interval calibration and the final chronological test use separate time ranges. The average absolute error shows how far predictions were from observed values in the test. Compare it with the last-observation baseline and check the reported interval coverage. A long projection can be calculated far beyond the observed history, but its accuracy is unknown. A scenario applies your assumptions and must never be treated as an observed amount.

A grouping column enables separate estimates and a check of whether the group forecasts can be added together. Incomplete groups remain visible. Use **Settings** to adjust the horizon, model, seasonal cycle, historical window, error metric, interval, simulation count or resource limits. When forecast tracking is enabled and learning is allowed, future runs compare new actuals with the retained forecast for that scope. If historical values changed, review the correction and clear the tracked forecast for that profile before starting a new comparison.

## Settings and privacy

For appearance and profiles, choose **Settings** inside **Workspace** or press **Ctrl+,**. The **Settings** page in the main menu controls network access and audit limits. Open **Learning** to change what the app may remember.

With the default settings, text size and the sidebar adapt as you resize the window. Choosing your own font size or text scale takes priority. Appearance settings grant no additional cloud access or permission to retain data. See the [appearance and settings guide](specs/aiux-acceptance.md) for native limitations.

Search for a setting by name or purpose. Check the factory and effective values. Profiles can inherit shared preferences and override them by mode and company. Profile scopes identify preferences. Select explicit data filters for financial scope. A saved company preference alone does not filter source rows.

**Local rules** handles supported questions on this computer. **With AI help** starts locally and can ask a configured AI planner to interpret an unclear question. **AI-led** requires a planner you have approved. Financial calculations and forecast evaluation stay local. The audit planner has its own evidence retrieval and verification workflow. Local mode never automatically upgrades to a cloud endpoint.

Use **Restore shared runtime limits** to review and reset the eight shared execution settings. It respects profile overrides. **Undo last shared runtime reset** requires an unchanged post-reset configuration. The application stores these limits separately from workspace profiles. The reset leaves provider and learning settings untouched.

Conversation history and tracking are opt-in. Clear them separately. Workspace backups exclude provider credentials, history and tracking permissions. Resetting workspace profiles leaves audited reports, learned knowledge, global provider configuration and credentials intact. Use the existing provider, learning and maintenance panels for their separate controls.

## Audit a changing master

1. Open **New audit**. Select the template workbook directly or search a folder. When several candidates appear, select the intended workbook. Add separate, non-overlapping evidence folders if needed.
2. To clarify a text label or instruction, select its sheet and cell. Check the original text and the proposed replacement. Save a separate revised master of the same type. Start a new audit with that revision. Confirming a clarification never certifies a financial output.
3. Review the company, dates, source labels, scope and output columns. Pick a separate output location. Select the audit mode and run the audit.
4. Inspect the branch status, warnings, audit evidence and unresolved entries. Choose the run in **Audit history** before asking about an annexure. A partial result still needs work. Check whether an issue is an unreadable source, a missing field, an unsupported instruction or a genuine ambiguity before changing any inputs.
5. For a verified branch, export a results register as CSV, JSON, DOCX or PDF. This carries the verified cell results and locations. Use the original workbook for layout and formulas. Unsupported text or formats must be corrected before export.

Scanned documents require a separate local review. OCR uses system-installed Tesseract and language data. Scanned PDFs also need Poppler. Compare words, coordinates and amounts to the original and correct any errors before confirming the new JSONL evidence file. OCR alone cannot verify amounts.

See the [acceptance procedure](specs/v07-acceptance.md) for what has to be tested before publication. A historical report for another period cannot prove the current figures.

## Review a linked master or a revised audit

**Use an approved snapshot** creates a new local copy of a master that refers to a second Excel file. Choose both XLSX files independently. Check the source hash, worksheet names, dates, company, example cells and every proposed formula change. Approval copies the referenced numeric constants into visible input tabs in the new master. A link stored by Excel as a numeric index depends on your explicit choice of file. The engine never follows the stored link. This operation handles one workbook and direct A1 cells or rectangles. It rejects missing values, cached calculations and unsupported references. Run a fresh audit on the saved copy.

When repeating a deterministic audit in the same session, the planner can reuse verified planning work. It checks which rules depend on the revisions, then executes and verifies all amounts again. See [revision planning](specs/revision-planning.md) and [dynamic formulas](specs/dynamic-arrays.md) for the applicable limits.

While tasks are running, refresh the branch list, select a branch and optionally choose one task. Confirm the scope before stopping it. A request can stop only outstanding work. A task that depends on a stopped result cannot be published as verified. Already started attempts count against the same repair limit on resume. The separate whole-run stop remains available.

## Combine verified branch results

After all branches in a run verify, select the measures you want to add. Check units and scope. A percentage, average or point-in-time balance cannot generally be added across populations. For shared amounts, specify a complete set of positive allocation weights that total one. For an interbranch elimination, identify the two matching entries and supply a reason. Review every proposed adjustment before saving. Keep the original branch reports with the new workbook. It records source references, postings and a reconciliation for the selected measures. It cannot certify the economic intent of an allocation or establish that the source omitted no transactions.

To split a long results register, choose XLSX, set the number of records per sheet and approve the split. Every part repeats the header. Check the ordinal column, original sheet and cell, and commitments to the report and its evidence. Formulas are displayed as text. The original workbook is unchanged.

## Invoice losses

For supported invoice-level schedules the engine checks the current labels, office, report dates and percentage threshold. It distinguishes per-item lines from invoice totals and preserves the reported percentage. The diagnostic checks for ordinary spreadsheet serialization and display rounding use a 0.000001 profit residual and 0.0051 percentage points. Those checks cannot change the measured input, the threshold comparison or the saved output. Evidence records nonzero profit residuals. Review the supplied percentage basis, any residuals and the separate claim documents. This calculation alone cannot verify a claim reimbursement.

A standalone list may contain reported amounts longer than Excel's 15 significant digits. If the target is an eligible blank General or text cell and the listing has no downstream financial consumers, a marked partial report can preserve the original decimal as text. The accountability record identifies those cells. The app blocks publication as a verified financial workbook when it cannot guarantee numeric use. Review those values in the original evidence.

For quantity exceptions in promotion exports, the current comparison and quantity field control the observed list. Exact repeats require the current duplicate policy and a matching full record. A listing cannot answer an independent request for an accounting total, a different promotion category or an absent branch.

For detailed coverage, see the [interface and settings](specs/aiux-acceptance.md), [business analytics](specs/ubae-acceptance.md) and [forecasting](specs/ufe-acceptance.md) acceptance guides.
