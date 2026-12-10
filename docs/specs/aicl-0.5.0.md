# Get It Taxed 0.5.0: learning that takes part in real work

Status: implementation contract. Completion needs executable evidence. This
extends the user's 10 December 2026 architecture and replaces the previous
round's exclusion of continuous statistical learning. Windows publisher
certification and Apple delivery remain outside this round.

The later [everyday-learning extension](everyday-learning-0.5.0.md) maps all nine
requested workstreams to code, ordinary desktop controls and executable checks.
It covers behavior, idle training, attribution, source coverage, report review,
optional provisioning, strategy learning, resilience and longitudinal evidence.

## The promise

Keep the current audit core, provider choices, memory, checks, repair limits,
source commitments and supported installers. Add a replaceable learning system
that runs on current evidence, records its decisions, learns from authenticated
outcomes and approved preferences, evaluates new models and can restore an older
model. Learning must never supply an old financial answer as current evidence.

## Coverage and evidence register

| Requirement | Implementation home | Required executable evidence |
|---|---|---|
| Twelve algorithm domains, real implementations | intelligence/algorithms | Every bundled adapter executes; distinguish trained, cold, unavailable and unsupported |
| Open capability registry | intelligence/registry.py | Registration, duplicate rejection, capabilities and availability |
| Measured single/ensemble/sequence selection | intelligence/orchestrator.py | Different contexts and measured outcomes change eligible selection |
| Offline first, no mandatory GPU/provider | algorithms and runtime policy | Baseline works with no network or optional dependencies |
| Learn from verified work and approved feedback | audit_memory and learning service | Authentic receipt and trust checks; pending/imported records cannot train |
| Durable online learning and replay | intelligence/store.py and learning.py | Restart, duplicate outcome, bounded retention, concurrent writes |
| Model versions, evaluation and promotion | intelligence/learning.py | Run/time separated holdout, bad challenger rejection, successful promotion |
| Drift, calibration and rollback | algorithms/reliability and learning.py | Changed distribution signals; older model restores; stale lineage invalidates |
| Separate organization/user/company knowledge | intelligence/store.py | Equal company names in different local namespaces cannot read each other |
| Current source and template authority | audit integration | Changed amounts/thresholds control current outputs with ML on |
| Actual document, layout, header and relation advice | intelligence/integration.py | Real source context requests produce bounded evidence-linked findings |
| Hybrid retrieval and learned memory ranking | audit_memory and learning_context | Ranking changes only after eligible evidence passes old trust gates |
| Planning, repair and worker capabilities | retained intelligence context | Real agents receive pinned findings; resume does not change inputs |
| Scheduling, hardware and configured provider advice | intelligence/integration.py | Bounds and configured routes retained; no silent provider switch |
| UI personalization and controls on both desktops | MainWindow.Intelligence.cs | Real EngineClient actions show algorithms, events, models, learning and rollback |
| Independently configurable and removable | intelligence configuration | Disabled path preserves existing core behavior and report values |
| Honest resource bounds and graceful fallback | orchestrator and worker | Timeout, absent adapter and bad output cannot fail a valid audit |
| Safe model files and extensible runtimes | store and adapters | JSON state, no pickle, explicit local assets, no mutation of signed app payload |
| Portable scoped learning and deletion | learning export/import | Imported models remain untrusted; deletion invalidates derived models |
| Native install and update compatibility | existing CI plus ML acceptance | Five native targets execute learning actions; historical upgrades and public delivery |
| Easy explanations and diagnostics | README and learning guide | Explain actual actions, limits, data sources and how to inspect/reset learning |

## Shared algorithm contract

Trusted adapters use `AlgorithmSpec` and `Algorithm` in
`engine/getittaxed/intelligence/contracts.py`. `fit` consumes JSON examples with
`x` features, `y` labels and a `group` (the audit/run identity). It returns JSON
state. `run` consumes current items/query/features and optional state and returns
scores, labels or capability-specific values with their meaning. Scores alone
do not establish financial truth. Optional algorithms advertise their exact
missing dependency or local model; a catalogue entry is not execution evidence.

The registry admits executable adapters, not package names supplied by a model.
The system selects among installed, authorized capabilities. It does not install
code into the signed application or silently download a model/library. Local
model assets stay outside the application payload and require explicit admission.

## Learning and trust

The operating system's per-user data directory is the outer local security
boundary. Within it, installation, organization, user and company namespaces
separate features, model versions and performance. A local namespace is not a
claim of cloud identity authentication or a finished global service.

Existing memory remains the source of historical documents and approved methods.
The new store holds bounded features, feedback, model state and algorithm results.
Only existing memory/receipt validation can supply verified financial labels.
Manual preference labels remain distinct. Failed attempts retain their category;
a timeout is not a negative financial fact. Models are evaluated on later audit
groups that were excluded from fitting. Self-predictions never become labels.

ML can suggest evidence, roles, matches, anomaly checks, priorities and settings.
It cannot remove source rows, discard legitimate duplicates, replace current
financial values, bypass independent checks, reset attempts, or change an active
run's retained context. Existing configured provider choices and network consent
remain in charge. A new recommendation is not permission for a provider switch.

## Delivery order

1. Implement algorithms, scoped store, registry, orchestrator and lifecycle.
2. Connect real audit and memory flows and both desktop interfaces.
3. Run focused behavioral and integration checks; record actual evidence.
4. Bump application version to 0.5.0 and run unchanged required build gates plus
   installed learning acceptance. Keep only the existing remote main branch.
5. Bind signed update metadata to the exact successful build, publish, and verify
   actual public update delivery. No success claim before those gates complete.

Broad synthetic evidence does not prove every future audit correct. Lifelong
learning means continued, controlled updates over the installation's lifetime;
it is not a guarantee of eternal compatibility or zero future mistakes.
