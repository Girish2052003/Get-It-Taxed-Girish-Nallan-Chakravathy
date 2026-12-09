# Source storage and distinct-workbook measurement

## Why the storage changed

The earlier million-file benchmark used 16 distinct content groups. It exercised
physical-file discovery and cache reuse, but it did not measure extraction of a
million different Excel workbooks. A new measurement of 1,000 genuinely distinct
XLSX files exposed a separate database allocation for every distinct content
hash: the retained cache occupied 802,816,000 allocated bytes for only 2,000 detail
records. The original source files occupied 4,096,000 allocated bytes.

New source scans use the Python runtime's SQLite library and combine distinct
sources into bounded row-store batches. This removes that per-source database
allocation without combining financial populations or changing decimal values.
The previous DuckDB reader remains available for existing captured audits on
platforms that include its native dependency.

## Identity, exact values and source isolation

`source_store.py` implements `sqlite-shard-v1`. Each completed shard has four
tables: source members, table descriptions, detail records and structural rows.
Each member key is derived from the exact source SHA-256, actual source extension
and extraction version. Catalog and record reads bind both the member key and
the source's table ordinal. JSON payloads retain decimal spellings and string
identifiers; SQLite does not calculate financial amounts.

A source-table ID still includes its physical relative path, source hash and
table ordinal. Consequently, equal-content files can share stored extraction
bytes while retaining separate physical record populations, evidence paths and
table IDs. Sharing storage never authorizes transaction deduplication.

New table descriptors contain `index_backend`, `index_member` and `index_version`
in addition to `data_path`, `index_sha256` and `table_no`. Catalog verification
checks the exact source namespace, complete table membership, descriptor equality
and retained file hashes. Query verification also checks actual row counts and
unique physical coordinates. Caches of checked tables include the namespace;
the same shard and table ordinal can belong to many distinct sources.

Index version `v12` covers both the new storage contract and the contemporary
source-reader corrections. Source, template and settings editing remain allowed.
An edited source is extracted under its new hash, while the recorded data for an
earlier audit continues to refer to its captured bytes. There are no filesystem
immutable flags, release locks or new restrictions on user changes.

## Publication, interruption and concurrency

A writer stages each batch in its own temporary directory. A database savepoint
isolates each source's extraction; a partial source is rolled back without
removing successfully extracted members. Completed batches are closed, hashed
and renamed before the mutable lookup cache is updated transactionally. An
inventory is returned only after all referenced batches have been published.

The defaults of 256 source members or 100,000 rows per batch are storage batching
thresholds, not limits on a source, company, annexure or audit. A single source
can exceed the row threshold and completes its member before the next batch.
The writer accepts different batch thresholds without changing business logic.

A failed extraction produces a distinct source error. A failed batch publication
prevents a complete inventory from being returned. If publication succeeds but
lookup registration fails, the unused shard is not silently accepted as a cache
hit. A later scan can recover by extracting the source again. Concurrent scans
use independent staging directories and short lookup transactions. Hash and
namespace checks remain mandatory when using a completed shard.

Tests cover extraction interruption, failed file publication, failed lookup
registration, concurrent scans, edited sources and namespace/backend/ordinal
tampering. These are executable interruption and recovery checks; they do not
claim to simulate every storage controller or sudden power-loss condition.

## Historical audit compatibility

Legacy descriptors without the new backend and namespace fields are read through
DuckDB in read-only mode. The database header must identify a real legacy file;
removing namespace fields from a new SQLite descriptor cannot downgrade it into
the old reader. A missing legacy dependency produces an explicit error when
that historical audit is accessed. New indexing, querying and application health
checks do not require DuckDB to import successfully.

The original six-platform package dependency sets retain the legacy reader.
The new Windows x86 build omits only that legacy dependency, because its vendor
does not provide the required 32-bit wheel. New SQLite audits remain available;
opening a captured DuckDB-backed audit still requires a package with that reader.
Removing this dependency from new indexing is not evidence that a new processor
architecture has passed installation, GUI, credentials, inference or update
acceptance. See [Windows x86 deployment](windows-x86-deployment.md).

## The independent unique-workbook benchmark

`scripts/benchmark_unique_workbooks.py` creates real OOXML workbooks whose
transaction identifiers and amounts differ in every file. Its generator is
deterministic. A separate standard-library ZIP/XML reader checks every original
transaction against every indexed transaction, together with a closed-form
decimal total and the complete source catalog. Generator validity is also
checked with openpyxl in the test suite.

Cold extraction requires an empty cache. Warm indexing requires a populated
cache. The receipt reports both phases, real distinct source hashes, actual
row-store counts, logical and filesystem-allocated bytes, index wall/CPU time,
catalog-verification time, accounting time, peak process RSS where observable,
and measured hardware details. A small real pilot estimates storage before the
requested workload. An insufficient-volume result stops execution; an estimate
alone is never recorded as a successful requested benchmark.

For example, on a machine with the development dependencies installed:

```bash
python scripts/benchmark_unique_workbooks.py \
  --workspace /path/with-space/unique-xlsx-run \
  --report /path/with-space/unique-xlsx-result.json \
  --files 10000 --rows-per-file 2 --phases both
```

The paths identify a dedicated benchmark directory and its receipt. To inspect
the storage estimate for a larger workload first, add `--preflight-only`. Set
`--pilot-files` and `--reserve-bytes` for the intended machine. Reusing an existing
generated corpus requires `--reuse`; a partial or unowned directory is rejected.
These are developer acceptance tools, not steps Anna must perform to run an audit.

## Measured result on 9 December 2026

The before/after runs used 1,000 byte-identical originals with 1,000 distinct
content hashes and two detail rows each. Both phases independently reconciled
all 2,000 records to exactly `20010.00`, with no extraction errors.

| Actual measurement | Previous per-source DuckDB | SQLite batches |
|---|---:|---:|
| Cold indexing | 38.739386 s | 1.191010 s |
| Warm indexing | 10.304357 s | 0.351287 s |
| Cold catalog verification | 8.856043 s | 0.287786 s |
| Cold independent accounting | 9.016665 s | 0.389678 s |
| Retained cache, logical bytes | 800,175,267 | 3,351,715 |
| Retained cache, allocated bytes | 802,816,000 | 6,008,832 |
| Row-store files | 1,000 | 4 |
| Cold peak process RSS | 135,581,696 bytes | 45,105,152 bytes |

On this measured workload, cold indexing was 32.53 times faster and allocated
cache storage fell by 99.25%. Both runs executed on the same Linux x64 host with
nine available CPU cores and approximately 10.45 GB physical RAM. Root-volume
page caches were not forcibly dropped: "cold" means an empty application cache,
not an uncached operating-system or storage controller.

The source original footprint was 1,455,267 logical bytes / 4,096,000 allocated
bytes in each run, separate from the retained cache figures. The comparison
receipt is [unique-workbooks-1000-comparison.json](../validation/unique-workbooks-1000-comparison.json).

The subsequent 10,000-workbook run used 10,000 distinct source hashes and checked
all 20,000 transaction records against an independently computed exact total of
`2000100.00`. Both application-cache phases passed with zero extraction errors:

| Actual 10,000-workbook measurement | Cold application cache | Warm application cache |
|---|---:|---:|
| Index wall time | 12.252217 s | 4.221425 s |
| Index CPU time | 11.306062 s | 4.187498 s |
| Catalog verification | 3.397946 s | 2.802525 s |
| Independent transaction accounting | 4.834735 s | 4.453516 s |
| Peak process RSS | 72,306,688 bytes | 90,329,088 bytes |

The retained cache occupied 33,341,691 logical bytes / 59,899,904 allocated bytes,
including 40 row-store shards and retained source snapshots. The original source
folder occupied 14,565,627 logical bytes / 40,960,000 allocated bytes. A 32-file
pilot verified accounting and storage headroom before the requested run. The
same host had nine available CPU cores; no inference server was running during
this coordinated measurement. The full receipt, including the pilot, observed
hardware and unknown GPU telemetry, is
[unique-workbooks-10000.json](../validation/unique-workbooks-10000.json).

These tiny but genuinely distinct workbooks exercise extraction, record identity,
cache storage and arithmetic reconciliation. They do not measure million-workbook
execution, AI planning, large task graphs, report publication, Anna's hardware,
or GPU inference. Larger mixed-layout and real-audit acceptance remains separate.
