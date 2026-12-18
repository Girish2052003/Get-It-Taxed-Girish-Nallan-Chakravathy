# Percentage representation and workbook formats

Current template styles determine how a stored numeric result is displayed.
The engine resolves the actual OOXML number format before model planning and
checks it again when accepting a task, publishing the workbook and independently
reopening the saved report. It never guesses a percentage representation from a
company, worksheet name, column position or the magnitude of the result.

## Explicit numeric representations

Numeric output operations and projection columns can declare `unit: "fraction"`
or `unit: "percent_points"`. A raw fraction of `0.30` in an Excel `0.00%` cell
displays `30.00%`. A percentage-point value of `30` belongs in a non-scaling
format when the requested output is thirty points. Publishing that value in a
percentage-scaling format would display `3000.00%`, so publication rejects it.
There is no automatic conversion or silent division by one hundred.

The audit expression `PERCENT_POINTS(numerator, denominator)` produces explicit
percentage points through exact arithmetic and is not an Excel worksheet
function. Its calculated representation cannot be relabelled as a fraction.
Declared and inferred units must agree. Known units travel through relation
projections, compatible reductions, joins, final output columns and selected
upstream results. The independent verification path reconstructs the units as
well as numeric values, destinations and source lineage. Unknown or conflicting
transformations remain unresolved.

An ordinary ratio can explicitly declare `fraction`. Ratios greater than one
are valid: raw `2` in a percentage format displays `200%`. No maximum such as
one or one hundred is inferred from financial terminology.

## Captured style information

Every inventoried cell includes the raw resolved `number_format`, its
`number_format_id`, `number_format_status`, `number_format_source` and effective
`number_format_style`. The inventory retains the styles-part hash and full style
catalogue. Row and column defaults also remain available for outputs written to
previously absent cells. An explicit cell style overrides a row default, which
overrides a column default. The stored cell format is retained when the OOXML
`applyNumberFormat` named-style update flag is false or absent.

The parser distinguishes an actual `%` scaling operator from a quoted or
backslash-escaped percent character, an underscore spacing instruction, a fill
character and text inside a bracketed format instruction. Numeric format
sections are chosen from the final stored value, including supported exact
numeric conditions and positive, negative and zero sections. Literal semicolons
inside quoted or escaped text do not split sections. OOXML string escapes are
decoded exactly once.

Unknown format IDs, malformed or unsupported section conditions, repeated
percent operators, mixed percentage/comma scaling and unresolved conditional
formatting rules that can override a number format are explicit publication
issues. Preserving their package bytes is not acceptance of their display
semantics. Color-only conditional formatting does not trigger a number-format
issue.

Existing user-authored formulas are preserved. When the exact original formula
receives a verified cache, it retains its established formatting contract; a
receipt records that basis. This exemption does not accept a replacement formula
or an explicitly conflicting percentage-point unit.

## Numeric results and calendar displays

The same publication checks reject a numeric amount if the active section
would render it as a date, clock time or elapsed time. An empty numeric
section that hides the result is also a conflict. The check covers inherited
row and column styles. If the first section causes the workbook reader to
reopen an ordinary number as a date, the result stays unresolved even when
Excel could select a different numeric section. The app preserves the style
and identifies the conflicting cell for review.

An unchanged, independently evaluated outer `DATE`, `EDATE`, `EOMONTH`,
`WORKDAY` or `WORKDAY.INTL` can populate a calendar display with a whole-day
serial. An unchanged `TIME` can populate a clock or elapsed display with a
fraction of a day. An arithmetic expression containing one of these calls
does not establish that unit. Text dates remain text. The regression tests
in `test_temporal_output_formats.py` include all known built-in styles,
conditional numeric sections, preserved formulas and saved-report tampering.

## Verification

`workbooks.number_format_issues(template, writes)` runs alongside numeric
precision checks and identifies the exact affected cell, resolved style,
selected numeric section, declared unit and failure reason. The actual writer
reopens the captured template and repeats the check before saving. The saved
report verifier reads the real stored values and styles and repeats the check
independently of the writer's successful receipt. Successful typed or
percentage-formatted writes carry `number_format_checks` in the verification
receipt.

Generated workbook regressions cover fractions versus points, values above one,
escaped literal percents, conditions, built-in and custom formats, effective row
and column defaults, unknown styles, preserved formulas, conditional format
overrides, independent saved-report rejection and unit tampering across
projection/reduction/dependency outputs. These checks do not claim a complete
Excel rendering engine or acceptance of every future custom format.

Primary format references:

- [Microsoft: NumberingFormat and built-in format identifiers](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.spreadsheet.numberingformat?view=openxml-3.0.1)
- [Microsoft: Custom number-format sections, literals and percentage scaling](https://support.microsoft.com/en-us/excel/review-guidelines-for-customizing-a-number-format)
- [Microsoft Office OOXML implementation: percent numeric values](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/c6046ec6-f96d-4609-98e4-0dd549292955)
- [Microsoft Office OOXML implementation: cell format application flags](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/68362a4b-5589-4504-b566-e8154dce1de3)
