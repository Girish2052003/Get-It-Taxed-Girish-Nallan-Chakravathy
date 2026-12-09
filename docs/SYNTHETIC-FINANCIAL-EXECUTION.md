# Synthetic financial execution benchmark

`scripts/benchmark_financial_execution.py` measures a complete, controlled financial execution through the existing `Application` authored-plan import path. It supplements the source-only benchmarks with actual task scheduling, independent calculation verification, dependency execution, workbook publication and saved-output checks.

**This is an imported, independently authored synthetic plan. No live AI interprets the template.** It does not establish acceptance of an actual client audit, another computer's performance, arbitrary Excel compatibility or a large task graph.

## Workload and independent checks

The source generator is shared with `benchmark_unique_workbooks.py`. Every physical XLSX has different record identifiers and different amounts. With the default two detail records per workbook, the amounts are successive integer cents across the complete population. The independent raw OOXML reader verifies every original record and each workbook's distinct content hash.

The generated template requests three financial outputs:

| Output | Application execution | Independent expectation |
| --- | --- | --- |
| Record count | Aggregate every table in the current schema family | Number of workbooks × rows per workbook |
| Total amount | Sum `Amount` over that complete family | Sum of all physical source amounts, also checked against the closed form |
| Average amount | Preserve and execute the template formula `=B3/B2` after both upstream tasks pass verification | Physical total divided by physical count |

The authored plan binds a source schema family, not a list of selected filenames. The benchmark independently checks that both aggregate receipts include every physical workbook and select each physical detail row exactly once, with no excluded rows. A duplicated row fails this check even if the aggregate values remain unchanged.

The application must report `verified`, retain all three verified task receipts, finish workbook publication and produce a complete cell-accountability ledger. The benchmark then reads the saved XLSX numeric cells directly from OOXML and compares them with independent expectations. It also checks the preserved formula's two declared upstream dependencies. Network policy is offline and no model profiles or roles are configured.

## Running a measurement

Use a new workspace outside the repository. Keep the receipt outside its generated `corpus/SOURCE` directory.

```bash
python scripts/benchmark_financial_execution.py \
  --workspace /path/to/financial-execution-1000 \
  --report /path/to/financial-execution-1000.json \
  --files 1000 --rows-per-file 2 --pilot-files 100
```

For 10,000 workbooks, use another workspace and change `--files` to `10000`. The default configuration uses two workers, a 30-minute complete-run deadline, a 10-minute task deadline and no repair retries. A failed deterministic operation makes the benchmark fail rather than repeatedly running the same authored operation.

Before generating the requested workload, the script executes a complete application pilot and measures its source files, snapshots, row stores, receipts and published report. It scales that storage observation with a 25% margin and reserves 512 MiB of free space by default. It also checks the remaining free space during corpus generation and application execution. Existing nonempty workspaces are rejected rather than overwritten.

For a larger CI runner, the same command can request a larger workload and reserve more space:

```bash
python scripts/benchmark_financial_execution.py \
  --workspace /path/to/financial-execution-million \
  --report /path/to/financial-execution-million-preflight.json \
  --files 1000000 --pilot-files 1000 \
  --reserve-bytes 2147483648 --preflight-only
```

`--preflight-only` executes only the specified pilot. Its receipt deliberately has `passed: false` for the requested full workload. A storage estimate that fits does not establish that the runner has enough memory or execution time. Source-only million-file CI evidence cannot substitute for this financial execution measurement. A million-file run is accepted only when the full command, without `--preflight-only`, completes all three financial tasks, publication and independent checks at that actual workload size.

## Receipts and limits

Successful receipts record the workload, exact source and saved-output comparisons, source-population checks, task/report counts, elapsed times, full workspace footprint and engine-source fingerprint. Raw application files remain in the requested workspace. Aggregate receipts contain relative artifact locations and can be retained in `docs/validation/` without copying the generated corpus into the repository.

The workload always contains two aggregate tasks and one dependent formula task. Increasing source-file count measures complete source processing for those operations; it does not turn the benchmark into a million-task scheduler test. All results remain specific to the recorded synthetic population, source version, host and settings.

## Retained 1,000-workbook measurement

The [retained synthetic execution receipt](validation/synthetic-financial-execution-1000-0.4.0.json) records a successful run on 9 December 2026 using source index version `v13`. Its engine-source fingerprint identifies the measured working tree; the recorded base Git commit alone is not a claim that the measurement used an unchanged released build.

| Observed result | Measurement |
| --- | --- |
| Distinct physical XLSX workbooks | 1,000 |
| Independently reconciled physical and indexed detail records | 2,000 |
| Published count | 2,000 |
| Published total amount | 20,010.00 |
| Published average amount | 10.005 |
| Verified tasks / saved reports | 3 / 1 |
| Model requests | 0 |
| Complete application duration | 11.074 seconds |
| Additional independent verification | 1.521 seconds |
| Measured workload total, excluding the separate pilot | 13.001 seconds |
| Allocated complete workspace | 20,578,304 bytes |

Both aggregate receipts selected all 1,000 source workbooks and each of the 2,000 physical detail rows exactly once. No records were excluded. The saved workbook values, task results and independent physical-source expectations agreed. This is successful synthetic financial execution, with the limitations described above; it is not live-model or actual-client acceptance.
