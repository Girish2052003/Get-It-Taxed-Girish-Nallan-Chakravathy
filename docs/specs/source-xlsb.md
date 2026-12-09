# Read-only XLSB source evidence (X02)

This contribution adds ordinary-grid Microsoft Excel Binary Workbook (.xlsb)
source ingestion to the existing recursive source catalogue. It does not replace
the planning engine, change financial business rules, or add an XLSB output
writer. No new runtime dependency is introduced.

## Supported scope

- OPC workbook, worksheet and shared-string relationships; multiple ordinary
  worksheets, original sheet names and visibility, physical sparse row/column
  coordinates, and horizontal merged headers.
- Stored numeric (including RK), Boolean, text, shared and rich-text values;
  supported built-in/custom calendar date formats and 1900/1904 date systems.
  Known elapsed-time formats yield ISO duration text at millisecond precision,
  retaining the original serial days and number format in cell evidence.
  Binary numeric values are represented as their shortest round-trip decimal
  strings, not falsely claimed to preserve the original typed decimal.
- All four ordinary formula-result record types are **unavailable evidence**:
  their cached results are never admitted as current constants. Error cells
  retain a distinct processing-failure explanation.
- Existing row/column interpretation, provenance, source fingerprints, duplicate
  source identities, cache reuse, and transactional source publication.

The parser checks record lengths, relationship targets, worksheet populations,
record boundaries, string indices, and physical coordinates. It does not
execute formulas, macros, links or workbook code. It refuses to certify a
partial worksheet when it encounters unsupported data-bearing structures.
Malformed records are processing failures, not missing information.

## Limits

Encrypted/compound packages, named tables, pivot/query tables, non-worksheet
sheet types, formula-dependent auxiliary records, unknown data records,
phonetic rich strings, ambiguous/unsupported date formats,
and Excel's fictitious 1900-02-29 are not certified by this reader. The bounded
record/XML limit is a resource-safety guard. This is not complete Excel/VBA
compatibility or proof that every intended financial requirement has been met.

## Evidence

Fourteen local generated-binary unit tests passed, including sparse coordinates,
signed/scaled RK values, Unicode, date epochs, formula caches, error values,
duplicate records and malformed/unsupported packages.

An independent generated fixture contains a deliberately stale numeric formula
cache (777) for a constant formula whose correct result is 1. The separately
installed pyxlsb reader exposed the cached 777; headless LibreOffice conversion
recalculated it to 1. This reader instead marks that cell unavailable and
preserves the independent ordinary values. No customer files were used in
these tests. The catalogue integration regressions additionally exercise
physical duplicate identities, warm cache reuse and atomic rejection of a
malformed later worksheet; both passed in Linux CI at commit 4ffed14 (run 48313864406, engine job
148337908557). That earlier engine suite ran 773 tests, with 761 passing and 12
explicit skips. Its native Windows results remain a separate gate.

## Format reference

Microsoft's public [MS-XLSB specification](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xlsb/)
defines the binary record headers, cell, row, formula and workbook/style
records used here.

This closes a bounded portion of source-format coverage (X02), not the
remaining end-to-end live financial, platform or large-scale audit acceptance
requirements.

## External interoperability correction

An independently retrieved public Calamine test workbook `tests/date_rk_int.xlsb`
(commit `89850f232f0128fb886dc82201f9bb2c7c53dfbf`, Git blob
`70c4b51d27219e1b50fc2e021dcd7ff6969faaf6`) reproduced rejection of an ordinary
binary workbook whose content type is declared through the OPC extension default.
Its real worksheet also uses alternate-content wrappers around BrtRwDescent and
stores an elapsed-time value longer than 24 hours. The old reader rejected these
valid forms. The revised reader resolves default/override content types,
rejects ambiguous duplicates, admits only a validated row-descent alternative,
and preserves raw temporal serials separately from normalized date/duration text.
Unknown data-bearing alternatives still fail rather than losing records.

The external workbook is not redistributed here. A local independently converted
LibreOffice 25.2.3.2 XLSX and the revised reader agreed on all six stored cells:
two dates, three ordinary integers and a duration of 918610 seconds. Three new
generated-record regressions reproduce the corrected forms and malformed/hidden
cell alternatives without an external runtime dependency. See
[interoperability receipt](../validation/xlsb-interoperability.json).
