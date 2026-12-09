# Get It Taxed 0.4.0 — implementation and acceptance evidence

This record distinguishes executable implementation, measured local behavior,
exact-source native deployment and professional financial acceptance. A larger
passing test count cannot close an unexecuted or failed financial requirement.
The [0.4.0 request register](USER-REQUESTS-0.4.0.md) preserves the complete scope;
[0.3.0 validation](RELEASE-VALIDATION-0.3.0.md) retains the prior development history.

## Native deployment and update gates

The owner's 9 December 2026 instruction makes Windows/Linux the current delivery
scope. A public 0.4.0 release requires all five payload jobs: Windows x86/x64/ARM64
and Linux x64/ARM64, their universal assemblies and the eight current installer
cases (four Windows choices and four Linux package/processor combinations).
Windows x86 is exercised as an actual 32-bit desktop/private-engine process on
x64 Windows through WOW64. Its receipt retains that distinction; this is not a
native 32-bit operating-system claim. Historical Apple releases remain retained,
while optional Apple diagnostics do not block or authorize current publication.

Publication additionally requires the actually published 0.1.0 and 0.2.0 Windows
x64 clients and the four Windows/Linux clients from 0.3.0 to perform signed
upgrade, rollback and re-upgrade. Once an x86 client has actually been published,
its subsequent upgrade case uses an explicitly declared WOW64 mode. Native and
compatibility evidence cannot be interchanged. Current package inspection and
public-feed delivery are separate gates. The release's BUILD-RECEIPT, SHA256SUMS,
publisher provenance and attached receipts identify exact source and bytes.

The continuation starts from `98b009724bbf742c0ed04c3cb88aee4d8068a962`, which is
newer than the supplied assessment's `27f224c`. Baseline native run `48304662606`
passed its engine job and six of seven then-required payload jobs. Linux x64's
credential fixture failed during keyring readiness. The corrected fixture uses
an isolated D-Bus configuration without host service activation directories, so
its readiness probe cannot launch a second daemon against its owned test store.
Both native credential and historical-upgrade harnesses share that configuration.
The real persistence, locking and cross-process checks remain required. This
workspace prohibits UNIX sockets, so the real bus regression is explicitly
skipped locally and must pass on native Linux CI.

Run `48315966586`, at commit `019d01d`, subsequently passed the separate engine
job (847 tests, 12 skips), both complete Linux native desktop jobs and all eight
universal installer cases. Windows deployment and runtime stages also passed,
but its Windows regression suites exposed open benchmark SQLite handles, a
Linux-only mock that assumed `os.confstr` exists on Windows, and an ARM64
cross-process run-record read conflict. This branch run did not stage a release.
The continuation closes connections and application resources explicitly, makes
the fixture portable, and retries transient Windows run-record read conflicts
against one one-second monotonic deadline. Persistent errors propagate and
malformed JSON is not retried. A spawned-process test requires an actual denied
Windows read; local Linux execution cannot replace that native regression gate.

Development run `48283953473` passed the engine job, all four POSIX native jobs,
all three universal assemblies and all ten universal installer cases. Three
Windows jobs failed before release: exact recorded bytes changed under CRLF
checkout, two test SQLite handles stayed open, concurrent snapshot replacement
hit an open Windows reader, a very short ARM64 benchmark duration rounded to zero,
and the x86 controller's console signature path comparison mishandled Sysnative.
These are retained failures. Corrections preserve hash/certificate checks, verify
concurrent winners, close owned handles and report below-resolution timing without
inventing throughput. Only the subsequent exact-source native gates can establish
that the corrected release passed.

## Windows/Linux continuation: finite new evidence

The continuation adds regression-tested lossless initial-request batching,
checkpoint-aware budget feasibility, independent inventory progress, mixed first
row retention, century-grounded dates, stricter output geometry, automatic Linux
userland/libc selection, and complete current-release populations. Completed and
waiting financial/model outcomes remain distinct from these implementation checks.

The actual input extraction was repeated with index version v13: 183 physical
files were accounted for, comprising 182 indexed workbooks and one confirmed
Office owner record. The catalog contains 182 tables and 778,775 physical indexed
rows, with zero extraction errors. The retained structural classifications include
12,516 ambiguous rows, so extraction success is not a claim that every row has
already received an accepted financial meaning. The current master retains 32
worksheets and 68,643 captured cells; it has no formula cells.

At the largest allowed 22,000-byte evidence-page setting, the former initial blind
request measured 72,012 bytes against a 65,536-byte native ceiling. Lossless
regrouping retains all 34 original document pages across 15 batches and peaks at
63,494 bytes. The minimum initial inventory is 45 calls. At a 2,048-byte setting,
the same master needs at least 261 inventory calls; a smaller retained call budget
now pauses before initial discovery. These measurements do not certify later
proposal/review size or model reasoning.

The [ARM32 cross-publish receipt](validation/arm32-crosspublish-0.4.0.json) records
an actual locked restore and emitted desktop inspection: 17 ARM hard-float ELF
components and 200 managed assemblies. The minimum required GLIBC is 2.35. This
is build preparation; no ARM32 native desktop, installer or inference acceptance
is claimed, and ARM32 is excluded from current signed-feed publication.

## Reproduced financial-engine corrections

| Behavior | Executable evidence |
|---|---|
| Actual initial model input capacity | Shared request builder, provider count APIs, recorded active limits, lossless page selection and persisted context decision; automatic/manual desktop controls |
| Scalar and table requirement shapes | Disjoint structured contracts, valid physical references, complete bounded feedback and preserved semantic checks |
| Section-derived source context | Independent extraction/reconstruction, exact section cells and detail rows, missing/ambiguous boundary regressions |
| Lazy structural evidence | Hash-checked source-structure documents and complete paged coverage without eager source-row materialization |
| Aggregate-before-join and projection | Separate grouping/reduction/expression verification, full population reconciliation and tampered-receipt rejection |
| Percentage semantics | Exact typed literals, fraction/point lineage, comparison before rounding and independently checked saved number formats |
| Noncontiguous output columns | Reproduced B/C/E headings incorrectly writing B/C/D; corrected production and independent paths, dependency ownership, repair invariants and spacer-safe stale clearing |
| Wildcards and exact lookups | Bounded matching and independent native spreadsheet comparisons, including escaped metacharacters and explicit unsupported modes; [native oracle receipt](validation/native-formula-0.4.0.json) |
| Report-only historical memory | Optional original master/SOURCE, pending approval, missing-context provenance, company isolation, current-binding patterns and method/style retrieval regressions |
| Concurrent source publication | Valid/corrupt/no-winner races and complete regular-file/hash checks, including Windows open-reader behavior |

A native LibreOfficeDev 26.8 development build independently matched 32 generated
scalar wildcard/lookup/percentage calculations and two percentage-display checks.
This oracle covered those generated cases only. It does not certify Microsoft
Excel/VBA compatibility or require Anna to install LibreOffice.

## Real input inspection and historical learning

The retained actual H1 input set contains 182 source workbooks. The master has 32
worksheets and 68,643 stored cells, including 494 populated cells and no formulas.
Its first live blocker was interpretation, so adding formula functions alone
cannot establish full acceptance.

Read-only private diagnostics examined source preambles, registers, complete table
metadata and bounded detail samples. They established exact section-heading
bindings and the two real noncontiguous table layouts. These are structural and
source-review results, not accepted financial branch reports.

The older completed report was separately imported without the H1 template or
SOURCE. Fifteen entries remain pending: an episode, an answer-free formula-pattern
candidate and thirteen finite style candidates. No approval or financial trust was
fabricated. A private portable backup retains the original artifact and explicit
missing-context metadata for Anna's review.

Reviewed evidence raises real period/grain questions: some stock balances are
labelled after H1 ended, source registers contain older thresholds, and some
requested categories lack a clearly identified source family. Current template
requirements control the period and thresholds. An unavailable physical count or
payroll/tax record must not become an observed zero, and an ambiguous source label
must not be silently promoted to the required financial category.

## Live financial evaluation

The original nine 0.3.0 financial evaluations remain six partial and three waiting,
with zero complete acceptance. Their [original receipt](validation/local-inference-0.3.0.json)
and separate continuation are retained.

The retained newer local evaluations used the synthetic sample, not the actual
H1 master. They use actual model weights and the ordinary application pipeline. No authored plan or expected financial answers are sent to the model.
The first Qwen3.5-4B attempt remained partial; a second was cancelled after rejected
inventories and retained its consumed repairs. The Qwen3.5-9B Q4 attempt measured
its real initial requests at 5,066 and 5,095 input tokens against an 8,192-token
input allowance, but generated too slowly on this host and reached its unchanged
900-second request timeout. The application paused with no accepted inventory or
report and retained its state and spent budget. These outcomes are not passes.

The [retained 2B continuation](validation/local-inference-2b-0.4.0.json) used
Qwen3.5-2B-Q4_K_M with llama.cpp b12977, four CPU threads, a 16,384-token context
and an unchanged 300-second request allowance. All 70 frozen engine snapshot
files were subsequently matched to commit `019d01d`. The first response was
valid JSON but failed the original-period citation check. Its correction did
not return a complete response before the request timeout. The ordinary
synthetic acceptance run ended waiting after 397.334 seconds, with no accepted
inventory, plan or report. Four charged calls and the in-flight second attempt
were retained; the sampled owned process-tree RSS peak was 2,394,877,952 bytes.
Thinking was already disabled at both the server and model chat-template levels.
No partial correction text was returned, so its unfinished tokens cannot be
classified as reasoning. The model fit the measured memory allowance, but it
did not establish financial acceptance. Actual H1 inference was not started in
this experiment.

Later continuation and real-master results must be recorded with exact source,
model/profile, original/remaining budgets, output population and independent
checks. A successful connection, structured response, deterministic demonstration
or installer test cannot substitute for complete live financial acceptance.

## Scale and performance

The [10,000-unique-workbook receipt](validation/unique-workbooks-10000.json) records
20,000 independently reconciled detail records and exact aggregate accounting,
with separate cold/warm indexing and actual cache/storage measurements. SQLite
shards address the reproduced per-workbook DuckDB storage overhead; legacy files
remain readable. The earlier million-physical-CSV measurement used repeated content
and remains [separately described](RELEASE-VALIDATION-0.3.0.md#source-scale).

The [complete 10,000-workbook application receipt](validation/audit-pipeline-10000-0.4.0.json)
measures a separate authored synthetic audit through ordinary indexing, scope
expansion, persisted scheduling, independent task checks and workbook publication.
It reconciles 20,000 distinct records to a count of 20,000, exact sum of
2,000,100.00 and mean of 100.005. Two full-population receipts, three initially
verified tasks and the saved original dependency formula were independently
checked. The rerun after the resource-lifetime and run-record corrections took
73.099 seconds on the recorded Linux x64 host, with a sampled process-tree RSS
peak of 711,008,256 bytes. The application cache started
empty; OS cache and shared-host workloads were not controlled. These timings are
one observation, not an improvement ratio or a prediction for Anna's hardware.
The authored plan does not establish live AI interpretation or customer financial
acceptance. Its exact engine and harness hashes are retained in the receipt.

The [million-workbook storage preflight](validation/windows-linux-storage-preflight-0.4.0.json)
used 256 physically unique XLSX files and projected 12,700,000,000 bytes for the
requested million-file source/cache workload, plus a 1 GiB free-space reserve.
Observed free space was 2,506,543,104 bytes. The requested million-file workload
was not executed; the receipt explicitly reports `passed: false` for that request.

A million genuinely unique Excel files and a complete million-file financial audit
require their own execution receipts. A sample-based space projection is not that
benchmark. Hardware discovery, observed RAM/VRAM or a model-size estimate is not
proof of GPU acceleration, inference speed or performance on Anna's machine.

## Explicit scope boundaries

- No accepted matching-period H1 baseline was supplied; the owner confirmed none
  is available. The old report is historical guidance only.
- Complete actual H1 branch-report correctness and every required annexure remain
  subject to successful execution and independent current-source reconciliation.
- Supported Excel forms, formats, model protocols and deployment targets are
  enumerated. Unknown future behavior cannot be certified by present tests.
- Windows publisher certification, Apple Developer ID/notarization and continuous
  ML retraining are explicitly excluded from this round. They are not falsely
  counted as implemented features or blockers requiring a purchase.
- Anna's current templates, sources and supported settings remain editable.
  Signatures and original attempt records describe what ran; no GitHub immutable
  release protection or filesystem immutability flag is enabled.
