# Get It Taxed — binding product requirements

Status: implementation contract, not a claim that every future template is interpretable.

## Product and installation
R01 Name: Get It Taxed. R02 New multi-agent platform, no prior Vx architectural dependencies.
R03 C#/.NET Windows desktop plus private Python engine and SQL allowed; introduce extra languages only with measurable need.
R04 One Windows installer bundles runtimes/dependencies; anna never writes code or runs installation commands.
R05 Local data, no mandatory online account/activation/telemetry. Offline operation with preinstalled reachable local model.
R06 No arbitrary company/branch/annexure caps; resource and spreadsheet limits are explicit.

R03/R04 retain the original Windows promise. The 9 December 2026 instruction makes Windows and Linux the current delivery scope. Historical macOS code, published packages and their verification remain retained, but Apple builds are optional diagnostics and are not a dependency of the current release. This scope change does not weaken the financial acceptance gate.

## Template and evidence
R07 Every run snapshots and hashes the actual template and source files. Changed content/format/formulas/instructions invalidates affected plans.
R08 Template is a complete evolving specification: settings may appear anywhere, be added/moved/renamed; no fixed schema/annexure names.
R09 Preserve workbook parts, styles, headings, sheet order/visibility and formulas unless authorized output targets require changes.
R10 Inventory populated, formatted, merged, formula-referenced and requested output cells; classify every relevant cell/range; unclassified cells block verified completion.
R11 New/removed/renamed sheets, columns, thresholds and wording drive a fresh checked execution plan.
R12 Recursively inventory all accessible source files; report unreadable/unsupported files distinctly. Do not equate retrieval failure with absence.
R13 Company/branch/period/aliases resolve from evidence and template; produce isolated branch workbooks.
R14 Lineage contains source hashes, paths, sheets/pages, rows/cells, predicates, transformations, counts and exclusions.
R15 Missing/ambiguous/contradictory/unsupported/processing failure/dependency blocked are distinct outcomes. No invented values or excuses.
R16 Preserve legitimate duplicate transactions; deduplicate only with explicit rules; document removed rows.

## Execution and assurance
R17 AI produces a schema-validated declarative plan, never executable code or arbitrary SQL.
R18 Deterministic exact financial arithmetic, explicit precision/rounding, independent checks; zero and unknown differ.
R19 Resolve cross-cell/sheet dependencies, detect cycles and unsupported formula semantics; preserve and evaluate supported Excel formulas.
R20 Parallel/concurrent independent tasks with resource bounds; serialize workbook commits.
R21 Verification is mandatory; successful initial execution has zero repairs. Stop after first successful repair.
R22 Maximum three repairs after initial attempt, counters survive crash/restart; new task IDs cannot reset the logical budget.
R23 Task/run deadlines, tool budgets, cancellation, progress, durable checkpoints; failure does not block unrelated work.
R24 Every required output is verified or explicitly unresolved. Unresolved upstream values never become numeric defaults.
R25 Final gate separately checks scope, coverage, provenance, math, reconciliation and workbook structure. Partial outputs are visibly partial.
R26 A different model agreeing is not mathematical evidence; semantic ambiguity remains an issue.

## Models and configuration
R27 UI selects provider, endpoint, model, credentials, capabilities, reasoning, tokens, budgets, timeouts, concurrency and role routing.
R28 Native OpenAI-compatible/chat, OpenAI Responses, Anthropic Messages, Gemini and Ollama protocols; configurable compatible services (DeepSeek/Qwen/Kimi etc.), extensible adapters.
R29 Credentials protected by the native per-user store: Windows DPAPI, macOS Keychain or persistent Linux Secret Service. Never workbook/logs/diagnostics/plaintext fallback. Store availability/lock state is explicit; only a deliberate unlock action requests the OS-owned prompt. Local host/LAN/VPS/cloud/hybrid modes require explicit outbound authorization.
R30 Support only parameters declared for model; no invented universal reasoning settings. Connection/capability probes; no silent model fallback.
R31 Fully offline blocks external network; cloud/VPS requires reachability. Existing deterministic work may finish without AI; new ambiguous planning waits explicitly.

## Maintenance
R32 Girish publishes versioned updates; anna downloads/installs through app or imports an offline package.
R33 Verify pinned publisher signature, complete package/file hashes, exact population, installed OS/architecture and POSIX executable modes; prevent path traversal, links/special entries and incompatible versions. Never activate an update mid-audit.
R34 Staged version directories, settings/history/memory preserved, backup and rollback, failed-update recovery through a startup component independent of the replaced application.
R35 Diagnostics export is opt-in/redacted; no client data automatically uploaded.
R36 Versioned contracts, reproducible run metadata, portable history/export and replaceable providers/runtimes.

## Acceptance and honest release gate
R37 Synthetic tests vary companies, branches, column order, filenames, thresholds/operators, periods, annexures, formulas, duplicates and missing evidence.
R38 Test retries 0/1/2/3/exhausted, cancellation, hang deadline, concurrent dependencies, restart persistence, tampered update and offline routing.
R39 Native packaging/build/install gates for every declared target, including the original Windows requirement, plus end-to-end template -> sources -> verified reports. Cross-builds, structural binary inspection and headless form tests are separate from native installed-GUI acceptance.
R40 Traceability maps each requirement to real code/tests/status. Mark provider live tests, publisher signing and unsupported formula/file features honestly.
A first release cannot certify arbitrary future tasks, 100-year binary compatibility or accuracy without its defined evidence/checks.

## Subsequent platform, hardware and maintenance requirements

R41 Current release candidates require five identities: `win-x86`, `win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`. The six identities actually published in 0.3.0 remain in immutable historical evidence, including `osx-x64` and `osx-arm64`; this does not promise a new Apple release. Windows uses WPF; Linux uses Avalonia and the same private audit engine/protocol. An x86 process tested on x64 Windows is a WOW64 compatibility result, not acceptance on a native 32-bit Windows operating system. Linux ARM32 build preparation and CPU/ABI recognition are separately labelled. Linux x86, RISC-V, native ChromeOS and arbitrary other combinations have no established application deployment acceptance. Dependency resolution, cross-compilation and binary inspection cannot replace installed execution gates.

R42 Universal installers let Anna choose the operating system and automatically choose the matching included payload. Windows candidates include x86, x64 and ARM64; the Linux release includes x64 and ARM64. Any enabled Windows x64-on-ARM64 or x86-on-x64 option is an explicit compatibility choice with separately measured desktop/interpreter execution. Linux checks userland ELF identity, kernel compatibility, libc family and measured GLIBC requirements before choosing a payload; kernel architecture alone cannot establish compatible userland. POSIX packages install a writable per-user application with separate private data and bundled application runtimes. Native host, actual process and installed payload identities are distinct observations. Missing or contradictory API evidence remains explicit.

R43 Linux Universal `.deb` and `.tar.gz` paths carry both verified release seeds, select the compatible seed without a system Python prerequisite and preserve an existing recognized user installation; the universal `.deb` declares `Architecture: all` for its installer contents only. OS prerequisites remain explicit, including Windows ARM64 11 22H2+/Framework 4.8.1 and Linux measured GLIBC plus declared desktop libraries. A system package operation may require administrator authorization; the application runs as an ordinary user. All current installed-selection cases remain required gates. Historical macOS packages and optional diagnostics preserve their original requirements without blocking Windows/Linux delivery.

R44 Observe CPU, available RAM, application-data storage, GPU/VRAM and acceleration metadata through bounded read-only OS/vendor APIs. Retain measurement sources, errors and unknowns. Driver/API availability is not proof of working model acceleration; never infer capability from a GPU/model name or add separate GPU capacities/unified memory twice.

R45 Recommend worker counts from actual CPU/RAM constraints and rank local models from returned sizes and loaded-model metadata with explicit resource assumptions. New interactive installations may select workers automatically at each new audit. Manual choices remain available. Suggestions must not download/select a model, change an existing run's limits or claim financial reasoning quality. Captured deadlines, request/token budgets and repair counters survive resume/model switches.

R46 Optional managed runtime provisioning selects the official asset for measured native OS/processor or validates a user-supplied compatible archive. Download integrity and redirect policy, confined snapshot extraction, native identity, executable permissions, process ownership and durable job states are mandatory. Model weights remain user-selected, outside the application package. Offline imports/local inference never trigger cloud fallback. Active audits block managed-runtime mutation.

R47 A shared signed feed authenticates every included platform envelope and the separately signed legacy Windows x64 envelope. Releases from 0.4.0 require exactly the five Windows/Linux identities in R41. Retained 0.3.0 metadata remains verifiable with its original six-platform population; older 0.1.0/0.2.0 root-only Windows metadata remains historical. Current-generation readiness cannot fall back to a root-only layout when platform metadata is missing. Match updates to the installed payload, not the host processor. Interrupted downloads may resume only against the same signed commitment and must pass complete final validation. Saved automatic check/download preferences default off, run only online/idle, and never authorize activation; install/restart remains an explicit action. Signatures protect exact downloaded bytes without enabling GitHub immutable releases or restricting changes to Anna's templates, models or settings.

R48 Keep the POSIX startup/recovery runtime and publisher key outside replaceable `app/`. Preserve installation ownership while the real desktop remains alive. First-update baseline creation validates original installer commitments, exact files and modes rather than blessing modified current bytes. Stage/activate/health-check/rollback/interrupted-recovery cases require executable tests; ordinary updates cannot change the launcher protocol or platform.

R49 Audit memory remains model- and platform-independent application data. Versioned export/import validates records, artifact bytes, paths and lineage, resets imported trust for approval and excludes credentials/runtime/model executables. Native protected credentials require the destination OS account/store. Code signing/notarization and complete same-period financial acceptance remain separate external/evidence gates.

Implementation and observed acceptance are tracked in [RELEASE-VALIDATION.md](../RELEASE-VALIDATION.md). The release's exact source-bound native, installation and distribution receipts establish deployment acceptance. Nine retained live financial-model evaluations remain partial or waiting, and no matching accepted actual-audit baseline was supplied. Separate server-startup failures are not counted as financial audits; deployment success cannot close that financial-acceptance milestone.

## 0.9.0 policy effective 17 December 2026

R50 supersedes the earlier platform lists in R03, R41–R43 and R47 for new
deliveries. Ship x64 and ARM64 only. Accept 64-bit Windows 10 starting at
build 10240 and Windows 11 without filtering by edition. This includes Home,
Pro, Pro N, Education and Enterprise. The corrected ARM64 launcher carries
its own runtime. Test the build thresholds separately from actual installation
on each available system. Record the Windows builds used for testing.
Retain existing downloads, rollback evidence and old signing pins for recovery.
The supported transition starts at 0.8.3. Earlier binaries cannot be made
to poll or install a new version by changing the feed. A retired system gets
no new application builds. See [the release contract](control-090.md).

R51 supersedes the optional update policy in R32 and R47. Check the signed
publisher list on startup, periodically while running and on **Check online**.
A verified newer release is required before starting or resuming an audit,
including after going offline. Let current work finish. If no newer signed
release is known, a network outage must allow local work. Require one
**Download and install** action. Show the stage and progress percentage,
verify the package, back up data and restart safely without another prompt.
Use the official feed and bundled key independently of AI permissions.
Recover on failure and require an explicit retry. The corrected 0.9.0
installer replaces older launchers and applies same-version corrections.

R52–R66 cover the shared engine, personal plugin, security, testing,
financial assurance and acceptance evidence in [control-090.md](control-090.md).

R67–R79 cover the [local plugin](chatgpt-plugin-090.md).
R80–R85 add [control and acceptance requirements](control-amendments-090.md).

## 0.9.1 regular ChatGPT access

R86–R89 add an optional [private browser connection](chatgpt-chat-091.md)
for supported regular chats. Preserve local Codex access, the current Windows
targets, update policy, desktop permissions and offline audit operation.
