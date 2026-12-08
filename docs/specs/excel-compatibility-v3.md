# Excel calculation and reference support in 0.3.0

This document records executable coverage. It does not claim complete Microsoft Excel or VBA compatibility. The original ambition remains broader than this release.

## Calculation coverage

The engine recognizes **102 named functions**, up from **38** in 0.2.0. Recognition means the bounded forms below execute in the deterministic engine; it does not mean every optional argument, coercion or array form of those functions is implemented. Financial operands remain exact rational values until an explicitly requested decimal rounding operation.

| Area | Newly implemented functions or operators |
| --- | --- |
| Rounding and integer arithmetic | `ROUNDUP`, `ROUNDDOWN`, `TRUNC`, `INT`, `MOD`, `QUOTIENT`, `SIGN`, `MROUND`, `CEILING.MATH`, `FLOOR.MATH`, `POWER`, Excel postfix `%` |
| Statistical reductions | `SUMPRODUCT`, `SUMSQ`, `MEDIAN`, `LARGE`, `SMALL`, `RANK.EQ`, `ROWS`, `COLUMNS`, `AVERAGEIF`, `AVERAGEIFS`, `MINIFS`, `MAXIFS`, `COUNTBLANK` |
| Loans, present values and depreciation | `PMT`, `PV`, `FV`, `NPV`, `IPMT`, `PPMT`, `SLN`, `SYD` |
| Working days and calendar | `NETWORKDAYS`, `NETWORKDAYS.INTL`, `WORKDAY`, `WORKDAY.INTL`, `WEEKDAY`, `ISOWEEKNUM` |
| Text transformation and formatting | `SUBSTITUTE`, `REPLACE`, `FIND`, `SEARCH`, `REPT`, `CONCAT`, `TEXTJOIN`, `NUMBERVALUE`, `VALUE`, `TEXT`, `CLEAN`, `PROPER` |
| Types and lazy decisions | `ISNUMBER`, `ISTEXT`, `ISLOGICAL`, `ISBLANK`, `N`, `T`, `IFERROR`, `IFNA`, `ISERROR`, `ISNA`, `IFS`, `SWITCH`, `CHOOSE`, `NA` |

Existing arithmetic, exact lookups, boolean, conditional, text, calendar and criteria functions remain available. `_xlfn.` prefixes are accepted for recognized functions.

### Explicit numeric and resource contracts

- Financial payment periods and financial exponents are integral and bounded to 10,000. The existing 4,096-bit bound on exact intermediate numerators and denominators can impose a smaller limit for particular operands. Rates must exceed -1; payment timing is 0 or 1. Nonterminating final decimal results require explicit rounding, including an enclosing Excel `ROUND` call.
- Decimal rounding positions remain between -100 and 100. `ROUNDUP` moves away from zero and `ROUNDDOWN` moves toward zero. `INT` floors negative values; `TRUNC` truncates toward zero.
- `SUMPRODUCT` accepts rectangular arrays of identical shape. Its argument form is supported; arbitrary array-valued arithmetic expressions are not. Text and known empty array entries contribute zero according to this function's semantics.
- `TEXT` supports explicit formats `0`, `0.00` and analogous zero-filled decimal formats, optional `#,##0` grouping, optional percent, and the calendar formats `yyyy-mm-dd`, `dd/mm/yyyy`, `mm/dd/yyyy`. Other formats remain unsupported. `VALUE` uses invariant decimal/group separators; `NUMBERVALUE` permits explicit separators. The application does not guess the user's locale.
- Working-day functions support conventional and international weekend codes, seven-day masks, explicit holidays and reverse date order. Intervals are bounded to 366,000 days; offsets to 100,000 workdays; no wall-clock date is substituted.
- Formula text retains the Excel cell limit of 32,767 UTF-16 code units. Formula reference footprints remain bounded to 100,000 cells. No file, network endpoint, command, macro or generated code is invoked by these functions.

## Workbook-native references

`workbooks.resolve_formula_reference(snapshot, token, sheet, cell=None)` resolves a formula token to either a checked worksheet/range or a typed literal constant. Its inputs come from the inspected, hashed template.

- Workbook and worksheet scoped defined names support absolute cell/range definitions, literal numeric/text/Boolean constants and aliases to these names. Worksheet scoped names take precedence on their worksheet. Cycles, ambiguous names, external workbook references and relative name definitions are rejected.
- Structured table references support named columns, contiguous column spans, `#Data`, `#Headers`, `#Totals`, `#All`, and current-row selectors. Table column names, scope and rectangle geometry are checked. Empty table sections and unsupported selector combinations remain explicit unresolved cases.
- Shared formulas are translated from their actual master cell to each follower for calculation and dependency binding. The published workbook retains the original shared-formula `<f>` text and attributes. Only checked cached results are added, updated or removed. Scalar writes into shared formula ranges remain prohibited.
- Named/range/table references feed dependency discovery before execution. A named reference to an output cannot read its historical placeholder. It must use the verified upstream write. Formula receipts retain the actual referenced coordinates and named-definition provenance.

The saved report is independently reopened to check its requested values, formula definitions, styles and unrelated package parts. The original template is untouched.

## Known blank versus unresolved data

An explicit `Blank` value represents an empty worksheet cell already classified as preserved. The committed cell-input policy stores these cells separately from populated static cells. Required outputs, unresolved cells and possible table output bands are excluded. A null value from a verified upstream write is likewise an explicit published blank.

This enables Excel's blank-aware functions and arithmetic without treating missing source evidence as zero. A missing dependency, absent binding, unsupported formula, extraction failure or unclassified empty operand still blocks the calculation.

`IFERROR` and `IFNA` catch typed Excel calculation errors only. They cannot suppress absent evidence, unknown bindings, unsupported syntax or a resource limit. Formula reference binding happens before lazy expression evaluation, so missing evidence in an unchosen arm is not silently discarded.

## Verification

- `engine/tests/test_excel_extended.py` contains hand-checked expected results for every newly added function family, both arithmetic engines, sign/rounding behavior, interest timing, holidays, text formatting, error handling and blank identity.
- `engine/tests/test_excel_references.py` executes actual generated OOXML workbooks containing workbook/local names, table columns and shared formulas, verifies stale named-output dependencies are blocked, verifies numerical results, rejects forged receipts, writes caches, reopens the report and checks preservation of the original definitions.
- Existing expression, calendar, evidence and publication tests are retained. The complete suite and native release checks are recorded separately by the release pipeline.

The two engines share the validated formula grammar and function contracts. They use independent rational representations and arithmetic/rounding; selected reductions, working-day counting, NPV and interest calculations also use different evaluation paths. This is supplemented by fixed expected-answer tests. It is not a formal proof of every Excel semantic rule, nor is agreement with the second engine sufficient evidence of semantic completeness.

## Still outside verified coverage

This release does not implement every Excel function, arbitrary dynamic arrays/spills, all implicit type coercions, formula-valued/relative defined names, all wildcard/approximate lookup modes, whole-column/intersection/union/three-dimensional references, external workbook recalculation, Power Query, pivot refresh, arbitrary chart/control semantics or VBA execution. It does not execute workbook macros. Preserving advanced package bytes does not establish that their behavior was executed or independently verified. Microsoft Excel is not installed in the current validation environment, so no native Office execution is claimed.

### Primary semantic references

- [Microsoft: PMT](https://support.microsoft.com/en-us/excel/functions/pmt-function)
- [Microsoft: NETWORKDAYS.INTL](https://support.microsoft.com/en-us/excel/functions/networkdays-intl-function)
- [Microsoft: IFERROR](https://support.microsoft.com/en-us/excel/functions/iferror-function)
- [Microsoft: COUNTBLANK](https://support.microsoft.com/en-us/excel/functions/countblank-function)
- [Microsoft: structured references](https://support.microsoft.com/en-us/excel/using-structured-references-with-excel-tables)
