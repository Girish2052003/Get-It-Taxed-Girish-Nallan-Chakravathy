# Get It Taxed corrective release implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement and review the tasks. The user authorizes continuous implementation and redeployment.

**Goal:** Close the reproduced financial correctness and functionality gaps, test against private H1 evidence, and publish version 0.2.0 with a working update channel.

**Architecture:** Keep the Windows application and bounded orchestration. Add independently reconciled relational sources, a separate requirement inventory, bounded template contexts, safe annotated workbook publication, and shared execution/publication repair limits. Maintain exact input identity throughout planning, execution and release.

**Tech Stack:** C#/.NET WPF, private Python, DuckDB, SQLite, OOXML, signed GitHub releases.

**Spec:** docs/specs/original-acceptance.md plus docs/specs/requirements.md.

## Global Constraints
No company/branch/annexure/filename/threshold/column-position/period-specific logic. Initial execution + at most 3 repair attempts per logical task, persisted across restart. Stop immediately on verified success. Only verified upstream values may feed downstream calculations. No silent zeros, fabricated missing evidence, or silent cloud fallback. All financial quantities use decimal strings and explicit rounding. Client H1 data remains outside the public repository.

## Review Focus
- Two compatible source files contain 100 and 200: 100 cannot be verified as the complete 300 population.
- A planner marks a requested count blank: independent requirement ownership must reject the omission and retain a repairable task.
- A styled 68,643-cell workbook: compacting blank cells must preserve every instruction and requested target while bounding every request.
- A required scalar fails with an old 777: the saved report must not display 777 as its current value.
- A grouping/join grows an output: correct dependencies, exact geometry, source row identities and stale-tail cleanup must survive publication and repair.

## Task 1 — relational evidence and independent reconciliation
Files: execution.py, contracts.py; new relations.py and focused relation tests; docs/specs/relational-api.md.
Consumes current inventory, exact quantities and scope. Produces relational query support and exported shape/width helpers used by publication and planning. Preserve legacy single-table calls only when their population is complete; omitted compatible partitions fail closed.
- [x] Reproduce omitted-partition and grouped-output cases in executable tests.
- [x] Implement declarative union, renamed-field mapping, typed keyed join with cardinality and unmatched-row accounting, grouping and aggregate filters; no model SQL.
- [x] Independently reconstruct source membership, join pairs, duplicates, groups and exact outputs.
- [x] Test cross-file row-number collisions, aliases, empty populations, missing fields, duplicate identifiers and tampered provenance.
- [x] Document final interfaces, run focused tests and provide a reviewable diff.

## Task 2 — requirement compiler and bounded context
Files: planning.py; new requirements.py/context module, focused tests and compiler API docs. Do not edit execution.py/service.py.
Produces requirement manifest independent of the task proposal and checks each requirement-to-output mapping. Compact all blank formatting losslessly as ranges. Supply paged source schema families/details; never truncate silently. Scope includes normalized dates and evidence references.
- [x] Reproduce blank-classified count and oversized worksheet requests.
- [x] Compile independent requirements before tasks, reject dropped outputs, and persist reviewed artifacts/checkpoints.
- [x] Partition meaningful worksheet content and source metadata with explicit context bounds and resolution of cross-sheet references.
- [x] Mutate sheets/columns/headings/settings/thresholds/periods and verify fresh contracts. Exercise actual private master context sizes without publishing its contents.
- [x] Coordinate relation schema with Task 1 and calendar functions with Task 3; run focused tests and provide review diff.

## Task 3 — calendar/formula primitives and workbook evidence
Files: expressions.py, workbooks.py; new calendar_math.py and formula tests. Do not edit service.py/execution.py without coordination.
Produces parse_period(text), add_months(ISO, months, end_of_month=False), resolve_date_bound(value, scope), broader checked scalar/range/date functions, and write_report annotations/hyperlinks. Root owns removal of unresolved values at final gate.
- [x] Test month ends/leap years, explicit/inferred year ranges and ambiguous/inverted dates without a hardcoded expiry interval.
- [x] Extend exact/independent expressions and Excel functions with preserved formula text; keep unsupported semantics explicit.
- [x] Publish per-cell annotations and local evidence hyperlinks, preserve existing OOXML parts and static structure, and test link integrity/injection resistance.
- [x] Run focused tests and document APIs for root/other tasks.

## Task 4 — integration, final verification and bounded repairs
Owner root. Files service.py, scheduler.py, ledger.py, workers.py, config.py and integration tests.
- [x] Integrate new requirement contract and relation output geometry in scope discovery, final accountability and formula dependencies.
- [x] Clear/annotate all unresolved financial outputs and add independently checked evidence navigation.
- [x] Put task-local publication checks inside each attempt; share the four-total-attempt budget with execution, repair declared dependencies from checked inputs, and invalidate dependent receipts safely.
- [x] Add end-to-end cases for all five reported failures, cancellation, resume, schema mutations and large catalogs.

## Task 5 — operating update channel and new release identity
Owner root, later delegate bounded maintenance work. Files packaging, scripts, build workflow, publisher metadata, updates.py/config.py and desktop.
- [x] Version application/protocol-compatible engine/installers as 0.2.0; preserve v0.1.0 assets.
- [x] Build/test installer and upgrade/rollback from 0.1.0 on native Windows.
- [x] Generate a deterministic signed package outside Git; publish public signature/manifest metadata, reconstruct/verify it in a publisher workflow, upload the exact .gitu and publish a signed stable feed.
- [x] Configure the real feed default; implement optional certificate-backed Authenticode pipeline and report certificate availability accurately.

## Task 6 — original requirements acceptance and delivery
- [x] Inspect and index private H1 contents; identify template, sources and accepted baseline from actual evidence.
- [ ] Run private acceptance and live provider tests when supplied; never synthesize an accepted baseline or key.
- [x] Independent task and whole-branch review with concrete adversarial cases; fix material findings.
- [x] Run full regression suite and native packaging gates, publish immutable tested revision and artifact hashes.
- [ ] Save installer/portable/update/validation handoff and original-goal closure matrix. Keep unresolved external evidence visible.

## Measured release checkpoint

The application release is `v0.2.0`, source commit `58d0068804fc4270e8b0472d641f9628a1a756da`. The local suite passed all 166 tests with the private master enabled. Both Linux and native Windows gates passed in [release workflow 48172910609](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48172910609); public CI excludes the private-template capacity input. The installer, portable release and eight native recovery cases passed. The signed update contains 1,326 authenticated application files. The separate published-0.1.0 upgrade and online-feed activation remain gated by `publish-update.yml`.

Eight private population probes matched 36,902 physical detail records, 199 groups and 398 count/quantity comparisons against independent original worksheet XML. This is representative source validation, not a full live-model audit. The supplied historical workbook includes earlier-period schedules and an overlapping May2026 stock-count date; it is not established as the accepted baseline for the entire six-month source scope. Live model credentials and a CA-issued code-signing certificate were not supplied. Full arbitrary Excel/VBA semantics remain outside the implemented function contract. These boundaries keep full original-goal acceptance open.

The authenticated publisher workflow [48174884860](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48174884860) passed public reconstruction, five native published-0.1.0 upgrade/rollback stages, immutable update upload and stable-feed activation. The authenticated update SHA-256 is `ca2ef4f90a8cd3c9643b88f37a482ac2f67c7eb14de6765b38b1983b4553c3df`. A separate native distribution workflow exercises the original application’s actual public feed and download path.
