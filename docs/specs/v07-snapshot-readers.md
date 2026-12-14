# Additional source snapshots

Use a standalone export in an authorized source folder. The normal audit and
analytics readers preserve its physical identity, hash and row coordinates.
These formats use reader contract 1 within the existing row store. They add
new format namespaces without changing earlier format interpretations. A
failure in any row or table rolls back the file's entire indexed population.
Keep the original file and export metadata so you can check a disagreement.

| File type | Supported scope |
| --- | --- |
| `.fwf` | UTF-8. First line gives widths such as `#widths=4,7`. The next line gives field names. Every field-name and data line must have exactly the declared width in Unicode code points. Outer spaces are padding. Leading zeroes remain text. |
| `.html`, `.htm` | UTF-8 rectangular tables with one TH row and TD body rows. All DOM text rows count, including CSS-hidden rows. No script execution, style evaluation or remote retrieval. Nested tables, spans and dynamic cells require a flat export. |
| `.xmlrecords` | One root, repeated records, one text child per field. All records must share the same unique field names. Expanded namespace names and element line numbers preserve identity. DTDs, attributes, mixed content and nested fields are rejected. The separate `.xml` reader continues to serve Excel XML. |
| `.db`, `.sqlite`, `.sqlite3` | Export a standalone SQLite database in rollback journal mode with no sidecars. Use regular stored tables. The reader opens the frozen copy read-only, checks integrity and records ordered SELECTs and field types. Views, triggers, virtual tables, generated fields and BLOB values are unsupported. |
| `.parquet` | Flat named scalar columns on platforms with the bundled DuckDB reader. The reader disables automatic extension loading and restricts external file access to the captured snapshot. It checks row offsets and footer counts. Nested, binary, nanosecond and timezone-dependent types need a compatible export. |
| `.erpjson` | A paginated ERP or API export in the local format below. The reader only consumes a local capture. It never authenticates to an external business system. |

For SQLite REAL and Parquet FLOAT or DOUBLE, the original storage is binary.
The reader records that limitation and uses the stored value's round-trip
decimal spelling. Prefer DECIMAL or exact text for amounts. XML and HTML
documents have a 32 MiB parsing limit. SQLite records have a 16 MiB limit.
Fixed-width records and individual paged export lines have a 16,777,216
character limit. Partition larger documents at complete record boundaries and
retain a separate reconciliation of the expected population.

## Page export contract

Write one UTF-8 JSON object per line. The first is a versioned declaration with a
non-secret snapshot identifier, table name, field names, total pages and total
records. Every page repeats the identifier and has a contiguous one-based page
number. The next page number is explicit until the final page, whose next
value is null. Each row has exactly the declared fields. Extra pages, missing
pages, repeated keys, inconsistent snapshot identifiers, nonfinite amounts,
partial rows and mismatched totals invalidate the whole export.

```jsonl
{"version":1,"snapshot":"batch-1","table":"orders","columns":["Code","Amount"],"pages":2,"records":2}
{"snapshot":"batch-1","page":1,"next":2,"rows":[{"Code":"001","Amount":"1.23"}]}
{"snapshot":"batch-1","page":2,"next":null,"rows":[{"Code":"002","Amount":"2.77"}]}
```

The header is a control supplied by the exporter. It cannot establish whether
the exporter omitted transactions upstream. Reconcile against independently
authorized control evidence. Never include API keys, passwords or session
tokens in this file.

The regression suite in `engine/tests/test_source_snapshots.py` reads each
format through the ordinary cache, checks the catalogue, calculates exact sums
and runs independent verification. It also checks malformed and incomplete
inputs. These are synthetic data tests.
