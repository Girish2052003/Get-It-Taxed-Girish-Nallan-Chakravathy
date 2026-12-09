# Bounded historical financial scale diagnostic

This standalone Linux observer is a proposed follow-up to the interrupted million-file financial run. It is not an application change or a new financial verifier. The application checkout is fixed at `28c7a50b2e544f67f2f6c8f811f1b1609768e8f5`, whose source index is v14. Its existing `benchmark_financial_execution.py` still generates every workbook, imports its authored synthetic plan, runs the actual application, and performs the independent source-population and saved-output verification. The pending v18 source-header contract is outside this measurement.

## Proposed first experiment

Run 100,000 distinct XLSX files, two source records per file, with one worker. First complete the original 1,000-file pilot and its storage projection. Reserve 2 GiB free disk. The application deadline is 30 minutes, each task has 20 minutes, and the outer supervisor stops the complete experiment after 40 minutes. The proposed CI job allows 50 minutes including checkout, dependencies, small observer tests, cleanup, and artifact upload. These bounds are experiment limits, not business rules or performance guarantees.

Publish only the new observer/test files under `scripts/scale-diagnostic/` and the proposed workflow as `.github/workflows/financial-scale-diagnostic.yml`. The workflow runs on a dedicated `benchmark/financial-diagnostic/**` branch or explicit manual dispatch. It uses read-only repository permissions, separate observer and historical-application checkouts, and no release/update jobs. It retains receipts on success or failure where the runner remains able to upload them. No remote branch or workflow run has been created by this implementation task.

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

Outputs and generated workbooks must be outside the frozen application checkout and in separate, non-nested directories. The observer refuses a different source commit or changes under the engine, dependency manifest, or the two original benchmark scripts. It records source hashes before and after the run. The new observer itself is also hashed. Module-origin checks prevent a different installed engine from supplying the measured functions.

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

No 100,000-file or million-file run is part of local validation. Neither the tiny checks nor a future successful historical scale diagnostic establish live AI interpretation, actual client audit correctness, arbitrary task-graph scalability, current v18 population handling, or performance on another machine.
