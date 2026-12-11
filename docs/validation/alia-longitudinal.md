# ALIA day-one and longitudinal acceptance

`scripts/benchmark_alia_longitudinal.py` extends the existing lifelong-learning benchmark with source-bound day-one discovery, changed preferences, Markov workflow predictions and a task-similarity portfolio. It is an executable synthetic acceptance workload, not a release-wide or client-accuracy certificate.

## Run

```bash
PYTHONPATH=engine .venv/bin/python scripts/benchmark_alia_longitudinal.py \
  --output /tmp/alia-longitudinal.json \
  --workspace /tmp/alia-longitudinal-work
```

The workspace must be empty. Omitting `--workspace` uses a temporary private directory. The default seed is `606`; `--sessions-per-phase` accepts 16–64 sessions in multiples of four. The output contains engine, dependency, generator and companion-test hashes before and after the measurement. Source changes during a run fail its source-binding criterion. Retained model IDs, fitting groups, promotion holdout groups, workload commitments, actual decision IDs, per-method rankings and measured utilities make the comparison reviewable.

## What executes

The fresh scope has no company feedback or learned company models. Its bundled structural prior is evaluated on 32 independent project-authored synthetic examples. Current generated workbooks are parsed through the real inventory/template readers; discovery candidates retain those exact source and template commitments. This establishes useful structural starting behavior. It does not establish semantic pretraining or a verified financial interpretation.

Two separate learning stores receive identical authored navigation intentions. The enabled arm admits ordinary `intelligence.behavior.record_batch` events and drives the existing idle scheduler, group-separated evaluator, promotion rules and isolated ML worker. The disabled arm stores no behavior receipts, feedback or models. Each checkpoint evaluates eight independent sessions before any corresponding labels could be admitted; these external labels never enter fitting or promotion. Both offered action orders are balanced within each context. The workload never opens the Learning page.

After the first learned phase, the dominant audit-page preference changes from History to Audit Memory; the less frequent Providers-page transition also reverses. A declared 16-group replay window determines the recent fitting population. Measurements before and after the second phase expose whether preferences and workflow predictions adapt, rather than merely whether a new model file was written.

The portfolio uses actual TF-IDF and MinHash execution receipts on 16 authored retrieval tasks. Gold relevance means covering both requested keywords. Repeated irrelevant text and diverse irrelevant text stress different lexical assumptions; gold candidates are defined before either method executes. Eight external tasks remain outside all fitting, model promotion and parameter selection. The benchmark compares the learned selection against the best fixed method selected using training tasks only. Utility is the fraction of complete-keyword candidates ranked above incomplete candidates. This is a retrieval-usefulness measure, not financial correctness or a causal cost-saving measure.

## Focused measurement

The corrected local run completed all 14 acceptance criteria. These are small synthetic samples and should be read at that scope:

| Measurement | Before or disabled | Learned result |
| --- | ---: | ---: |
| Preference top-choice accuracy, eight warm sessions | 50% disabled | 75% |
| Workflow top-choice accuracy, eight warm sessions | 50% disabled | 100% |
| Preference accuracy after changed intentions | 25% before adaptation | 75% after adaptation |
| Workflow accuracy after changed intentions | 0% before adaptation | 100% after adaptation |
| Portfolio utility on eight external tasks | 0.5 training-selected fixed method | 1.0 |
| Portfolio regret relative to the available methods | Measured separately per task | 0.0 |

The full receipt records the exact source bundle measured. Any later implementation changes require a fresh receipt before attributing these results to that newer bundle. No private client data is used or committed.

## Companion acceptance and remaining limits

`engine/tests/test_three_mode_application.py` separately covers saved-report equivalence across all three modes, deterministic provider isolation and selective hybrid escalation. The longitudinal receipt identifies and hashes that test but explicitly marks it as **not executed in this run**. This avoids counting financial correctness without running its actual checks.

The idle admission signal is explicitly controlled CPU, RAM and power data. The scheduler, isolated workers, stores and actual training are production code. Native login/reboot behavior, installed Windows/Linux ARM64 execution, battery telemetry and signed update installation require their own platform acceptance. Runtime process and operational tests provide narrower detached-process/recovery evidence. The longitudinal result does not replace those checks.

The result measures only the named methods and authored workloads. It does not establish real-client semantic accuracy, a universal adaptation time, human effort saved, provider costs saved or improved throughput on an arbitrary computer. Optional model assets retain their separate provenance and functional-evaluation requirements.
