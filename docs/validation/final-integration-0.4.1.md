# 0.4.1 integration evidence

The repository-wide pull request audit covered all six PRs, including drafts and closed PRs. All 19 GitHub-listed commits were ancestors of tested main at `cb8b6663fd08ef3522a871f6e0905b191753a1b8` and remain in its descendants. The review also checked the resulting behavior where subsequent integration changed the implementation. All 61 focused regression cases passed in 1.150 seconds. [Audited source](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/commit/cb8b6663fd08ef3522a871f6e0905b191753a1b8)

| PR | Head at audit | Listed commits | Behavior checked on integrated main |
| --- | --- | ---: | --- |
| [#1](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/1) | `252c0a74e3da934fc32d9787cf8c5b4e63c23020` | 1 | Named JSON exports stream source records with bounded memory. |
| [#2](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/2) | `fc9f24616366e289bfc67104328cca50d92e3570` | 1 | Ambiguous mixed numeric/text headings preserve potential data rows. |
| [#3](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/3) | `6aa7880fa8ff700aab546fb81426c232eb1f6c48` | 2 | Bounded XLSB ingestion reads source records and rejects cached formula values as financial evidence. |
| [#4](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/4) | `8d57e3eac92a908003899bf6b7bab0c9ca2ca5c6` | 1 | Source prefix rows survive header inference. Fiscal-period century handling uses an explicit anchor. |
| [#5](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/5) | `176ba0c5f7d61398ee8b6a9b29144621c8fdac60` | 13 | Financial population and inventory completeness guards, resumable model-capacity pauses, Windows/Linux platform identity and published-client upgrade checks survive integration. |
| [#6](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/pull/6) | `69c7a1652b1c7f1b2f5abb94531527d0712801df` | 1 | Generated inventory requests bind to current evidence, hardware probes remain isolated, and Windows test readers close their database handles. |

PRs #1–4 were closed after their commits and behavior had been confirmed on main. PRs #5–6 had already been merged.

## Late historical diagnostic branch

A subsequent normal merge preserved `benchmark/financial-diagnostic/100000-e21` at `8439caffa738e2011e3732806efa8566e935c23b`. It contributed four standalone files covering the observer, focused tests, documentation, and workflow. Eight observer tests passed in 11.085 seconds against a clean historical checkout of `28c7a50b2e544f67f2f6c8f811f1b1609768e8f5` (source index v14). Plain and instrumented two-workbook runs agreed on the saved financial values and source-population checks. The measured checkout remained clean. [Branch change](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/commit/8439caffa738e2011e3732806efa8566e935c23b) · [Historical source](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/commit/28c7a50b2e544f67f2f6c8f811f1b1609768e8f5) · [Diagnostic workflow](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/8439caffa738e2011e3732806efa8566e935c23b/.github/workflows/financial-scale-diagnostic.yml)

## Branch cleanup sequence

The guarded cleanup in [run 48343288478](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48343288478) deleted 22 reviewed secondary branches after proving their heads were ancestors of tested main `cb8b6663fd08ef3522a871f6e0905b191753a1b8`. Its receipt recorded only main remaining at 16:31:52 UTC on 9 December 2026; the three historical release tags were preserved. The receipt's SHA-256 is `da12709aa2a08fcff9d7bf0ec2e5fd652140ccabdadbe1851258e3d5a2ffb9ac`.

The late diagnostic branch appeared afterward. The publisher's fresh sole-main check stopped the 0.4.0 draft before promotion. Its commits and files are included in the 0.4.1 candidate, whose successful build must run the same guarded deletion workflow again. The new release's attached `branch-cleanup.json` and `branch-publication-check.json` record that final outcome.

## Release and financial evidence

After the five release identity fields were updated to 0.4.1, the complete engine regression suite ran 1,128 tests in 249.843 seconds: 1,111 passed and 17 environment-specific cases were skipped. This local result supplements the required fresh native Windows/Linux workflow and does not replace its platform execution checks.

The 0.4.1 native build, signing and publication outcomes require fresh release receipts attached to the exact 0.4.1 candidate. The earlier 0.4.0 gates establish results only for their recorded source and artifacts. The observer tests cover a tiny authored synthetic workload. They establish no additional financial acceptance for live AI interpretation, client audits, later source-index revisions or larger workloads.
