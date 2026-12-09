# Get It Taxed acceptance improvements implementation plan

> **For agentic workers:** Execute each owned task with reproduced failures, functional changes and independent verification. Root integrates and releases the checked result.

**Goal:** Implement the remaining practical gaps identified in both pasted v0.2.0 assessments and publish a new, consistently versioned Windows release with precise acceptance evidence.

**Architecture:** Retain the C# desktop, private deterministic engine, declarative AI plans and durable scheduler. Add independent blind requirement discovery, a separately implemented workbook acceptance comparator, broader Excel/source support and managed local inference.

**Tech stack:** Existing .NET 10/WPF, Python 3.12 sidecar, OOXML, Decimal, SQLite/DuckDB and protocol adapters.

**Spec:** `docs/specs/requirements.md`, `docs/specs/original-acceptance.md`, and the user's two complete v0.2.0 assessments.

## Global constraints

- No company, branch, annexure, filename, threshold, column-position or period-specific production rules.
- Initial execution plus at most three repairs per logical task; counters survive restart.
- Only verified upstream values feed calculations. No silent zeros, fabricated missing evidence, or silent cloud fallback.
- Keep private client files and credentials outside the public repository.
- Preserve original templates and source bytes, formulas, styles, visibility and unrelated workbook parts.
- Passing bounded examples does not establish all future instructions, all proprietary formats or future operating systems.
- The already accepted private sidecar architecture remains; Anna installs no programming dependencies.

## Review focus

1. A worksheet contains both a named table and additional records: all evidence must be inventoried once.
2. The planner overlooks a requested output: blind discovery and deterministic destinations must preserve it.
3. A formula references names, tables, shared cells or unresolved inputs: calculate supported forms without accepting stale values.
4. An accepted workbook differs in one required cell, formula cache, branch or period: full comparison must reject equivalence.
5. Local provisioning is interrupted or offline: preserve integrity, stop owned processes and never route to cloud.

## Task 1: Excel calculation coverage

**Owner:** excel_compatibility. Files: `expressions.py`, `formula_functions.py`, `workbooks.py`, narrowly `execution.formula_result` and `planning.attach_formula_dependencies`, focused new tests.

- [x] Reproduce unsupported audit-relevant functions and references.
- [x] Implement deterministic functions and checked named/table/shared references while preserving formula text.
- [x] Run literal-answer regressions and existing arithmetic/publication tests.
- [x] State native Excel/VBA and untested advanced-feature boundaries explicitly.

## Task 2: Source completeness and measured scale

**Owner:** source_completeness_scale. Files: `sources.py`, source-grid/scope/catalog/relation modules, source tests and `scripts/benchmark_sources.py`.

- [x] Reproduce records omitted outside declared Excel Tables.
- [x] Index residual regions without duplicate records; extend deterministic source format/encoding support.
- [x] Remove redundant identical-content cache work and run a measured physical-file inventory benchmark.
- [x] Independently verify inventory counts, source hashes and selected row totals; distinguish inventory scale from a full audit and from Anna's hardware.

## Task 3: Managed local inference

**Owner:** model_provisioning. Files: new `local_models.py`, provider/config modules, desktop local-model card, focused tests.

**Interface:** `LocalModelManager(data_dir, settings_getter, emit=None, settings_saver=None)`, `dispatch(method, params)` for `models.local.*`, and `close()`.

- [x] Reproduce absent UI provisioning and validate required official runtime APIs.
- [x] Implement verified runtime installation/import, model import/pull/list/delete, owned process lifecycle and saved local profiles.
- [x] Exercise real local transport/process boundaries, cancellation and offline restrictions.
- [x] Integrate asynchronous status and desktop controls without blocking the host.

## Task 4: Independent completeness and real-workbook acceptance

**Owner:** root. Files: `requirements.py`, `planning.py` outside formula dependency function, new `acceptance.py`, `service.py`, CLI and desktop acceptance integration.

**Interfaces:** blind inventory uses the verifier profile without the first proposal; `compare_workbooks(actual_path, expected_path, scope, ...)` reads both OOXML files separately and emits a persistent acceptance receipt.

- [x] Write omission tests where an initial planner misses explicit sum/count/table requests.
- [x] Combine grounded blind inventories without discarding differences; preserve checkpoint and repair limits.
- [x] Write whole-workbook comparison tests for missing/extra cells, wrong values, formula/cache differences, structure and scope mismatch.
- [x] Implement usable local baseline comparison and prevent a passed comparison from overwriting audit execution status.
- [x] Inspect available private inputs and run applicable probes without publishing client data.

## Task 5: Release and maintained identity

**Owner:** root. Files: packaging/workflows/version files, original-goal traceability and release notes.

- [x] Run complete engine tests, deterministic demo/oracle and desktop build (native release gates remain below).
- [ ] Review all agent changes and resolve failures before publication.
- [ ] Update every versioned application/installer layer and publish a new immutable release.
- [ ] Preserve pinned update publisher trust, sign the exact built payload and verify upgrade/rollback and public delivery on Windows.
- [ ] Report real results and precisely identify acceptance blocked by a live model, matching-period oracle or trusted publisher certificate.

No documentation-only status change closes a functional requirement. External prerequisites remain open until observed evidence exists.

## Accepted scope addition: dynamic settings and persistent learning

The user explicitly added both requirements during implementation; neither replaces Tasks 1–5.

### Task 6: Audit Memory & Learning

**Owner:** excel_compatibility for new memory modules/tests/UI; root for planner, repair and service integration.

- [x] Persist working, episodic, procedural, corrective and semantic knowledge locally across model/version changes.
- [x] Import historical templates, reports and sources with integrity/provenance; approve examples and extract reusable methods automatically.
- [x] Retrieve approved methods/corrections without historical financial answers or stale thresholds; current template and SOURCE remain authoritative.
- [x] Separate company-specific knowledge from explicitly approved deidentified global methods.
- [x] Implement review, correction, invalidation, enable/disable, export/import/backup/delete controls.
- [x] Prove changed thresholds, source hashes and companies cannot inherit previous answers or inappropriate lessons.

### Task 7: Adaptive configuration and safe model switching

**Owner:** model_provisioning for catalogue/capabilities/UI; source_completeness_scale for hardware facts; root for switching.

- [x] Refresh model catalogues on a configurable schedule under current network policy.
- [x] Read actual provider capability metadata; distinguish observed support from unknown capabilities without guessing from model names.
- [x] Recommend worker counts using observed CPU/memory constraints with editable user control.
- [x] Switch configured models in an active audit through a bounded pause and recorded configuration revision; preserve successful tasks, consumed budgets and repair counts.
- [x] Run a real local model acceptance sample separately from deterministic protocol doubles; record exact model/runtime identity and outcome.

## Accepted scope addition: native Windows architecture and automatic choices

The user's two numbered architecture additions repeat the same installer requirement. They add to the earlier scope. Real-time recommendations and compatible manual choices must coexist with captured audit inputs, bounded repair and reproducible execution limits.

### Task 8: Native Windows packages and universal installation

- [x] Build matching x64 and ARM64 desktop, stable launcher, private Python and native dependencies; validate their actual machine identity and imports.
- [x] Include the matching Microsoft C++ runtime locally and verify its publisher and architecture.
- [x] Assemble both exact tested portables into one installer with automatic native selection and an explicit x64-on-ARM64 option.
- [x] Retain legacy signed x64 update compatibility while selecting individually signed installed-platform entries for new clients.
- [x] Reject foreign-platform updates, rollback payloads, unowned installation directories and unsupported processor architectures.
- [ ] Pass native x64 and ARM64 engine, installed desktop and recovery gates for the final candidate.
- [ ] Pass universal automatic installation on both native architectures and explicit x64 migration/execution on ARM64.
- [ ] Publish immutable binaries, sign the exact two native payloads, test real older-client upgrades and verify public delivery on both native architectures.

### Task 9: Automatic resource and local-runtime selection

- [x] Select recommended workers for each new audit on new installations; retain existing manual preferences and allow an explicit override.
- [x] Refresh hardware guidance in the actual desktop and keep a running audit's selected limits through model switches and resume.
- [x] Select the managed model runtime from the measured native architecture and reject incompatible imported executable files.
- [ ] Exercise the actual official managed runtime's download, installation, startup, health, restart and shutdown on both Windows architectures.
- [ ] Preserve exact source/benchmark/model receipts and state failed or incomplete financial acceptance without converting it into a deployment claim.
