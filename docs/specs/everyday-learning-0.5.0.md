# Everyday learning: nine-workstream implementation contract

This is the 10 December 2026 extension to [AICL](aicl-0.5.0.md). Version 0.5.0
was not published when this work began, so the extension uses that release.
The existing registry, private store, evaluated models and audit checks remain
the foundation. Each row maps a requirement to executable code and a check.
The [user guide](../LEARNING.md) explains the ordinary controls.

| Workstream | Main implementation | Executable acceptance |
|---|---|---|
| Ordinary-page behavior and assistance | `intelligence/behavioral.py`; shared desktop `MainWindow.Behavior.Shared.cs`; both framework views | `test_behavior_background`: opt-in, strict fields, atomic/deduplicated batches, stale scopes, actual navigation/settings/model fitting and prediction; desktop adaptive probe without visiting Learning |
| Resource-aware durable training | `intelligence/background.py`, `store.py`, `learning.py`; `service.serve` | Idle/CPU/RAM/battery/audit gates, actual background thread, subprocess completion queue, cancellation and restart; unsuccessful work cannot advance its training cursor |
| Outcome attribution | `intelligence/integration.py`, `orchestrator.py`, `strategies.py` | `test_continual_source_strategy`: candidate-use and exclusion receipts, per-algorithm contribution, no blanket success reward, repeated receipt protection |
| Population-wide source learning | `intelligence/source_index.py` and integration | Rotating files/tables, row cursors and full-range probes, reservoir/novelty selection, changed-file reset, scoped sparse lookup and item/byte limits; financial source inventory retained |
| Inline checked corrections | `report_review.py`, `learning_context.py`, root service; desktop correction controls | `test_report_review`: real original and follow-up audits, rejected invented replacement count, input/context binding, branch scope, approval/revocation, exclusive mutation ownership |
| Optional dependency/model provisioning | `intelligence/provisioning.py`, `library_packs.py`; native catalogue builder; desktop controls | `test_ml_provisioning`: explicit consent, offline import, authorized discovery without code download, runtime filtering, hash mutation, bad archive/cancel/restart; native pack admission and worker smoke in CI |
| Learned strategy/order/parameters; on-demand capabilities | `strategies.py`, registry/adapter parameter declarations, planning/repair contracts and worker integration | Exact strategy identities, bounded generated combinations, contextual observations, stateless parameter search; investigation receipts within current budgets and legacy protocol preservation |
| Resilience and portability | Scoped store/jobs, compatibility quarantine, compaction, existing export/import and memory revocation | `test_behavior_background`, `test_intelligence_lifecycle`, existing migration tests: interrupted work, privacy off, derived-model withdrawal, old feature quarantine, retained evidence, imports without inherited financial authority |
| Longitudinal gain and financial non-regression | `scripts/benchmark_lifelong_learning.py`; required CI engine job | Future-session recommendations are scored before labels; separate on/off stores; eight actual financial trials against independent expected cells; required full financial/native/update gates retained |

## Consent and data meanings

Behavior collection is off initially. It is independent of verified audit
learning. Allowed events contain finite page/action names, random identifiers,
bounded duration, selected safe setting enums and hashes of offered local-model
identities. They cannot carry arbitrary form text, file paths, keys or report
values. App input handlers update an idle timestamp without retaining key or
pointer content. The system does not observe other applications.

Implicit preferences teach personalization only. Operational failure and time
are contextual measurements. Verified financial learning still requires the
original independent audit/memory receipt checks. A frequently chosen action,
prediction or fast algorithm cannot become a financial label. Current global
opt-out overrides optional work in captured audits while leaving their financial
evidence and remaining budgets intact.

The UI returns suggestions and setting/model hints in existing views. It does
not silently rewrite forms, reorder required work, apply a provider or weaken
checks. Cold-start suggestions say they have no evaluated preference model.
An old response is discarded if its page, selection or workspace changed.

## Durable work and compatible state

The private engine hosts the scheduler only while the application is open. It
has separate inference and training workers. A durable job identifies its scope,
capability and target feedback position. Success is written only after fitting
and evaluation complete under current permission/resource checks. Failed,
cancelled, deferred and interrupted states remain distinct. Retries are bounded.
New feedback can create a later job; cancellation does not erase audit evidence.

Optional library mutation first excludes and stops training, waits with a bounded
deadline, and closes inference. A failed quiescence wait changes no library files.
Feature-contract mismatches quarantine models instead of interpreting them as a
new format. Compaction retains evidence needed by live models and pinned runs.
Hashed replay receipts survive pruning so an old acknowledgement cannot reteach
an event. Source indexes are rebuildable caches, excluded from portable trust.

## Population and attribution limits

The advisory inference population remains bounded. Rotating strata, incremental
row progress, probes across a table and novelty/reservoir choices give later
records a path into the index. Receipts state sampled or partial coverage.
There is no claim of constant-time coverage of millions of rows or lossless
neural understanding. The complete financial catalogue and independently
evaluated operations decide which source rows contribute to a report.

A reward is tied to the exact decision, output candidate, consumed/excluded
evidence and strategy. It can describe verified use, pairwise order or explicit
usefulness. It does not claim that one method caused a lower total audit time,
saved model calls or established financial truth. Parameter exploration uses
the installed adapter's declared values; evaluated model parameters remain bound
to that model. New investigation calls are included in existing request/context
budgets. Older runs retain their original contract.

## Correction authority

A report review is initially pending. It preserves the published report and an
optional private edited-copy snapshot. Its answer-free explanation enters a new
audit as a proposal, scoped to the original company/branch/period and committed
template/source inputs. The original task attempts are not reset or relabelled.

Approval requires a distinct verified investigation, independently checked
publication/evidence/input receipts, an exact edited-report comparison when a
copy was supplied, and explicit method approval. A mismatching expected count
is rejected. Approved method records retain their provenance. Withdrawing
approval revokes both the corrective entries and ordinary run entries admitted
by that approval, including dependent learned models.

## Optional library distribution

The catalogue builder runs on each actual native process architecture. Its
editable distribution policy and installed registry determine the CPU groups.
It accepts binary wheels only, constructs the dependency closure, validates a
pack and executes adapter API checks in a clean private worker. Only successful
packs enter the published catalogue; missing binary distributions have reasons.
Neural libraries and trained weights can still be supplied through explicitly
authorized custom/local packs and asset directories. A small synthetic API check
does not establish useful pretrained semantic quality.

The app loads published metadata only after an explicit online request. It offers
matching platform/Python packs, then asks separately before installation. It
checks the selected archive hash and existing platform/native/file rules. A
custom publisher URL or offline catalogue remains an explicit trust choice.
There is no silent download, source compilation, forced GPU or provider switch.

## Evidence boundary

The longitudinal workload tests one controlled preference pattern and the
independently authored financial fixture. It reports real timing and host
resource observations, but unobserved child peaks and human effort remain unknown.
Its authored plan uses no provider calls, so zero calls do not show paid-API
savings. Real-client acceptance remains a separate input/report comparison.

These are executable contracts and measured regressions. They are not a formal
mathematical proof of all future user behavior or financial accuracy. The final
source-bound native, historical-update and public-download receipts determine
whether the packaged release actually passed deployment.
