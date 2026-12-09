# Get It Taxed: first installation and first audit

## Install once

Open the universal `GetItTaxed-0.3.0-Setup.exe` from the published release; `GetItTaxed-Setup.exe` is an identical download alias. Keep **Automatically select the native application**. The installer selects x64 or ARM64 to match Windows, installs for your account and creates a Get It Taxed shortcut. The matching private Python, .NET desktop runtime and native dependencies are included. You do not need to identify the processor, use a terminal, install a development environment or install Excel for the supported calculations.

Native ARM64 requires Windows 11 22H2 or newer with Windows .NET Framework 4.8.1. The installer checks that prerequisite. When the release enables **Windows x64 compatibility application** on ARM64, it is an optional manual choice and runs through Windows emulation. Automatic selection does not silently substitute it. The release's architecture receipts distinguish native execution from compatibility execution; the revised matrix is awaiting its first native acceptance for this candidate.

32-bit x86 Windows, ARM32, RISC-V and unrecognized architectures cannot use this installer. Choose a dedicated program folder, separate from audit data. Reinstalling into a recorded Get It Taxed installation replaces its application binaries, including old native dependencies; settings, credentials, history and learning remain in their separate data directory. An architecture change uses this installer explicitly. Ordinary in-app updates and rollback keep the installed architecture.

This delivery is not signed with a Windows-trusted Authenticode certificate unless its build receipt explicitly records that verification. Check that the package came from Girish's repository or the deployment package he supplied. Publisher-authenticated software updates use a separate signature checked inside Get It Taxed. These are different trust mechanisms.

## Run the included example

Open Get It Taxed and choose **Try a sample audit**. This creates a synthetic master, nested source folder and two branch reports on your computer. The example runs without internet or an API key because its execution plan is supplied with its test fixture.

The expected successful result has two branches, no unresolved cells and no repairs. The East branch includes two transactions totalling 300.30; West includes two totalling 550.55. The master workbook retains its formula for mean value.

This confirms that the installed desktop can communicate with its private engine and that the basic execution, reporting and history path works. It does not test a model's ability to interpret your own instructions.

## Configure a model for your own templates

Open **Settings** and add a model profile. Choose the protocol supported by your provider, its API base endpoint and model identifier. Enter an API key only when that service needs one. The key field is masked; saved keys are encrypted for your Windows user.

Use the model catalogue and connection test where the endpoint supports them. Enable automatic catalogue refresh and choose its interval if desired. The capability panel reports supported, unsupported or unknown from actual endpoint metadata; a model name alone is not evidence. Custom metadata mappings and a declarative JSON/HTTP adapter are available for other compatible services. Then assign profiles to the planner, verifier and repair roles. You can use one profile for all three roles, or choose different models. Calculation and source-verification code still check the data independently.

Set only reasoning options supported by that model. Providers do not all use the same reasoning levels. Advanced options and budgets are available in Settings; an unsupported option produces an explicit issue rather than silently switching providers.

New installations choose the recommended concurrent worker count automatically when each new audit starts. The Runtime settings show the detected hardware and refresh the recommendation while that page is open. Leave automatic selection enabled, apply the recommendation once, or choose your own worker count. Existing saved manual settings are retained. The selected count is recorded with the audit and stays fixed when it resumes or changes models.

After saving your profiles and role assignments, choose **Test configured models** on the audit screen. This sends a synthetic two-branch exercise through your actual planner, verifier and repair configuration. A separate known-answer check evaluates the resulting workbook. A successful connection alone is not enough: this exercise also checks whether the selected models produce an executable interpretation. Its audit-history entry is labelled **MODEL-SAMPLE**, and failures include the actual issue. The sample contains no customer source data. Hosted models may charge their normal API fees.

Choose the appropriate network mode:

| Mode | Intended configuration |
|---|---|
| Offline | A managed or existing model service on the same computer, using a loopback endpoint. No external endpoint is permitted. |
| Local network | A model service on a reachable private network address. |
| Online | An authorized remote provider or VPS over HTTPS. Remote AI processing must also be enabled before sending audit context. |

A remote VPS requires a network connection. Offline interpretation needs local model software and model weights. Use the managed local-model controls to install the supported runtime from its official distribution or import its archive, then download a model in online mode or import a local GGUF. Choose its name yourself, start the runtime and create a profile for it. Downloads obey the selected network policy. Runtime archives and model weights are separate from this installer. You can continue deterministic work with already available evidence and a checked plan, but the app cannot invent a new model interpretation when no configured model is reachable.

## Audit Memory & Learning

Open the **Audit Memory & Learning** controls in Runtime settings. Learning is local to this application and continues to be available after provider changes and software updates.

- Import a historical template, its source folder and completed reports, and state the company they belong to. Import creates reviewable candidates; approval is explicit.
- Review learned entries, their provenance, trust and scope. Approve an applicable historical example, add a correction or invalidate an obsolete method. An approved historical report is a learning example; it is not automatically a same-period financial baseline.
- Add an approved company field, scope or alias mapping when needed. Every later use must bind to actual current fields and current requirements.
- Promote a reusable method to global scope only when it is appropriate. The promoted version removes company-specific labels and financial evidence.
- Enable or disable retrieval and automatic learning. Export or back up the knowledge base, import a backup for review, or delete entries and their unreferenced retained artifacts. Imported trust is not automatically inherited.

The five layers are working context, historical episodes, reusable methods, corrections and semantic mappings. Successful runs contribute methods only after retained input commitments, verified receipts and saved reports are checked. Demonstrations and configured-model samples do not automatically become client knowledge.

The current template governs thresholds, periods and scope; current source evidence supplies amounts. A remembered method for a threshold of 25 must be rebound if the next template says 50. Historical answers do not become current calculations. Learning guidance is captured per audit for reproducibility; new approvals, corrections, disabling and invalidations affect new audits. Active audits keep their captured interpretation, inputs and remaining budgets.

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

A task that succeeds initially receives no repairs. A failing task receives at most three repair attempts after its first execution and stops when one succeeds. The attempts remain recorded after restart. Dependent calculations cannot use unverified values; independent tasks continue when possible.

If a model is unavailable or the network policy blocks a pending request, the run waits explicitly. During an active audit, edit provider profiles or role assignments and choose **Apply models to current audit**. The app pauses the worker, records the change and resumes completed checkpoints. Consumed requests, elapsed time and repair attempts remain consumed; resource-limit fields stay fixed for that run. If a configuration switch was interrupted, reapply the desired model settings before using Resume. For an otherwise paused run, its saved configuration remains reproducible; start a new audit to use changed inputs or different execution limits. Cancellation and elapsed resource budgets are respected; resume does not grant unlimited execution or reset repair counters.

## Compare against an accepted financial baseline

History includes a full-workbook comparison control. Select a generated report and an accepted workbook for exactly the same company, branch and period. Enter and confirm that scope. The independent reader compares every stored cell, values, formula text and caches, relevant formatting, workbook structure and preserved advanced package parts. Its complete receipt lists differences.

A different-period historical report cannot establish current-period correctness. A comparison cannot promote an unresolved audit to verified. A run that already passed its implemented checks still requires a genuine same-scope accepted baseline before this separate acceptance gate can pass.

## Maintain the application

Girish can publish a tested update. Use **Updates** to check a configured signed feed, download a package or import an offline `.gitu` file. Finish or cancel an audit before installing. The app verifies the publisher signature and file hashes before activation. Settings, credentials, audit memory and audit history are stored separately from replaceable program files.

Use rollback if an update needs to be reversed. Back up your reports and the application's data directory. On a replacement Windows account or computer, you may need to enter API keys again.

Use the opt-in diagnostics export when reporting a software problem. It excludes client source contents, template text, prompts and credentials. If Girish needs a client-specific example, agree separately on exactly what to share; a synthetic reproduction is usually preferable.

## Supported boundaries in this release

Structured sources include XLSX/XLSM/XLTX/XLTM, CSV/TSV, streamed JSON arrays, JSONL, ODS and SpreadsheetML XML. TXT, DOCX and text-based PDFs have limited readers. Scanned documents, legacy binary XLS, protected workbooks and proprietary formats need additional readers and are reported accordingly.

The safe expression engine implements exact arithmetic, comparisons, lazy conditionals, supported aggregate/range, lookup, criteria and date functions. Calendar calculations respect calendar months, leap years and explicit expiry-month interpretation. The expanded engine recognizes 102 function names in documented forms, named ranges/constants, structured table references and shared formulas. See `docs/specs/excel-compatibility-v3.md`. Unsupported formulas, external links, VBA, data-model calculations and ambiguous dependencies remain explicit issues; their old cached values are not accepted as a fresh audit calculation.

Simple dropdowns containing an inline list of allowed values are supported. Their constraints are read on every run and checked against final values. A pending or failed output selection is kept separate from independent tasks. An invalid preserved selection must be resolved before dependent audit results can be accepted. Formula-based or custom validation requires additional support; validation prompt text is extracted as a requirement source.

Supported comments, text boxes, validation prompts and header/footer text are extracted and retained. An instruction without a usable cell anchor or unsupported custom workbook data remains explicitly unresolved. Ordinary presentation styles are preserved, but visual formatting alone is not a complete executable specification. Grouped aggregates and multiple grouped measures can be published and used by later calculations.

No hardcoded count limits companies, branches or annexures. Available memory, storage, Excel dimensions, context windows, model budgets and time limits still apply. These limits and unsupported features are visible in run records.

The audit deadline covers filesystem validation, copying, indexing, model requests, calculation and reporting. Source and template files are retained privately as evidence; restart uses the committed snapshots and remaining budgets.
