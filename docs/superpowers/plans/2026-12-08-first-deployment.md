# First Deployment Implementation Plan
> For agentic workers: use subagent-driven-development, with parallel ownership per explicit user autonomy and runtime delegation requirements.
**Goal:** Build a real Windows audit application, execution engine, provider configuration, evidence reports and installer with measured tests.
**Architecture:** WPF desktop talks over private JSON stdio to bundled Python; checked declarative plans drive isolated workers and exact arithmetic. SQLite persists runs; immutable evidence and output commit keep concurrency safe.
**Tech Stack:** C# .NET 10, Python 3.12+, DuckDB, SQLite, OOXML, cryptography, Inno Setup.
**Spec:** docs/specs/requirements.md and docs/specs/interfaces.md.
## Global Constraints
No company/annexure hardcoding. Three repairs maximum after initial attempt. No unverified outputs, silent cloud fallback, secret logs or confidential repo data. User authorized development, repository sync and deployment packaging.
## Review Focus
- Correct behavior after crash between execution and verification (task 1).
- Unknown source formats and missing evidence distinction (task 2).
- Offline mode and credential leakage (task 4).
- Invalid sheet references, decimals and cycles (tasks 1/2/4).
- Failed/tampered update and active-run update attempts (tasks 3/4).
## Tasks
### Task 1: Contracts, exact expressions, persistent execution and dependency scheduler
- [ ] Implement ledger, safe arithmetic, DAG, independent verifier gate, isolated attempts, time budgets and cancel/resume.
- [ ] Test retries 0/1/2/3/exhausted, dependencies, cycles, hung worker, restart and decimal boundary cases.
### Task 2: Template/source inventory, evidence execution and faithful output
- [ ] OOXML snapshot/diff/patch, source catalog and supported format readers, query executor and independent verifier.
- [ ] Test additions/deletions/renames, source order changes, branches, duplicates, zero/missing, formulas and provenance.
### Task 3: Native desktop experience
- [ ] WPF audit/configuration/history/updates screens, private engine process, credential input, cancellation/progress, model setup.
- [ ] Build Windows project and include clean launch smoke mode.
### Task 4: Gateway, planner, orchestration, secure updates, release integration (root)
- [ ] Capability-aware provider adapters, offline network policy, encrypted credentials, planner/semantic verifier and schema validation.
- [ ] Run pipeline: immutable snapshots, branch tasks, cell ledger, final gate, export and reports.
- [ ] Signed updates/rollback and diagnostics. Installer + CI Windows builds, synthetic demo and acceptance matrix.
- [ ] Independent whole-branch review; resolve material defects; publish tested package and exact limitations.
