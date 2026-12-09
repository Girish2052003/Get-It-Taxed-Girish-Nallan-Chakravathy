# Get It Taxed Story Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Continue the existing candidate and remove reproducible obstacles to dynamic, independently verified audit execution.

**Architecture:** Preserve the current C# desktop, private Python engine, declarative plans, independent verifiers and retained audit state. Correct the bounded planning and filesystem boundaries, then exercise the complete production pipeline with separately labelled evidence.

**Tech Stack:** Python 3.12, standard unittest, SQLite, OOXML, C#/.NET, GitHub native build gates.

**Spec:** `docs/specs/story-continuation-2026-12-09.md`, `docs/specs/requirements.md`, `docs/USER-REQUESTS-0.4.0.md`.

## Global Constraints

- No company, branch, annexure, filename, threshold, column-position or period-specific production logic.
- Financial values use decimal strings and explicit rounding. No eval/exec, AI-generated code execution, or unrestricted SQL from a model.
- Initial execution + at most 3 repair attempts per logical task, persisted across restart. Stop immediately on verified success.
- No silent zeros, fabricated missing evidence, or silent cloud fallback.
- Private source data stays outside the public repository; commit synthetic fixture generators only.
- Windows/Linux are this round's platform priorities; certification, Apple expansion and continuous model retraining are excluded.
- Evidence must distinguish local synthetic, actual-source, live-provider, native-device and deployment results.

## Review Focus

- Large sets of individually small same-target instructions must not escape paging and abort all planning.
- Conflicting independent interpretations must preserve explicit ambiguity and unrelated valid work through recovery.
- A stalled filesystem probe must not block hardware discovery or bypass an audit deadline.
- A resumed audit whose output directory has been redirected must not overwrite its source evidence.
- Benchmark success must require the actual saved workbook and complete source population, not just an in-memory result or invented counts.

---

### Task 1: Resilient independent requirement interpretation

**Files:** `engine/getittaxed/planning.py`, `planning_context.py`, `planning_recovery.py`, `requirements.py`, focused tests under `engine/tests/`.

**Interfaces:** Preserve `Planner.build` and saved manifest/recovery contracts. Paged documents retain original requirement IDs, citations, target ownership and exact population. Explicit ambiguity/failure is unresolved, never verified.

- [x] Reproduce oversized combined target records, conflicting independent layouts and independent-page failure with executable regressions.
- [x] Page oversized target requirement groups and require full reads by both planning/review roles.
- [x] Preserve independent successful pages and explicit failed/conflicting declarations through recovery and restart, retaining budgets.
- [x] Verify focused planning/recovery suites and the ordinary audit path.
- [x] Review exact changed behavior and document finite evidence.

### Task 2: Bounded hardware and resumed filesystem validation

**Files:** `engine/getittaxed/hardware.py`, `hardware_devices.py`, `architecture.py`, `service.py`, focused hardware/source/runtime tests.

**Interfaces:** `discover_hardware(data_dir)` keeps version-1 observations. Separate recognized observed architecture from an admitted installable payload. Resume keeps retained snapshots but validates the current output location.

- [x] Reproduce blocking/malformed storage observation and resumed-output containment gaps.
- [x] Isolate storage path resolution, ancestor lookup and disk usage in a bounded child.
- [x] Report recognized unsupported Linux processor observations without admitting unsupported packages or asserting unmeasured emulation.
- [x] Check publication destination on every invocation inside the existing watchdog; permit retained runs when original files are absent.
- [x] Run focused hardware/architecture/resume regressions and review failure behavior.

### Task 3: Complete financial workload evidence

**Files:** `scripts/benchmark_unique_workbooks.py`, a complete-audit benchmark script, focused benchmark tests, `docs/validation/` receipts.

**Interfaces:** Reuse existing corpus generator and normal `Application` audit path. Independent oracle reads source OOXML and saved output; imported-plan mode is explicitly labelled and is never a live-model claim.

- [x] Recover actual private template/source inputs outside Git and inspect current requirements/source extraction.
- [x] Extend measured scale validation through planning/execution/publication and independent saved-workbook reconciliation, with editable workload size/resource limits.
- [x] Exercise changed template names, columns and thresholds; preserve legitimate duplicates and missing/unreadable distinctions.
- [x] Run feasible local workloads; record actual resource limits instead of claiming an unrun million-file/GPU/device result.
- [x] Retain measured local live-model attempts and their incomplete outcomes. Complete actual-input live acceptance remains open.

### Task 4: Workbook compatibility and source observability

**Files:** workbook/source feature inspection modules, focused tests and interface documentation chosen after inspection.

**Interfaces:** Detect concrete unsupported workbook dependencies; preserve original parts and current report semantics. A preserved macro/add-in is not an executed or verified dependency.

- [x] Inspect existing compatibility gaps and select reproducible cases that affect financial acceptance.
- [x] Implement feature inventory and explicit unsupported handling where current code could accept incomplete/stale evidence.
- [x] Add independent workbook fixtures and verify unchanged static parts.
- [x] Review the change against current ordinary audit and report preservation behavior.

### Task 5: Integration, native gates and delivery

**Files:** affected CI/credential/runtime checks only when a specific observed failure requires a fix; final acceptance register in `docs/`.

**Interfaces:** Exact-source build/test receipts, unchanged signed-update identity and retained user data.

- [x] Run baseline tests, focused integration regressions and complete saved-report demonstrations.
- [x] Run the final local engine suite on the frozen application and tests. At `9f22403`, 1,093 passed and 17 skipped out of 1,110 in 196.366 seconds.
- [ ] Check latest Windows/Linux native gates and diagnose actual job failures.
- [x] Review business-input dynamicity and reconcile all reviewed branch histories.
- [x] Verify ancestry for all 23 reviewed heads and preserve the three historical release tags.
- [ ] Consolidate the tested source onto main and verify exact-SHA branch cleanup before deployment.
- [ ] Report implementation and evidence separately from unavailable provider/hardware/professional acceptance. Publish a release only if its actual gates pass.
