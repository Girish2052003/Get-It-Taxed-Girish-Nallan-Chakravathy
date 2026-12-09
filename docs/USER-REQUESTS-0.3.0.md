# User-request implementation map — 0.3.0

This map follows the requested order: governing instructions, the previous release gaps, dynamic configuration, and persistent learning. It does not redefine the original stories to make all statuses green. **Implemented** means there is a functional path and a targeted executable check; the supported boundary still applies. Published workflow and release receipts establish deployment outcomes for the exact release, rather than a source-only claim.

## Governing instructions

| Instruction | Implementation and evidence |
|---|---|
| Preserve ongoing progress and previous passing functionality | Existing implementation retained; full Linux and Windows suites remain release gates. New tests exercise actual indexed sources, processes, model protocols and saved workbooks. |
| No hardcoded client/company/branch/template/model choices | Production schemas are general; user inputs define scope, thresholds and sources. Model/runtime configuration is selected in Settings. Synthetic fixtures and independent known-answer oracles are isolated from real audit planning. |
| No fabricated green claims | Unsupported features, missing evidence, processing failure and semantic ambiguity remain explicit. Test doubles, live model tests, private source probes and full accepted-baseline comparison are distinguished. |
| Implement functional controls, not mock interface illustrations | WPF handlers call the private engine for models, learning, active reconfiguration, hardware guidance, acceptance and updates. Native build/integration tests remain mandatory. |
| Update release identity and redeploy | Engine/package/desktop/launcher/installer identities are 0.3.0. Versioned immutable release, signed update and public-delivery workflows are required. |
| Use available H1 sources and older report without inventing a baseline | Private indexing and independent representative source probes were rerun. Different-period historical totals are not treated as current financial answers. |
| Anna chooses local, private server or hosted AI | Settings-controlled profiles, endpoints, credentials, role assignments and network policy; optional managed local inference and declarative protocol extensions. No cloud fallback. |

## Original user stories and earlier gaps

| Requirement | Functional implementation / evidence | Acceptance boundary |
|---|---|---|
| Windows desktop, one installation, bundled application runtimes | C#/.NET 10 WPF, private Python runtime, installer/build/integration gates | Local model weights remain separately chosen/imported/downloaded. |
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
| Live provider acceptance | User-configured connectivity test and synthetic known-answer audit; real local inference evaluation recorded separately | Protocol compatibility and one selected model's results do not prove all hosted/private/local models. |
| Online/offline updates, rollback, retained credentials/history | Ed25519 signatures, hashes, native update recovery, actual 0.1.0 and 0.2.0 upgrade/delivery gates | Windows-trusted publisher identity additionally requires a CA-issued Authenticode certificate. |
| Decades of maintenance and model replacement | Modular adapters, data separate from program files, authenticated updates, persistent model-independent memory | No guarantee can be made for unknown operating systems or protocols a century from now. |

## Additional requirement 1 — dynamic settings

| Requested capability | 0.3.0 implementation |
|---|---|
| Add/remove profiles; own keys; custom endpoints; private VPS/server/local services | Existing functional controls retained with DPAPI credential storage and explicit network restrictions. |
| Model discovery, dropdown and manual model IDs | Provider catalogues, pagination, complete/incomplete status, cache and configurable refresh; manual entry remains available. |
| Automatic model-specific capabilities | Returned metadata is mapped to known controls; custom metadata paths supported; supported/unsupported/unknown evidence retained. Undocumented capabilities remain unknown. |
| Reasoning effort, thinking budget, temperature and advanced parameters | Protocol-specific settings and declarative extensions; unsupported options produce visible failures. |
| Every future provider/model/parameter | User-defined compatible protocol mappings and model IDs are functional; incompatible new transport or semantics still require an adapter. No universal future guarantee. |
| Different models for agent roles | Independent planner, verifier and repair assignments remain functional. |
| Connection and interpretation tests | Connectivity test plus actual synthetic audit checked against a separate saved-workbook oracle. |
| Continuous catalogue refresh | Timer in the actual desktop, configurable interval, cached data and explicit refresh errors under network policy. |
| Local runtime installation/import | Integrity-checked official runtime download or local archive import, confined extraction, startup/shutdown/status and interruption handling. |
| Local model download/import/list/delete/use | Model-management engine and UI; selected model profile created with a loopback endpoint. No fixed model identity. |
| Hardware-aware worker suggestion and automatic selection | Measured CPU/memory/container limits, explicit reserve/per-worker heuristic and visible unknowns. New installations default to selecting the recommendation at each new audit; existing manual preferences remain unchanged. The running audit records and retains its selected worker count through model switches and resume. |
| Model changes during active audit | Supervised pause, sanitized revision history, same run identity, preserved receipts and attempts, remaining shared budgets. Invalid settings do not cancel good work. |
| Settings after interrupted switch | Pending transaction is visible; ordinary resume blocked until desired configuration is explicitly reapplied. |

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
| Export/import/backup/delete | Integrity-checked package and artifact manifests; path/lineage/schema validation; imported copies require approval; deletion removes unreferenced retained artifacts. |
| Offline operation and provider independence | Local SQLite/artifacts, no training or provider-hosted memory dependency. Retrieval obeys the audit's selected AI network policy. |
| Survive application/model changes | Private data directory separate from application files; model-switch tests and native rollback/re-upgrade memory-preservation gate. |
| Memory failure cannot invalidate already completed calculations | Optional post-publication learning remains supervised, with a durable pre-deadline financial-completion check. |
| Improve accuracy rather than merely accumulate data | Current-source recomputation, independent checks and explicit trust/scope gates; no claim that more remembered entries automatically prove better financial correctness. |

## Single Windows installer and processor architecture

| Requested behavior | Implemented path | Acceptance boundary |
|---|---|---|
| One installer without requiring Anna to identify the processor | Universal Setup contains both portables and selects the native Windows architecture by default | Revised native x64/ARM64 and universal-installer gates are pending for this candidate. |
| Native x64 and ARM64 application, private engine and dependencies | Architecture-specific build hosts, PE checks, runtime diagnostics, app-local CRT and installed WPF audit oracle | Binary labels and cross-compilation alone are not native execution evidence. Native ARM64 requires Windows 11 22H2+ and Windows .NET Framework 4.8.1. |
| Optional compatible manual selection | Explicit x64-on-ARM64 choice with a mandatory emulated installed-audit and same-directory migration gate | No automatic emulation fallback; compatibility execution is never labelled native ARM64. |
| Reinstall without mixed native libraries or lost audit data | Owned program-subtree replacement, obsolete-extension check, separate user-data sentinel and unowned-directory rejection | Architecture changes require the installer; ordinary updates/rollback retain the installed architecture. |
| Clear unsupported-platform behavior | x86, ARM32, RISC-V, unknown architectures and incompatible manual choices are rejected | No claim of support for processors or Windows versions without an implemented and executed payload. |
| Live guidance with Anna's own choices retained | Hardware guidance refreshes while its Settings page is open; model catalogues refresh on the selected interval. Anna can choose automatic worker selection, apply a recommendation once, or enter his own settings. | Current audit inputs and execution limits remain captured for reproducibility; an explicit model switch preserves successful work and spent budgets. |

## Items that cannot truthfully be marked universally green

1. Every conceivable future instruction, source format, provider protocol or model parameter.
2. All Excel functions, VBA/macros, add-ins, external data connections and workbook behavior.
3. Complete professional correctness of all actual branch reports without successful live execution and a matching accepted baseline.
4. Runtime performance on hardware that has not been measured.
5. Windows-trusted publisher certification without the required certificate/private-key access.

These boundaries remain visible rather than being converted into simulated success. The release implements the listed functional paths, preserves prior supported behavior, and provides stronger evidence and acceptance controls.
