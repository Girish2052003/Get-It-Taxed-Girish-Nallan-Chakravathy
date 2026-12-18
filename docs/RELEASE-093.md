# Get It Taxed 0.9.3 for Windows

## What changed

- A blank spacer between a setting and its declared value no longer drops a supported row filter. If the selected value is unclear, the affected amount stays open for review.
- A blank detail grid and its grouped summary can share one literal selection when their headings identify a single source table. Both sheets preserve the columns and use the same selected records.
- Worksheets with several native Excel tables now share one data scan. A temporary local database holds the rows until the reader finishes the worksheet.
- An unsupported formula or error beyond the last populated column outside a table now keeps its original cell address. The reader can index the remaining records and flag the affected field.
- When a later repair fails, the affected cell retains an earlier warning about Excel's 15 significant digits. Rounding still requires a specific instruction.
- Source grids compare potential totals using exact integer units. If an audit reaches its time limit, the app retains the last known stage and any available worksheet row count.
- Chat reports why a workbook is unavailable. Resuming an audit invalidates the previous workbook listing when its publication changes. List results again before downloading the new copy.
- In a supported grid, a total next to a row identifier now uses that identifier as a filter. Previously a row could receive the total for the whole table. A missing or ambiguous match stays visible for review.
- A row total can also use an explicit field and text value from a settings table. For example, when the same reference appears in two regions, selecting West keeps the East amount out of the West total. A calculated heading that cannot apply a relevant setting stays open for review.
- Local planning can read additional explicit calculations in column headings. The engine checks the original headings, inputs and operations before accepting a result.
- Large Excel sources show progress while the engine checks formulas and merged cells. The reader skips unnecessary work on empty styled cells while checking their addresses.
- The source reader preserves leading zeroes on integer identifiers with supported multi-section Excel formats. It flags day 60 in Excel's 1900 calendar because 29 February 1900 did not exist.
- The app checks whether a calculated amount would reopen in Excel as a date or time. It flags the affected cell and keeps independent results. Calendar formulas still use their matching formats.
- Automatic planning can pack repeated layout information into fewer pages. A new audit can warn about a clearly insufficient request allowance before reading the entire source folder. The app preserves your limits and the independent review.
- When a request times out, the app checks whether smaller sections would fit the remaining budget. A pause preserves checked proposals and reviews. Connection and upload failures no longer cause the app to split workbook pages.
- The cell review includes source evidence for partial tables and failed calculations when available. It keeps missing fields distinct from genuine zeros.
- Each branch must reconcile its own cell counts and report before the whole audit can be marked verified. The app distinguishes a checked empty selection from a workbook filled with values.
- While the desktop has fresh confirmation that an audit is active, a plugged-in PC can postpone automatic idle sleep. It stops refreshing the timer for a paused or finished audit, battery use, low power or stale status. The display can turn off. Manual sleep, closing the lid and power settings still apply.
- The companion chat update checks the same authorized session after a long interruption. It rejects commands delayed past the connection window. The private Site delivers this change separately from the desktop installer.
- Windows ARM64 recognizes the reviewed Ollama 0.40.24 archive. The app checks the archive, the individual file and every direct and delayed import before excluding one unused x64 library. Other archives still need their own review.

## Check a completed workbook

Use **Deterministic**, **Hybrid** or **Agentic** mode with the original template and its corresponding sources. Keep the originals and open the saved workbook in the results folder. Check the audit status and review the evidence for each target cell. If an input is missing or ambiguous, review unresolved cells before using totals that depend on them.

The source index now uses reader version 25. Earlier reports and receipts remain readable. If a retained version 24 source would yield different identifiers or dates, start a fresh audit from the original files. The app keeps the original snapshots and attempt history.

## Update safely

After the signed release is available, finish active work and open **Updates → Check online → Download and install**. After restart, check that **Updates** shows **0.9.3**. The update path covers the corrected 0.9.0, 0.9.1 and 0.9.2 on Windows x64 and ARM64. For an older launcher, back up your data and use the universal installer on **Automatic**.

## Verification scope

The release checks cover blank and prefilled templates, missing inputs, negative amounts, zeroes and dependent formulas. The bounded check tests 96 synthetic cases across the three modes. A separate randomized check compares saved values with independent calculations and checks how the app handles a provider outage. The local model simulator supplies plans. Private workbooks and live model responses require separate verification.

The [completion check](../scripts/prove_workbook_coverage.py) checks the arithmetic conditions on cell counts, three example region filters and the source grid’s decimal units. It cannot establish that an instruction was interpreted correctly or that the source contains every transaction.

Native tests exercise both Windows architectures, four installer configurations, restart, rollback and pairing. The disposable 0.9.4 package is confined to the upgrade rehearsal.

[Installation and recovery](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/FIRST-START.md) · [Bounded workbook checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/BOUNDED-WORKBOOK-CHECKS.md)
