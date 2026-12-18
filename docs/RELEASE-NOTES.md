# Windows 0.9.1

[Setup](FIRST-START.md) · [Changes](RELEASE-091.md) · [Application control](LOCAL-ASSISTANT.md) · [Chat requirements](specs/chatgpt-chat-091.md)

Version 0.9.1 adds a browser connection for the private **Get It Taxed Chat** plugin on its owner's account. In **Connect to ChatGPT** choose **Start ChatGPT session** after approving app access. Check the account and choose **Connect this PC**. Keep the app and tab open. The local **Get It Taxed** plugin remains available in Codex on this PC. Use the [connection guide](LOCAL-ASSISTANT.md) to check which plugin can run your request.

# Windows 0.9.0

[Setup](FIRST-START.md) · [Changes](RELEASE-090.md) · [Application control](LOCAL-ASSISTANT.md) · [Acceptance criteria](specs/control-090.md)

The corrected 0.9.0 installer accepts 64-bit Windows 10 from build 10240 and Windows 11 on x64 and ARM64, regardless of edition. See [setup](FIRST-START.md#install-or-update-090) for the fresh download. Use the checksums and test results for the corrected files. The installer replaces the old 0.8.3 launcher and applies the correction to an existing 0.9.0 installation. For newer signed versions, the [required update screen](FIRST-START.md#maintain-the-application) asks you to choose **Download and install** once. The tests cover selected systems only. The build, installed tests, signed delivery and full real-world acceptance are separate checks. The remaining sections record earlier versions.

# Windows 0.8.3

[Windows guide](FIRST-START.md) · [What's new](RELEASE-083.md) · [Connect a local assistant](LOCAL-ASSISTANT.md) · [Installed checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.8.3/installed-assessment.json)

Start a fresh template audit to use the new planning and Excel checks. **Open local results** lets you review the local workbook while the AI works. If a request times out or reaches its limit, check **Audit status** in the local copy for verified values and unresolved items. A partial report needs review before use. Full financial acceptance remains open. Linux stays on 0.7.2.

## Previous Windows releases

[0.8.2](RELEASE-082.md) · [0.8.1](RELEASE-081.md)

# Windows 0.8.0

[Windows guide](FIRST-START.md) · [Release details](RELEASE-080.md) · [Installed checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.8.0/installed-assessment.json)

Linux remains on 0.7.2. The previous reports below retain their original scope. Full product acceptance is open.

# Get It Taxed 0.7.2

[Download 0.7.2](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.7.2) · [Install or update](FIRST-START.md#install-or-update-072) · [Review the checks](RELEASE-VALIDATION.md)

The product owner approved distribution with user acceptance and financial validation still open. Of 675 requirements, 382 passed within the tested scope, 247 have partial coverage and 46 await external evidence. Review unresolved items against your original records.

The new check mark is made of three folded sheets. Look for it on the Windows installer and in the Windows and Linux apps.

* **Start in Workspace.** Add a file or folder, type a question and choose **Send**. The first screen makes room for your work when you open a result.
* **Find a page.** Select an icon with its name, or press **Ctrl+K** and type the task. On a smaller window, **Menu** opens the page list and **Esc** returns you to your question.
* **Make it comfortable.** In Workspace, open **Settings** and expand **Appearance**. Follow your computer’s theme, use light or dark, or set a schedule. Pick an accent or type your own color. Drag a slider or enter a number. Choose **Preview appearance** to try your changes. End the preview to return to the saved look.
* **Choose how much detail to see.** Glass and blur depend on your computer. The app can switch to solid surfaces for better contrast or when it needs to save resources. Larger text and reduced motion are still supported.
* **Refresh safely.** Choose **Refresh** or press **Ctrl+R**. Your page, drafts, results and active audit stay in place. To calculate new figures after editing a file, run the analysis again.

Your saved choices take priority over the new blue default. The update keeps the existing audit engine, verification rules and repair limits. Keep checking partial results against the original evidence.

---

# Get It Taxed 0.7.1

## Combined installer for Windows and Linux

Use the [combined installation steps](FIRST-START.md#installing-the-combined-071-release) to get the desktop changes and both engineering updates in one installation. This build still reports 0.7.1.

* Choose **Refresh** or press **Ctrl+R** on any page. **Refreshed** appears when the check finishes. Your drafts stay open. Refresh leaves running audits alone and does not send questions or check online for updates.
* Ask for several figures in one question. For example, try “Forecast sales and quantity for the next six months” with a file that has both columns and enough dated history. Check the units and results separately. Choose a figure to try a what-if change without changing its original forecast.
* Review the filters the app understood from your question. These stay with the selected data. Opening a saved audit hides the file filters until you return to your data.
* Check the new date, financial and statistical calculations. The source reader can also handle more structured documents, including some Word, HTML and XML tables. Check the evidence in each report. Unsupported layouts and ambiguous calculations can still require review.
* Search for a page with **Ctrl+K**. Choose **Show** to reopen a collapsed result. Review unsaved changes before switching settings.

The original signed update and the earlier desktop installers remain available. Their receipts apply only to those earlier builds. The combined package has its own test receipt and checksums. User acceptance testing remains open.

## Earlier desktop improvements

This Windows and Linux update focuses on screen fit and making common tasks easier to find.

* The window uses the space available on your display at startup and when you move it between screens. Default text size adjusts with the window. Your own font size or text scale takes priority.
* On smaller windows, the sidebar can close to give you more room. Choose **Menu** or press **Ctrl+F6** to reopen it.
* In **Workspace**, add a file or folder and ask a question. Press Enter to send or Shift+Enter for a new line. Suggestions change when you select a past audit. Open **Data options** for columns, filters and forecast settings.
* Use **New audit** for templates and **Audit history** for saved reports. Open **Learning** to review privacy choices.

### Desktop refresh, also version 0.7.1

* Press **Ctrl+K**, type a task such as “reports” or “text size” and press **Enter**. In narrow windows the menu takes the place of the page until you choose where to go. **Esc** returns to your draft.
* Choose **Help** for the current page. Open **Local models** to set up AI on this computer or **Audit memory** to review saved methods.
* Questions about a saved audit stay with that audit, even after an error. File controls return when you leave the audit. Open the details only when you need them.

These desktop improvements are included in Combined. One installation is enough. The signed updater still offers the original 0.7.1 to users on 0.7.0.

User acceptance testing remains open. Check partial reports, missing evidence and unresolved items before using the results. See [release validation](RELEASE-VALIDATION.md) for what to verify.

---

# Get It Taxed 0.7.0

This version adds a shared workspace for audit questions, business analysis and forecasts on Windows and Linux. See the [workspace guide](WORKSPACE.md) for examples. Existing local, hybrid and agentic mode choices remain available.

* You can change a named numeric cutoff in the master workbook. The next audit checks the definition and recalculates the affected operations. External names, formula results and uncertain thresholds cannot serve as fixed inputs.
* Forecasts check the underlying calendar periods in each group. Missing months can make a group ineligible even when another group has complete data.
* The settings editor can recover after a provider is removed. You can review changes at the selected level without overriding a narrower preference. Resetting shared visual settings from deterministic mode preserves hidden AI budgets.
* Large task receipts can span several database rows. The engine verifies their order and content before reuse. The HTML evidence view links to the complete records.

Check [release validation](RELEASE-VALIDATION.md) before relying on an installation. A development build can produce partial reports. Review withheld cells and scope questions before using any figures.

---

# Get It Taxed 0.6.0

Version **0.6.0** adds three execution choices and ALIA to the existing AICL foundation. All existing audit infrastructure, the original 63 adapters and compatible learned state remain part of the application. The registry now contains 69 executable adapters: 51 bundled methods and 18 optional adapters.

## Everyday audit work

Both desktops show the three mode choices on Home and Run Audit. Full deterministic mode compiles supported current workbook requirements locally and blocks agents and generative provider calls. Hybrid compiles each requirement first, then uses the existing configured agents for eligible unresolved work. Full agentic keeps the existing AI-led workflow and gains bounded deterministic tools. All modes share current-source indexing, exact operations, independent verification, memory and machine learning.

The compiler reads current scope, headings, thresholds, expressions and dependencies without a fixed company or annexure layout. Unsupported or materially ambiguous instructions remain explicit. Partial table contracts preserve independently checked cells while withholding unknown fields; those partial receipts never become verified upstream inputs. Archives join the existing source reader with bounded expansion, private bundled RAR decoding and independent original-container/member verification.

Scalar requirements distinguish all rows, nonblank field values and distinct field values. Hybrid assistance for an imported plan uses the same durable request and token budget as other audit work; reopening a run cannot reset its spent allowance.

## Authorized autonomous learning

ALIA adds a persistent per-user runtime, scoped relationship graphs, source preparation, workflow prediction, evaluated transfer and bounded AutoML. Existing privacy choices remain authoritative. New recommended learning choices require visible acceptance. Continuing after the window closes, login startup, selected-source preparation and reviewed catalogue downloads each have their own permission. Active audits take priority over optional work.

Optional library and model-data provisioning uses exact source/asset hashes, platform and dependency checks, licence information, download/storage budgets and explicit authorization. Offline import remains available. The day-one structural prior has disclosed synthetic provenance; an installed model is not automatically a financially qualified model.

Ordinary ML requests share one deadline across selection, current library admission, worker ownership, startup and execution. The saved startup policy remains intact, with its effective allowance capped by the request's remaining time. Late results are withheld and existing audit checks remain in force. If timely computation is followed by slow receipt persistence, its truthful execution history can remain, while the caller receives no prediction, decision identity or executed-decision notification. Full integrity checks and saved resource limits remain required; native gates measure actual request wall time.

Repeated ML library checks create fewer temporary file-path objects while retaining the complete filesystem scan and integrity checks.

Shutdown releases owned model resources without reopening a removed database. Windows library and model change notifications discard prior admission evidence and permit only one complete fresh check; actual integrity failures remain errors. Model paths retain their original ownership during cleanup, including when a rejected replacement path points elsewhere. Native archive builds use the discovered compiler executable and verify the exact version, processor banner and real decompression results.

Background source scans read fresh filesystem metadata without following links. Entry types and reparse checks use the same fresh record, so cached Windows directory listings cannot supply stale change hints. All existing metadata fields, entry limits, cancellation and visible filesystem errors remain in force; every admitted audit still hashes its actual source bytes.

Read-only status checks cannot falsely reject a new foreground operation; genuine competing writers remain excluded. An audit stays visibly busy until its actual resource reservation is released. Cleanup attempts every owned handle, and uncertain release keeps further mutations blocked with a recovery message. Focused native checks include the universal x64 installer on ARM64 as well as native Windows installations.

Local model provisioning keeps public completion pending while its operation remains owned. Its saved outcome cannot overwrite a newer operation, and a completed worker's final thread activity cannot falsely block the next audit. Uncertain resource cleanup keeps the owning manager blocked with recovery guidance. Attached managers check actual kernel operation ownership: if Windows already unlocked the final guard before reporting a descriptor-close error, another manager may observe completion while the original manager retains its recovery state. Status readers do not take the writer admission guard.

Windows login startup keeps short commands in the current user's Run entry and saves longer commands as a native Unicode Startup shortcut. Registration is read back before being reported as active, and permission withdrawal removes either representation. This supports long data-directory arguments while retaining Windows' executable-path and total process-command limits.

Windows shows actionable guidance for consent, provider setup, learning settings and correction choices. Expected user-input messages retain credential redaction; unexpected internal errors keep their generic notice. Installed desktop checks require an unchecked model-install click to leave its job and permission unchanged.

## Installation and evidence

The native Windows process test owns a dedicated parent-and-child fixture with explicit readiness and release. It checks that complete process tree instead of inspecting descendants of the long-running test runner. Inaccessible process observations still fail, with bounded numeric context retained for diagnosis; access rights, lifetime checks and cleanup rules remain strict.

Optional Windows ARM64 runtime installation recognizes the separately reviewed Ollama v0.40.22 archive and its exact unused foreign DLL, retaining the original v0.40.21 handling and strict native/import checks. Official runtime jobs retain public release and archive identity even when download or admission fails; credentials and release response bodies are excluded.

The current five release targets remain Windows x86/x64/ARM64 and Linux x64/ARM64. Because the old private signing key is unavailable, existing 0.5 users make a one-time explicit 0.6 installer handoff. The new key is never silently trusted by the old updater. Actual installer, retained-data, signed-update and rollback gates cover every target. The original signed 0.5 feed stays intact. The separate 0.6.1 build used to exercise a newer signed update is acceptance-only and is never published as a production release.

The complete 145-requirement register must pass source-bound engine, real desktop-control, longitudinal, three-mode, financial-scale, source-scale and native release gates. Final receipts distinguish synthetic financial/protocol coverage from real language-model quality and professional audit acceptance. Windows x86 is exercised under WOW64 on an x64 host.

Each target also needs an installed ALIA receipt. It records actual current-user startup registration and invocation, installed engine-owner exit, daemon recovery, a fresh registered start after losing both runtime processes, retained synthetic learning state and pending work, and permission withdrawal. These component checks use actual OS processes and registration facilities. They do not claim a physical login, reboot, GUI-window-close experiment or training completion after owner exit; existing detached-learning tests provide their separately stated evidence.

Read [first start](FIRST-START.md), [learning](LEARNING.md), [formal acceptance](V06-ACCEPTANCE.md) and [publisher migration](PUBLISHER-TRUST-MIGRATION.md).

---

# Historical Get It Taxed 0.5.0

Version **0.5.0** adds adaptive continual learning to the existing audit workflow.
Learning runs on current evidence, learns from authenticated audit outcomes and
approved feedback, and evaluates models before allowing them to affect later
recommendations. The current template, exact financial calculations, complete
source population and independent verification still govern every report.

## Learning in real audit work

- Optional behavior learning works on existing pages. Allowed navigation, action
  outcome, duration, setting and offered-model choices can produce evaluated
  next-page and preference hints. Collection starts off and has its own controls;
  a separate Learning-page visit is unnecessary.
- Durable background jobs wait for app idle time and measured CPU, memory and
  battery headroom. New activity, audits, cancellation and permission withdrawal
  stop optional work before promotion. Interrupted work is retained honestly.
- Source learning rotates through a bounded persistent index with representative
  sampling and file/feature invalidation. The full financial population remains
  authoritative. Exact candidate-use receipts teach combination, order and
  permitted parameter choices; success alone does not credit every algorithm.
- History includes report review, optional edited-workbook comparison, a fresh
  audit investigation and explicit method approval. A proposed replacement number
  never becomes a learned financial answer. Approval withdrawal revokes both
  the corrective and ordinary knowledge admitted through that review.
- Optional pack discovery lists actual compatible published CPU packs. Downloads,
  imports, local model-file admission and removal need explicit permission.
  Missing binary libraries remain unavailable; the bundled algorithms still work.
- The release adds a chronological learning-on/off benchmark with actual saved
  synthetic financial outputs. It reports measured utility and resource fields
  without turning unmeasured human effort or model-cost savings into claims.

- An executable registry covers 12 domains with **45 bundled methods** and
  **18 adapters for optional local libraries and models**. Bundled methods need
  no extra download, GPU or paid API. Trained methods require suitable reliable
  examples; missing optional dependencies are shown explicitly.
- The orchestrator chooses applicable methods using available data and models,
  observed usefulness, latency, errors and measured resource headroom. It can
  combine results or perform dependent reranking. Decision records identify
  the methods that actually ran and any sampling or fallback.
- Real audit context now receives document, spreadsheet, retrieval, relation,
  anomaly, pattern, temporal and repair advice. Learned memory ranking acts
  only after the existing scope and evidence-admission checks. Ready-task
  scheduling preserves dependencies, worker limits and the repair budget.
- Verified outcomes and explicit usefulness choices feed scoped statistical
  learning. Training continues after the replay window fills and survives
  restart. Predictions do not become their own labels.

## Evaluated models and user controls

- Earlier audit groups train each candidate; later groups evaluate it. Metrics
  distinguish class probabilities, class labels, query-relative ranking,
  durations, rewards and prediction intervals. Task queries and contiguous
  spreadsheet sequences remain separate within each audit group.
- Model versions retain parameters, lineage and evaluation evidence. Measured
  improvements can be promoted automatically. Worse candidates are rejected;
  drift can restore a better retained model. Missing monitoring history is
  explicit. Withdrawing approved evidence invalidates dependent models.
- Organization, user and company namespaces separate local learning and memory.
  Retained audits keep their captured configuration and model choices. Disabling
  ML preserves the existing audit workflow.
- Both desktop interfaces include **Learning** controls for decisions, feedback,
  models, fitting, evaluation, promotion, rollback, export/import, deletion and
  optional library packs. Suggestions learn from actual authorized choices.
  **Check learning** executes all 45 bundled methods and 16 lifecycle checks in
  an isolated synthetic workspace; it does not train a client's models.
- Optional trusted library packs live outside the signed application. Import
  checks platform, Python ABI, native headers and exact file hashes. Local neural
  models use admitted local assets; no model or library is silently downloaded.

Read the [easy Learning guide](LEARNING.md),
[algorithm mapping](specs/aicl-algorithms.md) and
[implementation/evidence contract](specs/aicl-0.5.0.md) for full coverage.

## Installation and release acceptance

The release retains all five Windows/Linux targets and eight universal-installer
cases. Installed desktop checks now execute the learning controls. Signed
upgrade coverage adds all five actual 0.4.1 clients to the six older cases, for
**eleven historical upgrade/rollback/re-upgrade cases**. Learning state, approved
memory and existing private data must survive these transitions.

The source-bound native build, 10,000-workbook financial check, signed publication
and real public-download receipts establish the delivered version. See
[release validation](RELEASE-VALIDATION.md) for measured outcomes and limits.
Synthetic checks do not establish universal financial accuracy or a deployed
global service. Windows Authenticode certification and Apple Developer ID /
notarization remain separate; **continual ML is included in 0.5.0**.

---

# Historical Get It Taxed 0.4.1 release notes

The following notes retain the previous release's scope and evidence. Its
continual-learning exclusion was superseded by the 0.5.0 implementation above.

Version **0.4.1** extends the existing application with measured planning capacity,
additional grounded financial transformations, report-only historical learning,
sparse workbook output layouts, sharded source storage and a Windows x86 payload.
The original user stories remain the acceptance authority. Package identity,
implementation coverage and actual financial acceptance are separate facts.

The 0.4.1 candidate incorporates the standalone historical benchmark observer
that arrived during publication checks. The 0.4.0 draft was never published.
The new source revision requires fresh matching build, upgrade and publication
receipts. The observer measures a pinned historical application and does not
change the current audit verifier.

[Historical benchmark observer](../scripts/scale-diagnostic/README.md)

## Financial completeness and retained results

- Ordinary inferred source headings and preamble rows stay in the candidate
  population until a current, exact physical row/cell decision accounts for
  them. Complete alternative layouts support reordered source-family columns
  without silently omitting a possible first record.
- Whitespace-only company or branch identities remain unresolved evidence.
- Saved verified receipts undergo bounded current verification before supplying
  dependencies or current reports. Successful rechecks preserve original
  attempts, receipt bytes and model charges; incomplete checks retain history
  for retry.
- Both desktop interfaces expose rechecking a completed audit. Rejected input
  and launch errors refresh current/historical report lists, while original
  workbook bytes remain intact. A failed supervisor start no longer strands an
  active owner and blocks the next retry.
- Incomplete requirement discovery cannot publish intended financial values or
  stale formula caches as currently accepted output.

These changes require the final candidate's native build and installation
checks. They do not establish complete actual-client or live-model financial
acceptance. [Current evidence](RELEASE-VALIDATION.md)

## Model configuration and recovery

- Automatic planning capacity measures the actual initial planner and independent
  inventory requests through supported provider token-count endpoints. It uses
  reported active context/input limits, reserves the selected output allowance,
  and keeps field-level evidence for the decision. Unknown limits or count APIs
  remain an explicit fallback; a known impossible fit pauses before planning.
- An explicit retained-audit action can apply new model profiles to a waiting, cancelled, interrupted, failed or partial audit. It preserves current input commitments, accepted receipts, elapsed time and spent budgets; another active audit or a failed checkpoint supervisor blocks the change. Ordinary idle Settings Save configures future audits and does not unexpectedly resume old work.
- Users can choose automatic or manual context paging in both desktops. No model,
  endpoint, company or financial rule becomes an application default. The selected
  page layout and spent budgets survive resume and model changes.
- Inventory wire contracts distinguish scalar requirements from table layouts,
  use valid physical cell references and return bounded, complete validation
  feedback. Full semantic and evidence validation still applies to every answer.
- A changed retained planning-contract fingerprint now produces an explicit compatibility pause, preserving its original attempts and proposals. It cannot turn into a fallback financial plan or spend repair attempts. Legacy fingerprints are not silently rewritten.
- Optional local runtime/model files remain user choices. A larger model or an
  estimated memory fit is not a guarantee of inference throughput or audit quality.

## Current evidence and exact publication

- Cited structural section headings can supply record fields, including branch or
  account context, with the exact source cell, original text and covered detail
  rows retained. An ambiguous intervening section stops inheritance.
- Structural source evidence is available through lazy, hash-checked planning
  documents. Complete coverage does not require eagerly loading all source rows
  into each prompt.
- Relational group and projection stages support aggregation before joins, safe
  arithmetic and independent reconstruction. Repeated measures require declared
  reduction semantics; a join cannot silently multiply its denominator.
- Explicit percentage literals, fraction units and percentage-point units retain
  their meaning through predicates, groups, repairs and publication. Numeric
  thresholds are compared before output rounding. The saved workbook's effective
  number format is checked; an untyped 30 cannot silently display as 3000 percent.
- Table columns can be separated by spacers. Exact current header citations
  determine physical offsets. Production writes, independent reconstruction,
  dependencies, repair contracts and stale clearing all respect those positions.
- Bounded Excel wildcard matching expands criteria, exact lookup and search
  behavior, including escaped wildcards. Unsupported forms and resource limits
  remain explicit rather than becoming zero or a stale cached answer.

## Persistent historical learning

The historical master and SOURCE folder are independently optional when importing
an old completed report. Missing context is recorded explicitly; absent files do
not acquire fabricated hashes, counts or source mappings. Report-only imports
produce pending, answer-free formula patterns and finite style features.

Approval, correction, invalidation, company separation, export/import and deletion
remain available. Applicable current textual requirements and current sources can
make an approved pattern eligible even when the new template contains no formulas.
Eligibility is not acceptance of the method's applicability. Equal-relevance
calculation methods are not displaced solely by later style approvals. Current
requirements and current records still determine every financial result.

Version 0.4.1 introduced no continuous model retraining. Long-term accuracy improvement must
be measured through independently checked audits rather than inferred from the
size of the knowledge base.

## Source storage and platform maintenance

- New evidence caches use bounded SQLite shards instead of one large DuckDB file
  per distinct workbook. Existing DuckDB records remain readable on payloads that
  retain the legacy reader. Windows x86 supports new SQLite indexes; its installer
  refuses migration when retained DuckDB indexes need the unavailable 32-bit
  reader or the retained-history check is incomplete. Content-addressed publication
  handles concurrent Windows readers only after independently checking an identical
  regular-file winner and its complete hash.
- Read-only BIFF8 XLS constants are extracted with explicit cell and formula-cache
  boundaries. Aggregate footers require structural evidence and are not excluded
  solely because a transaction label contains a familiar word.
- The current release and feed scope is five Windows/Linux payloads: `win-x86`,
  `win-x64`, `win-arm64`, `linux-x64` and `linux-arm64`. Installers and updates
  select matching payloads; normal updates retain the installed architecture.
  Historical Apple packages, signed metadata and optional diagnostic paths remain
  retained, but do not authorize or block this publication or promise a 0.4.1
  Apple package.
- The Windows x86 execution gate measures an actual 32-bit process under WOW64
  on x64 Windows. It does not establish native 32-bit Windows OS acceptance.
  Linux x86, RISC-V and native ChromeOS have no established application deployment
  acceptance. Linux ARM32 has a [preparation-only cross-publish receipt](validation/arm32-crosspublish-0.4.0.json)
  for inspected hard-float binaries; native desktop, installer, credentials,
  inference and update acceptance remain unestablished. ARM32 is excluded from
  the current release and feeds.
- The release requires eight universal installer cases: Windows automatic x64
  and ARM64 selection, explicit x64-on-ARM64 and x86-on-x64 compatibility, and
  Linux `.deb` plus `.tar.gz` installation on both x64 and ARM64.
- Historical upgrade gates require six actual published clients: Windows x64
  0.1.0 and 0.2.0, followed by Windows x64/ARM64 and Linux x64/ARM64 from 0.3.0.
  Each must upgrade, roll back and upgrade again while preserving protected
  credentials, approved audit memory, source data and original task counters.
  Historical 0.3.0 metadata still verifies its original six-platform population,
  including Apple; that retained evidence does not expand the current upgrade
  matrix.
- Package signatures continue to authenticate exact bytes. No GitHub immutable
  release setting or lock on Anna's editable inputs and settings is required.

## Release and financial acceptance

The exact-source build, installer, upgrade and public-delivery receipts establish
which packages passed deployment. They cannot establish every financial annexure.
Read [current validation](RELEASE-VALIDATION.md) and the [requirement register](USER-REQUESTS-0.4.0.md)
for measured scope, retained failures and remaining limitations.

The owner has no accepted matching-period H1 baseline. The older report is useful
historical material and is never substituted for H1 expected amounts. Unavailable
physical measurements, tax/payroll records or ambiguous source categories remain
explicit evidence gaps. Model execution itself must also succeed; the missing
baseline is not an explanation for all earlier failures.

Complete Excel/VBA/add-in semantics, every possible future instruction/provider or
file format, universal hardware compatibility and century-scale binary operation
are not established. Windows publisher certification, Apple Developer ID and
notarization, and continuous ML retraining were excluded from the 0.4.1 round.
Ed25519 update authenticity remains implemented and required.
