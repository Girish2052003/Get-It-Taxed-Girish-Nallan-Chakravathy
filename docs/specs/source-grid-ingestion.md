# Reading a source report grid

The source index retains the immutable file and its physical worksheet row identities. Native Excel tables use their declared bounds and totals row. Ordinary grids inspect the first 64 nonempty rows for the earliest plausible header. Merged report titles, numeric headings spanning subordinate columns, actual header values, unexpected header errors, and leading rows remain in table metadata. A value beyond the declared headings extends the schema with a stable positional name such as Column H. Earlier records expose null for that absent column. An added column with an error or formula retains its physical cell and unavailable status.

## Record roles

| Recorded role | Source evidence and effect |
| --- | --- |
| detail | A body row remains available to the query. Duplicate transactions retain distinct physical identities. |
| declared_total | A native table explicitly declares its footer as a total. Preserve the row outside the body. |
| repeated_header / repeated_preamble / section / summary | Legacy indexes retain these historical inferred roles and their original commitments. A fresh v14 ordinary-grid index does not establish exclusion from these layout or arithmetic clues. |
| ambiguous_header / ambiguous_section / ambiguous_summary | A row may be an individual entry or a structural row. It remains in the physical body population and in the classified-row evidence. Its unresolved role must be addressed before certifying a calculation. |

`sources.iter_records(inventory, table_id)` returns body rows. `sources.iter_structural_records(inventory, table_id)` additionally exposes each classified row's original values, worksheet row, file hash, role and explanation. Catalog metadata carries structural_counts and ambiguous_structure_count. The two relations intentionally overlap for ambiguous rows; physical row accounting must count those identities once. The initial physical header/preamble remains preserved in metadata. A summary is never used as both a transaction and a control total.

A customer can be named Total, an ordinary record can repeat header text, and a merged text cell can still be a legitimate record. Matching preceding numeric sums, a SUM formula, a report title, or merged formatting does not establish that a body record may be excluded. These ordinary-grid clues therefore create an ambiguous candidate in v14. A merged single-text candidate carries `section_candidate: true`; this is an observation, not permission to supply account or branch context. A current cited task must explicitly resolve the record's role. Native Excel table totals retain their stronger explicit structural declaration.

The relational detail-key contract supports explicit positive inclusion as well as blank-key exclusion. An old exclusion-only rule never automatically gains permission to include an uncertain row. Formula/error keys, partially populated keys and unapproved roles remain unresolved. Source-role inference is still a bounded interpretation of the current workbook; the successful extraction oracle does not certify every header boundary or financial selection.

`index_sources` classifies an Excel owner artifact as non_source only when its filename prefix, extension, fixed-size binary record, ANSI and UTF-16 lengths, padding and decoded identity all agree. It retains the hash and snapshot. An ordinary workbook with the prefix is still indexed and a damaged workbook still yields a processing error.

The index version participates in both the cache filename and inventory identity. Already retained older catalogs can still be read and their previous commitment checked.
