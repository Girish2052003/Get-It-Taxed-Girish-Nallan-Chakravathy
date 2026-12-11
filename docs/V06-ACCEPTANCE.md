# Get It Taxed 0.6.0: what must work before release

The two supplied design documents remain unchanged in
[the ALIA architecture](specs/v06-alia-architecture.md) and
[the three-mode architecture](specs/v06-three-modes-architecture.md).
Their exact hashes and every one of their 25 ALIA and 120 mode requirements
appear in [the requirement register](specs/v06-traceability.json).

The register links each requirement to actual implementation files, an observable
behavior and executable acceptance. A module name or a proposed diagram is not
completion evidence. A requirement marked partial blocks the release gate.

## The shared architecture

The three planners use the same source reader, operation contracts, exact
executor, independent verifier, ledger and workbook publisher. All three use
the existing AICL service. ALIA extends that service with permitted persistent
work, evaluated experiments, scoped relationships and contextual assistance.
It does not replace AICL or create a separate financial calculation engine.

Deterministic execution blocks agent construction and generative provider calls
before credentials or transport. Hybrid performs local compilation per
requirement and preserves valid local work if optional assistance fails. Full
agentic execution retains the existing planning/investigation path and can
request bounded deterministic candidates. No mode can publish an unverified
model-written amount.

## Acceptance receipts

| Receipt | What actually runs | What it establishes |
|---|---|---|
| `engine-tests.json` | Complete existing engine test discovery, with each test outcome and unchanged source hashes | The recorded suite passed for these exact inputs; skips remain visible |
| `headless-bindings.json` | Actual desktop controls connected to the private engine | Mode selection, provider conditions, onboarding, inline advice, scope/privacy and source authorization round trips |
| `alia-longitudinal.json` | Shared local workers, feedback, idle jobs and model promotion on chronological synthetic groups | Declared day-one structure, preference, workflow and strategy comparisons; training and external groups remain separate |
| `three-mode-benchmark.json` | Actual independent application runs on identical template/source bytes | Saved financial equivalence, real shared ML, deterministic provider isolation and measured time/CPU/memory for this workload |
| `financial-execution-1000.json` and `financial-execution-10000.json` | Actual complete audits over unique synthetic XLSX populations, with independent raw and saved-report checks | The declared complete financial workloads produced the checked results |
| `source-scale-100000.json` and `source-scale-1000000.json` | Real physical source files, retained indexes and independent raw-record reconciliation | Full source discovery/index coverage at these sizes; this is not a million-report audit |
| `alia-installed-<platform>.json` for each of the five release platforms | Actual installed registration and startup command, authenticated detached runtime, engine-owner exit, process-loss recovery and permission cleanup | The installed startup mechanism and retained scoped work survive the declared process transitions; an OS login or reboot is not claimed |
| `v06-requirements-engine.json` | Requirement, source and executed-test reconciliation | Engine acceptance only; publication is still disallowed |
| `previous-upgrade-validation.json` | Retained historical upgrade cases and five actual publisher installer handoffs, updates and rollbacks | Original trust is preserved; installed private state and compatible learning survive the real transitions |
| `v06-requirements-release.json` | Final reconciliation of engine, scale and actual native migration receipts | All recorded mandatory release gates passed for the exact built source |
| Public online delivery receipt | Actual installed clients fetch the activated public release | Public download, signature and installed-client delivery after publication |

The normal native desktop, private runtime, credentials, universal installer,
architecture and update checks remain mandatory. Windows x86 executes under
WOW64 on an x64 runner. That does not establish a native 32-bit Windows OS or
native 32-bit local-inference runtime. The other current targets are Windows
x64/ARM64 and Linux x64/ARM64. Apple diagnostics are retained separately.

## How the release gate behaves

`scripts/run_engine_checks.py` runs the full mandatory suite and retains the
actual test IDs, statuses, skipped reasons and timing. Source inputs are hashed
before and after the run. `scripts/verify_v06_requirements.py` checks the exact
145 requirement identities, unchanged supplied documents, actual code/test
paths, passing executed tests and source-bound benchmark evidence. It rejects a
missing requirement, empty test coverage, stale source or a failed check.

The engine stage deliberately reports `engine_validated_release_pending`.
Publication still needs the two financial scales, two source scales, all five
installed ALIA lifecycle receipts and all five genuine installer/update/rollback
transitions. The publisher runs the release stage before making the draft public
or activating the new feed.
The separate online delivery workflow then verifies the live public route.

Installed ALIA evidence is separate from the desktop forms probe. The forms
receipt deliberately records `persistent_startup_tested: false`; testing its
controls does not establish a background process or OS registration. The
installed lifecycle probe must record the actual current-user registration,
installed command and private runtime identity, authenticated process generations,
durable scoped state and jobs before and after the declared exits, and successful
revocation and cleanup. A collection of successful Boolean flags cannot replace
those observations. The release gate rejects missing platforms, stale source,
different installed engine files and incomplete lifecycle records.

The probe invokes the registered installed startup command and exercises actual
process loss. It does not reboot the runner or observe an OS login event. Its
receipt preserves both limits explicitly. This component acceptance supports the
implemented startup and recovery mechanism; it is not evidence that a physical
reboot or interactive login was performed. The supplied architecture's restart
scenario must retain this distinction in release reporting.

During development, run the checks affected by a change. The final build runs
the mandatory complete gates. An unrelated small edit does not justify repeatedly
running the entire suite before the release build.

## Existing installations and the signing-key handoff

The original private signing key is unavailable. The replacement key was
explicitly authorized. The old 0.5 client must reject the new signature.
An actual 0.6 installer installs the new publisher trust root while retaining
private data. The original signed 0.5 feed remains unchanged. Custom feeds,
custom keys, disabled updates and privacy opt-outs remain authoritative.

The native test then uses an acceptance-only 0.6.1 package to exercise a genuine
newer signed update, rollback to 0.6 and re-upgrade. That package is not a public
production release, tag or active feed. See
[the exact migration contract](PUBLISHER-TRUST-MIGRATION.md).

## Evidence limits that remain visible

Synthetic source/report tests do not establish financial correctness for every
future workbook or a real auditor's professional acceptance. A protocol fixture
is not a measured external language model. Optional pretrained weight admission
is separate from actual library compatibility and useful model qualification.
The bundled structural prior uses disclosed project-authored synthetic layouts.

Adaptive neural acceleration has executable policy, device-placement, bounded
batch, reserve, fallback and deterministic-CPU tests in
`engine/tests/test_neural_acceleration.py`. Its positive GPU paths use explicit
runtime fixtures; they verify that every neural adapter actually passes the
admitted device to its constructor or model/input tensors. They do not measure
a physical GPU, GPU-pack compatibility, model quality or a speed improvement.
The CPU fallback also executes through a real isolated Python worker without
optional neural libraries. Native neural/GPU acceptance needs a compatible
admitted runtime, qualified local weights and actual hardware; absent hardware
remains an explicit evidence limit. Every real GPU decision must pass a native
operation and post-inference memory checks within the normal worker budget.

The legacy source inventory records every effective declaration and override.
Original-body characterization and generic replacement acceptance are tracked
separately. Fixed client names, ERP defaults, annexure coordinates, thresholds,
standalone dialogs and the old independent bootstrap are not silently carried
into a general current-evidence compiler. Unsupported semantics remain explicit
until a reviewed operation contract can represent and independently verify them.

Raw financial sources, private legacy source text, API keys and private publisher
keys stay outside the public repository. All public fixtures and measured
financial workloads are synthetic.
