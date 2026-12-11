# Get It Taxed 0.6.0 implementation and release plan

## Authority and scope

Girish authorized implementation and deployment on 11 December 2026. The two
complete supplied designs are retained in `docs/specs/v06-alia-architecture.md`
and `docs/specs/v06-three-modes-architecture.md`. Their 25 ALIA workstreams and
120 mode requirements are individually registered in `docs/specs/v06-traceability.json`.
These design documents describe requirements; their proposed outcomes are not
measured results. Existing `requirements.md`, `interfaces.md` and `AGENTS.md`
continue to bind the implementation.

The published baseline is v0.5.0 source `114926135f6aaeeeb7cc184506873f4310a7cdb4`.
Development starts from `e045d98c9d2557b958cca7b06287963aeeea22b3` in the isolated
`feature/alia-0.6` worktree. Existing release evidence is a regression baseline,
not evidence for the changed source. Release completion requires native gates
and published delivery verification for the final source.

## Invariants

1. AICL remains the one intelligence service. ALIA extends its store, registry,
   evaluation, resource policy and model lifecycle. Existing algorithms remain.
2. All modes use the current source readers, typed operation contracts, exact
   arithmetic, independent verification, durable scheduler and publication gates.
3. Full deterministic execution makes zero generative provider or agent calls,
   including planning, repair, model discovery and hidden legacy API hooks.
4. Hybrid escalation is limited to identified requirements. Accepted independent
   work survives unavailable AI, cancellation and restart. Full agentic planning
   keeps its original AI-led workflow and gains bounded deterministic tools.
5. Unknown interpretation, unsupported operations, missing evidence and source
   processing failures remain distinct. No guessed financial values or silent
   substitution is acceptable.
6. User, organization, company and branch boundaries apply to learned state.
   Existing privacy refusals survive upgrade; persistent activity and optional
   downloads require visible authorization. No unrelated computer monitoring.
7. Inputs, approved method contracts, models, mode and execution limits are pinned
   for each run. Optional background changes cannot mutate an active audit.
8. Every logical task retains the existing initial attempt plus at most three
   repairs, across restart and model changes. Only verified dependencies flow on.
9. No private client workbook, credential, raw legacy script or generated code
   execution enters the public repository. Use synthetic fixtures.

## Work packages and owned files

### 1. Baseline, inventory and formal contracts

- Preserve the two complete source documents and their hashes; register every
  requirement with implementation, acceptance and evidence links.
- Inventory all effective legacy declarations, overrides, closures and patches
  before migration. Characterize safe reviewed semantics without starting its
  GUI, dependency loader or cloud hooks.
- Introduce versioned mode contracts; absent mode on a historical run means the
  existing agentic behavior. Do not change old run fingerprints opportunistically.
- Add a hard provider boundary for deterministic execution and immutable mode
  commitments to new run records.

### 2. Generic deterministic planning and shared operations

Owner: deterministic implementation agent; shared contract extensions: root.

- Implement `DeterministicPlanner` over the existing template/source inventories.
- Inventory every relevant sheet and cell, dynamic scope, formulas, references,
  thresholds, units and dates; compile understood requirements into version-1
  audit tasks. Retain explicit unresolved requirements for unsupported semantics.
- Reuse approved procedures only after binding current source and requirement
  evidence. ML supplies ranked candidates; it cannot certify financial truth.
- Preserve legacy exact measure, boundary, signed return and stock-date semantics
  through generic contracts. No company, annexure or fixed column logic.
- Add bounded sorting/relational capabilities only through the shared execution
  and independent verification path where demonstrated necessary.

### 3. Application mode integration

Owner: root, primarily `modes/`, `service.py`, `providers.py`, `workers.py` and
`runtime_configuration.py`.

- Route deterministic, hybrid and agentic planning to the shared scheduler.
- Use one requirement manifest and maintain provenance for every escalation.
- Limit hybrid AI planning/repair to eligible unresolved requirements. Preserve
  deterministic tasks and run them when providers are unavailable.
- Make deterministic tools available in the existing agent investigation protocol.
- Carry mode, learning snapshot and capability receipts into progress/history.
- Verify cancellation, restart, imported plans and model reconfiguration without
  weakening old identity, financial or repair-budget contracts.

### 4. Persistent ALIA runtime

Owner: runtime implementation agent; application/update integration: root.

- Implement the authorized per-user daemon and login supervisor, authenticated
  bounded local control, OS-level singleton ownership and durable recovery.
- Coordinate GUI and daemon through the existing background-learning scheduler.
  Foreground audit/maintenance leases preempt optional work.
- Add visible onboarding and independent controls; keep previous privacy choices.
- Extend trusted optional library provisioning with platform and byte budgets,
  durable reservations and offline fallback. Never arbitrary package installation.
- Quiesce persistent services for signed update/rollback and verify runtime version
  handshake. Closed-window work uses only previously authorized application data.

### 5. Cognitive ALIA extension

Owner: cognitive implementation agent; core dispatch/invalidation hooks: root.

- Add scoped evidence-backed graph relationships and dependent-state invalidation.
- Add evaluated cold-start assistance, task transfer, few-shot and workflow models,
  uncertainty and anomaly capabilities through the existing algorithm registry.
- Use grouped independent evaluation for bounded AutoML, parameter/strategy search
  and controlled experiments. Separate search data from final evaluation data.
- Provide contextual advice, predictive preparation, incremental index/cache and
  resource recommendations. Apply only authorized evaluated changes.
- Preserve existing models and rollback. Heavy optional methods remain subject to
  actual compatible assets and admission; no fabricated pretrained-model claim.

### 6. Desktop and operational experience

- Add the three clearly explained options to both WPF and Avalonia Home/Run Audit.
- Require provider setup only for operations using agents; deterministic mode must
  work offline with no profile. Hybrid must expose optional assistance availability.
- Show actual ML activity, requirement escalation, mode history and recommendations.
  Recommendations never silently switch the user's selected mode.
- Show onboarding and persistent-runtime controls in the ordinary application;
  learning must not require a separate visit to the Learning page.
- Preserve one-time installers, private runtimes and signed updates on all five
  current targets.

### 7. Acceptance and deployment

- Run focused tests for the changed contracts during development. Broaden only
  for concrete integration risks or required release gates.
- Instrument deterministic execution for zero provider and agent invocations;
  compare equivalent financial tasks across all three modes.
- Exercise malicious inputs, scope isolation, source population completeness,
  formula preservation, exact boundaries and non-fabrication failures.
- Measure enabled/disabled learning on held-out longitudinal workloads and retain
  correctness, duration, resource and assistance-utility results without inventing
  improvements. Test the stated scale tiers with their distinct scope.
- Run full required regression, native installation, migration, rollback, private
  runtime and signed update checks on the final source. Include v0.5.0 migration.
- Validate the traceability ledger against real code, tests and acceptance outputs.
  Publish v0.6.0 only after mandatory gates pass, then verify public release assets
  and stable update delivery. Retain clear evidence for any actual blocker.

## Progress recording

The JSON register records each requirement's current status and evidence. Parallel
agents report file ownership and exact APIs before crossing integration boundaries.
Commits preserve coherent changes. A passing test is recorded with its exact
command/source; planned or merely named capabilities do not count as completion.
