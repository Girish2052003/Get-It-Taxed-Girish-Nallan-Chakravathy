# Prior application products in source selections

GIT-068 applies when a prior audit delivery or row cache sits beside new source records. During directory or archive discovery, `sources.index_sources` classifies individual retained files. A recognized artifact keeps its original source path, snapshot hash, `generated_artifact` role and `identified_by_sha256` reference. Its default disposition is `non_source` with no table IDs. A conflicting committed hash produces an `ambiguous` error and no tables. Neither disposition deletes or edits the original.

## How identity is established

- A prior audit manifest must carry a run identifier, source and template commitments, branch details and an independent saved-workbook receipt. The receipt must agree with the reported path, template, output counts, and preservation of original workbook parts. A branch's workbook and accountability ledger are checked against the declared SHA-256 values. Candidate names from the receipt are compared only to local sibling names. The scanner never opens a path supplied by a manifest.
- Companion status, plan and inventory documents use run, template or source identity and structural checks. The issue CSV must match the reconstructed diagnostic records. HTML summaries and evidence pages require matching delivery context and application-specific markup.
- A cache locator requires its SQLite schema and valid member keys and shard identities. Snapshot filenames must match the retained content hash in this context. SQLite row stores require the application ID, supported schema version, table set and member keys. Inspections use read-only immutable snapshots, leaving live databases and their journals untouched.
- The active cache path is reserved for the scanner and excluded during traversal. A prior cache or delivery directory is still traversed. Additional source files remain eligible, including files with similar names. An archive undergoes its usual full membership and decoder checks before member classification.
- A retained inventory from an earlier reader can still be read historically. If its financial tables include a newly recognized product, current execution raises `SourceCompatibilityError` with dependency `generated_input_population`. Start a new capture without altering the earlier receipt.

## Deliberate evidence selection

A Python caller may name exact relative inventory paths in `generated_evidence`. For example, to examine an earlier workbook as source data after reviewing its identity, pass the recorded relative path.

```python
from getittaxed.sources import index_sources, verify_inventory_integrity

inventory = index_sources(
    source_directory,
    separate_cache_directory,
    generated_evidence=[reviewed_relative_path],
)
verify_inventory_integrity(inventory, require_current_reader=True)
```

This opt-in retains the artifact role and marks the record `explicit_evidence`. It applies ordinary source reader and integrity rules. It does not authorize formula caches, unsafe archive members, linked files or incomplete datasets. The desktop has no dedicated generated-file override in this implementation.

## Limits and checks

These are structural and content-integrity checks. They do not authenticate the producer. JSON documents above 64 MiB are outside this recognition path. A workbook detached from its delivery, an incomplete or renamed receipt, an unmarked analytics export or an arbitrary temporary file may be indistinguishable from user evidence. Review the selected population before relying on such inputs.

Run `python -B -m unittest -v engine.tests.test_source_artifacts` from the repository root with the engine and repository root on the Python import path. The synthetic tests include a second full service audit, mixed-content folders, mismatched hashes, archive order, explicit selection and retained-inventory compatibility.
