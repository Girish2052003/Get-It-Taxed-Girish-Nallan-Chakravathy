# Get It Taxed 0.3.0 — implementation and acceptance evidence

The original requirements remain the authority. This release adds persistent learning, managed local models, dynamic discovery and active model switching while expanding source, formula and acceptance coverage. A successful build establishes deployment readiness for tested functionality; it does not certify every possible financial requirement.

The published `BUILD-RECEIPT.txt` identifies the exact source commit and successful Linux/Windows workflow. `SHA256SUMS.txt` identifies installer and portable bytes. Signed-update and online-delivery receipts establish actual distribution separately. The [request matrix](USER-REQUESTS-0.3.0.md) maps the previous gaps and both newly requested features to implementation and explicit boundaries.

## Functional verification

| Area | Functional code and independent check |
|---|---|
| Persistent learning | `audit_memory`, `audit_memory_patterns`, `learning_context`; actual historical import/approval, artifact integrity, company/global isolation, corrective lifecycle, import trust stripping, backup/delete and same-run context retention tests |
| Current requirements outrank history | An actual two-branch audit at threshold 25 learns methods; a new template at threshold 50 with changed quantities/amounts produces the new branch totals 701.25 and 802.80. Planning receives bounded hints; blind inventory does not. No previous financial answer is a current input. |
| Failed-attempt learning | Real ambiguous lookup consumes four attempts, creates pending observations, then approval permits advisory retrieval. A new threshold 50 and changed sources produce 73.91. Changed commitments, fabricated attempt histories and cross-company retrieval are rejected; real unexpected worker death retains completed failure observations. |
| Observation style and corrections | Finite approved style features reach actual planning; changed template structure retains compatible methods. Company-specific correction meaning is quoted as bounded advisory guidance, with historical numeric/date/path literals removed and global promotion stripped. |
| Safe model switching | Real spawned task regression records physical executor entries: accepted count remains attempt 1 with byte-identical receipt; interrupted sum continues at attempt 2 with replacement-model repair/review. Cancelled requests remain charged. Invalid settings do not interrupt active work. |
| Interrupted switch | Fault injection after credentials/settings save leaves an explicit pending journal. Reopening refuses ordinary resume until desired settings are reapplied. Altered revision history fails validation. |
| Managed local inference | Runtime integrity/import/download, process ownership/start/stop/restart, interrupted operations, model list/pull/GGUF import/delete/profile selection; actual loopback HTTP and real subprocess tests on Linux and Windows |
| Model discovery and extensions | Provider metadata and custom paths, unknown capability preservation, paginated catalogues, stale-cache protection on malformed/incomplete responses, offline policy, optional synthetic JSON probe, declarative HTTP adapter and exclusive structured-response schemas |
| Hardware recommendations | Native memory/CPU/affinity measurements and available cgroup constraints; conservative editable heuristic; native Windows API observation in Windows CI |
| Independent requirement completeness | Primary and blind-verifier inventories see original workbook pages separately; exact citations/metrics/columns/predicates and omitted explicit destinations are checked; required source pages retain context |
| Excel expansion | 102 recognized function names in supported forms; typed blanks/errors, names/constants, structured table references, shared formulas, preserved original formula text and fresh cache validation |
| Source completeness | Native-table residual regions including numeric-only evidence, malformed-coordinate rejection, BOM/delimiter/preamble handling, streamed JSON arrays, ODS and SpreadsheetML XML; independent record/population regressions |
| Full-workbook baseline acceptance | Separate OOXML reader compares cells, numeric/text values, formula text/caches, date epoch, relevant formatting/structure and preserved advanced package parts. Different scopes, changed report bytes, missing caches and partial runs cannot pass. |
| Optional learning isolation | Learning timeout/cancellation after durable in-time financial verification preserves reports and emits completion. Unfinished financial work or a financial commit after the original deadline still fails. |
| Existing functionality | Original decimal, evidence, relational, publication, repair, privacy, configuration, updates and execution suites remain part of the full release gate; they were not replaced by feature demonstrations. |

Tests using controlled protocol responses establish executable integration and deterministic invariants. They do not establish that a real model understands every template.

## Large-source benchmark

The reproducible `scripts/benchmark_sources.py` harness created **1,000,000 physical CSV files** with **2,000,000 detail records**. The anonymous raw receipt is [source-scale-0.3.0.json](validation/source-scale-0.3.0.json).

| Observation | Result |
|---|---:|
| Physical files | 1,000,000 |
| Distinct repeated-content groups | 16 |
| Detail records | 2,000,000 |
| Source payload bytes | 33,875,000 |
| Original corpus generation | 15.576s |
| Final-code indexing | 122.726s |
| Catalog verification | 15.050s |
| Independent raw-file count/sum | 63.557s |
| Indexing peak RSS | 886.67MiB |
| Final process peak RSS | 1,188.89MiB |
| Raw and indexed decimal sums | 170000.00 each |
| Extraction errors | 0 |

The final-code measurement reused the previously generated corpus and retained snapshot/catalog caches; operating-system caches were not flushed or controlled. It ran in a shared Linux development container. The receipt preserves the earlier measurement separately and pins the measured implementation hashes. This is a repeated-content CSV inventory benchmark, not a cold-cache disk benchmark. It does not benchmark one million distinct Excel workbooks, all AI planning, a million-task graph, complete report publication or Anna's own hardware. Distinct file identities and original record multiplicity are retained; cached parsing is not a license to discard legitimate records.

## Actual master and source evidence

The final private master envelope check covers **32 worksheets and 68,643 cells**. The targeted check passed on source commit `8f2305b533b5d2294b4b10ff60e4cbb93d129160` with 20 controlled provider requests, a largest request of 39,789 UTF-8 bytes and 848,021 conservative budget units including reserved output capacity, within the configured default budget. These are byte-based reservation units, not measured provider token usage. The envelope check does not claim semantic interpretation by a live model.

The supplied private source archive contains 183 physical inputs: 182 workbooks and one signature-confirmed Office owner artifact. The new reader indexed the workbooks with zero extraction errors. Eight representative probes across four branch folders matched 36,902 physical detail records, 199 groups and 398 count/sum comparisons against a separate raw-worksheet-XML reader. Physical row membership, headings and numeric results matched. These are representative population checks, not all annexures.

Private inspection also found overlapping exports among candidate populations for annexure 11.2. Some populations were identical; another pair overlapped substantially. Annexure 12.2 requires reconciling differently structured sales/return populations for one branch. Blindly combining every candidate would not establish correct totals. The original source documents and private comparisons remain outside the repository.

## Actual historical-memory ingestion

The supplied current master, current H1 sources and older report were imported as explicitly mixed-period reference material into an isolated store. All 185 original/snapshot hash and size comparisons matched; reopening retained 14 pending entries (one episodic, 12 procedural and one semantic). No entries were approved, and retrieval returned zero hints. The [sanitized ingestion receipt](validation/history-import-0.3.0.json) records the observed counts. This validates real-file import, persistence and the pending-trust barrier; these materials are not a matching-period baseline and no financial correctness was inferred.

## Live model and full professional acceptance

The release includes a configurable live interpretation exercise and a complete actual-master execution path. Real local inference evaluation uses an explicitly configured test-only model and loopback endpoint, without a supplied plan or simulated provider responses. It is not a product default or an endorsement of that model for every audit. Each attempt retains its real outcome; protocol/grammar fixes do not rewrite failed attempts or reset a run's repair budget.

Live connectivity is separate from semantic audit acceptance. A model may reach the endpoint and return valid JSON yet produce unsupported requirements, incorrect scope or incomplete source mappings. Such outcomes remain partial/unresolved. A real-model evaluation receipt must be read alongside the controlled integration tests.

The actual evaluation used official **Qwen3-4B Q4_K_M** weights and the official **llama.cpp b12977** CPU runtime, with both downloaded artifacts checked against their published hashes. The allowlisted [live-inference receipt](validation/local-inference-0.3.0.json) records exact identities, settings and all five attempts without client names, private paths, source figures or prompts.

| Actual observation | Result |
|---|---|
| Live connection and JSON response | Passed |
| Live model catalogue refresh | Passed |
| Per-model capability metadata | Unknown: this endpoint returned HTTP 404 |
| Final typed synthetic audit | Partial after 631.79 seconds: 0 verified and 27 unresolved cells |
| Actual master and source audit | Waiting after 469.32 seconds; first planning request reached the configured 300-second timeout |
| Actual source extraction in that live run | 182 workbooks, 182 tables, zero extraction errors |
| Actual branch reports published | 0 |

Live testing exposed structured-response portability defects that were fixed and regression-tested. The private run used the typed schema before the optional requirement identifier was added; the final synthetic run preceded the subsequent nonempty-array constraints. Their checkpoint fingerprints and those differences are recorded in the receipt. Later corrections do not turn those observed failed or waiting runs into successful live financial acceptance. No model budget or repair counter was reset to conceal a failure.

No confirmed accepted baseline for the same company, branches and H1 period was supplied. The older report is useful historical material, but its totals cannot be substituted for an accepted same-period oracle. The new comparator implements the acceptance path; the absence of that independent financial baseline remains an unclosed professional-acceptance milestone.

## Native deployment and update gates

`build.yml` requires the full engine suite on Linux, native Windows x64 and native Windows ARM64. Each Windows job packages a matching self-contained .NET desktop, explicit-architecture launcher, private Python runtime, native Python dependencies and authenticated Microsoft app-local CRT. PE inspection checks the binary population; actual process diagnostics independently measure Windows architecture, running process architecture and emulation status. Installed WPF-to-engine execution and the independent XLSX oracle follow. Ten native update/recovery checks include independent engine and launcher rejection of foreign-platform activation.

The universal installer is assembled from those exact two portables. Separate jobs install it with automatic native selection on x64 and ARM64, and with an explicit x64 compatibility choice on ARM64. The compatibility job first installs native ARM64, then changes the same installation to x64 and performs the actual emulated WPF audit. Checks reject stale native extensions, foreign/unsupported manual choices and unowned populated destinations; program-root and separate user-data sentinels must survive reinstall. Native ARM64 requires Windows 11 22H2 and Windows .NET Framework 4.8.1 or newer. x86, ARM32, RISC-V and unknown architectures remain unsupported.

**These revised architecture gates are awaiting native execution for this candidate.** The preceding x64 checkpoint `274a2d6e` ran 314 engine tests with one private-data skip and no failures, and passed the installed WPF demonstration, independent report verification and eight native update/recovery checks. That evidence does not establish ARM64 or universal-installer acceptance. `universal-build.json` records assembly inputs and hashes; it is not an execution receipt. Only successful `universal-x64-native.json`, `universal-arm64-native.json` and `universal-arm64-compatible-x64.json` receipts establish their respective installed cases. The compatibility receipt explicitly reports emulation. A compile-only installer fixture, PE header inspection or successful cross-build cannot replace these gates.

`publish-update.yml` reconstructs the signed update from the exact published portable bytes and public signature metadata. It tests actual published 0.1.0 and 0.2.0 engines authenticating and staging the new archive, native activation, preserved DPAPI credential/configuration/task counters, upgraded desktop execution, rollback and re-upgrade. Approved audit-memory bytes must survive rollback and re-upgrade. Only after these gates pass can the workflow publish the update asset and activate the stable feed.

`verify-distribution.yml` uses both previous published Windows clients to authenticate the actual public feed, download its actual HTTPS asset and verify the signed manifest and every application byte. These receipts are attached to the release. They are separate from an offline update fixture.

Publisher keys and private client data never enter CI. Ed25519 update authenticity is functional and distinct from Windows Authenticode. The optional Authenticode build path requires a CA-issued signing certificate; no such certificate was supplied for this work.

## Release decision rules

The release can be distributed after its implemented-feature, native deployment and authenticated-delivery gates pass. It must not be described as universal Excel/VBA support, universal future-template interpretation, verified behavior of every future model, or complete independent financial acceptance of all actual branch reports. Those limitations are visible in the application, request matrix and final handoff.
