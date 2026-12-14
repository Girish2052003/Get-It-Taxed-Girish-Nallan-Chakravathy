# Get It Taxed: first installation and first audit

This guide covers the 0.7.0 Windows and Linux candidate. Check the [release page](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases) for the latest signed version. The [workspace guide](WORKSPACE.md) explains how to review evidence, run an analysis and choose a forecast interval. Use the installer from a published release for your operating system and check its `BUILD-RECEIPT.txt` and `SHA256SUMS.txt`. Existing Mac users can find the historical 0.3.0 instructions below.

**Everyday learning:** review the recommended first-start choices and use
**Accept and save choices** to grant the permissions you want. Existing saved
opt-outs stay in force. Verified audit learning and permitted ordinary-page
preferences work without visiting Learning. Optional training waits for idle
time and available resources. Continuing after the window closes and starting
at login are separate permissions; pending work also survives restart.
[The Learning guide](LEARNING.md) explains the controls, report corrections,
reviewed optional library/model installation, export and deletion.

[GitHub releases](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases) · [Release validation](RELEASE-VALIDATION.md)

## Install once

Choose the installation section for your operating system. Each package includes the application runtimes and private audit engine. Model weights are a separate choice. Microsoft Excel is not required for the implemented calculations, but unsupported Excel/VBA features do not become supported merely because a workbook opens.

### Windows

Open `GetItTaxed-0.7.0-Setup.exe` or its identical download alias `GetItTaxed-Setup.exe`. Keep **Automatically select the native application (recommended)** for native x64 or ARM64 Windows. The installer creates your shortcut and includes the matching private Python, .NET desktop runtime, and native dependencies. The default installation folder is `%LOCALAPPDATA%\Programs\Get It Taxed`.

The other choices are explicit compatibility modes. On compatible Windows 11 ARM64 devices, **Windows x64 compatibility application** uses Windows emulation. Native ARM64 requires Windows 11 22H2 or newer and .NET Framework 4.8.1. On x64 Windows, **Windows x86 application** runs a 32-bit process under WOW64. The x86 acceptance case measures WOW64 on x64 Windows. Native 32-bit Windows remains unverified.

Dedicated installers are `GetItTaxed-0.7.0-Windows-x64-Setup.exe`, `GetItTaxed-0.7.0-Windows-arm64-Setup.exe`, and `GetItTaxed-0.7.0-Windows-x86-Setup.exe`. On x64 Windows, keep the native x64 application if you need to open retained DuckDB indexes from a prior audit. The x86 engine reads new SQLite indexes. An installer switching an existing default-data installation to x86 refuses the change if it finds legacy DuckDB indexes or cannot complete the check, preserving the existing application and private data.

Choose a dedicated program folder, separate from audit data. Reinstalling into a recorded Get It Taxed installation replaces its application binaries, including old native dependencies; settings, credentials, history and learning remain in their separate data directory. An architecture change uses the installer explicitly. Ordinary in-app updates and rollback keep the installed architecture.

### Linux

Use the system package installer to open `GetItTaxed-0.7.0-Linux-Universal.deb` or its identical alias `GetItTaxed-Linux.deb`. It contains both native seeds and automatically chooses the one matching the computer; you do not need to choose x64 or ARM64. The `.deb` installs read-only system seeds and a desktop entry. Its first ordinary-user launch verifies and copies the selected application to `~/.local/opt/get-it-taxed`, where in-app updates can operate without changing system files. Run the application as your desktop user. The system package operation may require administrator authorization; the application does not run as root.

The package declares the required GLIBC and desktop libraries. The 0.7.0 Linux payloads target x64 and ARM64, and native CI uses Ubuntu 24.04 on both. Other distributions require compatible system libraries and a desktop session. The `GetItTaxed-0.7.0-Linux-Universal.tar.gz` alternative supplies the native-selection install helper and the same bundled runtimes; the desktop/file manager's handling of shell installers is distribution-specific. Neither path requires a separate Python or .NET development installation. An existing recognized per-user installation is retained when the system seed is launched again.

### Historical macOS installation for 0.3.0

Use the 0.3.0 release and open `GetItTaxed-0.3.0-macOS-Universal.pkg` on either Apple silicon or an Intel Mac. The guided package identifies the native processor, chooses the matching payload, requires macOS 14 or newer and installs for the current user at `~/Applications/Get It Taxed.app`. Unknown or contradictory identity is rejected instead of selecting a guessed payload. Per-architecture packages remain available for validation. The native installation checks verify actual installed processes and reports on both Mac architectures.

### Package trust and private data

The five 0.7.0 package identities are `win-x86`, `win-x64`, `win-arm64`, `linux-x64` and `linux-arm64`. Linux x86, ARM32, RISC-V and ChromeOS are outside the current packaged release. Ordinary application updates retain installed OS and architecture.

Use the package from Girish's repository or the deployment package he supplies. Windows Authenticode and Apple Developer ID/notarization are separate publisher-certification requirements; neither is established by the internal update signature. No trusted certificate/notarization result is claimed without its actual release receipt. Do not disable operating-system security to treat an unverified package as certified.

Application files and private data have separate locations:

| System | Private settings, audit history, snapshots and memory |
|---|---|
| Windows | `%LOCALAPPDATA%\GetItTaxed` |
| Linux | `$XDG_DATA_HOME/GetItTaxed` when `XDG_DATA_HOME` is an absolute path; otherwise `~/.local/share/GetItTaxed` |
| macOS | `~/Library/Application Support/GetItTaxed` |

Keep selected source folders and report destinations separate from program files. Back up reports and the application data directory. OS-protected credentials require the corresponding user account and secure store; copying a data directory does not transfer access to another account's secrets.

## Run the included example

Open Get It Taxed and choose **Try a sample audit**. This creates a synthetic master, nested source folder and two branch reports on your computer. The example runs without internet or an API key because its execution plan is supplied with its test fixture.

The expected successful result has two branches, no unresolved cells and no repairs. The East branch includes two transactions totalling 300.30; West includes two totalling 550.55. The master workbook retains its formula for mean value.

This confirms that the installed desktop can communicate with its private engine and that the basic execution, reporting and history path works. It does not test a model's ability to interpret your own instructions.

## Optional: inspect the learning system

Everyday learning follows your saved permissions while you use the ordinary
pages. For an explicit diagnostic, open **Learning**, choose your audit company or the general workspace, and use
**Check learning**. It runs all 51 bundled methods and checks actual fitting,
evaluation, promotion, rejection, rollback and restart in a temporary synthetic
workspace. This check does not train your company from invented examples.

Ordinary audits supply learning feedback only after their evidence is checked.
Your **Useful / Not useful** choices teach preferences. The decision and model
lists show what actually ran, what was learned and which models passed separate
validation. A new installation can use current-evidence methods immediately;
company-specific classifiers need reliable examples first.

Read [Learning in Get It Taxed](LEARNING.md) for settings, privacy, optional local
libraries, model rollback and turning learning off. The audit's language model
still uses the provider or local runtime you choose below.

## Choose your audit mode

Home and Run Audit both show **GO Full Deterministic**, **GO Partial Agentic AI Assisted** and **GO Full Agentic AI Assisted**. Choose deterministic for supported local rules without agents or provider calls. Choose hybrid for local work first, with optional configured AI help for unresolved requirements. Choose full agentic when you want your existing model roles to lead investigation. Every mode receives shared AICL and ALIA capabilities and uses the same financial checks.

First-start learning recommendations need **Accept and save choices**. Your old saved opt-outs are preserved. Continuing after the window closes, login startup and reviewed downloads have separate permissions. You can use the app without visiting Learning.

If you are upgrading from 0.5.0, run the 0.6.0 installer once to establish the replacement publisher signing key. Keep your normal private data location. This is a deliberate installer transition; the old updater must reject new-key signatures. Custom update feeds and keys are retained. The [migration guide](PUBLISHER-TRUST-MIGRATION.md) explains the measured installer/update/rollback gate.

## Configure optional agent assistance

Full deterministic execution does not need the following model setup. Hybrid can start without it and reports requirements that still need assistance. Full agentic model-led interpretation requires saved planner, verifier and repair roles.

Open **Settings / Providers** and add a model profile. Choose the protocol supported by your provider, its API base endpoint and model identifier. Enter an API key only when that service needs one. The key field is masked. Saved keys use Windows DPAPI, macOS Keychain or the Linux desktop Secret Service, according to the operating system.

The Providers page reports whether secure storage is available and locked. On Linux, a persistent desktop keyring service must be running; a temporary session collection is not accepted as permanent storage. On Linux/macOS, **Check secure storage** reads status without requesting a password. **Unlock secure storage** asks the operating system to handle its own unlock prompt; Get It Taxed does not ask for your OS password. A locked/unavailable store leaves a visible issue and does not silently erase the saved key or write it as plaintext. Your unsaved profile/key draft stays in the form. Keyless local profiles can be used without creating a cloud credential.

Use the model catalogue and connection test where the endpoint supports them. Enable automatic catalogue refresh and choose its interval if desired. The capability panel reports supported, unsupported or unknown from actual endpoint metadata; a model name alone is not evidence. Custom metadata mappings and a declarative JSON/HTTP adapter are available for other compatible services. Then assign profiles to the planner, verifier and repair roles. You can use one profile for all three roles, or choose different models. Calculation and source-verification code still check the data independently.

Set only reasoning options supported by that model. Providers do not all use the same reasoning levels. Advanced options and budgets are available in Settings; an unsupported option produces an explicit issue rather than silently switching providers.

New installations choose the recommended concurrent worker count automatically when each new audit starts. The Runtime settings show the detected hardware and refresh the recommendation while that page is open. Leave automatic selection enabled, apply the recommendation once, or choose your own worker count. Existing saved manual settings are retained. The selected count is recorded with the audit and stays fixed when it resumes or changes models.

Full hardware guidance also reports observed CPU, RAM, free storage and available GPU/VRAM metadata, with the measurement source and unknown fields. Missing telemetry does not mean that no GPU exists. Local-model guidance ranks the installed models returned by the selected runtime using actual reported sizes, loaded-model state and conservative memory estimates. It does not choose a mandatory model, sum unrelated GPUs, prove GPU acceleration or establish audit reasoning quality. Use **Measure and rank installed models** and explicitly select/apply a model if the recommendation fits your needs. Context length and model-specific memory demand can exceed the estimate. See [the measurement contract](specs/hardware-and-managed-runtimes.md).

After saving your profiles and role assignments, choose **Test configured models** on the audit screen. This sends a synthetic two-branch exercise through your actual planner, verifier and repair configuration. A separate known-answer check evaluates the resulting workbook. A successful connection alone is not enough: this exercise also checks whether the selected models produce an executable interpretation. Its audit-history entry is labelled **MODEL-SAMPLE**, and failures include the actual issue. The sample contains no customer source data. Hosted models may charge their normal API fees.

Choose the appropriate network mode:

| Mode | Intended configuration |
|---|---|
| Offline | A managed or existing model service on the same computer, using a loopback endpoint. No external endpoint is permitted. |
| Local network | A model service on a reachable private network address. |
| Online | An authorized remote provider or VPS over HTTPS. Remote AI processing must also be enabled before sending audit context. |

A remote VPS requires a network connection. Offline interpretation needs local model software and model weights. The optional local-model manager can select the official runtime archive for the measured native OS/processor or import a compatible local archive. Supported archive containers include ZIP, TAR, TGZ/TAR.GZ and TAR.ZST; the decompressor is bundled. Download a model in online mode or import a local GGUF, choose its name yourself, start the runtime and create a profile for it. A custom runtime download requires its expected SHA-256. Imported files are hashed and confined before use; incompatible runtime binaries are rejected.

Provisioning shows progress, cancellation and durable completed/failed/interrupted status. The local-model panel also lets you save its startup timeout, from 1 to 300 seconds, with a 60-second default. This includes runtime integrity checks and initialization; first-time hardware discovery may take longer than a later start. During an audit, startup cannot exceed the audit's remaining time. This setting does not change a model's request timeout or reset an audit's budgets.

The application owns the loopback server and its isolated model storage, and blocks runtime mutation during active audits. Downloads obey the saved network policy, including every redirect. The managed server disables its cloud fallback. An independently managed local/office/VPS endpoint remains an equally valid profile choice. Runtime archives and model weights are separate from the application installer. Already checked deterministic work can continue without another model request; new ambiguous planning waits explicitly when no configured model is reachable.

## Audit Memory & Learning

Open the **Audit Memory & Learning** controls in Runtime settings. Learning is local to this application and continues to be available after provider changes and software updates.

- Import a historical template, its source folder and completed reports, and state the company they belong to. Import creates reviewable candidates; approval is explicit.
- Review learned entries, their provenance, trust and scope. Approve an applicable historical example, add a correction or invalidate an obsolete method. An approved historical report is a learning example; it is not automatically a same-period financial baseline.
- Add an approved company field, scope or alias mapping when needed. Every later use must bind to actual current fields and current requirements.
- Promote a reusable method to global scope only when it is appropriate. The promoted version removes company-specific labels and financial evidence.
- Enable or disable retrieval and automatic learning. Export or back up the knowledge base, import a backup for review, or delete entries and their unreferenced retained artifacts. Imported trust is not automatically inherited.

The versioned memory export contains records and hash-checked retained artifacts for import on another supported installation, including another operating system. Use this application-level transfer instead of copying credential blobs or model/runtime executables. Imported knowledge returns to review and approval; current machine paths, model profiles and credentials remain separate choices. Memory packages can contain confidential historical workbooks and need the same care as the originals.

The five layers are working context, historical episodes, reusable methods, corrections and semantic mappings. Successful runs contribute methods only after retained input commitments, verified receipts and saved reports are checked. Demonstrations and configured-model samples do not automatically become client knowledge.

The current template governs thresholds, periods and scope; current source evidence supplies amounts. A remembered method for a threshold of 25 must be rebound if the next template says 50. Historical answers do not become current calculations. Learning guidance is captured per audit for reproducibility; new approvals and corrections apply to later work. Global learning-off immediately stops optional new inference and collection. Active audits retain their financial interpretation, inputs, evidence and remaining budgets.

## Start a real audit

1. Select the current Excel master. Keep your Audit Settings worksheet, and change or extend the workbook as needed. Settings and requirements can also be expressed elsewhere in the workbook.
2. Select the SOURCE directory. All nested folders are inventoried. Keep original source files available until the initial snapshot has finished.
3. Choose a report directory outside SOURCE. This prevents generated reports from becoming evidence in a later recursive scan.
4. Choose **Start audit**. Watch the progress and run details. Independent branches and tasks can execute concurrently within your configured resource budget.
5. Open the resulting branch workbooks and Audit Summary. Use the accountability and evidence records to inspect a value, a dependency or an unresolved issue.

Every new run reads and fingerprints the actual workbook. It does not assume that the old company, annexures, columns, thresholds or sheet names still apply. Reusing an old audit's Resume action continues that audit's saved snapshot; start a new audit to use changed inputs.

## Understand the result

**VERIFIED** means the implemented checks passed for the interpreted task, scope and supported source/calculation features. Review the interpretation and report before professional use. A model's agreement is not a guarantee of correct interpretation of every possible instruction.

**PARTIAL** means some requirements or checks remain unresolved. The issue record explains the category, scope and supporting evidence. Unsupported processing, ambiguous instructions and missing information are separate conditions. An issue is not automatically a claim that you failed to provide a source.

Open **Audit Summary.html** and choose **Download the issue list**. In **Unresolved issues.csv**, filter by `report_file` to see which workbook needs attention. The `report_number` matches the number at the start of its filename. If two branches share a name, check the company and report number. A branch without a saved workbook keeps its number and has a blank filename. Rows marked `run` apply to the audit as a whole.

A task that succeeds initially receives no repairs. A failing task receives at most three repair attempts after its first execution and stops when one succeeds. The attempts remain recorded after restart. Dependent calculations cannot use unverified values; independent tasks continue when possible.

If a model is unavailable or the network policy blocks a pending request, the run waits explicitly. During an active audit, edit provider profiles or role assignments and choose **Apply models to current audit**. The app pauses the worker, records the change and resumes completed checkpoints. Consumed requests, elapsed time and repair attempts remain consumed; resource-limit fields stay fixed for that run. If a configuration switch was interrupted, reapply the desired model settings before using Resume. For an otherwise paused run, its saved configuration remains reproducible; start a new audit to use changed inputs or different execution limits. Cancellation and elapsed resource budgets are respected; resume does not grant unlimited execution or reset repair counters.

## Compare against an accepted financial baseline

History includes a full-workbook comparison control. Select a generated report and an accepted workbook for exactly the same company, branch and period. Enter and confirm that scope. The independent reader compares every stored cell, values, formula text and caches, relevant formatting, workbook structure and preserved advanced package parts. Its complete receipt lists differences.

A different-period historical report cannot establish current-period correctness. A comparison cannot promote an unresolved audit to verified. A run that already passed its implemented checks still requires a genuine same-scope accepted baseline before this separate acceptance gate can pass.

## Maintain the application

Girish can publish a tested update. Use **Updates** to check a configured signed feed, download a package or import an offline `.gitu` file. The signed feed selects the installed OS and architecture. Finish or cancel an audit before installing. The app verifies the publisher signature, package hash, exact application file population, native components and applicable executable permissions before staging it. A matching interrupted download can resume; it still has to pass the complete final checks.

Automatic checking and automatic download are separate saved preferences and start disabled. When enabled, the desktop checks while idle in online mode at most every six hours and may download/inspect the available release. **Install verified release and restart** remains a separate action. An offline policy, a missing configured source or an active audit does not silently enable internet access or activate new code.

Activation closes the desktop and uses the independent installed startup component to swap the staged application, perform health checks and restore the previous verified application after failure or an interrupted transaction. Linux/macOS keep a separate private bootstrap runtime for recovery; it does not depend on importing the broken replacement engine. Settings, credentials, audit memory and audit history remain outside replaceable program files.

Use rollback if an update needs to be reversed. Back up your reports and the application's data directory. On a replacement account, computer or operating system, enter API keys into the destination secure store again as needed. Changing the startup/recovery protocol or installed architecture requires a tested installer, rather than an ordinary `.gitu` update.

Use the opt-in diagnostics export when reporting a software problem. It excludes client source contents, template text, prompts and credentials. If Girish needs a client-specific example, agree separately on exactly what to share; a synthetic reproduction is usually preferable.

## Supported boundaries in this release

Structured sources include XLSX/XLSM/XLTX/XLTM, read-only Excel 97-2003 BIFF8 XLS constants, supported source-only XLSB ordinary grids, CSV/TSV, streamed JSON arrays (including named arrays), JSONL, ODS and SpreadsheetML XML. Binary XLS and XLSB formula caches remain unavailable and macros do not execute. TXT, DOCX and text-based PDFs have limited readers. Scanned documents, older BIFF versions, protected workbooks and proprietary formats need additional readers and are reported accordingly.

The safe expression engine implements exact arithmetic, comparisons, lazy conditionals, supported aggregate/range, lookup, criteria and date functions. Calendar calculations respect calendar months, leap years and explicit expiry-month interpretation. The expanded engine recognizes 102 function names in documented forms, named ranges/constants, structured table references and shared formulas. See `docs/specs/excel-compatibility-v3.md`. Unsupported formulas, external links, VBA, data-model calculations and ambiguous dependencies remain explicit issues; their old cached values are not accepted as a fresh audit calculation.

Simple dropdowns containing an inline list of allowed values are supported. Their constraints are read on every run and checked against final values. A pending or failed output selection is kept separate from independent tasks. An invalid preserved selection must be resolved before dependent audit results can be accepted. Formula-based or custom validation requires additional support; validation prompt text is extracted as a requirement source.

Supported comments, text boxes, validation prompts and header/footer text are extracted and retained. An instruction without a usable cell anchor or unsupported custom workbook data remains explicitly unresolved. Ordinary presentation styles are preserved, but visual formatting alone is not a complete executable specification. Grouped aggregates and multiple grouped measures can be published and used by later calculations.

No hardcoded count limits companies, branches or annexures. Available memory, storage, Excel dimensions, context windows, model budgets and time limits still apply. These limits and unsupported features are visible in run records.

The audit deadline covers filesystem validation, copying, indexing, model requests, calculation and reporting. Source and template files are retained privately as evidence; restart uses the committed snapshots and remaining budgets.
