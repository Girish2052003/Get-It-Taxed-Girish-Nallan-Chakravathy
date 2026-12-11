# ALIA persistent-runtime implementation progress

This is an implementation checkpoint, not a release or native-installed acceptance claim.

## Implemented contracts

- `RuntimeController(data_dir, service, settings_getter, active_audit=..., fresh_install=False)` integrates desktop lifetime with the existing AICL service. `start`, `notify_activity`, `status`, `foreground`, `quiesce_for_update`, `resume_after_update_failure`, `dispatch`, and idempotent `close` are available.
- Explicit onboarding recommends enabled intelligence but does not change retained learning/behavior refusals unless the user supplies and authorizes those switches. Persistent startup is separate from ordinary desktop learning.
- `runtime.py` runs an independent current-user daemon under a restart supervisor. Kernel locks exclude duplicate daemon/scheduler/work owners. Desktop close leaves an authorized daemon alive; permission withdrawal stops it.
- Loopback JSON control uses a per-user 256-bit key, fresh challenge HMAC authentication in both directions, a 64 KiB frame limit, four simultaneous connections, whole-frame deadlines, a closed method catalogue, and an exact application-version handshake. Windows protects the key with per-user DPAPI; POSIX uses mode 0700/0600. No request deserializes executable objects.
- Windows login startup uses the current user's Run registry key. Linux uses a generated user systemd unit with a bounded restart policy, private umask, and null public output. Both execute the packaged private interpreter, without system Python or administrator service installation.
- A foreground intent cancels optional work before an audit obtains exclusive work ownership. The lease spans the actual audit or asynchronous provisioning operation. Update quiescence waits for both daemon and supervisor ownership to end and retains a foreground barrier until desktop shutdown or explicit failure recovery.
- The supervisor uses the existing AICL `BackgroundLearning`, durable SQLite jobs, evaluation/promotion pipeline, and ML pack admission. It retains current organization/user/company/branch scope and never creates an audit/provider service.
- Autonomous provisioning pins the explicitly authorized complete catalogue, exact pack hashes, platform and Python ABI. It reserves durable nonrefundable per-pack/daily byte budgets before network work, respects current network/resource permission, and leaves bundled methods available offline. It never invokes a package manager or generated model code.
- Corrupt learned models move to a private scoped quarantine with their original bytes retained; an unchanged previously evaluated model may be restored only with still-valid lineage and present automatic-promotion permission. Audit evidence is not changed.

## Focused executable evidence

The focused command below passed 57 tests before the final isolated Windows registry-contract case was added. That additional case passed independently. The final runtime-only command then passed all 21 runtime/provisioning tests with the cognitive-service property integrated.

```text
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_alia_runtime engine.tests.test_alia_runtime_provisioning engine.tests.test_ml_provisioning engine.tests.test_behavior_background -q
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_alia_runtime.PolicyAndOwnership.test_windows_startup_registration_is_confined_to_current_user -v
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_alia_runtime engine.tests.test_alia_runtime_provisioning -q
```

Coverage includes existing AICL behavior/background regressions, explicit onboarding and preserved refusals, one scheduler owner, an audit taking ownership only after training yields, branch-safe durable job recovery, corrupt model quarantine, fresh-challenge replay rejection, invalid-key/oversized/version-mismatched IPC, permission withdrawal, scoped asynchronous pack ownership/cancellation, pinned catalogue and network/resource gates, nonrefundable byte budgets, and declared model source/licence retention.

Two tests launch actual detached supervisor/daemon processes. They verify learning after the GUI's controller and service close, resumption of a previously claimed durable job, abrupt daemon death and restart, a stable learning namespace, update quiescence of both processes, and restart after failed update staging. The first closed-GUI attempt correctly deferred on missing host power telemetry. A development-only subprocess fixture explicitly supplies synthetic CPU/RAM/power observations while executing the actual daemon, supervisor, SQLite jobs, isolated ML worker, and update-stop path. Production has no switch for injecting these observations and retains the conservative unknown-power gate.

The Windows registration case uses a synthetic current-user registry adapter. It validates exact HKCU confinement, command quoting, persisted registration readback, and removal; it does not claim Windows-native process execution.

Current release targets remain Windows x86/x64/ARM64 and Linux x64/ARM64. This Linux container evidence does not establish native installed Windows or Linux ARM64 startup acceptance, battery telemetry acceptance, signed installer/update acceptance, or financial correctness on private audit workbooks.

## Executed operational preparation

`OperationalRuntime` now executes the cognitive operational proposals through the same scheduler, learning database, source reader and `SourceIndex` used by AICL. The supervisor owns the kernel work lease, recovers interrupted operation claims once, runs at most one eligible operation per pass, and interrupts the isolated worker before foreground audit ownership can proceed. It does not instantiate a second ML service or change any pinned audit settings.

- `source_prepare` verifies an existing run's immutable source-inventory commitment, reads only its retained evidence, and advances the shared index's actual sequential coverage cursor. Changed current source generations invalidate queued old-source work. A completed preparation reports observed rows, retained feature bytes and coverage; partial passes do not claim full population coverage.
- `source_refresh` reads a specifically authorized source folder through the existing `sources.index_sources` reader into separate private preparation storage. A metadata change hint avoids re-reading an unchanged tree; each real refresh hashes source bytes and verifies the retained index. Audit execution still captures and hashes its own current inputs. Preparation never substitutes its cache for financial source evidence.
- Cache maintenance applies the actual member/generation/recency proposal inside a write transaction and uses the existing `LearningStore.compact` retention logic. Active run cache identities, explicit source-item pins, model pins and replay-protection receipts remain protected. Optional `SourceIndex.sample(cancelled=..., protected_ids=...)` now commits generation and coverage updates in the same transaction, so cancellation rolls the entire pass back.
- Resource proposals produce a temporary operation-only row budget and a single bounded worker. Saved configuration and active run resources remain unchanged. CPU, idle, memory and power gates are rechecked; the process has a wall deadline and sampled resident-memory/disk guards. Disk scanning is inside the killable worker, rather than blocking foreground ownership in the scheduler. No timing improvement is inferred from those resource proposals.
- Interrupted work has durable attempt/failure state, with initial execution plus at most three failed retries. Unsuccessful folder work pauses after four failures across its jobs. Completed/cancelled operation identities remain as small receipts after ordinary history retention, and pending refresh/compaction jobs do not accumulate on every scheduler tick.

### Folder consent and private paths

`prepare_selected_sources` is false in actual saved defaults and true only in the recommended onboarding choices. Explicit acceptance records an independent authorization time. Only folders selected in new audits after that time automatically acquire a grant; older selections remain unobserved. Re-enabling the switch does not restore old grants from a withdrawn permission epoch. Per-folder revocation is sticky across new ordinary selections; explicit source authorization can renew it. The separate explicit folder action also supports a reviewed retained audit.

Every grant requires an existing same-namespace, same-company/branch AICL run pin and the original committed inventory. Source paths cannot be supplied directly over the permission RPC, escape their recorded original root, point into private application data, or contain the private application directory. Retained preparation handles must remain in their committed run/private preparation directory. Existing symlink/junction preparation paths are rejected; original source traversal does not follow links and defers observed Windows reparse entries. `forget` removes scoped preparation jobs, grants and generated preparation artifacts while retaining original run evidence.

The new public RPCs are `intelligence.alia.source.status`, `.source.authorize`, `.source.revoke`, `.operations.status` and `.operations.cancel`. They accept company/branch and optional expected scope; authorization additionally requires a retained run ID and explicit consent. Source status exposes `display_path` only for the private user interface. Job results, daemon status and public diagnostics contain sanitized counts, hashes, reason categories and measured resource values, without original paths or financial values. The shared UI's actual authorize/revoke controls were exercised by the cognitive integration agent against these RPCs.

Existing approved login-startup registration is refreshed to the current desktop's trusted private interpreter after an application version change. Update-failure cleanup also releases its marker/lease when the optional learning service is unavailable, returning `learning_unavailable` rather than attempting to restart absent learning.

### Operational validation evidence

The focused combined runtime/source command passed 44 tests, including 17 new operational cases. Five later focused cases passed separately: stale queued-generation rejection, Windows reparse deferral, preparation symlink rejection, authorized startup-command refresh, and completed/cancelled operation receipt behavior. The detached operational case was also rerun with a foreground barrier held until the GUI controller and service had closed, proving that its observed source preparation began only after GUI shutdown. There are 49 unique affected cases across these modules; a full engine-suite repeat was not performed for this phase.

```text
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_alia_runtime_operations engine.tests.test_alia_runtime engine.tests.test_continual_source_strategy -q
```

The operational tests use generated source files outside the repository. They execute the actual spawned source worker, real SQLite coverage and cache mutations, committed evidence checks, branch isolation, durable recovery, CPU/power/memory gates, disk budget, unresponsive-process termination and cancellation. The additional detached daemon case uses the same explicitly synthetic hardware fixture described above. Results establish those specific behaviors; they do not establish native Windows installation behavior, arbitrary-source parser correctness or universal performance improvement.
