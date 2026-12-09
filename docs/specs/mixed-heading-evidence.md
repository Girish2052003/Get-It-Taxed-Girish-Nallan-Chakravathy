# Preserve mixed heading candidates as source evidence

This document records the earlier mixed-heading correction. The v18
[explicit source-header contract](source-header-decisions.md) now also retains
all undeclared textual candidates, including text followed by numeric rows and
single-record sources. Its exact physical decisions supersede the earlier
ordinary textual-header exception described below.

The ordinary source grid formerly interpreted the first mixed numeric/text row
as headings, including headerless transactions. A title followed by such a row
could also be treated as a singleton heading. The new reader retains the original
population, uses physical column names and records the mixed candidate (and any
preceding uncertain section) with an explicit ambiguous structural role.

Numeric headings can be genuine; the correction does not claim that every
mixed row is a transaction. The existing relation checks still prevent
unresolved ambiguous populations from producing verified totals. A grounded
resolution path for an ambiguous row with a populated detail identifier
remains necessary; neither the reader nor an agent may silently count or
exclude that row. This is a loss-prevention improvement, not complete header
inference for every possible export. Declared native Excel tables and the
ordinary textual and hierarchical heading paths remain unchanged in the
targeted cases.

The original branch used extraction revision v13-mixed-heading. Integrated
source scans now use the distinct combined revision `v17`, including unavailable
first-row evidence, retained-header compatibility, and inferred population
preservation. A cached catalog
that silently consumed a candidate row cannot supply current verified results;
its original historical evidence remains readable through its recorded version.

Local targeted regression: the unmodified source_grid.py was verified against
its Git blob at 0215a80fe3c4bb006981d62ebba9b50d231f87d2. Three new cases
failed, and all six direct grid tests passed after correction using the exact
grid module and unchanged coordinate/range helpers in an isolated Python
environment. The additional real CSV/XLSX catalog regression is included for
full repository CI and was not executed in that isolated environment. No claim
of financial acceptance, universal heading identification or full native
deployment is made.
