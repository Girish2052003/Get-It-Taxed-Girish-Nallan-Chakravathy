# Everyday learning and reliable background work implementation plan

**Goal:** Complete the nine requested learning workstreams inside the unpublished 0.5.0 release, using the existing AICL service and registered algorithms.

**Architecture:** The WPF and Avalonia desktops send bounded, permitted interaction events to the private engine. The existing scoped learning database, algorithm registry and evaluated-model lifecycle remain the common foundation. Behavioral preferences never become evidence of financial correctness.

**Tech stack:** Existing Python 3.12 private engine, SQLite, C#/.NET WPF and Avalonia. Existing offline library-pack admission and JSON-only model state.

**Specification:** The user's 10 December 2026 nine-workstream request, alongside `docs/specs/requirements.md` and `docs/specs/interfaces.md`.

## Global constraints

- 0.5.0 is not published as of the initial inspection. The current native build contains Windows database-handle failures; it cannot yet establish release readiness.
- Preserve editable templates, providers, models, settings and the complete source catalogue. No company, annexure, period, filename or financial threshold is built into learning policy.
- Behavioral collection is independently optional, local, scoped and limited to declared non-sensitive event fields. No keylogging, passwords, API keys, raw report figures or unrelated computer activity.
- Current source evidence, exact arithmetic and independent financial checks remain authoritative. Imported learning does not inherit verified financial trust.
- Test changed behavior and its dependencies during development. Run the required release gates once the integrated source is ready; never disable a failing gate.
- This implementation provides executable contracts and measured acceptance. It is not a universal mathematical proof of future personalization or financial accuracy.

## Review focus

- Revoked permission and namespace changes must stop collection/reuse across old sessions and captured runs.
- Interrupted, timed out and failed training must remain retryable without falsely advancing training progress.
- Later source files and rows must become eligible within bounded memory, with partial coverage stated honestly.
- A correction or an edited workbook must remain a proposal until its method and current evidence are checked.
- Windows must release SQLite handles on success, failure and corrupt-storage paths.

## Tasks and file ownership

- [x] **1. Ordinary app use and assistance:** Add `intelligence/behavioral.py`, extend the learning configuration/service and shared desktop event helpers. Show suggestions in the existing pages; test consent, payload validation, namespace isolation and preference feedback without visiting Learning.
- [x] **2. Durable background training:** Add `intelligence/background.py`, extend training progress transactions, and bind its lifecycle in `service.serve`. Test idle/resource deferral, cancellation, recovery and promotion only after successful evaluated training.
- [x] **3. Outcome attribution:** Extend `intelligence/orchestrator.py` and `integration.py` with decision-specific contribution receipts. Test that unconsumed candidates and unrelated successful audits receive no invented credit.
- [x] **4. Source population coverage:** Add `intelligence/source_index.py` with bounded sampling, incremental persistence, rotation and version/hash invalidation. Test large populations and late evidence; preserve the complete financial inventory.
- [x] **5. Report review and corrections:** Add a private review service, ordinary History/Reports controls and workbook-difference review. Bind approved method learning to independently checked evidence; test changed-input refusal, explicit approval and absence of replacement-number training.
- [x] **6. Optional ML provisioning:** Build hardware/capability guidance around the registry and library-pack validator. Provide explicit import and authorized download/install paths with integrity/platform checks and offline behavior. Test unsupported hardware, bad archives, cancellation and authorization.
- [x] **7. Strategy and parameter learning:** Extend the orchestrator with recorded strategy identities and measured contextual selection, plus on-demand investigation calls within existing budgets. Test strategy feedback, availability and bounded requests.
- [x] **8. Long-term resilience and portability:** Preserve export/import trust reset, drift/rollback and retention. Add safe feature-contract handling and invalidation for the new event/index/job state. Test namespace/reset/restart boundaries and SQLite cleanup.
- [x] **9. Longitudinal benchmark and financial regression:** Add repeatable learning-on/off trials with chronological evaluation and independently defined correctness checks. Report recommendation utility, missing evidence, elapsed time, calls/tokens, repairs, interactions and resources where actually measured; retain explicit unknowns. The release workflow retains the existing financial and native installation gates; their live results establish deployment, separately from this completed implementation checklist.

## Execution and release

The implementation is divided across independent backend, desktop and source/strategy workers. The primary worker owns application bindings, report review, provisioning, integration evidence and release publication. Shared file ownership is explicit. No intermediate push should launch a duplicate full build. Recheck the remote head before publication, preserve concurrent work, and bind release receipts to the final source revision.
