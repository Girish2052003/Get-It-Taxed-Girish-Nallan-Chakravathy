# Get It Taxed

Use an Excel template to run an audit, or ask a question about a file. You can do both without an AI account.

**[Latest published Windows release](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/latest)** · [0.9.1 changes](docs/RELEASE-091.md) · [Install or update](docs/FIRST-START.md) · [Connect ChatGPT](docs/LOCAL-ASSISTANT.md)

**[Download GetItTaxed-0.9.1-Setup.exe](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.1/GetItTaxed-0.9.1-Setup.exe)** for 64-bit Windows 10 or 11. Leave the installer on **Automatic** for x64 or ARM64. If you have the corrected 0.9.0 installed, use **Updates → Check online**.

**Using regular ChatGPT?** Version 0.9.1 adds an optional connection for the owner of the private **Get It Taxed Chat** plugin. On your PC, choose **Connect to ChatGPT**, review app access and choose **Start ChatGPT session**. In the browser, check your account and choose **Connect this PC**. Keep the PC awake with the app and tab open. Select **Get It Taxed Chat** in a supported web, desktop or mobile chat on that same account. [Connect and test your first message](docs/LOCAL-ASSISTANT.md)

**Using Codex on this PC?** Keep the local **Get It Taxed** plugin. Its tools run on the Windows PC. A regular chat can display its name without being able to run its tools. For a new personal account, choose **Regular ChatGPT → Set up another account → Copy setup message**. [Set up a separate private plugin](chatgpt/SETUP.md) once per eligible account. Use the same signed-in account on supported phones, tablets, browsers and desktops.

**Still seeing 0.8.3 after an upgrade?** Finish your audit, back up your data and close the app. Run the installer above in the same program folder. An in-app update from 0.8.3 keeps the old launcher. Open Get It Taxed from its Start menu shortcut and check the version in **Updates**. [Recovery steps](docs/FIRST-START.md#if-the-app-returns-to-083)

**Future updates are required.** The app checks for newer signed releases when it opens. You can also choose **Updates → Check online**. Finish any active work, then choose **Download and install** once. The app shows the current step and percentage, verifies the files and restarts without a second prompt. [What happens offline](docs/FIRST-START.md#maintain-the-application)

**Review reports before using them.** User acceptance and live financial validation remain open. Check missing or partial results against the source files.

**Upgrading after a missed archive?** Start a fresh template audit. The original run keeps its saved file list. In each branch workbook, **Audit status** now links directly to the first verified cell on each tab. [Help with an empty report or paused AI](docs/FIRST-START.md#when-a-report-looks-empty)

**Starting a new AI-led audit?** Leave **Prepare local Excel results before asking AI** on. You can open the local workbook while the AI checks continue. To run a local audit from chat, [choose a connection](docs/LOCAL-ASSISTANT.md).

Use **Back**, **Alt+Left** or the mouse Back button to return to a previous page. Drag across displayed text and press **Ctrl+C** to copy. Passwords and protected values are excluded.

## Find your way around

| You want to | Choose |
|---|---|
| Ask about a file or forecast sales | **Workspace** |
| Create a report from an Excel template | **Template audit** |
| Change colors, text or a personal profile | **Customize workspace** |
| Change privacy, limits or expert options | **Settings** |
| Pair this PC, check recent use or disconnect | **Connect to ChatGPT** |
| Get step-by-step help on any page | **Ask guide** |

## Get started

* **Ask a question.** Open **Workspace**, choose **Add file**, select a spreadsheet and type “Count rows”. Press Enter to send. Choose **Local rules** if you have no model or API key.
* **Try the app without your own files.** Open **Template audit** and run the [offline example](docs/FIRST-START.md#run-the-included-example).
* **Run an audit.** In **Template audit**, choose a mode, your Excel template, the folder with your source files and a separate output folder. Choose **Start audit**.
* **Check the results.** Choose **Open Excel results** or **Open partial results**. Read the **Audit status** tab in the filled template. For multiple branches, the first workbook links to each branch. See [where to find your results](docs/FIRST-START.md#where-is-my-filled-workbook). **PARTIAL** means some items still need review. Check the evidence before relying on any figures.
* **Manage privacy.** Open **Learning** to review and save your choices. You can decide separately whether the app may learn from checked results or remember activity.

The window and default text size adapt to the available space. If the sidebar disappears, choose **Menu** or press **Ctrl+F6** to bring it back. See the [workspace guide](docs/WORKSPACE.md) for shortcuts, filters and forecast options.

## Choose an audit mode

| Mode | How it works | AI provider required? |
|---|---|---|
| Local rules | Applies supported local rules and flags unclear instructions for review | No |
| With AI help | Starts locally and can ask AI about unresolved items | Optional |
| AI-led | Uses configured AI models to plan and investigate | Yes for AI planning. A reviewed plan can run directly. |

When you resume an audit, it keeps its original mode. The app flags unsupported instructions or missing evidence. The same financial checks apply in every mode.

Open **Connect AI** and choose a company before entering its key. **Find models** works before you have selected a model. Choose one for every step and save. Alternatively, open **AI on this PC** for local setup. [See the steps](docs/FIRST-START.md#connect-ai).

**Upgrading from 0.5.0** requires you to run the 0.6.0 publisher installer once. This explicit installer handoff replaces the old update-signing trust root while preserving user data. The old client correctly rejects a package signed only by the new key. After the handoff, the new signed update feed works normally. Custom trust/feed choices remain unchanged. See [the trust migration guide](docs/PUBLISHER-TRUST-MIGRATION.md).

## Current delivery targets

The corrected installer accepts 64-bit Windows 10 (build 10240 onward) and Windows 11. It selects x64 or ARM64 automatically. Home, Pro, Pro N, Education, Enterprise and other editions use the same installer. Older builds may have limits in the bundled runtime or optional services. [Check compatibility and setup](docs/FIRST-START.md#install-or-update-090).

Windows before 10, 32-bit Windows, Linux and Apple releases remain historical. They receive no new packages. See [the strengthened release checks](docs/specs/control-amendments-090.md) and [the application control contract](docs/specs/control-090.md) for user permissions, update behavior and the difference between a passing test and real audit acceptance.

## What the code implements

- Evolving workbook inventory, retained input snapshots and content fingerprints; no fixed company, branch, annexure name or master layout.
- Mode-appropriate current requirement inventory, exact original citations, quantitative boundary checks and explicit unresolved results. Agentic interpretation keeps its independent inventories, semantic review and lossless paged context; deterministic compilation uses bounded local grammar and the shared independent financial checks.
- Recursive source inventory and provenance, content-addressed snapshots, sharded SQLite record storage with legacy DuckDB read compatibility and a precise distinction between unreadable evidence and absent values.
- Multi-file unions, typed joins with cardinality checks, aggregate-before-join stages, grouped measures, HAVING, explicit duplicate policies and independent source-population reconciliation. Section-heading fields carry exact row/cell provenance and stop at ambiguous boundaries.
- Source-grounded company, branch and calendar scope from fields, workbook preambles and directory metadata. Producer identity is distinct from a supplier/manufacturer column.
- Decimal and independent rational arithmetic, calendar month arithmetic, typed ranges, supported lookup/date/criteria functions, cross-cell task graphs and bounded dependency repair. Percentage literals, fractions and percentage-point outputs retain explicit units; saved number formats are checked independently.
- Concurrent branch execution, independently scheduled worker processes, hard task deadlines, progress, cancellation and SQLite restart checkpoints.
- Initial execution plus **at most three repairs** per task. Stop immediately on verified success; no unverified upstream defaults.
- Output ownership, geometry, precision and applicable dropdown checks before receipt acceptance; final-gate rejection retains original receipt history and the same logical attempt counter.
- Unresolved current outputs are cleared, existing formulas lose stale caches, and explanations plus evidence navigation are written into the workbook. Independent saved-package verification rejects a writer that leaves old values behind.
- Windows WPF and Linux Avalonia interfaces, with retained historical macOS code, connected to the same private engine for model configuration, managed local models, audit memory, full-workbook acceptance comparison, history, run detail, diagnostics and updates.
- Local, provider-independent working, episodic, procedural, corrective and semantic memory. Approved historical examples and verified completed runs contribute reusable methods and company-scoped mappings; current requirements and evidence always take priority.
- Actual ML advice for source/document/layout interpretation, retrieval, entity matching, anomalies, patterns, time changes, reliability, repair, resource guidance and configured-provider recommendations. Eligible historical memory can use a trained ranking model; ready independent tasks can use learned duration priorities. Current source populations and independent financial verification remain required.
- Continual learning with independent audit-group evaluation, versioned JSON models, incremental updates and bounded replay, measured algorithm selection, drift observation, promotion/rejection and rollback. User/organization/company ownership, durable duplicate receipts and source revocation prevent cross-workspace reuse or repeated training from the same outcome. Retained audits pin their original learning configuration and models.
- Both desktops offer private optional behavior learning and suggestions on existing pages, durable idle training, scoped controls and report corrections in History. Optional library discovery, consent, installation/removal and offline import live beside the existing model controls. The app selects among available capabilities; library or model downloads need explicit permission.
- Representative source indexing rotates through large populations within measured limits. Verified candidate use can credit the exact algorithm/strategy that supplied it. Planning and repair can request extra source-analysis capabilities within their existing budgets. A correction must pass a fresh checked audit and explicit method approval before it can teach future work.
- Active model switching at a supervised pause, preserving accepted calculations, input snapshots, execution deadlines, consumed model budgets and original repair counters. Interrupted configuration changes require an explicit reapply before resume.
- Cached and configurable model-catalogue refresh, metadata-based capability discovery and optional synthetic JSON probing. CPU/RAM worker guidance is separate from full CPU/RAM/storage/GPU observations and a conservative ranking of actual installed-model sizes; unknown telemetry and untested inference remain explicit. Manual model and worker choices remain available.
- OpenAI Chat-compatible, OpenAI Responses, Anthropic Messages, Gemini generateContent and Ollama adapters. Compatible endpoints cover many other providers without audit-engine changes. A declarative JSON/HTTP adapter also maps compatible synchronous protocols without executable extensions; unsupported transport semantics still need a software adapter.
- Explicit offline/local/online network policies, Windows DPAPI, macOS Keychain and Linux Secret Service credential storage, with visible locked/unavailable states and no plaintext fallback or online activation.
- Version-specific signed update feeds and packages, exact file/hash/mode verification, interrupted-download resume, staged activation, rollback, private data preservation and offline package import. The corrected Windows desktop requires a verified newer publisher release before new audits can start, even if the PC goes offline after the check.

Automatic planning capacity uses supported provider token-count endpoints and reported context limits for the actual initial requests. If measurement is unavailable, the interface reports its fallback; it never invents model capabilities. Users can choose a manual page allowance. Current settings and template changes govern new audits, while resume keeps the original spent budgets.

Historical report import accepts its original template and SOURCE independently as optional inputs. Report-only learning records the missing context explicitly and proposes answer-free methods and bounded style features for review. Approval does not establish a same-period financial baseline.

The engine never executes model-written Python, SQL, shell commands or unrestricted tools. General computation primitives are implemented in code; company rules and template values are supplied by the actual audit inputs.

## Supported input and calculation boundary

Source ZIP, TAR/TGZ/TAR.GZ/TAR.BZ2/TAR.XZ and RAR containers are read with bounded member counts, sizes, nesting and time. Members retain their own hashes and a verifiable relationship to the original archive. Links, unsafe paths, encrypted or split containers and incomplete populations produce explicit issues. The private RAR decoder is bundled; no separate system installation is needed.

Structured readers: XLSX/XLSM/XLTX/XLTM, read-only Excel 97-2003 BIFF8 XLS constants, supported source-only XLSB ordinary grids, CSV, TSV, streamed JSON arrays (including named arrays), JSONL, ODS and SpreadsheetML XML. TXT, DOCX and text PDFs are indexed with limitations recorded in their metadata. Binary XLS and XLSB formula records are identified separately and their stored caches remain unavailable; macros and embedded objects do not execute. Older BIFF versions, password-protected workbooks, scanned PDFs requiring OCR, arbitrary image interpretation and undocumented proprietary formats require additional readers. Inventory does not pretend those files were completely understood. See [source evidence handling](docs/specs/source-evidence-v4.md).

Formulas: exact arithmetic and 102 recognized function names in documented supported forms, plus named ranges/constants, structured table references and shared-formula dependencies. See [Excel compatibility](docs/specs/excel-compatibility-v3.md) for precise forms and boundaries. Unsupported Excel functions, VBA, external links, data-model formulas or unresolved references stay preserved and unresolved; no stale Excel cache is accepted as a fresh calculation. Excel itself stores numbers with finite precision, so the exact decimal evidence remains in the accountability record and incompatible writes are rejected.

Inline-list dropdown constraints are inventoried and checked against final cell values. Pending or failed output selections do not invalidate independent tasks. An invalid preserved input remains a template issue. Comments, supported text boxes, validation prompts and header/footer text are extracted; unresolved unanchored instructions, custom/formula-based validation and unsupported package features are identified explicitly. Existing worksheet structure and ordinary visual formatting are preserved.

Tables and grouped aggregates publish to their declared physical output columns, including noncontiguous layouts, and participate in cross-cell calculations. Cited current headers determine column positions; spacer cells remain outside table ownership. Filesystem validation, copying, indexing, model calls, task execution and report writing all run inside the whole-audit watchdog.

Source table detection is inspectable and can be ambiguous for irregular worksheets. A model's confidence cannot replace a source reference, an executable computation or a reconciliation check.

## Evidence is scoped to what actually ran

The [0.7.0 integration history](docs/diagnostics/0.7.0-integration.md), [acceptance rules](docs/specs/v07-amendments.md), [540-item register](docs/specs/v07-traceability.json), [135 additions](docs/specs/v07-additions.json) and [verification procedure](docs/specs/v07-acceptance.md) track implementation and outstanding checks. User acceptance testing remains open. A stable software release does not certify a financial report. Keep client files, credentials and financial exports out of this public repository.

The [145 earlier requirements](docs/specs/v06-traceability.json) cover the previous release checks. The shared learning system includes 69 adapters, with 51 bundled methods and 18 optional adapters. See the [learning guide](docs/LEARNING.md) for details.

The [0.6.0 acceptance guide](docs/V06-ACCEPTANCE.md), [0.4.0 requirement register](docs/USER-REQUESTS-0.4.0.md), [0.5.0 learning contract](docs/specs/aicl-0.5.0.md) and [current validation record](docs/RELEASE-VALIDATION.md) distinguish source implementation, local regressions, exact-source native builds and actual financial-model evaluation. Continuous statistical learning is included in 0.5.0. Windows publisher certification and Apple Developer ID/notarization remain outside this round. No GitHub immutable-release protection or input-editing lock is required.

### Retained 0.3.0 financial history

The [nine recorded live financial-model evaluations](docs/validation/local-inference-0.3.0.json) did not establish successful financial acceptance: six remained partial and three waiting. The latest lost its inference server to SIGKILL during the first inventory request; the cause of that signal was not established. Two separate startup failures did not begin an audit and are recorded separately. The actual private-master attempt indexed 182 workbooks but published no branch reports, and no accepted same-period baseline was supplied. Later contract corrections preserve those outcomes.

A separately recorded continuation of the ninth audit preserved its original settings, attempt and spent budgets while using a smaller external runtime context. Its server survived, but the unchanged model-request timeout elapsed with no accepted inventory or report. That continuation did not establish financial acceptance or the cause of the earlier SIGKILL.

A separate [real Linux CPU model-management probe](docs/validation/managed-model-linux-native-runner-0.3.0.json) imported an official test-only GGUF, observed the actual native server and inference runner, completed one structured JSON request, and deleted/stopped the test resources. It used unchanged CPU files derived from a completely hash-verified official archive; it did not test the full GPU-inclusive distribution or financial reasoning. Avalonia's [headless form harness](desktop/GetItTaxed.CrossPlatform/README.md#executable-acceptance-and-boundaries) uses the real engine and synthetic reports, but explicitly does not establish native-window acceptance. Full native packages, secure-store behavior and installed GUI execution remain separate CI gates.

## Source layout

| Directory | Responsibility |
|---|---|
| `desktop/GetItTaxed.Desktop` | Native C# / .NET 10 WPF application and private engine process |
| `desktop/GetItTaxed.CrossPlatform` | Native Linux/macOS Avalonia desktop using the shared engine transport |
| `desktop/GetItTaxed.CrossPlatform.Tests` | Headless form bindings exercised against an actual private engine; not native-window acceptance |
| `engine/getittaxed` | Python orchestration, providers, template/source handling, exact computation, ledger and updates |
| `engine/getittaxed/intelligence` | Local ML methods, registry, bounded worker, scoped feedback/models, measured selection, learning lifecycle and audit integration |
| `engine/tests` | Synthetic kernel, evidence, integration, provider and security tests |
| `docs/specs` | Binding requirements and versioned component interfaces |
| `packaging` | Native Windows/Linux/macOS builds, installers and independent startup/recovery components |
| `scripts` | Independent output verification and publisher packaging tools |

## Development

Python 3.12+ and .NET 10 SDK are developer tools only.

```bash
python -m pip install -r engine/requirements.txt -r engine/requirements-dev.txt
PYTHONPATH=engine python -m unittest discover -s engine/tests -v
PYTHONPATH=engine python -m getittaxed demo --data-dir artifacts/demo
python scripts/verify_demo.py artifacts/demo
```

On Windows PowerShell use `$env:PYTHONPATH = 'engine'` before Python commands. `packaging/build.ps1 -Architecture x64|arm64` produces the selected architecture's portable and installer with measured build/execution identities. `packaging/build-universal.ps1` assembles both Windows portables after their platform gates. `scripts/verify_installer_architecture.py` then checks automatic selection, reinstall/migration, actual launcher/engine architecture, the installed WPF audit and the independent workbook oracle. Developers need Inno Setup 6.3 or newer to compile the installer; Anna does not. Compile-only fixtures and cross-compilation never count as native execution acceptance.

On matching Linux/macOS build hosts, `python packaging/build-posix.py --platform linux-x64|linux-arm64|osx-x64|osx-arm64` bundles the pinned private CPython runtime and native dependency wheels, publishes the self-contained Avalonia desktop, and runs its native install/audit/recovery gates. `--skip-desktop-tests` is preparation only and cannot satisfy release acceptance. See [hardware and managed runtimes](docs/specs/hardware-and-managed-runtimes.md) for the observation and provisioning contracts.

## Reproducibility and maintenance

Run snapshots bind the template, evidence, plan, branch scope, original execution limits and captured learning guidance. Model-routing revisions are recorded in an integrity-checked history. Resuming the same audit reuses verified results and remaining repair budgets. Changed input belongs to a new run. Every run includes its engine version and source fingerprints.

The publisher's **public verification key** is bundled. The private key must never be committed. Ed25519 update authentication is separate from Windows Authenticode and Apple Developer ID/notarization; an authenticated update does not establish either operating system's trusted publisher certification. See [maintenance guide](docs/MAINTENANCE.md).

Installed source evidence and reports stay on the user's machine. Selecting an authorized remote AI endpoint sends the requested template/evidence context to that endpoint. Diagnostics export excludes source rows, client names, prompts and credentials. Production keys persist in the OS-protected store; a locked or missing service produces an explicit issue. Session-only credentials are restricted to an explicitly selected unpackaged developer fixture and are forbidden in release packages. Portable audit-memory export/import is separate from credentials and executable/model files; imported knowledge requires review and approval on the destination installation.

## Product contract

The binding [requirements](docs/specs/requirements.md) and corrective [original acceptance contract](docs/specs/original-acceptance.md) replace the earlier Vx-engine assumptions. The supplied real-world workbook is an example, never a permanent schema. “One installation” includes managed maintenance; it is not a promise that an unchanged binary will run for a century. “No business limits” does not remove resource, file-format or inference capability limits.

All code contributions must follow [AGENTS.md](AGENTS.md). Project owner: **Girish Nallan Chakravathy**.

### Windows x86 retained-history boundary

The x86 private engine supports new SQLite source storage. The legacy DuckDB
reader is unavailable in that 32-bit dependency stack. Before an installer
switches an existing default-data installation to x86, it checks for retained
legacy DuckDB indexes and refuses the change if they are present or the bounded
check is incomplete. Existing application and private-data bytes remain intact;
Anna can keep the recommended native x64 installation. Clean SQLite-only x86
migration has its own installed-data verification. Portable copies or custom CLI
data paths still need the same compatible historical reader; detecting a
processor cannot manufacture that dependency.
