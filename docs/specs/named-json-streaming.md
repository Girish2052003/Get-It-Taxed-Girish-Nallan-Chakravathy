# Streaming named JSON exports

A nonempty top-level JSON object whose values are all arrays retains the prior
named-table semantics. Each array is now consumed sequentially instead of
loading every table and row into memory. A bounded-record shape/validation pass
rewinds the captured input before extraction. It prevents malformed later arrays
or duplicate member names from being ignored. Mixed and empty objects retain the
ordinary single-record path; a single exceptionally large record still needs
memory proportional to that record. Table names, late fields, physical item
positions, duplicate records and decimal spellings are preserved. Repeated
transactions are not deduplicated. No customer, filename or model is fixed.

The two-pass approach trades extra decoding and I/O for lower allocation.
Retained parser memory also includes buffering and distinct top-level table
names used to reject duplicate names; it is not independent of table count.
The original array reader also now checks complete scalar tokens at buffer
boundaries before accepting them. No source-cache format or business rule is
changed.

Local bounded validation: the exact reader and three copied adapter functions
were tested in isolation under Python 3.13 (eight tests passed). The adapter
functions are also exercised by tests in the full repository. This is not a
full engine, installed application, actual H1 or financial acceptance receipt.

A generated 5,340,937-byte named JSON file contained 12,001 records in two
tables. Both paths counted 12,001 and summed exactly to 120.20. Python
tracemalloc peak for the previous whole-object decoding path was 14,029,454
bytes (0.109 seconds); the streaming adapter path used 362,168 bytes (0.255
seconds). These are single-run local Python allocation and elapsed-time
observations, not total process RSS, a native-platform benchmark, or a full
financial-audit throughput result. The ordinary object fallback is not covered
by the streaming-memory claim.
