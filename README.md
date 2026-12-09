# Get It Taxed

A Windows application for template-driven, evidence-accountable audit execution.

**Release identity: 0.3.0 — audit memory, model management and acceptance improvements.** Read [release validation](docs/RELEASE-VALIDATION.md) and the [original acceptance contract](docs/specs/original-acceptance.md) for implementation evidence and outstanding acceptance boundaries. Version 0.2.0 remains an immutable previous release. Deployment and full professional-audit acceptance are separate gates. There are no embedded customer credentials, private company workbooks, or financial exports in this repository.

## Anna's workflow

1. Open the universal Windows Setup package and keep automatic architecture selection. The matching x64 or ARM64 application, private Python, .NET desktop runtime and native dependencies are included; no terminal or separate application-runtime installation is needed.
2. Open **Get It Taxed**. Use **Try a sample audit** for a complete synthetic, offline demonstration that does not need an API key.
3. Configure model profiles in Settings. Select an API protocol, endpoint, model, credentials and supported reasoning settings. Assign planner, verifier and repair roles explicitly. One profile may serve all roles.
4. Select the current Excel master template, source folder, and an output directory outside the source folder. Start the audit.
5. Review the branch reports, cell accountability records, source inventory and Audit Summary. A PARTIAL report contains unresolved requirements and is not a verified final audit.

Real natural-language interpretation requires a capable, configured model. For fully offline inference, Settings can install or import a managed local runtime, download or import a model selected by the user, and start or stop it. An existing local server is also supported. Model weights are not embedded in the installer; the application does not choose a mandatory provider or silently substitute a cloud model.

## Windows architectures

`GetItTaxed-0.3.0-Setup.exe` is the universal installer; the release also provides the identical `GetItTaxed-Setup.exe` download alias. Automatic selection uses native x64 on x64 Windows and native ARM64 on ARM64 Windows. The native ARM64 startup component requires Windows 11 22H2 or newer with Windows .NET Framework 4.8.1. A separately enabled **x64 compatibility** choice on ARM64 runs through Windows emulation and requires its own installed-audit gate. It is never labelled native ARM64 execution or selected as an automatic fallback.

32-bit x86 Windows, ARM32, RISC-V and unrecognized Windows architectures are unsupported. Application updates remain on the installed architecture; an explicit installer reinstall changes architecture while preserving the separate audit-data directory. See [first start](docs/FIRST-START.md) and [native deployment evidence](docs/RELEASE-VALIDATION.md#native-deployment-and-update-gates). The revised architecture matrix is awaiting native execution for this candidate; earlier x64 results do not establish ARM64 or universal-installer acceptance.

## What the code implements

- Evolving workbook inventory, immutable snapshots and content fingerprints; no fixed company, branch, annexure name or master layout.
- Two independently authored requirement inventories before task planning, exact original citations, quantitative boundary checks, separate semantic review, explicit unresolved results and lossless paged context.
- Recursive source inventory and provenance, content-addressed snapshots, DuckDB record catalog and a precise distinction between unreadable evidence and absent values.
- Multi-file unions, typed joins with cardinality checks, multiple grouped measures, HAVING, explicit duplicate policies and independent source-population reconciliation.
- Source-grounded company, branch and calendar scope from fields, workbook preambles and directory metadata. Producer identity is distinct from a supplier/manufacturer column.
- Decimal and independent rational arithmetic, calendar month arithmetic, typed ranges, supported lookup/date/criteria functions, cross-cell task graphs and bounded dependency repair.
- Concurrent branch execution, independently scheduled worker processes, hard task deadlines, progress, cancellation and SQLite restart checkpoints.
- Initial execution plus **at most three repairs** per task. Stop immediately on verified success; no unverified upstream defaults.
- Output ownership, geometry, precision and applicable dropdown checks before receipt acceptance; final-gate rejection retains immutable receipt history and the same logical attempt counter.
- Unresolved current outputs are cleared, existing formulas lose stale caches, and explanations plus evidence navigation are written into the workbook. Independent saved-package verification rejects a writer that leaves old values behind.
- Native WPF interface with model configuration, managed local models, audit memory, full-workbook acceptance comparison, history, run detail, diagnostics and update controls.
- Local, provider-independent working, episodic, procedural, corrective and semantic memory. Approved historical examples and verified completed runs contribute reusable methods and company-scoped mappings; current requirements and evidence always take priority.
- Active model switching at a supervised pause, preserving accepted calculations, input snapshots, execution deadlines, consumed model budgets and original repair counters. Interrupted configuration changes require an explicit reapply before resume.
- Cached and configurable model-catalogue refresh, metadata-based capability discovery, optional synthetic JSON probing and measured, editable hardware recommendations.
- OpenAI Chat-compatible, OpenAI Responses, Anthropic Messages, Gemini generateContent and Ollama adapters. Compatible endpoints cover many other providers without audit-engine changes. A declarative JSON/HTTP adapter also maps compatible synchronous protocols without executable extensions; unsupported transport semantics still need a software adapter.
- Explicit offline/local/online network policies, Windows DPAPI credential storage, no telemetry/online activation.
- Signed update manifests/packages, hash checks, staged installation, rollback, private data preservation and offline package import.

The engine never executes model-written Python, SQL, shell commands or unrestricted tools. General computation primitives are implemented in code; company rules and template values are supplied by the actual audit inputs.

## Supported input and calculation boundary

Structured readers: XLSX/XLSM/XLTX/XLTM, CSV, TSV, streamed JSON arrays, JSONL, ODS and SpreadsheetML XML. TXT, DOCX and text PDFs are indexed with limitations recorded in their metadata. Legacy binary XLS, password-protected workbooks, scanned PDFs requiring OCR, arbitrary image interpretation and undocumented proprietary formats require additional readers. Inventory does not pretend those files were completely understood.

Formulas: exact arithmetic and 102 recognized function names in documented supported forms, plus named ranges/constants, structured table references and shared-formula dependencies. See [Excel compatibility](docs/specs/excel-compatibility-v3.md) for precise forms and boundaries. Unsupported Excel functions, VBA, external links, data-model formulas or unresolved references stay preserved and unresolved; no stale Excel cache is accepted as a fresh calculation. Excel itself stores numbers with finite precision, so the exact decimal evidence remains in the accountability record and incompatible writes are rejected.

Inline-list dropdown constraints are inventoried and checked against final cell values. Pending or failed output selections do not invalidate independent tasks. An invalid preserved input remains a template issue. Comments, supported text boxes, validation prompts and header/footer text are extracted; unresolved unanchored instructions, custom/formula-based validation and unsupported package features are identified explicitly. Existing worksheet structure and ordinary visual formatting are preserved.

Grouped aggregates publish to their declared rectangular output area and participate in cross-cell calculations. Filesystem validation, copying, indexing, model calls, task execution and report writing all run inside the whole-audit watchdog.

Source table detection is inspectable and can be ambiguous for irregular worksheets. A model's confidence cannot replace a source reference, an executable computation or a reconciliation check.

## Source layout

| Directory | Responsibility |
|---|---|
| `desktop/GetItTaxed.Desktop` | Native C# / .NET 10 WPF application and private engine process |
| `engine/getittaxed` | Python orchestration, providers, template/source handling, exact computation, ledger and updates |
| `engine/tests` | Synthetic kernel, evidence, integration, provider and security tests |
| `docs/specs` | Binding requirements and versioned component interfaces |
| `packaging` | Self-contained Windows build and per-user installer |
| `scripts` | Independent output verification and publisher packaging tools |

## Development

Python 3.12+ and .NET 10 SDK are developer tools only.

```bash
python -m pip install -r engine/requirements.txt
PYTHONPATH=engine python -m unittest discover -s engine/tests -v
PYTHONPATH=engine python -m getittaxed demo --data-dir artifacts/demo
python scripts/verify_demo.py artifacts/demo
```

On Windows PowerShell use `$env:PYTHONPATH = 'engine'` before Python commands. `packaging/build.ps1 -Architecture x64|arm64` requires a matching native Windows/Python build host and produces that architecture's portable and installer. `packaging/build-universal.ps1` assembles both exact portables after their native build gates. `scripts/verify_installer_architecture.py` then checks automatic selection, reinstall/migration, actual launcher/engine architecture, the installed WPF audit and the independent workbook oracle. Developers need Inno Setup 6.3 or newer to compile the installer; Anna does not. Compile-only fixtures and cross-compilation never count as native execution acceptance.

## Reproducibility and maintenance

Run snapshots bind the template, evidence, plan, branch scope, original execution limits and captured learning guidance. Model-routing revisions are recorded in an integrity-checked history. Resuming the same audit reuses verified results and remaining repair budgets. Changed input belongs to a new run. Every run includes its engine version and source fingerprints.

The publisher's **public verification key** is bundled. The private key must never be committed. Publisher signing is separate from Windows Authenticode: an internally authenticated update package does not imply a Windows-trusted installer certificate. See [maintenance guide](docs/MAINTENANCE.md).

Installed source evidence and reports stay on the user's machine. Selecting an authorized remote AI endpoint sends the requested template/evidence context to that endpoint. Diagnostics export excludes source rows, client names, prompts and credentials. Local API keys are encrypted with Windows DPAPI; non-Windows development keys are memory-only.

## Product contract

The binding [requirements](docs/specs/requirements.md) and corrective [original acceptance contract](docs/specs/original-acceptance.md) replace the earlier Vx-engine assumptions. The supplied real-world workbook is an example, never a permanent schema. “One installation” includes managed maintenance; it is not a promise that an unchanged binary will run for a century. “No business limits” does not remove resource, file-format or inference capability limits.

All code contributions must follow [AGENTS.md](AGENTS.md). Project owner: **Girish Nallan Chakravathy**.
