# Dynamic array formulas and spill ranges

The template formula evaluator supports SEQUENCE, FILTER, SORT, SORTBY, UNIQUE, TRANSPOSE, HSTACK, VSTACK, TAKE, DROP, CHOOSECOLS, CHOOSEROWS, TOCOL and TOROW. A reference such as `'Report A'!D1#` or `_xlfn.ANCHORARRAY('Report A'!D1)` binds to the complete current verified output of that formula. Use the anchor form to reference a new, data-dependent rectangle. For direct follower references the planner can also use an existing declared extent or literal SEQUENCE dimensions.

## Verification and publication

The evaluator derives row and column counts from the operands at calculation time. The task returns the top-left value, typed writes for all output cells, the source references and spill evidence. Every write identifies its anchor and range. The independent arithmetic path checks the result, then the final workbook gate recalculates it against the complete proposed writes. These checks share parsing, shape logic and ordering rules.

A spill cannot cross another formula's reservation, a merge, an Excel table, the worksheet boundary, a preserved value or a conflicting output. Such a failure leaves the task unresolved. Resizing a previous declared array clears stale followers owned by the original range. Publication rechecks that every new follower and required clear is present and preserves the original formula text. The workbook verifier checks the saved formula attributes, cell values and caches.

## Limits

Each array may contain at most 100,000 cells. Each formula may generate at most 500,000 intermediate cells and reference at most 100,000 cells. Unsupported cases include volatile array generation, ragged stacking requiring error padding, general array constants, mixed-type implicit coercions and arbitrary legacy array formulas. No Excel process runs. Tests cover generated XLSX templates and OOXML report verification, with a second read using openpyxl. This does not certify the behavior of a specific Excel build.
