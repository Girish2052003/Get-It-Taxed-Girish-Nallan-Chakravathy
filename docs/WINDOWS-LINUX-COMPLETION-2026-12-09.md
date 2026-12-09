# Windows/Linux completion work — 9 December 2026

## Current acceptance boundary

This development work corrects reproduced financial completeness and deployment defects. It is not a declaration that the actual H1 audit, every future template, every provider, or every operating system is accepted. The last published stable release remains separate from this development evidence.

The source starts at `98b009724bbf742c0ed04c3cb88aee4d8068a962`. Private workbooks, transaction values, company and branch identities, model prompts, and credentials are excluded from this repository. Validation receipts contain synthetic data or deidentified measurements.

## Corrected financial behavior

| Reproduced problem | Implemented behavior |
| --- | --- |
| A legitimate customer called `Total`, a repeated heading, or a merged detail row disappeared before execution. Both calculation and verification could agree on the reduced population. | Fresh v17 indexes retain ordinary inferred structural rows as ambiguous body candidates. A grounded physical-identifier rule must explicitly include or exclude them. Ambiguous, partial, or unavailable keys remain unresolved. |
| Source section formatting could classify its own key or carry an earlier account through an unresolved heading. | Physical key classification occurs before context extraction. Only an explicitly excluded section candidate supplies section context; unresolved boundaries interrupt inherited context. |
| Scope discovery skipped a retained candidate and omitted its company/branch. | Scope discovery uses the same physical population contract. An explicitly included candidate participates in company/branch discovery. Empty or unresolved identities produce issues. |
| An old run could reuse a population from which inferred rows had already been removed. | A whole-catalog compatibility gate refuses financial execution or recertification when retained metadata records those exclusions. Historical reports and counters stay intact; a fresh audit from original sources is required. |
| A failed inventory page stopped inspection of independent later pages. | Page failures retain their own attempt histories while later and blind inventory work remains inspectable. Incomplete inventories and conflicting global scope still block financial dispatch. |
| A model budget or output-capacity stop could consume repair attempts or accept valid-looking truncated output. | Typed budget/capacity/incomplete-response pauses retain the current logical attempt and charge every request. Explicit native failure/filter/refusal/unfinished metadata is checked before JSON acceptance. |
| Equivalent table layouts differed in incidental metadata and did not reconcile. | Physical headings, roles and offsets reconcile while each original citation remains retained. |
| OOXML escaped text did not round-trip faithfully. | Single-pass ST_Xstring decoding and safe encoding preserve literal escape-looking text and valid UTF-16 pairs; invalid unmatched pairs remain explicit errors. |
| Generated inventory wording and schema admitted invented worksheet names and conflicting reference forms. | New requests use the current worksheet-name set and delivered reference handles, while original evidence grounding remains mandatory. Configuration-only pages can have no output requirements. |
| A saved capacity measurement could be reused after the generation contract changed, before the first checkpoint existed. | A measured selection now commits to its initial primary/blind request envelopes. Missing or changed commitments pause before dispatch without changing layout, receipts, budgets or attempts. |

These are general operations. No customer name, branch list, annexure name, source filename, requested column, reporting period, or financial threshold was introduced as a production selection rule.

The finite supported operation grammar and explicit evidence contracts remain necessary. The engine does not infer a missing amount as zero or publish a complete financial result from an incomplete requirement inventory.

## Pre-integration local regression result

The source published at `176ba0c5f7d61398ee8b6a9b29144621c8fdac60` completed 852 discovered engine cases: **838 passed, 14 explicit environment/platform skips, zero failures or errors**, in 269.970 seconds. All 281 production, test, packaging and workflow inputs were byte-identical before and after that run. Its receipt remains in `validation/engine-suite-followup-0.4.0.json`.

The follow-up generation-contract and hardware-import branch completed **868 cases: 854 passed, 14 explicit skips, zero failures or errors**, in 263.752 seconds. All 286 captured inputs remained byte-identical. See `validation/engine-suite-contract-followup-0.4.0.json`. A subsequent two-file test-only change explicitly closes four SQLite readers after their queries; it changes no production code or assertion. The nine directly affected budget/provider tests also passed on that branch. The skipped native APIs, PowerShell and unconfigured spreadsheet oracle remain separate gates. These are retained pre-integration measurements; [RELEASE-VALIDATION.md](RELEASE-VALIDATION.md) records the combined-source validation.

## Physical evidence from the current source workbooks

The independent raw-OOXML comparison of the fresh v14 extraction measured:

| Measurement | Result |
| --- | ---: |
| Original workbooks compared | 182 / 182 |
| Populated cells compared and matched | 13,143,697 / 13,143,697 |
| Physical body rows retained as candidates | 905,340 |
| Exact numeric cells compared | 6,322,791 |
| Literal text cells compared | 6,613,498 |
| Date/time cells compared | 206,365 |
| Formula-unavailable markers preserved | 1,042 |
| Error-unavailable markers preserved | 1 |
| Mismatches, unvalidated values, or extra indexed values | 0 |

The original file population and bytes are unchanged. The additional 126,583 retained body rows are **candidates**, not asserted extra transactions: they include inferred headings and totals that require an explicit classification contract. The 139,098 ambiguous rows also appear in the structural relation; those copies were checked for equality and counted once in the physical population.

This establishes faithful extraction of those cells. It does not establish that the model selected every relevant transaction, interpreted every audit request correctly, or produced accepted branch reports. See `validation/source-xml-followup-0.4.0.json`.

## Model execution and repair accounting

The retained actual H1 experiment used a real local Qwen3.5-2B model through the ordinary application pipeline. It reached its 1,800-second run deadline with zero accepted requirement inventories and zero reports. Its unsuccessful result is retained in `validation/actual-h1-local-inference-followup-0.4.0.json`.

Two subsequent synthetic trials used an 8,192-token output allowance, 32,768-token context and the model's published non-thinking sampling settings. The first retained normally completed but ungrounded inventories before a later explicit output limit. The second, with the amended generation contract, reached the output limit on its first inventory response after 510.232 seconds. Neither produced an accepted inventory or report. See `validation/local-inference-sampled-followup-0.4.0.json` and `validation/local-inference-contract-followup-0.4.0.json`. A schema improvement is not evidence that a particular small model can complete the financial job.

Subsequent implementation checks reproduce both explicit output limits and normally completed but semantically wrong responses. A finished HTTP request is not financial acceptance. A JSON object with an explicit unfinished or filtered status cannot establish a complete inventory.

The original execution plus at most three repairs remains the policy. An explicit global-budget, output-capacity or incomplete-response pause keeps the same logical attempt; it does not refund requests or create a fresh repair allowance. Ordinary repair transport failures retain their existing unresolved-failure accounting; they are not covered by that same-attempt exception. Changing only the output-token cap can resume that attempt. Changing the actual model, routing, reasoning, or context settings still revalidates the relevant session identity.

See `MODEL-OUTPUT-CAPACITY.md` and `RETAINED-SOURCE-POPULATIONS.md` for exact compatibility and persistence boundaries.
See `GENERATED-INVENTORY-CONTRACT.md` for the generated citation and retained-measurement contract.

## Windows and Linux platform work

Automatic discovery now distinguishes native CPU, process CPU, executable ABI, implemented package, and observed prerequisites. Linux discovery reads bounded distribution metadata, identifies the running libc, and probes the required desktop libraries in a bounded child process. An unknown observation remains unknown. Recognizing ARM32 or RISC-V does not imply that a runnable native package exists.

The child probes now load the already-running engine package in an isolated interpreter. Real subprocess regressions established that unrelated working directories and shadow packages cannot replace the Linux-library or DXGI/Metal probe code or fabricate a successful device observation. Existing deadlines, output limits and unavailable results remain in force.

The integrated storage probe uses this same import boundary. Its regression also checks a caller-relative path containing spaces and missing descendants. The five-second storage deadline and existing volume validation remain unchanged.

The Linux credential-store integration fixture now waits for its own D-Bus service before probing the backend. The existing actual credential persistence and locked-store checks remain enforced.

The platform subset at `edd15e544dc86d84648f381cd21a8d730958d381` passed native Windows x64, Windows ARM64, Windows x86 through WOW64, Linux x64 and Linux ARM64 application jobs. It also passed all four Windows and all four Linux universal-installer cases in run [48310409954](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48310409954). Apple cancellation/failure in that run is recorded separately. This subset result is not the final combined financial-source result.

The subsequent combined-source full matrix at `176ba0c` passed both Linux and both macOS native jobs and all ten universal installer cases in [run 48325101690](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48325101690). Its three Windows jobs failed on the same four test-owned SQLite readers during temporary-directory cleanup, with `WinError 32`. Actual connection-lifetime instrumentation reproduced 19 open readers before the test-only fix and zero afterward; production budget connections already closed correctly. A fresh native run is required for the fixed source. Successful diagnostic installers did not override those failed engine jobs: publication remained blocked.

Windows x86/x64/ARM64 and Linux x64/ARM64 are the current build targets. Historical Apple releases remain retained. A main push can stage a draft after passing the engine, financial-scale, native, universal installer and exact-source branch-cleanup gates. Stable publication separately requires signed historical upgrade checks and current-package validation. Diagnostic branch builds cannot authorize publication.

## Scale evidence

The full synthetic application benchmark over 1,000 genuinely unique XLSX files produced and independently checked a saved report for 2,000 source rows, with every input selected once and zero exclusions. Count, exact sum and mean matched the independent raw-OOXML oracle and saved workbook. This uses an explicitly authored synthetic plan and makes zero model calls. It is execution evidence, not live-model interpretation. See `SYNTHETIC-FINANCIAL-EXECUTION.md`.

The required CI job passed the same complete financial exercise over **10,000 unique XLSX files and 20,000 rows** on `176ba0c`. Its saved count was 20,000, exact sum 2,000,100 and mean 100.005; all rows were selected once, with zero exclusions. Application execution took 65.882 seconds, independent verification 15.298 seconds and the complete measured exercise 83.950 seconds. See `validation/synthetic-financial-execution-10000-0.4.0.json`.

The separate source benchmark passed **1,000,000 physically distinct, semantically unique XLSX files and 2,000,000 rows**, with zero extraction errors and independent raw/index/closed-form sums of 20,000,010,000.00. Cold indexing took 1,574.308 seconds and warm indexing 850.097 seconds. This benchmark used source commit `3bfc08721d39aaff147ad05c6c11644425730910` and index format v12; it is not retroactively a v14 run. Its bounded two-record workbooks, resource use and exact evidence are retained in `validation/unique-workbooks-1000000-followup-0.4.0.json`.

A separate full synthetic financial run over one million unique workbooks is recorded under [run 48327324847](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48327324847). Its result must be read from its final receipt; a started run is not a pass. Neither indexing nor an authored synthetic plan proves autonomous model interpretation of arbitrary million-file audits.

## Outstanding acceptance work

- Actual H1 requirement interpretation, all intended output ownership, complete source selection, saved branch reports and independently verified financial results remain unaccepted.
- The actual requested return percentage has an unresolved unit choice. Quantity, quantity including free units, and monetary amount can select different records. That choice must come from an authoritative current instruction rather than an invented rule.
- Complete Excel/VBA/add-in compatibility, Linux x86, native 32-bit Windows OS, ARM32, RISC-V and native ChromeOS execution are not established by this patch.
- The available host provides CPU inference evidence; actual GPU performance and Anna's own hardware have not been measured.
- Retrieval-based memory and its preservation tests do not establish improved actual H1 financial accuracy or continuous model training.
- A signed v0.4.0 release requires successful publication gates; a development branch or partial native matrix is not a released update.

The owner prioritizes Windows and Linux. Windows publisher certification, Apple notarization and continuous ML retraining remain outside this round.
