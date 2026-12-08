# Get It Taxed: first installation and first audit

## Install once

On Windows x64, open `GetItTaxed-0.2.0-Setup.exe` and follow the installer. It installs for your Windows account and creates a Get It Taxed shortcut. Python and the .NET runtime are already included. You do not need a terminal, a development environment, or a separately installed Excel application for the supported calculations.

This delivery is not signed with a Windows-trusted Authenticode certificate unless its build receipt explicitly records that verification. Check that the package came from Girish's repository or the deployment package he supplied. Publisher-authenticated software updates use a separate signature checked inside Get It Taxed. These are different trust mechanisms.

## Run the included example

Open Get It Taxed and choose **Try a sample audit**. This creates a synthetic master, nested source folder and two branch reports on your computer. The example runs without internet or an API key because its execution plan is supplied with its test fixture.

The expected successful result has two branches, no unresolved cells and no repairs. The East branch includes two transactions totalling 300.30; West includes two totalling 550.55. The master workbook retains its formula for mean value.

This confirms that the installed desktop can communicate with its private engine and that the basic execution, reporting and history path works. It does not test a model's ability to interpret your own instructions.

## Configure a model for your own templates

Open **Settings** and add a model profile. Choose the protocol supported by your provider, its API base endpoint and model identifier. Enter an API key only when that service needs one. The key field is masked; saved keys are encrypted for your Windows user.

Use the model list and connection test where the endpoint supports them. Then assign profiles to the planner, verifier and repair roles. You can use one profile for all three roles, or choose different models. Calculation and source-verification code still check the data independently.

Set only reasoning options supported by that model. Providers do not all use the same reasoning levels. Advanced options and budgets are available in Settings; an unsupported option produces an explicit issue rather than silently switching providers.

After saving your profiles and role assignments, choose **Test configured models** on the audit screen. This sends a synthetic two-branch exercise through your actual planner, verifier and repair configuration. A separate known-answer check evaluates the resulting workbook. A successful connection alone is not enough: this exercise also checks whether the selected models produce an executable interpretation. Its audit-history entry is labelled **MODEL-SAMPLE**, and failures include the actual issue. The sample contains no customer source data. Hosted models may charge their normal API fees.

Choose the appropriate network mode:

| Mode | Intended configuration |
|---|---|
| Offline | A model service already running on the same computer, using a loopback endpoint. No external endpoint is permitted. |
| Local network | A model service on a reachable private network address. |
| Online | An authorized remote provider or VPS over HTTPS. Remote AI processing must also be enabled before sending audit context. |

A remote VPS requires a network connection. Offline interpretation needs local model software and downloaded model weights; these are not part of this installer. You can continue deterministic work with already available evidence and a checked plan, but the app cannot invent a new model interpretation when no configured model is reachable.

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

If a model is unavailable or the network policy blocks a pending request, the run waits explicitly. Configure a reachable endpoint or choose a new run with the intended configuration. Cancellation and elapsed resource budgets are respected; resume does not grant unlimited execution or reset repair counters.

## Maintain the application

Girish can publish a tested update. Use **Updates** to check a configured signed feed, download a package or import an offline `.gitu` file. Finish or cancel an audit before installing. The app verifies the publisher signature and file hashes before activation. Settings, credentials and audit history are stored separately from replaceable program files.

Use rollback if an update needs to be reversed. Back up your reports and the application's data directory. On a replacement Windows account or computer, you may need to enter API keys again.

Use the opt-in diagnostics export when reporting a software problem. It excludes client source contents, template text, prompts and credentials. If Girish needs a client-specific example, agree separately on exactly what to share; a synthetic reproduction is usually preferable.

## Supported boundaries in this release

Structured sources include XLSX/XLSM/XLTX/XLTM, CSV/TSV, JSON arrays and JSONL. TXT, DOCX and text-based PDFs have limited readers. Scanned documents, legacy binary XLS, protected workbooks and proprietary formats need additional readers and are reported accordingly.

The safe expression engine implements exact arithmetic, comparisons, lazy conditionals, supported aggregate/range, lookup, criteria and date functions. Calendar calculations respect calendar months, leap years and explicit expiry-month interpretation. See the supported function contract in `docs/specs/calendar-formulas-publication.md`. Unsupported formulas, external links, VBA, data-model calculations and ambiguous dependencies remain explicit issues; their old cached values are not accepted as a fresh audit calculation.

Simple dropdowns containing an inline list of allowed values are supported. Their constraints are read on every run and checked against final values. A pending or failed output selection is kept separate from independent tasks. An invalid preserved selection must be resolved before dependent audit results can be accepted. Formula-based or custom validation requires additional support; validation prompt text is extracted as a requirement source.

Supported comments, text boxes, validation prompts and header/footer text are extracted and retained. An instruction without a usable cell anchor or unsupported custom workbook data remains explicitly unresolved. Ordinary presentation styles are preserved, but visual formatting alone is not a complete executable specification. Grouped aggregates and multiple grouped measures can be published and used by later calculations.

No hardcoded count limits companies, branches or annexures. Available memory, storage, Excel dimensions, context windows, model budgets and time limits still apply. These limits and unsupported features are visible in run records.

The audit deadline covers filesystem validation, copying, indexing, model requests, calculation and reporting. Source and template files are retained privately as evidence; restart uses the committed snapshots and remaining budgets.
