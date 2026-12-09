# Bounded historical financial scale diagnostic

This standalone Linux observer measures the historical financial benchmark that followed the interrupted million-file run. The checked-in CI workflow pins the measured application to `28c7a50b2e544f67f2f6c8f811f1b1609768e8f5`, which uses source index v14. That commit is also the CLI default. Its existing `benchmark_financial_execution.py` generates every workbook, imports its authored synthetic plan, runs the application, and independently verifies the source population and saved output.

## Historical CI experiment

The workflow requests 100,000 distinct XLSX files, two source records per file, and one worker. It first runs the original 1,000-file pilot and its storage projection. It reserves 2 GiB free disk. The application deadline is 30 minutes, each task has 20 minutes, and the outer supervisor limits the experiment to 40 minutes. The CI job allows 50 minutes including checkout, dependency installation, observer tests, cleanup, and artifact upload.

The workflow in `.github/workflows/financial-scale-diagnostic.yml` runs on pushes to `benchmark/financial-diagnostic/**` branches or by manual dispatch. It uses read-only repository permissions and separate observer and historical-application checkouts. It attempts to upload receipts on success or failure whenever the runner remains available.

From a repository-independent working directory, with historical dependencies installed:

```bash
python -I -B scripts/scale-diagnostic/benchmark_scale_diagnostic.py \
  --source-root /absolute/path/to/clean-28c7-checkout \
  --source-commit 28c7a50b2e544f67f2f6c8f811f1b1609768e8f5 \
  --workspace /absolute/path/to/new-generated-workspace \
  --output-dir /absolute/path/to/new-observation-directory \
  --files 100000 --rows-per-file 2 --pilot-files 1000 --workers 1 \
  --reserve-bytes 2147483648 \
  --timeout-seconds 1800 --task-timeout-seconds 1200 \
  --wall-timeout-seconds 2400 --sample-interval 1 --termination-grace-seconds 10
```

To measure another revision locally, set `--source-root` to its checkout and `--source-commit` to its exact 40-character lowercase Git commit. The observer checks that HEAD matches the selected commit and that the measured engine, dependency manifest, and two benchmark scripts are clean. It records the commit and source-file hashes before and after the run, hashes the observer, and checks that measured functions came from the selected checkout. Keep generated workbooks and diagnostic output in separate, non-nested directories outside that checkout.

The historical v14 evidence applies only to the pinned commit and measured workload. Each override requires separate validation of the observer's compatibility and the financial checks for that revision. Consult the selected benchmark's result for its source-index version.

## Observations and their limits

`memory-samples.jsonl` captures each observed child process, PID start identity, RSS, visible `MemAvailable`, and readable cgroup v2 memory usage/limits/event counters. Summed process RSS can count shared pages more than once. Sampling can miss transient peaks. Visible host memory is not a dedicated allocation. Cgroup counters may include other processes, and `memory.peak` can predate the experiment. An unavailable controller remains unknown. Counter changes cannot identify a cancellation actor or prove which process caused an OOM event.

Metadata-only timing wrappers record source indexing, full inventory/catalog checks, structural planning, scope discovery, task execution/verification, relation selection, accountability, saved-workbook publication, and the benchmark's independent verification. They forward the original arguments, return values, and exceptions. They also install in spawned processes without wrapping multiprocessing entry points. Nested and concurrent durations overlap and must not be summed as elapsed wall time. This instrumentation adds overhead; it is not a pristine speed measurement. It does not record function arguments, source rows, or exception messages in stage journals.

`diagnostic-receipt.json` begins with completion false before the child starts. `supervisor-progress.json` is updated periodically, and `interruption.json` records a caught deadline or signal. The supervisor owns a separate child session, drains its output, and cleans up tracked descendants after the leader exits. A parent pipe stops the owned child session if the supervisor itself disappears. A machine or runner loss can still prevent artifact upload and final receipt updates; no wrapper can promise surviving evidence from a destroyed host.

The original `benchmark-result.json` is kept separately and is authoritative for that authored synthetic workload's financial checks. The diagnostic only reports financial completion when the original result, source identity, workload, worker count, task/report counts, zero model calls, and uninterrupted exit all agree. Diagnostic success additionally requires the expected pilot/target stage observations and process-memory samples. A telemetry failure can therefore fail the diagnostic while retaining a separately completed benchmark result. A preflight-only, interrupted, partial, missing, or mismatched result cannot become diagnostic success.

## Local validation boundary

The focused test file uses a maximum of two XLSX files per real case. It compares an unchanged plain benchmark run with the observed run, including every saved financial value and source-population check. Other tests cover journal failure without altered returns/exceptions, missing observations, unknown counters, exact result identity, deadline receipts, a SIGTERM-ignoring descendant after its leader exits, and parent-pipe EOF cleanup. The expected four-record count, decimal sum `0.1`, and dependent formula `0.025` belong only to this synthetic test fixture.

```bash
GETITTAXED_DIAGNOSTIC_TEST_BASELINE=/absolute/path/to/clean-28c7-checkout \
  python -I -B scripts/scale-diagnostic/test_benchmark_scale_diagnostic.py
```

No 100,000-file or million-file run is part of local validation. Neither the tiny checks nor a future successful historical scale diagnostic establish live AI interpretation, actual client audit correctness, arbitrary task-graph scalability, acceptance of later source-index revisions, or performance on another machine.
