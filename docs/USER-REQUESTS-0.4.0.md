# Get It Taxed — remaining user requirements after 0.3.0

Status: active implementation and acceptance work. This document does not declare
unfinished work complete and does not replace the original user stories.

## Instructions for this round

The owner requested completion of the remaining red/yellow items in the supplied
independent 0.3.0 assessment, while preserving the working application and its
existing release, native installation, signed updates, model freedom, audit memory,
parallel execution, verification and repair limits.

The owner explicitly excludes Windows publisher certification, Apple Developer ID
and notarization, and continuous ML model retraining from this round. Existing
retrieval-based audit memory remains in scope. The owner also explicitly rejects
enabling GitHub immutable-release protection. Do not enable it or introduce locks
that prevent changing templates, sources, business rules or supported settings.
Package signatures and reproducible audit evidence continue to check what actually
ran; editing current inputs remains supported through a newly captured audit.

No company, branch, annexure name, source filename, period, threshold, provider or
model may become a fixed business rule. Recommendations must retain manual choice.
Historical amounts are not current evidence. A smaller output or skipped source
population cannot satisfy the original completeness requirement.

## Current delivery scope — 9 December 2026

The latest owner instruction prioritizes Windows and Linux and removes Apple support as a delivery requirement. Current release gates and signed feeds therefore require Windows x86/x64/ARM64 and Linux x64/ARM64. Historical Apple releases and their integrity checks remain recorded; optional Apple diagnostic builds cannot authorize or block this Windows/Linux release. An additional processor can be recognized or prepared without being called an accepted deployment target. Automatic hardware and OS detection reports observed capabilities, and package admission independently checks compatible payloads.

## Preserved starting point

- Application source: `62339d7e1fdfb9e3ba3ed5a9cc03dd307a9451dc`, released as 0.3.0.
- Starting main: `4d8576e4df0fb93e7187e63a845629614732171f`.
- Final released engine suite: 548 passing tests and 11 explicit skips; all 165
  earlier passing Linux test identifiers retained.
- Six native payloads, nine universal-installation cases and seven public-delivery
  jobs passed. The stable release and signed feed remain available during this work.
- Nine original live financial evaluations: six partial, three waiting, zero
  complete; a separate same-run continuation also did not establish acceptance.
- Actual private master: 32 worksheets, 68,643 inventoried cells; actual source
  extraction: 182 workbooks, zero extraction errors. No completed actual branch
  report was established by the previous live audit.
- The owner has no accepted matching-period H1 baseline. Do not ask for it again,
  substitute the older report, invent expected figures or attribute the entire
  execution failure to that missing baseline.

## Requirement-by-requirement work register

Repeated entries in the pasted assessment are mapped to the same requirement.
Historical red entries for the already completed six-platform migration are
preserved as historical comparisons, not newly reopened defects.

| ID | Requested outcome | Work and required evidence |
|---|---|---|
| F01 | Complete actual H1 audit and every branch report | Diagnose real model/engine failures, execute the current master and sources through the ordinary application pipeline, verify all intended outputs and retain unresolved evidence explicitly. |
| F02 | Correct actual annexures including 11.2 and 12.2 | Independent source-population and calculation reconciliation, with no annexure-specific engine rules or copied historical answers. |
| F03 | Live financial acceptance across configurable providers/models | Run an independently checked financial fixture through the selected real provider; preserve exact profile/model/resource evidence. An adapter, mock response or one JSON answer does not establish financial acceptance for every model. |
| S01 | Discover every intended requirement and interpret changed instructions | Strengthen independent inventories, grounded references, current scope and lossless paging. Exercise changed wording/layout/thresholds. Finite tests cannot certify every future natural-language intention. |
| S02 | Retrieve every applicable source record | Trace source roles, evidence families, scope, complete populations and structural exclusions; retain ambiguities rather than silently dropping data. |
| X01 | Complete Excel/VBA/add-in and advanced workbook behavior | Inventory actual workbook features; implement concrete missing semantics and readers with independent results. Preserve unsupported features without accepting stale caches or executing untrusted code. Full compatibility remains open until its applicable behavior has evidence. |
| X02 | Every source format | Extend real readers and inspectable unsupported-format handling. Future undocumented formats require a defined parser and evidence; a filename extension alone is not support. |
| P01 | Windows x86 | Verify current .NET/private-Python/dependency feasibility, implement compatible payload and installer/update identity, and obtain accurately labelled execution evidence. |
| P02 | Linux x86 | Establish an actual desktop/runtime/dependency stack and execution evidence; do not relabel an x64 build. |
| P03 | ARM32 | Establish a compatible native runtime, private dependencies, desktop, packaging and actual execution scope. |
| P04 | RISC-V | Establish a compatible runtime/dependency stack and actual deployment evidence; architecture detection is insufficient. |
| P05 | ChromeOS native application | Distinguish a native application from a Linux-container or remote-browser deployment. Preserve that distinction in acceptance claims. |
| P06 | Every OS/hardware combination and century-scale maintenance | Preserve extensibility and accurate prerequisites; establish finite supported targets individually. Unknown future operating systems or hardware cannot be certified by present tests. |
| L01 | One million genuinely unique Excel workbooks | Generate unique physical workbooks, independently check content, measure cold/warm extraction, cache size, records, resource use and errors. The previous repeated-content CSV result cannot substitute. |
| L02 | Complete million-file audit execution | Measure full scope/plan/execution/publication separately from indexing. Retain the workload, resource conditions and independently expected outputs. |
| L03 | Performance on Anna's hardware | Provide reproducible hardware/benchmark measurements and execute on that hardware when it is available. Remote CI measurements are not that machine's acceptance. |
| H01 | Comprehensive GPU performance validation | Use an actual selected inference backend/model and measured device execution; distinguish GPU enumeration, memory estimates and real accelerated inference. |
| M01 | Demonstrated accuracy improvement from accumulated memory | Compare independently verified current audit outcomes with and without applicable approved knowledge, keeping current source/template authority. Do not introduce continuous retraining this round or promise inevitable long-term gains. |
| A01 | Every future provider protocol and parameter | Preserve configurable profiles and declarative extensions; implement concrete new transport semantics when defined. Unknown future protocols cannot be tested today. |

## First reproduced issues and measurements

1. The restored actual master has no formula cells. Its failed live execution
   stalled in requirement interpretation; additional formula functions alone
   cannot resolve that first blocker.
2. The existing first inventory request repeats schema material and uses verbose
   JSON encoding. The retained local-model logs show expensive cold prefill.
   Measure exact prompt tokens and latency before/after any lossless change;
   retain full schema validation, evidence, independent review and run budgets.
3. Source role detection admits some mixed-label aggregate footer rows as detail.
   Recognize grounded structural evidence without broad text-only exclusion or
   assuming that every footer value is the same measure as the detail records.
4. The source cache creates one DuckDB file per distinct source content. A measured
   1,000-unique-workbook baseline consumed 800,175,267 logical cache bytes for
   2,000 detail records. Address the actual storage overhead before attempting a
   million-unique-workbook measurement.

## Working and release discipline

- Preserve original failed runs and accumulated budgets; label new diagnostics
  and new acceptance invocations separately. Never manufacture a successful live
  result with an imported hand-authored plan.
- Private workbooks, reports, model prompts, keys and credentials stay outside the
  public repository. Commit synthetic reproductions and deidentified evidence.
- Independent tests must assert observable behavior, complete relevant populations,
  source lineage, exact financial values and saved workbook results.
- New native support requires matching package identity, runtime/dependencies,
  installed application, protected credentials, update/recovery and public delivery
  evidence. Cross-compilation and emulation must be labelled as such.
- Publish a new version only from the tested source; do not overwrite 0.3.0 assets
  as a substitute for an upgrade. Do not enable GitHub immutable-release protection.
- Report implemented, measured, unresolved and explicitly deferred requirements
  separately. A red/yellow item becomes green only for the behavior actually
  implemented and demonstrated.

## Implemented corrections in the 0.4.0 development round

These entries record finite implemented behavior and its evidence. They do not
convert the broader universal or actual-financial requirements above into passes.

| Requirement | Implemented correction | Verification boundary |
|---|---|---|
| F01 / F03 / S01 | Measured initial request token capacity, editable automatic/manual paging, stricter scalar/table inventory contracts and bounded complete feedback | Actual provider count endpoints and real local attempts; successful full financial interpretation remains a separate gate |
| F02 / S02 | Cited section context, aggregate-before-join, exact projection, explicit percentages, complete population and unit verification | Synthetic adversarial tests and private actual-source diagnostics; ambiguous financial meaning is retained |
| S01 / X01 | Current-header-derived noncontiguous output columns | Production and independent reconstruction, dependency/repair invariants, saved workbook checks and two actual private-master layouts |
| X01 | Bounded wildcard criteria/search/lookups and effective number-format verification | Native synthetic spreadsheet oracle: 32 scalar comparisons and two display checks; full Excel/VBA remains outside this scope |
| X02 / S02 | BIFF8 constants reader, explicit unavailable formula caches and structural footer classification | Generated binary fixtures, source-role tests and current-source diagnostics |
| L01 | Sharded SQLite source storage with old DuckDB read compatibility | One million unique physical/semantic Excel files and two million reconciled records passed on source-index v12; exact workload, version and resources remain bound to its retained receipt |
| L02 | Complete synthetic application execution, dependency calculation, report writing and independent saved-result verification | 10,000 unique Excel files and 20,000 rows passed with an authored plan and zero model calls on v14; the separately started million-file run is not a pass until its final receipt succeeds |
| P01 | Windows x86 payload, architecture-aware installer and signed update identity | Actual x86 desktop/private Python under WOW64 plus installed audit and data-preserving migration; no native 32-bit OS claim |
| M01 | Report-only historical import with explicit missing context; approved answer-free patterns work with formula-free current templates | Actual old report remains pending; synthetic lifecycle/company-isolation tests and meaningful method/style retrieval checks |
| Maintenance | Concurrent Windows source publication, exact-byte checkout preservation, paused model replacement and original-budget retention | Reproduced failures and dedicated regressions; exact-source native gates remain mandatory |

Windows publisher certification, Apple notarization and continuous ML retraining
are excluded by the owner. No change makes templates, source files, business rules
or supported user settings immutable; ordinary cryptographic provenance checks and
the owner's original maximum-three-repair execution policy remain in force.

## 9 December Windows/Linux continuation

Finite implemented corrections include complete initial-request envelope batching, durable budget pauses without charging unsent interpretations, continued independent inventory progress, cited table geometry, preservation of global branch/period evidence across companies, first-row retention, and explicitly grounded date centuries. The current native release population is five Windows/Linux payloads; historical six-platform signatures remain verifiable. Future recorded Windows x86 upgrade cases carry an explicit WOW64 evidence mode. Linux native credential and published-upgrade gates share a private non-activating D-Bus fixture.

ARM32 is a prepared and cross-published desktop target with inspected hard-float binaries, not an accepted native release. A new complete authored-audit benchmark verifies physical populations, independent raw-source arithmetic, persisted attempts and the saved workbook. The million-unique-workbook storage pilot did not fit this workspace and is retained as a blocked measurement, not an executed million-file pass.


## Reviewed follow-up corrections

The isolated implementation is based on `98b009724bbf742c0ed04c3cb88aee4d8068a962`.
Its source review reproduced financial failures beyond the original build icons:

- Independently cited but equivalent output layouts were rejected as conflicts.
- Equivalent company names with different interior whitespace could lose a
  documented source population. Reconciliation now retains grounded aliases.
- Incomplete inventory or conflicting global scope could reach financial repair
  through generic plan recovery. Dedicated pauses and retained-plan guards block
  that path while preserving discoveries and counters.
- Current ordinary planning retains partial candidates when another discovery
  pass accepted the page. A reproduced missed global instruction showed that
  those candidates could still populate a wrong financial cell under a partial
  report label. Final publication now withholds intended values, table outputs
  and formula caches until discovery is complete. Retained candidates remain
  explicitly provisional without consuming another semantic repair or changing
  paid request history.
- A refused global model reservation could consume all remaining repair attempts
  without sending requests. The durable ledger now resumes the same waiting
  attempt and preserves charged requests and verified sibling receipts.
- The Linux credential fixture could activate a second Secret Service daemon
  before its owned daemon registered. Readiness now checks the actual bus owner
  and process/user identities without service activation.
- Executable identity did not fully bind ELF machine, class and byte order.
  Platform discovery now distinguishes implemented payloads, observable Linux
  prerequisites, unsupported CPUs and actual native execution evidence.

Each correction has a synthetic failure reproduction and regression coverage.
These corrections do not establish complete actual financial interpretation,
arbitrary provider quality, new native processor ports or universal future support.
The private-source XML comparison and live-model failed outcome are retained as
deidentified aggregate receipts in `docs/validation/`. The one-million unique-XLSX
workflow measures source extraction and independent accounting separately from
financial report publication.

The later generation-contract correction uses actual worksheet names and delivered
reference handles without changing evidence grounding. Measured planning selections
now retain a request-contract fingerprint; incompatible old measurements pause
before inference without resetting charges or attempts. Linux, DXGI and Metal child
probes import the already-loaded engine in an isolated interpreter rather than
trusting the caller's working directory. The pre-integration local follow-up suite recorded
854 passes, 14 explicit skips and zero failures/errors before a narrow test-only
SQLite connection cleanup. Native acceptance of the final source remains separate.
