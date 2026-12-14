# Get It Taxed

A desktop application for template-driven, evidence-accountable audit execution. Current development and release acceptance focus on Windows and Linux; historical Apple packages remain available.

**[Get It Taxed 0.6.0](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.6.0) is the stable release.** For regular work, use the [Windows installer](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.6.0/GetItTaxed-0.6.0-Setup.exe) or [Linux packages](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.6.0).

**0.7.0 is in testing.** See the [preview guide](docs/PREVIEW-0.7.0.md) before downloading a test build from [Releases](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases). Use sample data on a clean virtual machine. The preview shares the normal installation directory and application data location. [Integration history](docs/diagnostics/0.7.0-integration.md) identifies the source used by each test.

The [workspace guide](docs/WORKSPACE.md) covers the new desktop tools and their limits. The [new acceptance rules](docs/specs/v07-amendments.md) cover calendar forecasts and Maximum Experience. The [540-item register](docs/specs/v07-traceability.json), [135 amendments](docs/specs/v07-additions.json) and [verification procedure](docs/specs/v07-acceptance.md) track exact requirements, open work and source-bound checks. This branch does not establish professional acceptance or a signed deployment.

**Version 0.6.0 is the preceding stable release.** AICL remains the central machine-learning service. ALIA adds an authorized persistent runtime, proactive source preparation, scoped knowledge graphs, evaluated AutoML, workflow guidance and optional capability provisioning. The original 63 algorithm adapters are retained, with six additional executable methods: **69 adapters, including 51 bundled methods and 18 optional adapters**. All three audit modes use the same intelligence, current-source evidence, exact calculations and independent publication checks.

The original design documents, [145-requirement register](docs/specs/v06-traceability.json) and [acceptance guide](docs/V06-ACCEPTANCE.md) distinguish code from measured behavior and release evidence. A public release requires the complete engine, desktop, financial, scale, native installation, signed update and rollback gates. Its `BUILD-RECEIPT.txt`, `v06-requirements-release.json` and package hashes identify the exact tested source and bytes. Client workbooks, credentials and financial exports do not belong in this public repository.

[Download a published release](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases) · [First installation and audit](docs/FIRST-START.md)

## Anna's workflow

1. Choose the universal installer for your operating system; its native selection chooses a supported x86, x64 or ARM64 payload without requiring you to identify the processor. The application includes its private Python, .NET desktop runtime and native engine dependencies. Linux also requires the desktop system libraries declared by its package.
2. Open **Get It Taxed**. Use **Try a sample audit** for a complete synthetic, offline demonstration that does not need an API key.
3. Choose an execution mode on Home or Run Audit. **GO Full Deterministic** needs no model setup. **GO Partial Agentic AI Assisted** performs supported local work first and can use configured agents for individual unresolved requirements. **GO Full Agentic AI Assisted** uses the existing configured agents to lead planning and investigation.
4. Select the current Excel master template, source folder and a separate output directory. Review the first-start intelligence choices and select **Accept and save choices**. Existing users keep their saved privacy settings.
5. Start the audit. Review the branch reports, cell accountability records, source inventory and Audit Summary. A PARTIAL report contains unresolved requirements. Known table cells can remain verified while unknown cells stay clearly unresolved; partial results cannot supply dependent calculations.
6. Use the ordinary pages. Permitted activity and verified work can teach shared local models without visiting Learning. Inline controls show actual ML activity and let you pause it. **Learning** remains the control panel for models, limits, explanations, export, deletion, rollback and optional packs.

| Mode | Who prepares the audit work? | AI provider required? | AICL and ALIA |
|---|---|---|---|
| Full deterministic | Bounded local compiler reads supported current requirements and prepares shared operations | No; agents and generative provider calls are blocked | Shared capabilities remain available |
| Partial agentic assistance | Local compiler first; existing agents handle eligible unresolved requirements | Optional; local work continues if unavailable | Same shared capabilities |
| Full agentic assistance | Existing agents investigate and plan, with controlled deterministic tools | Yes for model-led interpretation; an explicitly reviewed plan can execute directly | Same shared capabilities |

A mode is recorded with its audit and retained on resume. Advice never silently switches modes. The deterministic language is bounded: unsupported wording or missing evidence produces an explicit issue. AI assistance also must satisfy the current requirement and verification contracts.

For agent assistance, configure your own compatible cloud, private, office or local model profiles and assign planner, verifier and repair roles. Fully offline inference uses an authorized managed or existing local runtime. Model weights are optional separate assets; the installer does not force a provider or silently download a model.

**Upgrading from 0.5.0:** install the 0.6.0 publisher installer once. This explicit installer handoff replaces the old update-signing trust root while preserving user data. The old client correctly rejects a package signed only by the new key. After the handoff, the new signed update feed works normally. Custom trust/feed choices remain unchanged. See [the trust migration guide](docs/PUBLISHER-TRUST-MIGRATION.md).

## Current delivery targets

| Operating system | Required candidate payloads | Installer forms | Installation location |
|---|---|---|---|
| Windows | `win-x86`, `win-x64`, `win-arm64` | Universal `.exe` and dedicated architecture installers | `%LOCALAPPDATA%\Programs\Get It Taxed` by default |
| Linux | `linux-x64`, `linux-arm64` | Universal `.deb` and `.tar.gz`, plus architecture packages | `~/.local/opt/get-it-taxed` |

These five identities define current release gates and signed feeds. Windows x86 execution on the hosted x64 runner is explicitly WOW64 compatibility evidence; it does not prove execution on a native 32-bit Windows operating system. Native ARM64 requires Windows 11 22H2 or newer with .NET Framework 4.8.1. Optional x64-on-ARM64 installation remains an explicit compatibility choice with its own checks.

Linux selection checks the process userland as well as the kernel, libc family and measured GLIBC requirement. Native CI uses Ubuntu 24.04 on x64 and ARM64. Other distributions need compatible desktop/system libraries. Unknown, contradictory or incompatible observations stop selection with an explanation. Recognition of x86, ARM32 or RISC-V does not imply a downloadable desktop package. Linux ARM32 has a separately identified build-preparation path; native installation, credentials, inference and updates still need their own execution evidence.

The six payloads actually published in 0.3.0, including both Apple architectures, remain in historical verification. Apple source and optional diagnostic builds are retained; they are outside the current Windows/Linux delivery requirement. Ordinary application updates preserve the installed platform identity. See [first start](docs/FIRST-START.md) and [deployment evidence](docs/RELEASE-VALIDATION.md#native-deployment-and-update-gates) for actual release and acceptance boundaries.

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
- Version-specific signed update feeds and packages, exact file/hash/mode verification, interrupted-download resume, staged activation, rollback, private data preservation and offline package import. Saved automatic check/download preferences obey online/idle policy; activation requires a separate install-and-restart action.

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

On Windows PowerShell use `$env:PYTHONPATH = 'engine'` before Python commands. `packaging/build.ps1 -Architecture x86|x64|arm64` produces the selected architecture's portable and installer with measured build/execution identities. `packaging/build-universal.ps1` assembles the three exact Windows portables after their platform gates. `scripts/verify_installer_architecture.py` then checks automatic selection, reinstall/migration, actual launcher/engine architecture, the installed WPF audit and the independent workbook oracle. Developers need Inno Setup 6.3 or newer to compile the installer; Anna does not. Compile-only fixtures and cross-compilation never count as native execution acceptance.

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
