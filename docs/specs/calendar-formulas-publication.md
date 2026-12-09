# Calendar, worksheet calculations and evidence notes

## Calendar

`calendar_math.parse_period(text)` returns `{status,start,end,evidence,reason}`. Status is resolved, ambiguous, invalid or unrecognized. An unresolved range has null boundaries. Start and end are inclusive ISO calendar days. Inputs include English month names/abbreviations, explicit named dates, ISO days/months, and separated numeric dates with a determinable day/month order. One four-digit year may determine an adjacent omitted year. Two explicit four-digit years are preserved and reversed ranges rejected. A two-digit year inherits its century only from a four-digit year in the other endpoint of the same range; adjacent 99-to-00 endpoints can cross that grounded century boundary regardless of their month/day order. For example, `Apr'30 to Sep 2030` resolves within 2030, and `Nov 2099 to Feb'00` ends in 2100. A lone two-digit date or a range containing only two-digit years remains ambiguous, including years below 30. Unrelated numbers in the surrounding prose and the computer's current date supply no century evidence. No fixed century pivot or current audit period is assumed.

`add_months(iso, months, end_of_month=False)` clamps to the destination month's last valid day or selects that day when explicitly requested. `resolve_date_bound(value, scope, *, independent=False)` accepts a literal ISO date or an object such as `{"base":"period_end","months":3,"end_of_month":false}`. The example offset is provided by the caller. The two permitted bases are period_start and period_end. Missing offsets default to zero. Invalid or ungrounded scope values raise ValueError. Verification calculates its destination independently and probes valid days without calendar.monthrange.

## Supported stored formulas

The rational and independent integer-ratio evaluators share grammar, reference extraction, and function contracts. They use independent arithmetic and rounding implementations. Criteria selection is row-wise on the first pass and set intersection on verification. Lookups use the first matching position and independent candidate enumeration. Text transforms and several simple built-ins share implementation. Fixed expected-answer tests and a separate date serial oracle supplement recalculation. Model-authored arithmetic is subject to the separate execution grounding contract.

| Family | Forms |
| --- | --- |
| Arithmetic | Decimal arithmetic, comparisons, powers with bounded integer exponents, ABS, ROUND, SUM, PRODUCT, MIN, MAX, AVERAGE, COUNT, COUNTA |
| Boolean | IF with lazy arms, AND, OR, NOT over explicit Boolean inputs |
| Calendar | DATE, EDATE, EOMONTH, YEAR, MONTH, DAY, DAYS; 1900 and 1904 workbook epochs |
| Text | Concatenation using & or CONCATENATE, LEFT, RIGHT, MID, LOWER, UPPER, TRIM, LEN, EXACT |
| Criteria | SUMIF, SUMIFS, COUNTIF, COUNTIFS; same-shaped finite ranges and scalar criteria; leading and trailing asterisk text matches |
| Lookups | INDEX, MATCH with exact mode 0, VLOOKUP/HLOOKUP with FALSE or 0, XLOOKUP exact mode with optional missing result |

Inputs are verified writes or explicit static cells. A missing required operand blocks a result even when located on an unselected IF arm. Numeric-looking text identifiers retain their type. Dates in stored formula results are numeric serials, displayed with the original cell style. The 1900 calendar's fictitious leap day, localized date text, fractional time serials, general dynamic arrays, implicit mixed-type coercions, unsupported wildcards, approximate lookups, and external workbook links do not receive certified caches. Each stored formula reads at most 100,000 referenced cells. Unsupported existing formulas can be retained without their historical caches.

## Workbook API

`write_report(template_path, output_path, writes, annotations=None)` accepts annotations of the form `{sheet,cell,text,hyperlink?}`. A note may accompany a value/cache write to the same cell. The writer patches the worksheet, its affected relationships, comments, VML and required content types. Existing comments retain the original author and text. Checked notes append literal text, including leading equals signs. Existing template styles and unrelated package parts remain intact. Each clear is an explicit value write with null or a formula write without a cache.

A populated cell can link directly to an HTTP(S) URL, a local data-source file URI, or a relative report-side evidence document. Existing worksheet links stay intact; the additional URI goes in the note and its VML shape, and a collision appears in the writer warnings. For an empty cell or missing formula cache, the note carries the URI to prevent spreadsheet readers from filling the blank value with link text. Excel viewer support for clickable VML notes varies. The external evidence index remains the navigable fallback. The writer never fetches a link.

`inspect_template` includes sheet.instructions records with kind, part and text, plus cell/range when anchored. Classical comments, ordinary text boxes, validation prompts and errors, headers/footers and hyperlink tooltips are extracted. Ordinary literal dropdown validation continues to run even when a prompt is present. Nonliteral validation rules, drawings with unhandled objects, charts, threaded comments and unanchored instruction text have explicit unresolved metadata. Anchored instructions can be cited exactly like worksheet text.
