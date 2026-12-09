# User-request implementation map — 0.3.0

This map follows the requested order: governing instructions, the previous release gaps, dynamic configuration, persistent learning and the subsequent OS/hardware requirements. It does not redefine the original stories to make all statuses green. **Implemented** means there is a functional path and a targeted executable check; the supported boundary still applies. Version 0.3.0 uses six explicit native payloads. Exact successful workflow/release receipts are required for deployment claims; the build receipt identifies the tested source, and signed-update and public-delivery receipts establish distribution separately.

## Governing instructions

| Instruction | Implementation and evidence |
|---|---|
| Preserve ongoing progress and previous passing functionality | Existing implementation retained; full native suites and package gates cover Windows, Linux and macOS x64/ARM64. New tests exercise actual indexed sources, processes, model protocols and saved workbooks. |
| No hardcoded client/company/branch/template/model choices | Production schemas are general; user inputs define scope, thresholds and sources. Model/runtime configuration is selected in Settings. Synthetic fixtures and independent known-answer oracles are isolated from real audit planning. |
| No fabricated green claims | Unsupported features, missing evidence, processing failure and semantic ambiguity remain explicit. Test doubles, live model tests, private source probes and full accepted-baseline comparison are distinguished. |
| Implement functional controls, not mock interface illustrations | WPF and Avalonia handlers call the same private engine for models, learning, active reconfiguration, hardware guidance, acceptance and updates. Actual native installed execution remains distinct from controlled/headless UI fixtures. |
| Update release identity and redeploy | Engine/package/desktop/launcher/installer candidate identities are 0.3.0. Versioned immutable release, six signed platform updates and actual public-delivery gates must pass before publication. |
| Use available H1 sources and older report without inventing a baseline | Private indexing and independent representative source probes were rerun. Different-period historical totals are not treated as current financial answers. |
| Anna chooses local, private server or hosted AI | Settings-controlled profiles, endpoints, credentials, role assignments and network policy; optional managed local inference and declarative protocol extensions. No cloud fallback. |

## Original user stories and earlier gaps

| Requirement | Functional implementation / evidence | Acceptance boundary |
|---|---|---|
| Windows desktop, one installation, bundled application runtimes | C#/.NET 10 WPF, private Python runtime, installer/build/integration gates; Linux/macOS extend the original promise through Avalonia and the same engine | Local model weights remain separately chosen/imported/downloaded. OS display/keyring/system-library prerequisites still apply. |
| Multiple agents, concurrency, independent branches and tasks | Scheduler, worker processes, dependency graph, branch concurrency | Available hardware, time and model budgets apply. |
| Zero repairs on success; initial plus at most three repairs | Durable ledger, scheduler and runtime-switch tests; accepted receipts reused | Interrupted attempts stay consumed. |
| Cancellation, timeout, resume and restart recovery | Supervised subprocesses, checkpoints, persistent request budget, interrupted-switch journal | A run cannot acquire fresh limits by switching models or restarting. |
| Dynamic Audit Settings, fields, periods, companies, branches, annexures and column changes | Workbook inventory, citations, scope/calendar/compiler and mutation tests | Contradictory or ambiguous instructions stay unresolved. |
| Microscopic workbook/formula/format changes | Input fingerprints and fresh inventory for every new run | Detecting a change is distinct from interpreting its meaning. |
| Independent requirement completeness | Primary inventory, independent blind verifier inventory, union, exact metric/column/predicate/citation checks, omitted-output tests | No finite model pair proves every arbitrary natural-language requirement. |
| Exhaustive source inventory and relevant evidence retrieval | Recursive inventory, indexed record provenance, complete source-family paging, family/union/join population checks, residual Excel regions | Semantic relevance and overlapping export populations still need correct grounded interpretation. |
| Multi-file unions, joins, grouping and legitimate duplicates | Typed relational operations, cardinality checks, original record identity and explicit deduplication policies | Identical or overlapping exports are not automatically assumed to be distinct business populations. |
| Counts, totals, exact decimals, rounding and date/calendar arithmetic | Deterministic execution plus independent reconstruction and rational checks | Unsupported or ambiguous calculations cannot become verified values. |
| Cross-cell/cross-annexure formulas and dependencies | Safe formula parser, verified upstream receipts, circular-dependency checks and dependency repair | Unresolved upstream inputs block descendants. |
| Expanded Excel functions and advanced references | 102 function names in supported forms; names/constants, structured table references, shared formulas; Excel regression suites | Full Excel/VBA, external-link refresh, data-model and arbitrary add-in behavior remain incomplete. |
| Evidence-based observations and output publication | Verified dependencies, source hyperlinks/locations, ownership/precision/geometry checks, reopened-workbook validation | Narrative interpretation still requires current grounding. |
| No stale values; zero versus missing versus retrieval failure | Old scalars cleared, unresolved formula caches removed, explicit issue categories and workbook annotations | Historical numeric values never substitute for current source evidence. |
| Every relevant output accountable | Independent requirement manifest plus final cell ledger and saved-report comparison | A professionally intended requirement not identified by either inventory is not universally ruled out. |
| Millions of sources | Physical 1,000,000-file/2,000,000-record benchmark with independent raw count/sum and catalog verification | Sixteen repeated-content groups; not a million unique Excel workbooks, all audit stages or Anna's hardware. |
| Actual private source validation | 182 workbooks, zero extraction errors; 36,902 detail rows and 398 count/sum comparisons across representative families | Not every actual annexure. |
| Full actual financial acceptance | Functional same-company/branch/period full-workbook comparator and durable receipt; live audit execution path | No confirmed same-period accepted baseline exists in the supplied material. Older-period report values cannot close this gate. |
| Live provider acceptance | User-configured connectivity test and synthetic known-answer audit; nine actual financial-model evaluations retained in the receipt | Six partial and three waiting outcomes; no complete live financial acceptance. Two startup failures are recorded separately. A separate Linux model-management/one-JSON success does not erase those results. |
| Online/offline updates, rollback, retained credentials/history | Six RID signatures, hashes, POSIX executable modes, exact population, resumable downloads and independent recovery; actual Windows x64 0.1.0/0.2.0 upgrade/delivery gates | New native targets have no earlier published release. Same-version package inspection is identified separately. Windows/Apple trusted publisher certification requires external credentials and actual signing receipts. |
| Decades of maintenance and model replacement | Modular adapters, data separate from program files, authenticated updates, persistent model-independent memory | No guarantee can be made for unknown operating systems or protocols a century from now. |

## Additional requirement 1 — dynamic settings

| Requested capability | 0.3.0 implementation |
|---|---|
| Add/remove profiles; own keys; custom endpoints; private VPS/server/local services | Functional controls use Windows DPAPI, macOS Keychain or persistent Linux Secret Service and explicit network restrictions. Locked/unavailable storage is visible; explicit OS-owned unlock preserves unsaved drafts and never falls back to plaintext. |
| Model discovery, dropdown and manual model IDs | Provider catalogues, pagination, complete/incomplete status, cache and configurable refresh; manual entry remains available. |
| Automatic model-specific capabilities | Returned metadata is mapped to known controls; custom metadata paths supported; supported/unsupported/unknown evidence retained. Undocumented capabilities remain unknown. |
| Reasoning effort, thinking budget, temperature and advanced parameters | Protocol-specific settings and typed field controls for nested objects, lists, numbers, booleans and nulls, with optional expert JSON and declarative request bindings; unsupported options produce visible failures. |
| Every future provider/model/parameter | User-defined compatible protocol mappings and model IDs are functional; incompatible new transport or semantics still require an adapter. No universal future guarantee. |
| Different models for agent roles | Independent planner, verifier and repair assignments remain functional. |
| Connection and interpretation tests | Connectivity test plus actual synthetic audit checked against a separate saved-workbook oracle. |
| Continuous catalogue refresh | Timer in the actual desktop, configurable interval, cached data and explicit refresh errors under network policy. |
| Local runtime installation/import | Optional native OS/processor asset selection, integrity-checked official download or selected ZIP/TAR/TGZ/TAR.ZST import from a verified snapshot; confined extraction, helper permissions, owned loopback lifecycle and interruption handling. Actual native runtime/inference acceptance is separately gated for each target. |
| Local model download/import/list/delete/use | Model-management engine and UI; selected model profile created with a loopback endpoint. No fixed model identity. |
| Hardware-aware worker suggestion and automatic selection | Measured CPU/memory/container limits, explicit reserve/per-worker heuristic and visible unknowns. New installations default to selecting the recommendation at each new audit; existing manual preferences remain unchanged. The running audit records and retains its selected worker count through model switches and resume. |
| Measured GPU/VRAM/storage and local-model recommendations | Bounded OS/vendor observations, actual installed-model sizes and loaded-model metadata, explicit RAM/individual-GPU estimates and unknown states. No capacity is inferred from a model name; no model is selected/downloaded automatically. Compatibility, context/KV-cache demand and financial quality still require real validation. |
| Model changes during active audit | Supervised pause, sanitized revision history, same run identity, preserved receipts and attempts, remaining shared budgets. Invalid settings do not cancel good work. |
| Settings after interrupted switch | Pending transaction is visible; ordinary resume blocked until desired configuration is explicitly reapplied. |
| Automatic application-update checks and downloads | Saved check/download preferences, both initially off; six-hour online/idle policy, signed platform selection and commitment-bound download resumption. Download/inspection never activates the update. Explicit install/restart and rollback remain separate. |

## Additional requirement 2 — Audit Memory & Learning

| Requested capability | 0.3.0 implementation / executable protection |
|---|---|
| Working memory | Durable current-run, company and phase metadata; input hashes and resumable context. |
| Episodic memory | Retained historical examples and verified-run summaries with provenance, artifacts and lifecycle history. |
| Procedural memory | Safe reusable calculation/retrieval/dependency shapes extracted from verified effective tasks and historical formulas. |
| Corrective memory | Approved method guidance with historical numeric/date/path literals removed, invalidation of obsolete entries, successful repairs and pending candidates from actual unsuccessful attempts. |
| Semantic memory | Company-scoped logical/physical field mappings, source schema roles and explicitly approved terminology/aliases. |
| Import historical templates, sources and reports | Snapshot/hash validation and pending candidates; source files are treated as data. |
| Approve prior completed audits | Explicit user-approval trust label; never falsely relabelled as independently engine-verified. |
| Automatic learning from successful real runs | Input commitments, local task receipts and final reports verified first; synthetic demonstrations/model samples excluded. |
| Learn successful and failed experience | Verified methods/repairs plus automatically captured actual attempt failures. Negative candidates require approval and retain their failure disposition. Initial attempts carry the committed method shape; repair attempts without a retained effective operation keep only truthful category/phase evidence. |
| Anna’s observation style | Approved finite layout, sentence/paragraph/word-length, formality/evidence-marker and value-placeholder features; current facts and current observation requirements remain binding. No historical prose or answers are copied. |
| Added annexures or changed template layout | Retrieval ranks exact structure, current source-header overlap and compatible general methods; useful company knowledge is not restricted to an identical previous layout. |
| Change threshold25 to50 and use current amounts | End-to-end two-audit regression observes bounded hints in planning, no hints in blind inventory, current filter50 and independently checked changed branch totals. |
| Current template/source outrank history | Planner/repair instructions, fresh citations/mappings, deterministic execution, independent verification and answer-free reusable patterns. Historical labels are advisory. |
| No company evidence mixing | Exact normalized company scope; unknown company retrieves global methods only; imported lineage cannot cross scope or company. |
| Universal methods separate from company knowledge | Explicit global promotion deidentifies method and strips labels/evidence/private lifecycle notes. |
| Review/correct/invalidate | Actual UI backed by versioned entries and events; corrections require approval and invalidate obsolete interpretation. |
| Enable/disable learning | Retrieval and automatic-learning controls. Per-run context is captured; changes apply to new audits. |
| Export/import/backup/delete | OS-independent, integrity-checked package/artifact manifests; path/lineage/schema validation; imported copies require approval; deletion removes unreferenced retained artifacts. Keys, executables and model weights are excluded. |
| Offline operation and provider independence | Local SQLite/artifacts, no training or provider-hosted memory dependency. Retrieval obeys the audit's selected AI network policy. |
| Survive application/model changes | Private data directory separate from application files on all implemented OS targets; model-switch tests and native rollback/re-upgrade memory-preservation gate. Portable memory does not imply that DPAPI/Keychain/Secret Service credentials can move between OS accounts. |
| Memory failure cannot invalidate already completed calculations | Optional post-publication learning remains supervised, with a durable pre-deadline financial-completion check. |
| Improve accuracy rather than merely accumulate data | Current-source recomputation, independent checks and explicit trust/scope gates; no claim that more remembered entries automatically prove better financial correctness. |

## Single Windows installer and processor architecture

| Requested behavior | Implemented path | Acceptance boundary |
|---|---|---|
| One installer without requiring Anna to identify the processor | Universal Setup contains both portables and selects the native Windows architecture by default | Native x64, ARM64 and explicit x64-on-ARM64 installed-selection cases are mandatory release gates. |
| Native x64 and ARM64 application, private engine and dependencies | Architecture-specific build hosts, PE checks, runtime diagnostics, app-local CRT and installed WPF audit oracle | Binary labels and cross-compilation alone are not native execution evidence. Native ARM64 requires Windows 11 22H2+ and Windows .NET Framework 4.8.1. |
| Optional compatible manual selection | Explicit x64-on-ARM64 choice with a mandatory emulated installed-audit and same-directory migration gate | No automatic emulation fallback; compatibility execution is never labelled native ARM64. |
| Reinstall without mixed native libraries or lost audit data | Owned program-subtree replacement, obsolete-extension check, separate user-data sentinel and unowned-directory rejection | Architecture changes require the installer; ordinary updates/rollback retain the installed architecture. |
| Clear unsupported-platform behavior | x86, ARM32, RISC-V, unknown architectures and incompatible manual choices are rejected | No claim of support for processors or Windows versions without an implemented and executed payload. |
| Live guidance with Anna's own choices retained | Hardware guidance refreshes while its Settings page is open; model catalogues refresh on the selected interval. Anna can choose automatic worker selection, apply a recommendation once, or enter his own settings. | Current audit inputs and execution limits remain captured for reproducibility; an explicit model switch preserves successful work and spent budgets. |

## Native Linux/macOS and OS-selected installation

| Requested behavior | Implemented path | Acceptance boundary |
|---|---|---|
| Choose the OS and let its installer identify the processor | Windows universal Setup; `GetItTaxed-0.3.0-Linux-Universal.deb` / `.tar.gz`; `GetItTaxed-0.3.0-macOS-Universal.pkg`, assembled from exact native portables | Automatic installed-selection gates are required on each native target. Linux/macOS have automatic native selection; no manual foreign-architecture option is advertised. |
| Native x64 and ARM64 desktop/engine | WPF on Windows, Avalonia on Linux/macOS, private matching Python/.NET runtimes and native dependencies | Six explicit RIDs only: `win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`, `osx-x64`, `osx-arm64`. Actual process/host/payload checks must pass. |
| Install and update without programming or manual runtime setup | Linux read-only system seed creates an ordinary user's writable application; Linux tar helper provides a per-user path. macOS package installs into `~/Applications`. | OS display, keyring and system libraries remain prerequisites. Linux system package installation may require administrator authorization. macOS minimum is 14; Linux GLIBC/library requirements are declared by the build. |
| Private credentials on each OS | DPAPI, Keychain and persistent Secret Service, status and explicit native unlock | Actual native persistence/lock/unlock receipts are mandatory; a test-only in-memory backend is never a release fallback. |
| Matching signed update and safe recovery | Six separately authenticated platform envelopes, exact population/modes, partial-download commitment checks, stable independent POSIX bootstrap and native recovery gates | Normal updates retain the installed architecture. Initial POSIX rollback baselines require the original committed population to remain intact. Platform migration uses an installer. |
| Evidence that local AI actually ran | Six native full-archive lifecycle diagnostics at `c0def7b` passed with actual model import/use/one-JSON/delete/stop and native server/runner measurements; exact receipts bind job logs and artifact hashes | The earlier Linux CPU-subset receipt remains separately identified. Final integrated release gates still use the exact release source. No GPU-performance or financial-audit claim follows from a tiny structured response. |
| No unsupported universal claims | Unknown native observations fail acceptance; malformed/denied OS queries are not replaced with guessed architecture | Native x86, ARM32, RISC-V, ChromeOS and arbitrary OS/processor combinations are not implemented. Future compatibility cannot be guaranteed. |

The actual financial receipt contains nine unsuccessful acceptance attempts: six partial and three waiting. The ninth lost its inference server to SIGKILL before its first inventory was accepted; the cause was not established. The original eight outcomes and fingerprints were preserved. The private-master attempt extracted 182 workbooks but published zero branch reports. No independently accepted matching-period baseline was supplied. Headless UI bindings, native runtime success and more tests cannot close these professional-acceptance milestones by themselves.

## Items that cannot truthfully be marked universally green

1. Every conceivable future instruction, source format, provider protocol or model parameter.
2. All Excel functions, VBA/macros, add-ins, external data connections and workbook behavior.
3. Complete professional correctness of all actual branch reports without successful live execution and a matching accepted baseline.
4. Runtime performance on hardware that has not been measured.
5. Windows-trusted Authenticode or Apple Developer ID/notarization without the required publisher credentials and successful signing receipts.
6. Native support for unimplemented OS/processor combinations or target-native behavior whose installed execution gate has not passed.

These boundaries remain visible rather than being converted into simulated success. The release implements the listed functional paths, preserves prior supported behavior, and provides stronger evidence and acceptance controls.
