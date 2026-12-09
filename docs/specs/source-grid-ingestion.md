# Reading a source report grid

The source index retains the immutable file and its physical worksheet row identities. Native Excel tables use their declared bounds and totals row. Ordinary grids inspect the first 64 nonempty rows for the earliest plausible header. Merged report titles, numeric headings spanning subordinate columns, actual header values, unexpected header errors, and leading rows remain in table metadata. A value beyond the declared headings extends the schema with a stable positional name such as Column H. Earlier records expose null for that absent column. An added column with an error or formula retains its physical cell and unavailable status.

## Record roles

| Recorded role | Source evidence and effect |
| --- | --- |
| detail | A body row remains available to the query. Duplicate transactions retain distinct physical identities. |
| declared_total | A native table explicitly declares its footer as a total. Preserve the row outside the body. |
| repeated_header / repeated_preamble | An exact source header or preamble recurs in a report layout. Preserve the row outside the body. |
| section | An isolated text heading spans multiple source columns. Subsequent records reference its physical section_row. |
| summary | A total-labelled row has aggregate formulas over earlier source rows in the same column, or its numeric fields agree exactly with preceding body/group sums in a report layout. Preserve the source amount and location outside the body. |
| ambiguous_header / ambiguous_section / ambiguous_summary | A row may be an individual entry or a structural row. It remains in the physical body population and in the classified-row evidence. Its unresolved role must be addressed before certifying a calculation. |

`sources.iter_records(inventory, table_id)` returns body rows. `sources.iter_structural_records(inventory, table_id)` additionally exposes each classified row's original values, worksheet row, file hash, role and explanation. Catalog metadata carries structural_counts and ambiguous_structure_count. Confirmed structural rows exclude the physical header/preamble, which are already preserved in metadata. A summary is never used as both a transaction and a control total. An amount inferred by coincidence in an ordinary CSV cannot establish a total row. Layout inference and matched displayed amounts do not certify every possible export format.

`index_sources` classifies an Excel owner artifact as non_source only when its filename prefix, extension, fixed-size binary record, ANSI and UTF-16 lengths, padding and decoded identity all agree. It retains the hash and snapshot. An ordinary workbook with the prefix is still indexed and a damaged workbook still yields a processing error.

A mixed text-and-number first row is not silently discarded as a header merely because later rows have the same shape. Without an explicit native table declaration or enough header evidence, the source uses generated positional columns and retains the first physical row as `ambiguous_header`. Calculations must resolve that ambiguity before verification. The same protection applies when a singleton title precedes a mixed row containing an identifier and a possible numeric, date or percentage value. Earlier uncertain sections and the mixed candidate are retained with their actual roles unresolved. Extraction revision `v14-prefix-boundary` prevents reuse of earlier catalogs with different row classification.

The index version participates in both the cache filename and inventory identity. Already retained older catalogs can still be read and their previous commitment checked.
