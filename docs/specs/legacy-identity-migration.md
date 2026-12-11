# Exact identity and corroborating references

This is the migration decision for the reviewed identity lookup family in the
private reference script. The source hash, seven effective declaration hashes
and 18 executed synthetic observations are in
[legacy-identity-characterization-v1.json](legacy-identity-characterization-v1.json).
The private program, its embedded dependencies and its client data are not
distributed with Get It Taxed.

## Retained behavior

The shared relation engine can bind current source columns to a composite text
identity, normalize only explicitly authorized fields, and reduce corroborating
manufacturer references. Text identifiers retain leading zeros. Pack descriptions
do not become interchangeable merely because they look similar. The source
issuer and branch are checked before grouping; an explicitly cited effective-date
cutoff excludes later references.

A single-value reduction normally requires exact agreement. For a text measure,
the current requirement may explicitly authorize `comparison: case_whitespace`.
That comparison ignores only case and whitespace. It returns an observed source
literal and keeps every supporting row in the receipt. It never uses fuzzy
matching, supplier identity, a language-model guess or a majority vote to settle
contradictory manufacturers.

With `partial_measure_contract: 1` below a final table using
`partial_output_contract: 1`, conflicting manufacturer values leave that cell
unresolved. Independently proved codes, quantities and other item results remain
available. Unknown values cannot establish a filter, order, grouping identity,
join key or a verified downstream calculation. Execution and verification rebuild
the groups and joins through separate paths.

## Explicit migration decisions

| Legacy detail | Current behavior and reason |
| --- | --- |
| Fixed report-title and ERP header aliases | Current template declarations or approved compatible memory bind sources; the private names are not universal rules. |
| Native numeric item codes and textual codes | Native values may be explicitly represented as text; text such as `001` retains its identity and is never silently cast to `1`. |
| Same value with different case or spacing | Allowed only by an explicitly cited text comparison contract. The original source literal and corroborating proofs remain. |
| Conflicting or missing manufacturer | Withhold the disputed output with an explicit reason; keep other proved final cells. |
| Older or undated reference accepted with a warning | A current requirement must define the permitted temporal policy. Missing temporal evidence is not silently treated as a valid historical snapshot. |
| Supplied source is from another company or branch | Exclude it using bound scope evidence even if an index or proposed plan presents it as a candidate. |
| Supplier column used as a possible manufacturer hint | Supplier and manufacturer are distinct identities. No automatic substitution. |

`engine/tests/test_identity_consensus.py` executes the replacement against renamed
synthetic source fields. It checks agreement, conflicting values, leading-zero
identifiers, pack differences, issuer and branch exclusion, future references,
independent verification and tampered receipts. These are finite acceptance cases,
not evidence that arbitrary unreviewed natural-language policies or historical
client reports have been certified.
