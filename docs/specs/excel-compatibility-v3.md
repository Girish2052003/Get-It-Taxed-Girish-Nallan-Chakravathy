# Excel calculation and reference support

This document records executable coverage. It does not claim complete Microsoft Excel or VBA compatibility. The original ambition remains broader than this release.

## Calculation coverage

The engine recognizes **102 named Excel functions**, up from **38** in 0.2.0. Recognition means the bounded forms below execute in the deterministic engine; it does not mean every optional argument, coercion or array form of those functions is implemented. Financial operands remain exact rational values until an explicitly requested decimal rounding operation. The separately defined audit-expression primitive `PERCENT_POINTS(numerator,denominator)` is not an Excel function and does not increase that compatibility count; its percentage grounding and units are specified in [relational-api.md](relational-api.md).

| Area | Newly implemented functions or operators |
| --- | --- |
| Rounding and integer arithmetic | `ROUNDUP`, `ROUNDDOWN`, `TRUNC`, `INT`, `MOD`, `QUOTIENT`, `SIGN`, `MROUND`, `CEILING.MATH`, `FLOOR.MATH`, `POWER`, Excel postfix `%` |
| Statistical reductions | `SUMPRODUCT`, `SUMSQ`, `MEDIAN`, `LARGE`, `SMALL`, `RANK.EQ`, `ROWS`, `COLUMNS`, `AVERAGEIF`, `AVERAGEIFS`, `MINIFS`, `MAXIFS`, `COUNTBLANK` |
| Loans, present values and depreciation | `PMT`, `PV`, `FV`, `NPV`, `IPMT`, `PPMT`, `SLN`, `SYD` |
| Working days and calendar | `NETWORKDAYS`, `NETWORKDAYS.INTL`, `WORKDAY`, `WORKDAY.INTL`, `WEEKDAY`, `ISOWEEKNUM` |
| Text transformation and formatting | `SUBSTITUTE`, `REPLACE`, `FIND`, `SEARCH`, `REPT`, `CONCAT`, `TEXTJOIN`, `NUMBERVALUE`, `VALUE`, `TEXT`, `CLEAN`, `PROPER` |
| Types and lazy decisions | `ISNUMBER`, `ISTEXT`, `ISLOGICAL`, `ISBLANK`, `N`, `T`, `IFERROR`, `IFNA`, `ISERROR`, `ISNA`, `IFS`, `SWITCH`, `CHOOSE`, `NA` |

Existing arithmetic, exact lookups, boolean, conditional, text, calendar and criteria functions remain available. `_xlfn.` prefixes are accepted for recognized functions.

### Expanded text criteria and lookup forms after 0.3.0

Text criteria now support an asterisk at any position, a question mark for one
character, and tilde-escaped literal characters. A final unpaired tilde is
literal. Brackets and regular-expression punctuation remain ordinary text;
the supplied criterion is never executed as a regular expression. The existing
case-insensitive text policy remains locale-independent.

`COUNTIF`, `COUNTIFS`, `SUMIF`, `SUMIFS`, `AVERAGEIF`, `AVERAGEIFS`, `MINIFS` and
`MAXIFS` accept these patterns in equality and inequality criteria. Numeric and
Boolean values are not implicitly converted to text for a wildcard match.
Mixed-type inequality criteria remain explicitly unsupported rather than being
silently assigned an unverified coercion rule. Missing evidence remains an error;
only an explicitly classified blank receives known-blank behavior.

`MATCH` with mode 0 and `VLOOKUP`/`HLOOKUP` with explicit FALSE or 0 accept text
wildcards. `XLOOKUP` continues to treat `*` and `?` literally in its default
exact mode. Its explicit match mode 2 enables wildcards; mode 0 remains exact.
Wildcard mode requires a text lookup key.
Forward and reverse linear search modes 1 and -1 select the first or last
matching physical position respectively. Approximate matching and binary-search
modes are still unsupported. Optional arguments must be supplied explicitly;
empty argument placeholders are not added by this change.

The shared wildcard translation also serves `SEARCH`, retaining its unanchored
search behavior. It uses atomic intervening-star groups rather than exponential
regex backtracking. Pattern length respects Excel's 32,767 UTF-16 code-unit cell
text limit. These changes extend supported forms of the existing functions;
they do not increase the count of recognized function names.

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
- `engine/tests/test_formula_wildcards.py` checks fixed financial answers for all eight conditional aggregate functions, escaped punctuation, first/last lookup identity, literal default XLOOKUP behavior, mixed-type boundaries and non-exponential wildcard matching. The optional native oracle creates a fresh macro-free workbook from constant synthetic fixtures and compares its recalculated values with the fixed expectations and both deterministic evaluators. Set `GETITTAXED_NATIVE_CALC_ORACLE` to an installed `soffice` executable to run that gate; an absent native executable is an explicit skip, not native acceptance.
- Existing expression, calendar, evidence and publication tests are retained. The complete suite and native release checks are recorded separately by the release pipeline.

The two engines share the validated formula grammar and function contracts. They use independent rational representations and arithmetic/rounding; selected reductions, working-day counting, NPV and interest calculations also use different evaluation paths. This is supplemented by fixed expected-answer tests. It is not a formal proof of every Excel semantic rule, nor is agreement with the second engine sufficient evidence of semantic completeness.

## Still outside verified coverage

This implementation does not implement every Excel function, arbitrary dynamic arrays/spills, all implicit type coercions, formula-valued/relative defined names, approximate or binary-search lookup modes, whole-column/intersection/union/three-dimensional references, external workbook recalculation, Power Query, pivot refresh, arbitrary chart/control semantics or VBA execution. It does not execute workbook macros. Preserving advanced package bytes does not establish that their behavior was executed or independently verified. The optional generated-workbook LibreOffice test is an independent development oracle, not a native calculation backend in the application or a claim of native Microsoft Excel execution.

### Native calculation is a separate capability

A future native calculation backend must receive a newly generated calculation
workbook containing only validated pure formulas and current bound cells. It
must not open arbitrary original templates with executable objects, macros or
external data connections. Its own process/profile, deadlines, cancellation,
engine identity and input/output commitments must be recorded. Only authorized
results may pass through the existing guarded publisher; a round-tripped native
workbook cannot silently replace the original report.

Microsoft documents that programmatic opening enables macros by default and
that `AutomationSecurity=ForceDisable` does not disable Excel 4.0 macros.
LibreOffice separately exposes `MacroExecMode.NEVER_EXECUTE`,
`UpdateDocMode.NO_UPDATE` and `XCalculatable.calculateAll()`. These are useful
controls, not proof of universal isolation or financial correctness. A native
result still requires an appropriate independent verification method before it
can become a verified financial result. Excel and LibreOffice can also differ
in coercion semantics, so agreement is required only within a documented common
contract; native output does not override the intended Excel semantics.

### Primary semantic references

- [Microsoft: PMT](https://support.microsoft.com/en-us/excel/functions/pmt-function)
- [Microsoft: NETWORKDAYS.INTL](https://support.microsoft.com/en-us/excel/functions/networkdays-intl-function)
- [Microsoft: IFERROR](https://support.microsoft.com/en-us/excel/functions/iferror-function)
- [Microsoft: COUNTBLANK](https://support.microsoft.com/en-us/excel/functions/countblank-function)
- [Microsoft: structured references](https://support.microsoft.com/en-us/excel/using-structured-references-with-excel-tables)
- [Microsoft: COUNTIF text wildcards](https://support.microsoft.com/en-us/excel/get-started/use-the-countif-function-in-microsoft-excel)
- [Microsoft: wildcard characters](https://support.microsoft.com/en-us/excel/using-wildcard-characters-in-searches)
- [Microsoft: XLOOKUP matching and search modes](https://support.microsoft.com/en-us/excel/functions/xlookup-function)
- [Microsoft: automation security and the Excel 4.0 macro boundary](https://learn.microsoft.com/en-us/office/vba/api/excel.application.automationsecurity)
- [Microsoft: programmatic workbook opening](https://learn.microsoft.com/en-us/office/vba/api/excel.workbooks.open)
- [LibreOffice: macro execution modes](https://api.libreoffice.org/docs/idl/ref/namespacecom_1_1sun_1_1star_1_1document_1_1MacroExecMode.html)
- [LibreOffice: document update modes](https://api.libreoffice.org/docs/idl/ref/namespacecom_1_1sun_1_1star_1_1document_1_1UpdateDocMode.html)
- [LibreOffice: fresh recalculation](https://api.libreoffice.org/docs/idl/ref/interfacecom_1_1sun_1_1star_1_1sheet_1_1XCalculatable.html)
