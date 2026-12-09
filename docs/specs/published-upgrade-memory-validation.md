# Published-client upgrades and audit memory

The 0.4.0 publication gate derives the previous client population from
`packaging/published-clients.json`, checked against retained release provenance.
The current Windows/Linux scope requires six upgrade cases: the two original
Windows x64 clients and the Windows x64/ARM64 plus Linux x64/ARM64 clients from
0.3.0. Original six-platform 0.3.0 metadata, including Apple, remains fully
verifiable as historical evidence. The new Windows x86 payload has no previously published x86 client;
its current-package inspection and measured WOW64 installation are separate
cases, not invented historical or native 32-bit OS results.

## The actual native upgrade gate

`verify_published_upgrade.py` extracts the exact recorded old portable and runs
every update operation through that installation's private interpreter, with
its real publisher trust root and independent recovery component. Its stages
are original, staged, activated, rolled back and reactivated. The collector
rejects missing clients, different old/new package bytes, wrong versions,
emulated processes relabelled as native, and incomplete preservation checks.

Before staging an update, the old client completes the generated demonstration
and creates protected settings, task attempts, approved semantic mapping and
an approved historical master/SOURCE/report example. This historical example
is approved for learning; approval does not certify professional financial
correctness. At each subsequent stage the gate checks:

- The protected credential, provider choices and original task states and attempt counts.
- Every original indexed record and its provenance, including the actual old DuckDB index population.
- The exact approved historical entries, retained artifact hashes and sizes, actual method retrieval and company isolation.
- Memory database/artifact bytes and the original independent recovery files.

The upgraded application also executes the installed desktop demonstration and
passes a separate workbook oracle. This remains a synthetic deployment test.

The new client then imports and approves a report-only example without an old
template or SOURCE. The receipt captures those newly created memory bytes,
which must survive rollback. The old binary is asked to reopen its existing
supported history; it is **not** asked to interpret the new record kind. After
re-upgrade, the new binary must retrieve the report-only method with the same
entries, artifacts and explicit missing-context limits. This proves retention
and restored feature readability without claiming that a released older binary
understands future features.

The previously published 0.1.0/0.2.0 upgrade harness remains separate because
those clients expose an earlier protocol. Both still exercise their real
signed update and rollback sequence.

## Current evidence boundaries

The local [source compatibility receipt](../validation/legacy-memory-readback-0.4.0.json)
records actual code from the published 0.3.0 source and the captured 0.4.0
files reading generated data through 0.3.0 → 0.4.0 → 0.3.0 → 0.4.0.
It retained a v10 DuckDB population, approved historical examples and their
artifacts, and new report-only memory through the rollback/re-upgrade cycle.
It did not run native packaged binaries or a signed activation. The native
publication workflow must supply those separate receipts before publication.

`test_upgrade_memory_fixture.py` exercises the gate's actual memory API calls,
including changed-artifact rejection and loss of approved methods.
`test_published_upgrade_gate.py` rejects incomplete or incorrectly identified
receipts; fixture results cannot substitute for the native workflow.

## Refreshing public evidence

Publisher and online-delivery workflows use `publish_release_evidence.py` for
generated evidence JSON. It validates the target release and receipt identity,
retains an identical public asset, replaces only a differing recognized
current-release evidence asset, and downloads the result to check exact bytes.
A failed asset-list request is an error, not evidence that an asset is missing.
The action log records both previous and current hashes; existing Git commits
and previous CI artifacts remain available.

This helper cannot alter historical 0.3.0 assets, application packages,
signatures or source/build metadata. Existing package hash, source-identity
and signature gates remain in force. It does not enable GitHub immutable
releases or restrict editing templates, models, settings or sources.
