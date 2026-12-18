# Windows 0.9.1

[Setup](FIRST-START.md) · [Changes](RELEASE-091.md) · [Application control](LOCAL-ASSISTANT.md) · [Chat requirements](specs/chatgpt-chat-091.md)

The [0.9.1 patch workflow](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/.github/workflows/windows-091-release.yml) covers the desktop transport, permission checks, Windows x64 and ARM64, installation, optional learning packs and upgrade preparation. Check the exact release receipts, signed update and final installed version independently. These checks do not establish that a specific signed-in ChatGPT client can call the private plugin. Record each [client trial](specs/chatgpt-chat-091.md#live-client-checks) separately. Real financial reconciliation remains open.

# Windows 0.9.0

[Setup](FIRST-START.md) · [Changes](RELEASE-090.md) · [Application control](LOCAL-ASSISTANT.md) · [Acceptance criteria](specs/control-090.md)

The corrected 0.9.0 installer accepts 64-bit Windows 10 from build 10240 and Windows 11 on x64 and ARM64, regardless of edition. See [setup](FIRST-START.md#install-or-update-090) for the fresh download. Use the checksums and test results for the corrected files. The installer replaces the old 0.8.3 launcher and applies the correction to an existing 0.9.0 installation. For newer signed versions, the [required update screen](FIRST-START.md#maintain-the-application) asks you to choose **Download and install** once. The tests cover selected systems only. The build, installed tests, signed delivery and full real-world acceptance are separate checks. The remaining sections record earlier versions.

# Windows 0.8.3

[Windows guide](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.8.3/docs/FIRST-START.md) · [Release details](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.8.3/docs/RELEASE-083.md) · [Installed checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.8.3/installed-assessment.json)

Linux remains on 0.7.2. The previous reports below retain their original scope. Full product acceptance is open.

# Get It Taxed 0.7.2 checks

[Source code](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/tree/c08145d7304dd38026077a0b9a45355a4e5a1ff5) · [Screen tests](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49417035458) · [Installer and engine tests](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49417035568) · [Windows installer preview](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49430132931) · [Screenshots](APPEARANCE.md)

The app opened on all five target systems. All eight installer checks passed. The strict check for all 675 requirements stopped automatic publication. The product owner approved a release exception for 0.7.2 with the outstanding items [listed below](#what-remains-open). User acceptance and financial validation remain open.

## Signed updates and installation

[Publication checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49433061340) · [Online delivery checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49436019355) · [Signed upgrade results](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.2/previous-upgrade-validation.json) · [Checksums](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.2/SHA256SUMS.txt)

GitHub verified the signatures and rebuilt the updates from the tested files. The release checks covered 26 upgrade and rollback cases, five installer transitions from the earlier signing key and five native package inspections. The 0.7.3 packages were used only to test the next update and rollback. The public release is [0.7.2](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.7.2).

All 25 online delivery jobs passed. The previous clients were checked against the feed for their own signing key. Windows Authenticode certification is separate from signed app updates.

## Desktop checks

* Windows and Linux showed the new [Workspace](screenshots/workspace-072.png). The [compact Windows screen](screenshots/compact-072.png) shows the menu, Help, Refresh and window controls at 760 × 460.
* Each installed build exercised the three audit modes. The tests checked four theme choices, 15 sliders, typed values, automatic sizing, preview and both ways to refresh.
* The tests used selected screen sizes and simulated input. They cannot show how every monitor, screen reader or graphics driver will behave. The app can use solid panels if blur is unavailable.
* The [setup preview](screenshots/installer-072.png) came from the same setup file used in the Windows installation tests. It shows the first page before setup makes changes.

## Installation and engine results

The Windows setup checks covered x64 and ARM64, plus x86 on x64 and x64 on ARM64. Linux checks covered Debian packages and compressed archives on x64 and ARM64. The 32-bit Windows app ran under WOW64. A native 32-bit operating system was outside these checks. The optional sentence encoder remains unavailable for the 32-bit app.

Each run below found 2,595 engine tests. Skipped tests are counted separately.

| Test system | Passed | Skipped | Failed |
|---|---:|---:|---:|
| Main engine run | 2,572 | 23 | 0 |
| Windows x64 | 2,506 | 89 | 0 |
| Windows ARM64 | 2,506 | 89 | 0 |
| Windows x86 on x64 | 2,501 | 94 | 0 |
| Linux x64 | 2,566 | 29 | 0 |
| Linux ARM64 | 2,566 | 29 | 0 |

All 24 generated challenges passed. Separate tests checked saved reports for 1,000 and 10,000 unique workbooks. The largest file index test used one million small files with 16 distinct contents. It recorded all two million rows with zero extraction errors. These tests used synthetic data.

## What remains open

The installed assessment includes the platform evidence. The engine assessment alone credits fewer requirements. Partial coverage means some scenarios still need work or verification. Outside evidence may include a separately reviewed audit or a live provider check.

| Requirements | Passed within scope | Partly covered | Need outside evidence |
|---|---:|---:|---:|
| Original 540 | 352 | 156 | 32 |
| Additional 135 | 30 | 91 | 14 |
| Total | 382 | 247 | 46 |

Before relying on figures, review unresolved items and compare them with the original records and an independently accepted report for the same period.

---

# 0.7.1 release validation

This update changes how the Windows and Linux desktop displays pages, text and navigation. The checks below describe what to verify. Use the build receipt and test results for the exact release to determine what passed.

## Check the combined build

[Source](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/tree/e90aeb59e18d18cd846a3562b1aa0f3eab39af25) · [Installer checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49402110083) · [Engine checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49402110073/job/152054790206) · [Scale checks](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49402110073) · [Test receipt](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/COMBINED-071-RECEIPT.json) · [Full assessment](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/COMBINED-071-MASTER-ASSESSMENT.json)

The eight installation checks used the three Combined downloads. A separate test opened each Windows and Linux desktop and checked the layout. The [small Windows window](screenshots/combined-071-windows-small.png) shows where to find Refresh. The [Linux example](screenshots/combined-071-linux.png) uses 125% display scaling.

All eight installer checks passed. The engine suite recorded 2,570 passes and 23 skips. An [independent run](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49404485557/job/152062873130) on the same source recorded the same outcome for each test. User acceptance remains open. Review the assessment before relying on an audit result.

The engine also passed [all 24 generated cases](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/COMBINED-071-UNIVERSAL-ACCEPTANCE.json). These covered all three modes, financial calculations, missing data and errors in files. They do not establish that a client report is correct.

| Requirements reviewed | Passed within scope | Partly covered | Need outside evidence |
|---|---:|---:|---:|
| 540 original requirements | 337 | 156 | 47 |
| 135 additions | 5 | 112 | 18 |

The screen tests cover selected sizes on Windows and Linux. Testing across physical monitors, all desktop environments and assistive technologies remains incomplete.

Two checks in the wider build needed separate verification. The 32-bit Windows test for optional learning tools failed during setup and [passed on a new runner](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49403376334/job/152058965350). The optional sentence encoder remains unavailable on 32-bit Windows. A Linux x64 model runtime download was interrupted. The [Linux x64 package job](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49402110083/job/152054554859) completed the same download and ran a local model.

Use the installer named **Combined**. Match the file with `COMBINED-071-SHA256SUMS.txt`. The source revision and both engineering commits appear in `COMBINED-071-RECEIPT.json`. Read the combined assessment for the current limits. Original signed updates and earlier Desktop downloads have separate receipts.

1. Choose two figures in a dated file and forecast both. Preview a different percentage for each figure. Switch back to the first figure and confirm its draft was retained.
2. Apply a question filter, review a past audit and return to the file. The filter should disappear during audit review and return with the file.
3. Collapse a result and select **Show**. Edit a shared option, change profiles and check for a warning before discarding the edit.
4. Check a date range and a financial calculation against the original worksheet. Review report cells and supporting evidence before relying on any result.
5. Open **Workspace** and analyze a sample file. Type another question without sending it. Press **Ctrl+R**. The question, file and result should stay in place. Select a saved report in **Audit history**, start a correction and choose **Refresh** in the top bar. Verify the same report stays selected and the unfinished correction is still there.
6. Start the offline example. Choose **Refresh** while the example is running. Check that the run appears only once and keeps its progress.

## Check the desktop

1. Start at 1366 × 768 with the taskbar or desktop panel visible. Check that the title bar and window controls are reachable. Maximize the window, restore it and repeat on a larger display.
2. Change display scaling and move the window between monitors when available. Resize it and check the default text size. Set a larger font or text scale, then resize again and check that your choice remains in effect.
3. Open and close **Menu** with **Ctrl+F6**. Check that you can reach each page and return to **Workspace**. Test the keyboard and pointer on a narrow window.
4. Add a sample file, enter “Count rows” and send it. Check the result against the file. Open **Data options**, then **Past questions**. Check that only the selected panel stays open.
5. Run the [offline example](FIRST-START.md#run-the-included-example) and find it in **Audit history**. Select a past audit in **Workspace** and check that the suggestions match the audit.

### Additional checks for the desktop refresh

At 520 units wide, use a font size of 20. Type a question, press **Ctrl+K**, and search for “reports”. Try an unknown word and then press **Esc**. Check that the question is still there. Visit all ten pages and use **Help** on each. Check long report names and dates in **Audit history**. An unsuccessful question about a selected audit must remain with that audit when you retry, even if a different file was open earlier.

Use the receipt and checksums that match your installer. Upgrade results for the original signed installer apply to that build only.

## Release evidence and remaining work

Use the [engine assessment](specs/v07-acceptance.md) and [installed application checks](specs/v07-installed-acceptance.md) together. Match the source commit in `BUILD-RECEIPT.txt` to the tested build and the package hashes to `SHA256SUMS.txt`. Check the Windows and Linux installation results, publisher verification, upgrades from prior clients including 0.7.0, and rollback evidence.

The 540 master requirements, 135 additions and 145 earlier checks retain their original scope. Items deferred to user acceptance testing remain open. A passing build cannot certify a client audit. Review unresolved items and compare results with an independently accepted workbook for the same company, branch and period. Keep private workbooks and credentials outside the public repository.

## 0.7.0 validation scope

Use the [engine assessment](specs/v07-acceptance.md) and [installed application checks](specs/v07-installed-acceptance.md) together. The native workflow executes the workbook comparison tests with Calc on Ubuntu 26.04, checks that the packaged files match the tested Windows and Linux payloads, and retains the installation results. On main it repeats strict acceptance before branch cleanup and before staging a draft.

The 540 master obligations, 135 additions and previous 145 checks remain in force. A successful build alone cannot certify a client audit. A signed release requires the accepted build, publisher validation, upgrade and rollback evidence. The client baseline and any credentials stay outside the public repository.

---

# 0.6.0 release acceptance

The [0.6.0 acceptance guide](V06-ACCEPTANCE.md) and [145-requirement register](specs/v06-traceability.json) define the source-bound engine, desktop, learning, financial, scale and native installer/update/rollback gates. A development checkpoint or historical result is not a new successful release receipt. The final public `v06-requirements-release.json`, `BUILD-RECEIPT.txt` and online delivery receipts identify what actually passed.

The historical records below retain their original scope and outcomes.

---

# Get It Taxed 0.5.0 — implementation and acceptance evidence

## Current continual-learning release

The [nine-workstream extension](specs/everyday-learning-0.5.0.md) adds ordinary-page
learning, durable idle training, source rotation, attributed strategy feedback,
checked report review and optional library provisioning. Its changed paths have
focused executable tests in `test_behavior_background`,
`test_continual_source_strategy`, `test_report_review` and `test_ml_provisioning`.
Both desktop implementations include the actual EngineClient adaptive probe.
The final CI engine job runs `benchmark_lifelong_learning.py` and binds its
`lifelong-learning.json` to the source commit. The native installed probes include
the same ordinary-page controls; headless results alone are not native proof.

The earlier candidate's Windows tests exposed SQLite handles left open during
cleanup; native desktop checks also exposed a worker-readiness failure. The
extension closes handles on success/failure, supplies bounded configurable
readiness and distinct child-exit/channel/timeout diagnostics, and keeps both
gates required. The exact final workflow result establishes whether those
Windows paths passed. An earlier Linux pass cannot establish a Windows result.

**Earlier 0.5.0 receipts below describe their recorded source snapshots.** They
remain evidence for that development history, not a claim that the later changed
source has already passed every gate. The source-bound release receipts and
current workflow run are authoritative for the delivered files.

| Extension evidence | Measured local result |
|---|---|
| [Focused integration](validation/everyday-learning-focused-local-0.5.0.json) | 125 affected tests passed in 38.809 seconds; four later decision-retry/selection/privacy checks also passed. Overlapping test executions are recorded separately. |
| [Everyday desktop controls](validation/everyday-learning-desktop-local-0.5.0.json) | Actual private-engine form checks passed, including opt-in, ordinary-page events, stale responses, correction guards, queue cancellation and compatible catalogue import. Both WPF and Avalonia builds passed. |
| [Chronological comparison](validation/everyday-learning-longitudinal-local-0.5.0.json) | Later synthetic recommendation usefulness: enabled 1.0, disabled 0.0; eight of eight saved financial trials matched independent expected values. Measured timing did not establish a speed gain. |

The local comparison records its development-source hashes and scope. Final CI
repeats this required benchmark on the exact committed release source. This
allows a measured preference gain without relabelling a local run as native
deployment or claiming real-auditor time/cost savings.

Version 0.5.0 extends the published 0.4.1 source with actual statistical learning
inside the audit workflow. The [learning guide](LEARNING.md) explains the controls
and boundaries; the [AICL contract](specs/aicl-0.5.0.md) maps the requested
architecture to implementation and executable checks.

The registry contains 63 executable adapters across 12 domains: 45 bundled
standard-library methods and 18 adapters for optional local libraries/models.
The bundled methods need no network, GPU or paid API. Installed code, evaluated
models, and algorithms actually used by a request are reported separately.

Evidence for this release is separated by what actually ran:

| Evidence | What it establishes |
|---|---|
| [Consolidated engine receipt](validation/engine-suite-aicl-0.5.0.json) | One frozen local integration run, exact source fingerprints, test population and explicit skips. Native execution remains separate. |
| [Audit integration](validation/aicl-audit-integration-0.5.0.json) | Actual verified-audit feedback, learned memory ranking, ownership/revocation, current-input authority, and exact financial execution with ML disabled or unavailable. |
| [Desktop learning](validation/aicl-desktop-ui-0.5.0.json) | Both interface builds; actual Avalonia headless EngineClient-driven learning controls, isolated algorithm/model lifecycle, feedback, cold-start honesty and draft preservation. Headless rendering is not native-window proof. |
| [Optional adapters](validation/aicl-optional-adapters-0.5.0.json) | All 18 adapters executed against actual libraries on Linux x64. Tiny random neural fixtures prove APIs, not language or financial quality. |
| [Native query/sequence boundaries](validation/aicl-native-boundaries-0.5.0.json) | The later LambdaMART and CRF corrections executed against their actual libraries: independent task queries, numeric relevance order, and contiguous table sequences. |
| [External library pack](validation/aicl-library-pack-0.5.0.json) | A clean baseline interpreter imported an admitted native pack, trained/predicted with LightGBM in its worker, and revoked a modified pack without changing parent imports. |
| [Published-client migration](validation/aicl-published-migration-0.5.0.json) | Actual old/current source readback, exact legacy records and artifacts, checked additive schema migration, and a real learned model preserved across rollback/re-upgrade. Signed native package execution remains the publisher gate. |

The consolidated local run completed 1,304 tests in 233.442 seconds: 1,286 passed,
17 environment-specific skips, and one release-staging fixture failure. Its
inputs stayed unchanged. The fixture lacked the newly shipped `LEARNING.md`;
adding that required input and asserting the staged guide corrected it. All
eight tests in the affected module then passed. No production code changed
after the full run. The receipt preserves that failure and focused follow-up
separately; final-source full regression runs again in the required native CI.

Model evaluation records its target contract. Binary probabilities use Brier
loss; multiclass predictions use classification error; raw relevance scores use
within-query concordance; duration/reward errors use a fixed training-derived
scale; conformal intervals use an interval score and coverage. Missing comparable
ranking groups cannot claim a measured improvement. Evaluation populations are
held out by audit/feedback group, with task-query and physical-sequence boundaries
preserved inside those groups. Earlier development receipts using a different
metric are not authority to activate a current model.

The required release workflow retains its full engine regression, 10,000-workbook
saved-financial-output gate, five platform builds, native installation, managed
model/credential checks and universal installers. Every installed desktop also
runs the learning controls and the isolated 45-method, 12-domain lifecycle check.
After successful native gates, the published release carries their actual receipts as
`desktop-learning-win-x86.json`, `desktop-learning-win-x64.json`,
`desktop-learning-win-arm64.json`, `desktop-learning-linux-x64.json` and
`desktop-learning-linux-arm64.json`.

Publication additionally requires **eleven actual historical clients**: the six
retained 0.1/0.2/0.3 cases and all five published 0.4.1 Windows/Linux platforms.
Each performs signed upgrade, rollback and re-upgrade. The 32-bit Windows case
retains its explicit WOW64 execution identity. New learning files must survive
rollback byte-for-byte, and the upgraded client must reproduce its actual model
predictions. An older binary is not required to understand 0.5.0's model format.

The build first creates a source-bound draft. Only the successful signing and
upgrade gates publish it and activate the feed; the public-delivery workflow
then tests the actual HTTPS downloads. Consult the release's `BUILD-RECEIPT.txt`,
hashes and native/upgrade/delivery receipts for the exact committed candidate.
A local receipt or this document alone does not declare an unfinished CI job
successful. The release workflow links remain the current publication authority.

Continual learning is included in 0.5.0. Windows Authenticode publisher
certification and Apple Developer ID/notarization remain separate and excluded.
Controlled synthetic learning results do not establish universal real-client
financial accuracy, pretrained semantic quality, or a deployed global service.

## Retained 0.4.1 development and acceptance history

The remaining sections preserve their original 0.4.1 checkpoints. Their version,
commit, test population and native execution boundaries are historical; they
are not substituted for the 0.5.0 release gates above.

This record distinguishes executable implementation, measured local behavior,
exact-source native deployment and professional financial acceptance. A larger
passing test count cannot close an unexecuted or failed financial requirement.
The [0.4.0 request register](USER-REQUESTS-0.4.0.md) preserves the complete scope;
[0.3.0 validation](RELEASE-VALIDATION-0.3.0.md) retains the prior development history.

## Integrated source and release status

### Current financial integrity follow-up

The follow-up based on `8d8d767fc127e223b19781b072a2172f6dd7128f`
retains all ordinary inferred headings and preamble rows as v18 population
candidates. Exact current-instruction header decisions, including complete
alternative family layouts, must account for them. It also checks previously
accepted receipts before current dependency/report use and withdraws current
report notices when an explicit completed-run recheck cannot finish.

The frozen local integration suite completed **1,190 cases: 1,173 passed,
17 environment-specific skips, zero failures or errors**, in 326.336 seconds.
All 343 captured inputs were unchanged during the run. The subsequent adoption
of main's 0.4.1 identity changed exactly five version fields; the remaining
338 captured inputs are byte-identical. This is local implementation evidence.
The final candidate still requires its own Windows/Linux, installer and saved
financial-output CI; earlier native results do not certify these later changes.

The first candidate, `fe0f3fa805b2b60bd47bd26770723dbdac17d6f8`, passed
the full hosted Python suite (1,190 cases, 13 skips) and the 10,000-workbook
financial gate. Its desktop probes failed compilation with CS4007 because an
awaited file read occurred inside a byte-span comparison. The four affected
statements in the two desktop probe files now await into a byte-array local
before the unchanged equality check. This later probe-only correction needs
fresh native execution; the failed run is not an installed-desktop pass.
[Compile follow-up](validation/native-probe-async-followup-0.4.1.json)

That compilation correction passed compilation in `9f85825`, and the installed
checks then exposed an actual recheck defect: unchanged task results could arrive
in a different order, changing the publication digest and unnecessarily rewriting
the workbook. Every uncompressed workbook part remained identical; archive entry
timestamps changed. `4fcd64d` makes the retained plan's task order authoritative.
The subsequent compatibility correction independently verifies an older saved
workbook before reusing its original file, receipt and publication counter.
It also preserves the legitimate partial-to-verified filename transition through
the existing publication budget. Two-branch cross-version probes confirmed the
original ten task receipts and both workbook byte streams stay unchanged, while
the positive transition retains the earlier partial file and publishes the new
verified file at attempt two.
[Publication compatibility](validation/retained-publication-equivalence-0.4.1.json)

A separate reviewed scheduler change releases obsolete verifier/context locals
before reconstructing the next independent input. One paired, instrumented
5,000-workbook v18 observation retained all 10,000 detail records and identical
financial values, while sampled process-tree peak RSS fell from 624,676,864 to
481,710,080 bytes (22.89%). Application times were 79.821 and 81.273 seconds;
no speedup or larger-capacity claim is made. Full evidence and separate verifier
inputs remain present.
[Memory measurement and limits](validation/worker-memory-lifetime-0.4.1.json)

Windows testing of `4fcd64d` exposed three further failure patterns. Actual
Application reproductions established that an accepted folder alias could be
mistaken for a later redirection; a manually authored legacy fixture also kept
an aliased source root unlike the real indexer. A concurrent test observer used
one shared append file even though its actual receipt and workbook checks had
passed. The integrated `ac61a55` correction retains the admitted canonical
output directory, authenticates older aliases against original report parents,
normalizes those synthetic fixture paths and records concurrent test observations
in separate exclusively created files. Original evidence checks and the bounded
notice process remain in force. The earlier failed native jobs remain failures;
the complete corrected combination requires its own Windows/Linux execution.

The final local combination based on `ac61a554` completed **1,203 cases:
1,186 passed, 17 explicit environment-specific skips, zero failures or errors**,
in 287.373 seconds. All 345 captured source, test, desktop and packaging inputs
were unchanged throughout. This includes the alias corrections, older-publication
equivalence path, genuine partial-to-verified progression and scheduler memory
change. [Exact combined local receipt](validation/engine-suite-publication-memory-0.4.1.json)

[Exact local suite and version transition](validation/engine-suite-financial-integrity-0.4.1.json)
· [Follow-up review](validation/financial-integrity-review-0.4.1.json)
· [Header decisions](specs/source-header-decisions.md)
· [Retained result rechecking](RETAINED-RESULT-RECHECKING.md)

Independent raw-OOXML reconciliation matched all **13,143,697 populated cells**
and all **906,348 populated physical rows** across 182 original workbooks against
the frozen v18 reader, with zero mismatched, extra or unvalidated cells. These
are retained candidates, not an accepted transaction population or completed
client audit. [Extraction receipt](validation/source-extraction-v18-followup-0.4.0.json)

### Earlier publication checkpoint

The 0.4.0 candidate passed the source-bound build and staged a draft. The
publisher validated all six historical upgrade receipts and all five current
package inspections. A new remote benchmark branch appeared before promotion,
so the sole-main check stopped publication and the stable feed stayed on the
existing public release. The 0.4.1 candidate merges that branch's standalone
historical observer and requires fresh exact-source build, cleanup, signature,
upgrade and public-delivery evidence. Earlier receipts retain their original
source and version identities.

[0.4.0 build and cleanup run](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48343288478) · [0.4.0 publisher run](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48352299651)

At the earlier integration checkpoint, all 23 reviewed remote branch heads were ancestors of the local integration
commit, including the concurrent `69c7a16` follow-up discovered after the first
publication to main. The audit preserves PRs #1 through #4 and the three historical
release tags. The combined source reader is v17.

The earlier local engine suite on frozen application and test checkpoint `9f22403`
ran 1,110 tests in 196.366 seconds. It passed 1,093 with 17 explicit skips and
no failures or errors. The skips cover eight native Windows API cases, three
native macOS cases, two PowerShell checks, two real D-Bus tests requiring UNIX
sockets, and two optional measurements requiring a private template or native
spreadsheet oracle. The subsequent merge added only an isolated benchmark
workflow and two evidence receipts. Earlier extraction, benchmark and native
receipts retain their original source identities. Current native deployment,
remote cleanup, complete live financial acceptance, million-workbook performance
and publication each require corresponding measured evidence.

The [local suite receipt](validation/final-integrated-tests-20261209.json) records
the exact checkpoint, command, skip reasons and log digest. Fresh complete audits
then ran against the same frozen v17 application implementation:

| Physical unique XLSX files | Raw and indexed records | Selected records | Verified sum / mean | Application / independent oracle seconds |
| --- | --- | --- | --- | --- |
| [1,000](validation/complete-audit-1000-20261209.json) | 2,000 | 1,995 | 20,009.85 / 10.03 | 6.932035 / 1.060451 |
| [10,000](validation/complete-audit-10000-20261209.json) | 20,000 | 19,995 | 2,000,099.85 / 100.03 | 46.114755 / 10.806256 |

Both runs checked every physical workbook and saved output independently,
preserved the mean formula, verified all three outputs and needed zero repairs.
The 1,000-file case also used a different worksheet name and output column.
The receipts separate fixture generation, application execution and oracle
timing and bind the implementation before and after each run. These are
explicitly authored synthetic plans, not live model or actual client acceptance,
and the timings describe this measured environment. The ordinary CLI demo also
passed its independent saved-report check for both branches with zero repairs.

The later concurrent branch added generated inventory references and request
commitments. Integration uses the same workbook-specific schema for page sizing,
measurement and dispatch, and the same request fingerprint for capacity preflight
and checkpoint resume. The frozen combined checkpoint `c80c156` completed
**1,127 tests: 1,110 passed, 17 explicit skips, no failures or errors**, in 250.313
seconds. The [follow-up receipt](validation/integrated-contract-followup-tests-20261209.json)
binds its production, test, packaging and workflow files. A subsequent two-file
storage-probe fix prevents caller-directory package substitution while preserving
relative-path and timeout behavior; its real subprocess regression failed before
the fix and passed afterward, with 47 passing focused checks and two native skips.
The final published source still requires the complete native CI suites.

Published main `a346805` passed its engine and 10,000-workbook jobs, both Linux
native jobs, all four Linux universal installs, and all five standalone native
runtime/build/install stages. Its Windows regression suites failed on four
test-owned SQLite handles left open during temporary-directory cleanup. Explicit
reader closure fixes those fixtures without changing production budget behavior
or assertions. [Run 48330913215](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/48330913215)
therefore did not authorize branch cleanup or draft publication. Fresh workflow
receipts identify the final integrated candidate and its release-gate results.

After the engine, 10,000-workbook synthetic financial execution, native and universal install gates pass, branch cleanup
checks ancestry relative to the tested main SHA, deletes only merged branches
with explicit leases, and verifies that main is the sole branch. Draft creation,
promotion and stable-feed activation recheck the applicable tested main SHA.
Authenticated upgrade and rollback remain separate publication requirements.

[Branch integration audit](validation/branch-integration-20261209.md)

## Native deployment and update gates

The owner's 9 December 2026 instruction makes Windows/Linux the current delivery
scope. A public 0.4.1 release requires all five payload jobs: Windows x86/x64/ARM64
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

A [separate hosted 10,000-workbook receipt](validation/synthetic-financial-execution-10000-0.4.0.json)
records 20,000 physical source records, three verified tasks, and one saved
report with zero model calls. Its engine and benchmark hashes match the recorded
source `176ba0c`. The current release gate requires a fresh run against the exact
release build source. The isolated million-workbook financial workflow uses a
full-pipeline pilot and retains successful or unsuccessful results separately
from the source-only million-workbook workflow.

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
