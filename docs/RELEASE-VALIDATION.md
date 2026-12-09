# Get It Taxed 0.3.0 — implementation and acceptance evidence

The original requirements remain the authority. Version 0.3.0 adds persistent learning, managed local models, dynamic discovery, active model switching and six native OS/architecture payloads while expanding source, formula and acceptance coverage. A successful build establishes deployment readiness for tested functionality; it does not certify every possible financial requirement.

**Release publication requires the six-platform native and universal-installer gates.** The attached `BUILD-RECEIPT.txt` identifies the exact source commit and successful workflow, and `SHA256SUMS.txt` identifies installer/portable bytes. Signed-update and online-delivery receipts establish actual distribution separately. Development observations below retain their original outcomes and source checkpoints; they cannot substitute for the exact release build. The [request matrix](USER-REQUESTS-0.3.0.md) maps the previous gaps and subsequent user requests to implementation and explicit boundaries.

The build workflow stages a draft after native and universal installation gates. Public release publication additionally requires actual 0.1.0/0.2.0 upgrade, rollback and re-upgrade tests against the signed candidate plus inspection by all six current native clients. The publisher checks the candidate's build hashes and source tree before reconstruction. The stable feed activates only after the draft becomes public. This ordering keeps a failed historical upgrade from first becoming visible after an immutable public release.

## Functional verification

| Area | Functional code and independent check |
|---|---|
| Persistent learning | `audit_memory`, `audit_memory_patterns`, `learning_context`; actual historical import/approval, artifact integrity, company/global isolation, corrective lifecycle, import trust stripping, backup/delete and same-run context retention tests |
| Current requirements outrank history | An actual two-branch audit at threshold 25 learns methods; a new template at threshold 50 with changed quantities/amounts produces the new branch totals 701.25 and 802.80. Planning receives bounded hints; blind inventory does not. No previous financial answer is a current input. |
| Failed-attempt learning | Real ambiguous lookup consumes four attempts, creates pending observations, then approval permits advisory retrieval. A new threshold 50 and changed sources produce 73.91. Changed commitments, fabricated attempt histories and cross-company retrieval are rejected; real unexpected worker death retains completed failure observations. |
| Observation style and corrections | Finite approved style features reach actual planning; changed template structure retains compatible methods. Company-specific correction meaning is quoted as bounded advisory guidance, with historical numeric/date/path literals removed and global promotion stripped. |
| Safe model switching | Real spawned task regression records physical executor entries: accepted count remains attempt 1 with byte-identical receipt; interrupted sum continues at attempt 2 with replacement-model repair/review. Cancelled requests remain charged. Invalid settings do not interrupt active work. |
| Interrupted switch | Fault injection after credentials/settings save leaves an explicit pending journal. Reopening refuses ordinary resume until desired settings are reapplied. Altered revision history fails validation. |
| Managed local inference | Native runtime integrity/import/download, snapshot-bound extraction, executable helpers, process ownership/start/stop/restart, interrupted operations, model list/pull/GGUF import/delete/profile selection; controlled loopback HTTP/real subprocess tests and separately identified actual-vendor receipts |
| Model discovery and extensions | Provider metadata and custom paths, unknown capability preservation, paginated catalogues, stale-cache protection on malformed/incomplete responses, offline policy, optional synthetic JSON probe, declarative HTTP adapter and exclusive structured-response schemas |
| Hardware and model recommendations | CPU/RAM/storage/GPU/VRAM/acceleration discovery using bounded OS/vendor APIs; unavailable metadata stays unknown. Worker limits account for measured cgroup/affinity constraints. Actual returned model sizes and loaded-model metadata inform explicit resource estimates; no model is selected/downloaded and no compatibility, speed or audit-quality result is inferred. |
| Native protected credentials | Windows DPAPI, macOS Keychain and persistent Linux Secret Service backends; backend/scoping/lock regressions. Real native save/read/reopen/lock/unlock/persistence gates are separate from synthetic tests and remain release requirements. |
| Desktop controls | WPF and Avalonia call the same engine for profiles, catalogues, measured recommendations, memory, acceptance and authenticated updates. Typed provider fields preserve nested objects/lists/nulls; concurrent settings writes and stale responses are guarded. Headless form checks are separate from installed native UI execution. |
| Native identity and signed updates | Six platform markers checked against actual payload binaries; OS/process identity and emulation observed independently. Signed file population/modes, resumable downloads, independent activation/recovery and legacy Windows compatibility have dedicated regressions and target-native gates. |
| Independent requirement completeness | Primary and blind-verifier inventories see original workbook pages separately; exact citations/metrics/columns/predicates and omitted explicit destinations are checked; required source pages retain context |
| Excel expansion | 102 recognized function names in supported forms; typed blanks/errors, names/constants, structured table references, shared formulas, preserved original formula text and fresh cache validation |
| Source completeness | Native-table residual regions including numeric-only evidence, malformed-coordinate rejection, BOM/delimiter/preamble handling, streamed JSON arrays, ODS and SpreadsheetML XML; independent record/population regressions |
| Full-workbook baseline acceptance | Separate OOXML reader compares cells, numeric/text values, formula text/caches, date epoch, relevant formatting/structure and preserved advanced package parts. Different scopes, changed report bytes, missing caches and partial runs cannot pass. |
| Optional learning isolation | Learning timeout/cancellation after durable in-time financial verification preserves reports and emits completion. Unfinished financial work or a financial commit after the original deadline still fails. |
| Existing functionality | Original decimal, evidence, relational, publication, repair, privacy, configuration, updates and execution suites remain part of the full release gate; they were not replaced by feature demonstrations. |

Tests using controlled protocol responses establish executable integration and deterministic invariants. They do not establish that a real model understands every template.

## Retained regression evidence

The [original-test comparison](validation/original-test-retention-0.3.0.json) retains all 166 original 0.2.0 test identities: 155 bodies are unchanged and 11 retain their original assertions with the documented fixture/API adaptations. This is a static retention check, not an execution result.

At source `9fc54b1bc19078b41ac5dda0be93ad12531bfc46`, [workflow 48227305655](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48227305655) executed 529 engine tests on every native target with no engine-test failures. Linux executed 518 and skipped 11 platform/private cases; macOS executed 520 and skipped 9; Windows executed 499 and skipped 30. The separate integrated model failures recorded below do not change those engine results or become successful deployment acceptance. Later release receipts identify the final source and its own test results.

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

The current private master envelope check covers **32 worksheets and 68,643 cells**. The reference-decoder/capacity checkpoint `8649d771ab336b3a3f516206c16d78404f745421` passed in 1.231 seconds with 23 controlled provider requests, a largest request of 36,647 UTF-8 bytes and **925,357 conservative budget units** including reserved output capacity. The configured 65,536-unit per-request and 1,000,000-unit run limits were unchanged. These are byte-based reservation units, not measured provider token usage. The envelope check does not claim semantic interpretation by a live model.

The supplied private source archive contains 183 physical inputs: 182 workbooks and one signature-confirmed Office owner artifact. The new reader indexed the workbooks with zero extraction errors. Eight representative probes across four branch folders matched 36,902 physical detail records, 199 groups and 398 count/sum comparisons against a separate raw-worksheet-XML reader. Physical row membership, headings and numeric results matched. These are representative population checks, not all annexures.

Private inspection also found overlapping exports among candidate populations for annexure 11.2. Some populations were identical; another pair overlapped substantially. Annexure 12.2 requires reconciling differently structured sales/return populations for one branch. Blindly combining every candidate would not establish correct totals. The original source documents and private comparisons remain outside the repository.

## Actual historical-memory ingestion

The supplied current master, current H1 sources and older report were imported as explicitly mixed-period reference material into an isolated store. All 185 original/snapshot hash and size comparisons matched; reopening retained 14 pending entries (one episodic, 12 procedural and one semantic). No entries were approved, and retrieval returned zero hints. The [sanitized ingestion receipt](validation/history-import-0.3.0.json) records the observed counts. This validates real-file import, persistence and the pending-trust barrier; these materials are not a matching-period baseline and no financial correctness was inferred.

## Live model and full professional acceptance

The release includes a configurable live interpretation exercise and a complete actual-master execution path. Real local inference evaluation uses an explicitly configured test-only model and loopback endpoint, without a supplied plan or simulated provider responses. It is not a product default or an endorsement of that model for every audit. Each attempt retains its real outcome; protocol/grammar fixes do not rewrite failed attempts or reset a run's repair budget.

Live connectivity is separate from semantic audit acceptance. A model may reach the endpoint and return valid JSON yet produce unsupported requirements, incorrect scope or incomplete source mappings. Such outcomes remain partial/unresolved. A real-model evaluation receipt must be read alongside the controlled integration tests.

The actual financial evaluations used official **Qwen3-4B Q4_K_M** weights and the official **llama.cpp b12977** CPU runtime, with both downloaded artifacts checked against their published hashes. The allowlisted [live-inference receipt](validation/local-inference-0.3.0.json) records exact identities, settings and **all nine financial-audit attempts** without client names, private paths, source figures or prompts. Earlier runtime memory was approximately 6.12GiB; per-run peak measurements are retained separately. Connection/JSON and catalogue checks passed; this endpoint's per-model capability metadata remained unknown after HTTP 404.

| Financial attempt | Observed state / elapsed time | Accepted outcome and boundary |
|---|---|---|
| 1 — initial structured alternatives | Partial / 376.23s | Invalid top-level keys rejected; four initial-inventory attempts consumed. |
| 2 — shared alternative schemas | Partial / 280.28s | Mixed inventory/read fields rejected; four attempts consumed. |
| 3 — exclusive final/read alternatives | Partial / 262.22s | Prose branch list rejected; four attempts consumed. |
| 4 — actual private master and sources | Waiting / 469.32s | First request reached its configured 300-second timeout; 182 workbooks/182 tables extracted with zero errors, **zero branch reports**. Three inventory attempts had not started. |
| 5 — typed inventory and optional identifier | Partial / 631.79s | Unsupported targets rejected; zero verified and 27 unresolved cells after four attempts. |
| 6 — nonempty-array contract | Partial / 869.66s | No accepted inventory; 27 unresolved cells after the initial attempt and three repairs. |
| 7 — explicit A1 target contract | Partial / 901.89s | Same audit resumed after an environment interruption and a recovery-driver polling error; spent budgets retained. No accepted inventory; 27 unresolved cells. |
| 8 — exclusive citation/reference alternatives | Waiting / 823.74s | Three structurally valid answers failed current-template company/citation grounding; the fourth request timed out at 300 seconds. No accepted inventory or report; no unused inventory attempts. |
| 9 — grounded references, 16,384-token runtime context | Waiting / 222.03s | Connection/JSON passed. Server exit -9 (SIGKILL) was observed after processing 4,608 prompt tokens; its cause was not established. First inventory attempt remains in flight, one request/25,363 conservative units charged, three attempts not started, no accepted inventory or reports. |

These are six partial and three waiting outcomes, with **no complete live financial acceptance**. Live testing exposed structured-response portability defects that were fixed and regression-tested. The private run used the typed schema before the optional requirement identifier was added; subsequent attempts used the different contracts identified in the receipt. Later corrections do not turn earlier outcomes into successful acceptance. No model budget or repair counter was reset to conceal a failure.

Attempt 9 retained the same pinned model/runtime and 8,192-output limit, with a test-only 16,384-token runtime context after two separate 32,768-context startup failures. Those startups did not begin financial audits: the first earlier driver omitted its exit code, and the second recorded -9. The ninth audit charged 208.465809445 seconds; 222.03 seconds includes startup/connection/harness work. Its largest reported child RSS was 3,451,612KiB. SIGKILL was observed; an out-of-memory cause was not proven. The original eight run objects and fingerprints remain unchanged, and the ninth fingerprint was copied from its retained checkpoint rather than recomputed from later code.

No confirmed accepted baseline for the same company, branches and H1 period was supplied. The older report is useful historical material, but its totals cannot be substituted for an accepted same-period oracle. The new comparator implements the acceptance path; the absence of that independent financial baseline remains an unclosed professional-acceptance milestone.

## Native deployment and update gates

`build.yml` requires engine and installed-package checks for `win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`, `osx-x64` and `osx-arm64`. Each target packages a matching self-contained .NET desktop, native private Python runtime and dependencies. Windows also bundles authenticated Microsoft app-local CRT. PE/ELF/Mach-O inspection establishes payload structure; actual OS/process diagnostics establish native execution or explicitly classified emulation. Neither substitutes for the other.

Windows WPF and Linux/macOS Avalonia must execute the installed private engine, produce the demonstration reports and pass an independent XLSX oracle. Protected credentials must persist through reopening and behave correctly while locked. Native tests on all six targets also require actual managed-runtime/model operations and process architecture measurements. Headless controls/form-binding tests run against the actual engine but do not establish native window-system, keyring or installed-package acceptance.

Universal installers are assembled from the exact per-architecture portables. Windows requires automatic selection on both native architectures and the separately enabled x64 compatibility/migration case on ARM64. That case must measure the actual x64 desktop/interpreter as emulated; the managed bootstrap's actual process machine is measured separately. Linux Universal `.deb`/`.tar.gz` and macOS Universal `.pkg` select the measured native seed. Their six installed-selection cases cover both Linux installer formats on each native architecture and the macOS package on each native architecture. Reinstallation must preserve recognized user data and reject unowned populated destinations, mixed native payloads and unsupported choices.

Run `48219440492` retained a failed Windows x64-on-ARM migration gate: the installed x64 interpreter's `IsWow64Process2` result had a zero process-machine field, which the earlier probe incorrectly labelled native ARM64. Microsoft documents that [x64 on ARM64 does not use the WOW64 namespace](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ne-processthreadsapi-machine_attributes). The corrected engine, desktop, bootstrap and acceptance probes use [GetProcessInformation(ProcessMachineTypeInfo)](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_machine_information) for the actual process machine; unavailable or unknown ARM process identity cannot pass. Native x64 Windows 10/Server 2022 retains its unambiguous older-API path. Earlier zero-WOW64 observations and the historical runtime receipt remain unchanged, but they do not establish the previously inferred native-ARM managed-bootstrap interpretation. A new actual process-machine observation and the complete migration gate must establish the corrected result.

Native Windows ARM64 requires Windows 11 22H2+/Framework 4.8.1; macOS requires version 14+; Linux has measured GLIBC and declared display/system-library prerequisites. Native x86, ARM32, RISC-V, ChromeOS and arbitrary other OS/processor combinations remain unsupported.

**Development checkpoints retain their actual failures.** Run `48214272434` passed 446 engine tests on both native Linux hosts before its real keyring re-unlock fixture failed; macOS also exposed native child-inventory/Intel-identity/startup test issues. Corrections targeted those measured failures. Run `48227305655` at `9fc54b1` passed the engine suites and installed-package checks on all six native targets, while its model gate failed separately on Windows ARM64, Linux x64 and macOS ARM64. The Linux receipt records official release metadata HTTP 403 with a required 1,657-second retry delay; the bounded operation correctly refused to retry earlier. The Mac receipt records a 30-second runtime-start deadline after authenticated runtime/model downloads, with no inference. These results remain distinct from later corrected diagnostics and the final integrated release. Assembly manifests such as `universal-build.json` record inputs/hashes, not executed installation outcomes.

Real vendor evidence already retained has narrower scope:

- [Windows runtime receipt](validation/managed-runtime-windows-0.3.0.json): official Ollama 0.40.21 download/hash/import and actual native x64/ARM64 server start, health, stop, reopen/restart and close. These checks do **not** load model weights or execute inference.
- [Linux management/inference receipt](validation/managed-model-linux-0.3.0.json) and [native server/runner receipt](validation/managed-model-linux-native-runner-0.3.0.json): an independently hashed CPU subset of the official Linux x64 archive, official test-only Qwen3-0.6B GGUF import/list/use, one structured JSON response, native process measurements, deletion/blob absence and shutdown. The derived CPU ZIP and its upstream member commitments are explicit. This does **not** establish the complete GPU-inclusive archive, GPU acceleration, financial interpretation or other platforms.
- The full-archive, tiny-model native gates are separate release requirements. [Windows diagnostic 48227673125](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48227673125), at source `b8af128878f3cc8c4ed96fe42b332e5be2eceea1`, passed on native x64 and ARM64; the [new inference receipt](validation/managed-model-windows-0.3.0.json) binds its actual artifacts and workflow logs. Each downloaded the official runtime and pinned test GGUF, imported/listed/selected the model through the real manager, made one structured JSON request through the provider adapter, measured the native server/runner, rechecked the exact loaded digest immediately before stop, reopened to verify persistence, deleted the model/blob and closed. Windows process handles and creation-time ownership remain bound through exit verification; authenticated Windows console helpers are accounted for separately and cannot substitute for an inference runner. The earlier runtime-only receipt above is unchanged. Unknown actual process architecture cannot pass any native gate. Test-only model identities are not application defaults, and one JSON response is not financial acceptance.

`publish-update.yml` reconstructs six signed packages from the exact tested portable bytes and public signature metadata. Current native clients inspect each matching package. Actual published Windows x64 0.1.0 and 0.2.0 engines separately authenticate/stage the new archive, activate it, preserve DPAPI credentials/configuration/task counters, run the upgraded desktop, roll back and re-upgrade. Approved audit-memory bytes must survive rollback and re-upgrade. There is no previously published native ARM64/Linux/macOS application; a current-client same-version inspection is not labelled a historical upgrade.

`verify-distribution.yml` uses all six current native clients plus both previous Windows x64 clients to authenticate the actual public feed, download its actual HTTPS asset and verify the signed manifest and application population. Six independently signed platform envelopes coexist with the separate legacy Windows x64 envelope. Current-client receipts identify same-version distribution verification. Online receipts remain distinct from offline fixtures and are required before claiming that the new feed is operational.

POSIX update/recovery checks additionally enforce signed executable modes, exact file population, preserved initial-install commitments and independent bootstrap recovery. The gate creates an actual approved audit-memory mapping through the installed private interpreter and reopens its full entry, history and learning preferences after every exercised activation, rollback and recovery; the actual database-file hashes must remain unchanged before and after each read. These are native same-version recovery fixtures, explicitly separate from historical published-version upgrades. Interrupted downloads may resume only against the same signed version/platform/hash; every completed package is revalidated. Saved automatic check/download preferences default off, run only online/idle and do not authorize activation.

Publisher keys and private client data never enter CI. Ed25519 update authenticity is separate from Windows Authenticode, Apple Developer ID signing/notarization and operating-system package-repository trust. No Windows-trusted or Apple-trusted publisher receipt has been supplied for this candidate.

## Release decision rules

The release can be distributed after its implemented-feature, native deployment and authenticated-delivery gates pass. It must not be described as universal Excel/VBA support, universal future-template interpretation, verified behavior of every future model, or complete independent financial acceptance of all actual branch reports. Those limitations are visible in the application, request matrix and final handoff.
