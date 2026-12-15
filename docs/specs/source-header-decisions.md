# Explicit source heading decisions

## Physical population

The v18 ordinary-grid reader retains every inferred heading and preceding
populated preamble row in the record population. A text row followed by numbers
is still only a heading candidate. A single text row can be the sole record in a
headerless source. Neither layout proves that the row should be omitted.

Observed captions may remain descriptive column aliases, with their original
physical column positions. They do not authorize a financial exclusion.
`metadata.header_row` is `null` for ordinary grids;
`metadata.header_candidate` and `metadata.preamble` retain the actual source
cells. Candidate rows carry `ambiguous_header` or `ambiguous_section` roles.
Numeric/formula grids that already retained all their rows keep that property.
Source-native Excel Table declarations remain a separate layout contract.

## Declarative interpretation

A source or family relation leaf can provide a `header` decision:

```json
{
  "type": "source",
  "table_id": "current-catalog-table-identity",
  "header": {
    "mode": "header",
    "row": 2,
    "cells": [
      {"column": 1, "value": "Reference"},
      {"column": 2, "value": "Amount"}
    ],
    "preamble": [
      {
        "mode": "header",
        "row": 1,
        "cells": [{"column": 1, "value": "Current entries"}]
      }
    ],
    "requirement": {
      "sheet": "Instructions",
      "cell": "A1",
      "text": "Row 1 is the report title. Row 2 contains Reference and Amount headings. Count the body records."
    }
  }
}
```

`row` binds the captured initial candidate's actual positive physical row.
`cells` lists every occupied physical column in strictly increasing order,
including columns not used by the logical query mapping. Values must match the
captured literals exactly, including their scalar type and whitespace. Missing,
additional or changed cells reject the decision. An unavailable caption cannot
establish an exact literal layout. No filename or business vocabulary determines
the decision.

The required `mode` has two alternatives:

- `header` excludes only that exact bound row.
- `record` admits only that exact bound candidate as a record.

Each optional `preamble` entry has its own explicit mode and complete cell
bindings. Its row must be a captured preceding candidate. There is no implicit
exclusion of a prefix. A title followed by headerless data can therefore exclude
the exactly bound title while admitting the candidate as a record.

The citation must identify an original static template cell or worksheet
instruction and must be attached to the current task. A plain instruction such
as “Count every record, including the first physical row; there is no header
row” can support `mode:"record"` without requiring the user to invent names for
physical columns. The generated plan binds the actual source cells.

Citation identity and exact cell comparison establish provenance. They do not
prove that a natural-language instruction entails the chosen mode. The normal
planning/review contract must assess that interpretation; imported authored
plans remain authored interpretations. No model or deterministic checker may
treat a matching citation alone as complete semantic acceptance.

One family decision can apply to members with the same current physical layout.
Every member is checked separately. A different row, caption or populated cell
stops that declaration; family membership is not permission to assume matching
layout. There is no fixed source filename in the contract.

A family with explicitly different physical arrangements can instead use the
closed alternative `{layouts:[...], requirement:...}`. Each entry has the same
`mode`, `row`, `cells` and optional `preamble` fields as a single layout, without
a nested requirement. The one current citation applies to all listed layouts.
Each member must match **exactly one** complete layout, including all bound
preamble cells. Zero matches, competing matches, duplicate declarations and
malformed cells remain unresolved. The declaration is limited to 64 layouts as
a contract resource bound; excess alternatives are rejected, never truncated.
This permits a schema family whose columns are reordered to reconcile without
one decision per source filename. The selected complete layout's fingerprint is
retained in each physical-row decision and independently reconstructed.

## Classification, scope and verification

The source-header decision runs before physical detail-key classification,
section-context derivation and scope discovery. It does not change the existing
`detail_key` rules: an explicitly included ambiguous role needs all cited
physical identifiers, and a detail-key exclusion still needs all such identifiers
to be absent. An exact header declaration is separately represented evidence,
not an exception to that blank-identifier rule.

Unlisted preamble and later repeated heading text retain their own ambiguity.
A declaration for the first row cannot remove a later record whose values happen
to repeat the captions. A grounded detail-key inclusion can admit that later
record. Unsupported or unresolved structural interpretations remain unresolved;
the initial-row contract is not a universal detector of every repeated heading.

Receipts include all physical rows in `row_count`, exact admitted/excluded
`header_decisions`, their source cells and requirement fingerprint. Header
exclusions appear separately under `excluded_rows.source_header`; detail-key
exclusions keep their existing category. Execution compares complete ordered
physical rows. Independent verification reconstructs exact typed column maps,
repeats classification and checks the resulting receipt and selected population.
Known table-wide scope exclusions still validate any supplied header decision
without double-counting rows under multiple exclusion categories.

## Retained inventories

An earlier ordinary-grid descriptor with a non-native `header_row` and captured
`header_values` proves that its inferred header was absent from the record body.
The current financial admission gate rejects that omission using bounded catalog
metadata before scheduler ownership or task claims. Authenticated Application
resume also checks current-reader compatibility before financial dispatch and
publication. The user must start a fresh audit from the current original sources;
there is no silent reindex, migration, counter reset or budget refund.

Historical source rows, reports and ledgers remain readable. Native declared
Tables, intrinsically named-record formats and older grids that already retained
their candidate rows are not rejected merely because of a version label.

## Acceptance boundary

The regression uses actual Application execution, spawned deterministic workers,
independent verification and saved workbooks with explicitly authored synthetic
plans. Three unchanged headerless instructions now yield counts **2, 2 and 1**
for the all-text, numeric-following and single-record cases. Genuine headings,
exact preamble decisions, family populations, section context and scope discovery
have separate controls. These tests do not establish live AI interpretation,
actual H1 acceptance or universal spreadsheet compatibility.

## One-audit confirmation in Windows 0.8.1

For a new local or hybrid audit, an explicit **Row 1 has column names** choice supplies a run-scoped layout declaration. The optional boolean input is named `first_row_headings`. Unchecked is the default. It is unavailable for imported plans, AI-led planning, model acceptance and correction requests. The heading declaration is retained with the input commitment, task checkpoints, revision identity and exported manifest. A change requires a new audit.

This declaration is limited to plain tabular sources with a single complete row-one candidate, distinct literal captions matching every physical column in order, a body, no preamble, no generated labels and no competing ambiguous rows. Each task keeps its original operation reference. Independent execution still rechecks the exact cells and positions. Explicit template instructions and detail rules take priority. A native table keeps its own declared layout. Repeated headings, uncertain totals and unresolved calculations still require review.
