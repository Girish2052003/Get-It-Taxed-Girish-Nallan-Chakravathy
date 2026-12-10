# Published-client upgrades and audit memory

The 0.5.0 publication gate derives the previous client population from
`packaging/published-clients.json`. Existing provenance is retained; the actual
0.4.1 public GitHub release observation pins its five asset IDs, URLs and exact
SHA-256 digests without inventing a build receipt. The Windows/Linux scope now
requires eleven upgrade cases: the two original Windows x64 clients, Windows
x64/ARM64 plus Linux x64/ARM64 from 0.3.0, and all five Windows/Linux clients
from 0.4.1. The six older gates remain required. The current stable version must
have a complete historical portable record before a new release can publish.

Original six-platform 0.3.0 metadata, including Apple, remains verifiable as
historical evidence. The published 0.4.1 Windows x86 client now has an actual
upgrade/rollback/re-upgrade case on Windows x64 with explicitly measured WOW64
execution. That case does not claim native 32-bit Windows acceptance.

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
- Every original indexed record and its provenance, including the actual old DuckDB or SQLite population supported by that client.
- The exact approved historical entries, retained artifact hashes and sizes, actual method retrieval and company isolation.
- Memory database/artifact bytes and the original independent recovery files, subject only to the explicit first-initialization schema transition below.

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

## Additive memory schema and actual learned models

On the first 0.5.0 initialization, the gate snapshots every existing SQLite
schema object, column and row without interpreting legacy payloads. It permits
only the empty `memory_entry_owners` and `memory_intelligence_revocations`
tables, their primary-key indexes and `memory_owner_namespace`. Every legacy
row, schema object and artifact must remain unchanged. No owner or revocation
is invented for existing knowledge. After this verified additive transition,
the gate freezes the new exact database bytes for rollback and re-upgrade.

The new application also records 64 generated explicit usefulness preferences
in a separate synthetic company, fits an actual online SGD model, evaluates
it against disjoint held-out feedback groups and activates it only if its
measured improvement passes the normal promotion gate. An inference must use
that active model to rank the preferred example first. The fixture captures
learning configuration, scoped preferences, model JSON, evaluation/lifecycle
records and their exact stored file bytes.

Those learning files must survive rollback and re-upgrade byte-for-byte. After
re-upgrade, the new installed private interpreter must load the same evaluated
model and produce identical real predictions. The old application is never
asked to interpret the new learning store. The fixture labels are explicit
synthetic preferences and do not claim professional financial correctness.
Both retained legacy Windows 0.1.0/0.2.0 gates include this new-state retention
check after their first upgrade; they retain all their original checks.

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
`test_upgrade_learning_fixture.py` runs the actual local fitting/restart/prediction
fixture and rejects undocumented schema changes, old-row mutations, inserted
owners and altered artifacts. `test_published_upgrade_gate.py` rejects missing
0.4.1 platforms, false WOW64 claims, absent learning preservation and incorrectly
identified receipts. These source tests cannot substitute for the actual
signed native workflow, whose 0.5.0 receipts are required before publication.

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
