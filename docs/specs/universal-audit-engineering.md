# Universal audit completion — engineering branch

This branch is scoped to the financial engine and retained source evidence. It
does not change user interface ownership, ML model lifecycle, signing or release
publication. The 540 master obligations, 135 amendments and earlier 145 gates
remain binding. No requirement is promoted without source-bound execution and
review of its entire declared scope.

## Source reader v20

* A top-down iterative traversal replaces recursive walking; directory ordering,
  hidden-source policy, reparse exclusion and file admission remain in force.
  Every source still has a physical path and byte commitment. This does not yet
  establish resumable enumeration after process interruption.
* Ordinary .xml files dispatch by the actual root. Excel SpreadsheetML remains
  on its existing reader. A flat named record export goes through the same
  strict XML-record contract as .xmlrecords. DTDs, malformed rows, mixed grain,
  and invalid field layouts remain errors. No fallback from a failed spreadsheet
  extraction is allowed.
* JSON object scalar descendants are exposed under reversible RFC 6901
  JSON Pointer column names, e.g. json-pointer:/invoice/amount. The original
  nested values, exact decimal text, source row and pointer are retained.
  Arrays are not expanded: a new row grain requires an explicit relationship.
  A literal column collision, even in a later record, rejects the entire source.
* Renamed OOXML workbook packages are recognized by exact supported content
  types for .xlsx, .xlsm, .xltx and .xltm plus a validated workbook root, without
  executing VBA or accepting arbitrary ZIPs as workbooks.
* New extraction uses v20 cache identities. Existing historical byte readback
  is preserved. Earlier failed ordinary XML imports and older JSON catalogues
  missing nested scalar fields need a fresh audit before current financial
  execution; they are not silently upgraded or treated as missing records.

The new positive and negative checks are in
engine/tests/test_universal_source_expansion.py. They exercise the ordinary
index, catalogue and independent financial verifier in addition to reader
boundaries. Scope is related to GIT-061, GIT-065, GIT-087, GIT-088 and
GIT-341–360, without automatically marking any broad obligation complete.
The branch-specific focused workflow is not a substitute for the full native
and release gates.

### Workbook-controlled ranges

An explicit inclusive range can use two current workbook cell or fixed named-cell operands. Sheet spelling follows workbook-local case-insensitive identity, both endpoints retain exact current-cell citations, and a reversed range is unresolved rather than reported as a verified empty population. Percent-formatted inputs require the existing fraction-unit declaration. Reversed literal numeric, percentage and ISO-date bounds are also contradictory. Mixed reference/literal ranges, formula-produced limits and nonlocal or dynamic named ranges are not silently inferred.

### Source-local financial reconciliation

The deterministic language accepts an explicit named source reduction, for example `summarize source Credits by [Credit claim], [Credit branch]: [Applied credit] = SUM([Amount]), [Events] = COUNT(*)`, when the named input participates in an ordinary typed join. Each named source is scoped and filtered before it is independently reduced. This prevents payment or credit multiplicity from multiplying parent invoices, and avoids cross-products between independent child populations. The exact declared keys and measures are checked against the current workbook at execution and verification. Grouped outputs cannot silently overlap prior join columns, and neither a missing credit nor a missing payment is treated as observed zero. These bounded declarations are not claims of complete arbitrary ledger interpretation or of reconciliation against the private historical audit.

### Integration and acceptance boundaries

Compiler contract 7 invalidates older cached deterministic compilation decisions. The branch-only workflow first runs focused source, numeric and relational checks on Windows and Linux, then runs the full discovered engine suite, the original register assessment and the randomized three-mode financial challenges with the native spreadsheet oracle. It cannot publish a release or change another branch. Evidence is source-commit-specific. This is not a substitute for the complete installed-platform gates or independent professional and private historical workbook acceptance.

| Master obligation | New scoped evidence | Remaining boundary |
|---|---|---|
| GIT-061 | Iterative traversal plus real nested directories and synthetic deep traversal | Actual native maximum path lengths and disconnected/network volumes are separate checks. |
| GIT-065 | Renamed OOXML template type and prior signature checks | Other proprietary formats and encrypted inputs remain distinct. |
| GIT-087, GIT-088 | Nested JSON scalar path identity, named tables, JSONL and standard XML namespaces with whole-population safety | Array relationships are not inferred or exploded; XML mixed structures need explicit support. |
| GIT-046, GIT-006 | Current referenced range endpoints, moved/case-varied sheet identity, exact percentage boundaries and mutation to verified saved output | Mixed literal/reference and formula-generated filter limits remain explicit unsupported cases. |
| GIT-241, GIT-244–247, GIT-254 | Reusable source-local grouped reductions before ordinary joins; partial/full credits and independently reduced payment/adjustment populations | Full stock, ledger, tax, invoice allocation and private historical audit acceptance are still required. |

The shared master register is deliberately left unchanged until these evidence links and any coverage promotions can be reconciled with the other engineering branch. None of the 675 obligations or the prior gates has been waived.

## Second engineering round: Word sources and cache migration

Reader v21 admits static rectangular Word main-body tables as separate record populations with physical table, row, column and paragraph coordinates. An explicit leading Word repeat-header declaration is a header; ordinary unmarked tables retain their uncertain header and require the existing source-header decision. Paragraph text remains separate non-executable evidence. Nested or merged, tracked/revised, dynamic, wrapped and unsupported table content rejects the complete document rather than admitting a partial financial population. Previous text-only captures of documents containing tables remain historically readable but require re-extraction for current financial execution. This extends GIT-094, GIT-101 and GIT-100 within this stated scope; it is not unrestricted Word layout or native rendering compatibility.

Full-suite results on c3691dd exposed two stale exact reader-version assertions and a source advisory sampling check coupled to one arbitrary random epoch. Updated the exact version assertions, retained historical-cache and row-population checks, and assess late-row sampling over the actual nine bounded observations with per-pass budgets and monotonic durable progress. No production intelligence component was changed.

The v21 check revealed an underlying source sampling defect, not merely a stale expectation: with a quota of one, the random and novelty selectors could repeatedly discard the later-row probe. Reserve a real upper-half probe on alternate epochs within the existing row budget, retain sequential cursor coverage, and keep both the cumulative and final-epoch late-row assertions. This narrowly repairs the source coverage boundary without changing algorithm selection or learning policy. Also restrict automatic dataset exclusions to actual comparable nonempty labels on tabular populations; text views cannot serve as exclusion evidence.

### Exact debit/credit postings

Audit expressions now support `POSTING_AMOUNT([Amount], "debit_positive")` for explicitly marked amounts and `POSTING_AMOUNT([Amount], [Side], "credit_positive")` for a separate marker. This is a bounded audit primitive, not a native Excel function. The original operands, marker and explicit polarity remain part of the current workbook contract. Production parses exact decimal values; the verifier independently reconstructs the marker location, signed coefficient and decimal scale. No inline/column marker combination, contradictory explicit sign, malformed group separators or missing side is accepted. This extends GIT-110 into template-driven audits and remains subject to financial and native acceptance.

### Independent reconciliation policy checks

Source-local reductions now require the exact declared pre-join filter and duplicate policy, each named source population, and the original ordinary join sequence, key types, mode and cardinality. A numerically consistent plan with a removed cutoff or altered join is not accepted. The full workbook snapshot is supplied to planning-time checks and re-read for execution/final verification, including named numeric limits. These checks complement the independent arithmetic path rather than substituting for it.

### Explicit reporting calendars

The shared calendar parser resolves ISO week-year ranges, named calendar half-years, fixed-length inclusive periods with a stated starting/ending day, and explicitly anchored mid-month fiscal years and quarters. Fiscal boundaries are derived from the original anchor, not chained clamping; a missing day requires an explicit clamp or month-end policy. Invalid weeks, reversed ranges, contradictory fiscal years and incomplete declarations cannot silently resolve as single days. Saved-output challenges mutate the actual workbook period and independently check boundary amounts. This is explicit calendar support, not a guess about jurisdiction-specific fiscal or retail calendars.

The full run at e1b451b executed 2,495 tests (2,471 passed, 23 skipped, one failure). The previously unsupported mid-month fiscal start now has an exact positive oracle; invalid fiscal dates and contradictory labels remain negative tests. The earlier focused suite did not include that legacy calendar class; it is now included.

### Exact audit unit and FX conversions

A named direct projection may use `UNIT_CONVERT([Quantity], [Unit], "kg")` or `FX_CONVERT([Amount], [Currency], [Rate], [Rate base], [Rate quote], [Event day], [Valid from], [Valid to], "EUR")`. FX requires a left, exact, effective-dated many-to-one source join using the declared currency key and inclusive validity interval, with the amount and rate roles bound to their original source populations. The observed pair and date must match, rates must be positive, and same-currency rates must equal one. No network rates, implicit inversions or guessed unit factors. Physical-unit conversions use a finite exact definitions catalogue; incompatible dimensions and unknown units remain unresolved. Converted fields carry their own unit evidence through projections, joins and reductions, without changing the original row's currency basis. Mixing unconverted and converted values or different target units in one reduction is rejected. Arbitrary arithmetic on already converted fields remains withheld until a compatible-dimension expression contract is implemented. These are bounded improvements toward GIT-210 and GIT-217, not universal rate-source or unit compatibility claims.

### Exact workbook-bound threshold verification

Numeric range endpoints may combine an explicit literal and a current named or addressed numeric cell. Mixed percentage endpoints require explicit compatible field units. The compiler checks the ordered endpoints in the field's representation, without rounding away boundary distinctions. The execution/verification path rediscovers the original bound parameters from the actual workbook and checks their exact current cells, field, comparator, Boolean structure and selection stage. Exchanging two otherwise cited values, changing the comparison operator, omitting a bound or adding a new selection cannot pass merely because each number appears somewhere in the workbook. The focused tests retain exact saved-report oracles and adversarial plan changes.

### Additional renamed Office formats

Reader v22 recognizes renamed BIFF8, BIFF12, OpenDocument spreadsheets and ordinary Word main-document packages from bounded validated structure, in addition to the prior OOXML readers. A CFB probe requires a real BIFF8 workbook (up to 32 MiB for detection; explicitly named .xls inputs retain their ordinary reader). BIFF12 requires validated package and workbook sheet declarations; ODS requires its media type and actual spreadsheet body; Word requires its document content type and body. Malformed files remain errors and full extraction still checks every source row. Archive suffix routing remains separate. Current reader-version expectations were updated without changing historical retained bytes or financial checks.

## Fourth engineering round

Full engine run 49382632390 at 798c14d: 2,503 tests, 2,479 passed, 23 skipped, one failed. Both 236-test platform-focused suites passed. The new exact-parameter verifier had refused a valid compound filter operand because the compiler represents it as a generated calculated column. Reconstruct that calculated column from the current wording, verify its exact expression and guard against overwrites; keep the existing compound-filter expected results and add a changed-arithmetic attack. Include the affected original portable-operations suite in the focused gate.

### Additional exact worksheet statistics and financial calculations

Add 25 recognized worksheet names (19 canonical names and six legacy aliases beyond the earlier bounded set, counted directly from the registry): population/sample variance and covariance, squared deviations, average absolute deviation, slope/intercept/linear forecast, R-squared, inclusive/exclusive percentile and quartile, average tied rank, variable-rate future value, effective annual rate and fractional-dollar quotation conversion. The paired statistics contract requires matching physical shapes and numeric pairs; it does not independently compact missing entries and invent alignment. Exact rational arithmetic, the existing explicit rounding contract and bounded resources remain mandatory. Native worksheet compatibility is measured separately from support in audit expressions. These functions are ordinary spreadsheet arithmetic, not the other agent's time-series model selection or business-analysis workflow.

The fixed-answer fixture covers all 25 names, exact large-offset variance, ties, quantile endpoints, domain failures, missing-input rejection, saved formula caches and tampering. A native Calc check independently recalculates those same 25 stored formulas. All canonical names and aliases must pass before any support claim is promoted.

### Workbook-controlled calendar-day thresholds

Explicit date comparisons (for example `Event on or before named cell Cutoff`) and typed range endpoints (`cell Settings!B2 as date`) now read actual current static date cells. The date-cell reader uses the current active number-format section and the workbook's own 1900/1904 epoch, checks both date conversion paths, preserves the raw original citation, and rejects fictitious serial 60, times/fractional days, untyped numeric dates, stale formula caches and conditional display ambiguity. Exact ISO text and true OOXML date values are also supported. Mixed fixed-date/cell and two-cell ranges use ordered calendar-day bounds, not numeric serial comparisons. The existing parameter verifier binds the resolved days to their exact source and selection; revision reuse accounts for date-system changes. The implementation deliberately does not claim dynamically calculated or unverified output-cell dates.

## Fifth engineering round: streaming XML and memory-bounded admission

The preceding 0fb1f9a workflow passed 2,512 engine tests (2,489 passed, 23 skipped), both 269-test native-platform focused suites, the additional 25-name native formula fixture, and the randomized three-mode financial workflow. Reader v23 replaces full-document XML record materialization with streaming physical-record admission, including files beyond the former 32 MiB whole-document cap. Unique nested scalar paths and row/element attributes use reversible namespace-aware path identities while original flat headings remain compatible. Root attributes, repeated child collections, mixed text, changing schemas, DTDs and malformed later records remain explicit refusals. Each record retains original line and field locations. Record size and nesting remain bounded. Old refused XML exports require a fresh capture. Independently of the XML reader, source-store batches now bound both payload bytes and row count, keeping single large records intact and preserving atomic member rollback and structural evidence.

### Additional depreciation and audit worksheet calculations

Add 12 worksheet names: DB, VDB, ISPMT, DAYS360, YEARFRAC, TRIMMEAN, HARMEAN, MODE.SNGL, MODE, SUMX2MY2, SUMX2PY2 and SUMXMY2. DB's three-decimal rate uses exact root-boundary comparisons, with a separate integer-root reconstruction. VDB checks whole-period schedules and independently reconciles the switch from declining balance to straight line. ISPMT uses explicit zero-based periods. Day-count support includes European 30/360, bounded US 30/360 excluding disputed February month ends, and YEARFRAC bases 0, 2, 3 and 4 within those boundaries; basis 1 is still explicit unsupported. Paired statistics preserve positional alignment and refuse ambiguous nonnumeric pairs. Single-mode ties, fractional VDB switch schedules, ambiguous dates, and nonterminating unrounded results remain unresolved rather than guessed. Known answers cover exact rates, schedule boundaries, domain errors, saved formula caches, tampering and native spreadsheet recalculation. No claim is made for all Excel optional coercions.

### Declared hierarchical HTML headings

Reader v24 accepts explicitly declared THEAD header rows with bounded, complete rowspan/colspan geometry, preserving each physical heading cell and the ordered label path of every logical data column. Flat one-row header semantics remain; data cell spanning, repeated ambiguous label paths, incomplete/overlapping spans, dynamic cells and malformed later tables fail atomically. Original table/row/column/line evidence is preserved, rather than duplicating a heading or data amount. Older refused HTML evidence needs a fresh capture under the new contract. This is a declared HTML layout capability, not a claim of arbitrary rendered CSS table inference.

The VDB known-answer fixture also now records its independently derived full schedule (375, 234.375, 195.3125, 195.3125); native verification explicitly includes the switch boundary instead of relying on the initial incorrect final-year expectation.
