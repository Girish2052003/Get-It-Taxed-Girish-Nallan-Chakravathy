# Source evidence changes after 0.3.0

## Formula-backed report footers

An actual source review found footer rows whose aggregate formulas covered the
entire preceding report body but which also contained export metadata or a
qualified total caption. They had been classified as ordinary detail rows.
Some numeric footer fields did not reconcile to the corresponding detail fields,
so silently removing them would also be unsafe.

The grid reader now recognizes a structural candidate only when the row has
whole-word total wording and every unavailable formula is a checked same-column
SUM covering the entire preceding body exactly once. It marks this mixed row
`ambiguous_summary`, preserves every value and formula coordinate, and requires
the existing grounded structural-classification contract before exclusion.
No company, source filename, period, column name or position is built into this
decision. A total-like product/transaction label alone, a partial sum range or
an unrelated literal calculation cannot remove or reclassify a detail row.

The source index version changes so new scans do not reuse old row classifications.
Previously captured runs retain their original evidence and classifications.
This correction prevents silent interpretation of these footer candidates as
ordinary transactions; it does not claim that their financial meaning has been
universally established.

## Read-only Excel 97-2003 source workbooks

The BIFF8 `.xls` reader uses pinned `xlrd==2.0.2` to decode typed constants and
the workbook container. A separate bounded scan of the actual worksheet BIFF
records identifies every formula coordinate before values enter the catalog.
Numeric, string and Boolean formula caches are all unavailable evidence; a
successful file parse does not turn a stored calculation into a fresh result.

The reader preserves strings (including leading zeros), numeric constants,
Boolean values, dates and date-system identity, hidden worksheets, sparse row
and column coordinates, and horizontal merged preambles. Known stored errors
remain processing-failure fields. Repeated cell records, inconsistent multi-cell
record geometry, truncated records and missing worksheet EOFs fail the source.
A duplicate constant cannot disguise an earlier formula at the same coordinate.

BIFF numeric constants are IEEE-754 binary64 values. The reader records this
storage fact and uses their shortest round-trip decimal spelling for subsequent
exact arithmetic; it cannot recover a decimal precision that the file never
stored. The fictitious 1900-02-29 date cannot establish a real source date.

Only BIFF8 is admitted. Password-protected binary workbooks require a separately
decrypted input. The reader does not execute VBA, charts, external links,
embedded objects or workbook calculations. It reads source evidence; it does
not implement a binary `.xls` report-template writer.

## Executable evidence

`test_source_grid_roles.py` retains the earlier structural tests and adds actual
generated OOXML regressions for metadata-bearing footers, unreconciled numeric
footer values and legitimate total-named detail transactions.

`test_source_xls.py` generates genuine BIFF8 streams and CFB containers through
`xls_fixture.py`. Tests check independently known constants/dates, multiple
worksheets, stale caches of different types, physical coordinates, stored errors,
duplicate cell rejection, truncated input and encrypted-workbook rejection.
No private workbook bytes are part of the repository fixtures.

These are supported-source and accountability improvements. They do not prove
full professional acceptance of the actual master or compatibility with every
future spreadsheet format or workbook feature.

## Primary implementation references

- [xlrd scope and formula-cache behavior](https://xlrd.readthedocs.io/en/stable/)
- [xlrd worksheet BIFF handling](https://github.com/python-excel/xlrd/blob/2.0.2/xlrd/sheet.py)
- [xlrd workbook stream handling](https://github.com/python-excel/xlrd/blob/2.0.2/xlrd/book.py)
