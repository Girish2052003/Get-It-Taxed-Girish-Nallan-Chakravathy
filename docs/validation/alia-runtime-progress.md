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
