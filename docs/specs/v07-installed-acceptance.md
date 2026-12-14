# Verifying a candidate installation

The native build workflow retains the engine assessment and a separate installed assessment. The second requires a single checkout, a complete rediscovered engine test suite, successful linked assertions and receipts from the same hosted run. The two assessments must agree on every engine test result. Neither file grants publication permission. The original 145 gates, strict completion check and independent professional acceptance still apply.

## What is compared

* Both 1,000 and 10,000 distinct-workbook benchmarks use a new application run and output directory for the second pass. Both passes check every input and independently verify the saved workbook, population and dependent formula. A repeated run reuses eligible state. No particular speed improvement is required.
* Physical source benchmarks exercise 100,000 and one million file paths, with repeated content. These do not measure one million different workbook calculations.
* Each of three Windows and two Linux packages must open the installed desktop and run the private engine. Windows x86 runs on WOW64. The universal Windows installer must match across four selection cases. The Linux tar and Debian forms must each match across both CPUs.
* Each mode in every installed app exercises the rendered controls, system appearance, scheduled themes, high contrast, new fields, motion and pressure handling using injected events. The deterministic charts must match the engine. A physical screen reader, real load, real operating system event delivery and every possible monitor configuration require separate trials.
* The installed audit-start checks include an intentionally unavailable agent service. This checks safe recovery without a silent mode change. The optional live local model workflow checks actual inference on synthetic data separately.

## Reproducing the comparison

Extract each listed evidence artifact into its own directory named after that artifact under incoming. From the tested checkout, run the following command using the original commit and hosted run number.

```sh
PYTHONPATH=engine python -B scripts/verify_v07_matrix.py --directory incoming \
  --commit "$(git rev-parse HEAD)" --run "$GITHUB_RUN_ID" --output results/installed-assessment.json
```

The required evidence folders are V06-requirements-validation, Financial-scale-validation, Source-scale-validation, Windows-validation-evidence-*, POSIX-validation-evidence-*, Universal-installer-evidence-* and Universal-POSIX-installer-evidence-*. A local copy checks consistency. Verify artifact provenance with the build service separately.

The additional observations apply only to the named assertions. They do not alter the strict register or its open conditions. For details see [calendar checks](ufe-calendar-verification.md), [audit preferences](audit-preferences.md), [sales returns](sales-return-comparisons.md), [analytics](ubae-relationships-and-periods.md) and [planning recovery](guided-planning.md).

## Additional measured controls

Include Lifelong-learning-validation, ML-receipts-model-assets and all five ML-receipts platform folders. The verifier checks the source population again and recomputes the learning comparison from both arms. It requires distinct run identifiers, the same six expected financial answers in every run, real wall and host CPU measurements and resident samples after execution. It does not infer a speedup or a saving in provider costs from changes in recommendation quality.

The optional library evidence separates retained interfaces, qualified fits or predictions, and unavailable adapters by target. A policy or a registered name cannot substitute for measured execution. The release workflow still needs the actual libraries and weights.

The Windows recovery probe signs a temporary archive containing the exact staged population. The updater must reject a different test publisher, accept the correct one and check every file before the stable launcher exercises activation and rollback. Linux uses its isolated test pin. These are same-version tests. They cannot approve a production feed or replace the historical-client upgrade matrix. Production signing credentials are never supplied to these probes.

## Regression coverage by platform

The five hosted Python interpreters each run the complete discovered suite and write a separate platform-tests.json beside the human-readable regression log. Include every Windows-regression-log-* and POSIX-regression-log-* folder when reproducing the check. The installed comparison requires the exact test identifiers, source commit, release-input paths and measured interpreter architecture. It retains each raw source hash and compares cross-platform source text with checkout line endings normalized. Windows x86 results identify the x64 host explicitly.

Each platform keeps its own skip list. The union lists tests that passed on some hosts and those without any passing host. A Linux result never changes the status of an unexecuted Windows test. Any individual failure still fails its job. Local private-fixture runs, native spreadsheet comparisons and external financial review stay separate.

## Interpretation of the outcome

A candidate may be installed on a verification host before it is suitable for production. The workflow retains tested packages as temporary build artifacts. A successful build, a verified sample audit, a recovery test or an installed comparison alone does not grant authorization to publish an update. Use the signed stable distribution for ordinary work until the integrated release check passes.

## Distinct test observations

When the central runner skips tests specific to another operating system or a
private fixture, keep the skip in its original receipt. From the trusted candidate
checkout, run the independent observation review after extracting all the
evidence folders above and Installed-assessment. Use the original build run
identifier. The two macOS receipts must come from the same frozen revision
on Intel and ARM. Check the original workflow and archive digests separately.

Set GIT_TAXED_PRIVATE_TEMPLATE and GETITTAXED_REVIEWED_LEGACY_SOURCE locally to
the authorized template and the reviewed historical source. Keep them outside
the repository. Run the following in the candidate's Python environment.

```sh
PYTHONPATH=engine python -B scripts/verify_test_observations.py \
  --directory incoming --commit "$(git rev-parse HEAD)" --run "$GITHUB_RUN_ID" \
  --mac arm64/native-regression.json intel/native-regression.json \
  --output results/test-observations.json
```

The check reconstructs the installed assessment, runs all five private
characterizations locally and retains platform skips. A missing test or
a failure prevents success. Its output only describes test observations.
The original requirement register, professional review, update tests and
publication conditions remain in force. No client file or credential is
required by public CI for this local comparison.
