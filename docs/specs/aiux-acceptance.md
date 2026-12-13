# AIUX acceptance and limitations for 0.7.0

This guide follows the twelve sections of the Adaptive Intelligent User Experience specification. It supplements the master requirements register. It describes the candidate source and the limits of the checks. A build, a visible control and a verified financial result provide different evidence. Record the commit, OS, CPU architecture and actual test outputs separately for each release candidate.

Paths below are relative to the repository root. Shared desktop code is under `desktop/GetItTaxed.Desktop/`. The Avalonia project links its `MainWindow.Workspace*.cs` files. Engine modules are under `engine/getittaxed/` and test modules under `engine/tests/`. The last section gives reproducible checks and open acceptance tasks.

## 1. Current verdict

The 0.6.0 baseline already had execution modes, persistent settings, hardware recommendations and activity learning. The 0.7.0 desktop opens on a workspace with local questions, file selection, exact analysis, forecasting, evidence review and settings profiles. The remaining coverage gaps include unrestricted conversation, adaptation of every screen, full policy discovery, restoration of the entire application configuration and cross-platform usability evidence. Assess individual operations below.

## 2. Desktop architecture and new audit

| Entry point | What to inspect |
| --- | --- |
| Windows WPF | `desktop/GetItTaxed.Desktop/MainWindow.xaml` and `MainWindow.xaml.cs` define navigation, connection, status and page hosts. |
| Cross-platform Avalonia | `desktop/GetItTaxed.CrossPlatform/MainWindow.cs` constructs the sidebar, activity panel and page host. Its project file identifies shared controls. |
| Workspace | `MainWindow.Workspace.cs` builds the composer, mode selector, local path chooser, command buttons and result containers. **Prepare an audit** transfers a directory and execution choice. A standalone file must first be placed in the intended source folder. |
| New audit | Both `MainWindow.Audit.cs` implementations gather master, sources, output and optional reviewed plan. `MainWindow.WorkspaceAudit.cs` adds candidate discovery, additional roots and review of a replacement text instruction in a new copy. Several matching masters require a selection. |
| History and maintenance | History retains review, report and evidence workflows. Model, learning, runtime and update pages remain specialized. Navigation labels and locations for local models, memory and diagnostics differ between frameworks. |

A selected workspace mode and a prepared audit are separate drafts. Review the audit selector before starting. Resuming a retained run uses its recorded mode and budgets.

## 3. Existing settings and candidate additions

The following groups cover the settings inventory. A reference identifies where to inspect behavior and supporting tests. Native credentials, external provider compatibility and update installation need their own environment checks.

| Inventory items | Implementation and evidence | Boundary |
| --- | --- | --- |
| Custom providers, endpoints including private servers, API keys | `MainWindow.Settings.cs`, `config.py`, `providers.py`, `test_credentials.py`, `test_declarative_provider.py` | Endpoint type, network permission and a working credential store matter. Workspace profile exports exclude credentials. |
| Automatic catalogue refresh and model capability detection | `test_model_catalog.py`, `test_hardware_discovery.py`, provider settings and discovery controls | Requires compatible configured endpoints. Capability metadata alone cannot qualify inference quality. |
| Reasoning effort, thinking limits, temperature, additional generation parameters, planner/verifier/repair assignments | Provider profiles, runtime roles and `workspace_settings.Profiles.execution`. Inspect `test_provider_schema.py` and `test_model_budget_pause.py`. | Provider-specific options remain attached to shared profiles. Separate mode routes can reference different profiles. |
| Offline, local network and online policy, detected hardware, worker selection, task/run timeouts and token limits | `config.py`, `hardware.py`, `test_hardware.py`, `test_planning_page_settings.py`, `test_execution_budget_pause.py` | Automatic selection can change the resources actually used. Check the run record. |
| Local model management, AICL algorithm selection, advanced JSON, training and resource limits | Local model controls, `MainWindow.Intelligence.Shared.cs`, `test_local_models.py`, `test_intelligence_algorithms.py`, `test_ml_provisioning.py` | Availability depends on installed assets, compatibility and permissions. Some advanced settings still use structured inputs. |
| ALIA permissions and onboarding, persistent background work, activity personalization | `MainWindow.Alia.Shared.cs`, `MainWindow.Behavior.Shared.cs`, `test_alia_runtime.py`, `test_behavior_background.py` | Local activity collection, login persistence and optional provisioning have distinct permissions. Graphical coverage of every policy remains open. |
| Memory import, export and deletion | Memory controls, `test_audit_memory.py`, `test_report_only_memory.py` | Retained audit knowledge has separate scope and recovery operations. |
| Automatic update preferences, signed updates and rollback | Update controls, `test_updates_release.py`, `test_update_download_recovery.py` | Validate signed upgrade and recovery on installed targets separately. |
| Independent mode settings, search, reset, appearance, natural-language configuration | `MainWindow.WorkspaceSettings.cs`, `MainWindow.WorkspaceOptions.cs`, `MainWindow.WorkspaceCommands.cs`, `workspace_settings.py` | The scope is the registered profile fields. Sections 6–9 describe gaps and the required checks. |

## 4. Factory defaults

Compare `config.DEFAULTS`, the fresh-file branch in `SettingsStore`, `workspace_settings.schema` and `LoadWorkspaceAsync`. A pre-existing configuration can legitimately differ.

| New interactive installation | Expected value |
| --- | --- |
| Workspace and initial audit selector | Full Deterministic. A saved global default can select another mode. Legacy audit requests without a mode retain the agentic compatibility behavior in `modes/controller.py`. |
| Network and remote AI | Offline, remote AI disabled |
| Worker selection and evidence page sizing | Automatic on fresh interactive initialization. The compatibility defaults for explicit programmatic settings are manual. |
| Fallback evidence page size | 11,000 bytes |
| Individual task and overall audit limits | 120 and 7,200 seconds |
| Maximum tool calls and per-run tokens | 100 and 1,000,000 |
| Provider profiles and assigned roles | Empty |
| Model catalogue and capability detection | Automatic refresh and detection enabled, interval 60 minutes |
| Update check and download | Both off |
| Persistent ALIA runtime and automatic ML provisioning | Require separate authorization |
| Workspace appearance | System choice, size 14, comfortable spacing, charts enabled |
| Conversation retention and forecast tracking | Both off |
| Analysis and forecast | Monthly, six future periods, 90% requested interval, zero scenario change, automatic model selection |

## 5. Intelligent workspace

The first page offers **Send**, **Analyze**, **Forecast**, **Review audits**, **Capabilities** and **Settings**. A file or folder supports template-free business analysis. A template-driven report still uses the audit workflow. **Review audits** or **Explore cell evidence** binds questions to an existing run. Template discovery and reviewed clarification provide a path to revise a master. A conversational comparison of arbitrary templates has no dedicated general operation.

## 6. Intelligent behavior and example requests

| Requested capability | Candidate behavior and limit |
| --- | --- |
| Navigation | Explicit page links, transfer to Audit and learned next-action suggestions. The sidebar retains a fixed set of destinations. |
| Layout | Registered result cards, field selectors and schema-driven editors respond to data and mode. Specialized forms remain predefined. |
| Recommendations | ALIA guidance and activity-based suggestions use recorded context and permissions. Users retain control over accepting suggestions. |
| Input | Text, Ctrl+Enter, commands, local files, directories and structured controls. Local intent recognition uses bounded English patterns. |
| Progress | Audit status, activity messages, progress, refresh, resume, whole-run cancellation and scoped cancellation controls. A replayable interactive timeline is still open. |
| Settings | Search filters profile entries and links to specialist panels. Section 7 covers the gaps. |
| Personalization | Explicit profiles, optional question replay and permissioned learning. There is no guarantee of better recommendations for a given user. |
| Recovery | Validation messages, explicit mode choice, provider reconfiguration and retained audit recovery. Arbitrary error diagnosis remains manual. |
| Visualization | `MainWindow.WorkspaceResults.cs` renders searchable, paged tables, selectable metrics, magnitude bars, warnings, backtests and evidence details. Decimal strings supply labels. Floating point is used for bar lengths. |
| Reports | Inspect rows, open workbooks and export verified registers. Analysis export recalculates from current inputs. An earlier displayed result can differ after inputs change. |
| Evidence | `workspace._audit_review` checks the current namespace and ledger hashes. Matching published rows include cell, branch, status and available task information. A ledger may be missing for an unfinished run. |
| Adaptation across the application | Shared workspace controls and activity suggestions span several flows. Full application-wide dynamic composition remains unverified. |
| Templates | Candidate discovery, explicit text revision, issue lists and cell details represent parts of a template. A complete visual template or dependency editor remains open. |

Exercise the following prompts literally. A plausible reply alone is insufficient.

| Example intent | What counts as evidence |
| --- | --- |
| Explain an amount in annexure 2.1 | Select a retained audit, ask about annexure 2.1 and add a cell address where needed. Compare the returned ledger rows with the saved workbook. The parser supports restricted sheet tokens. It cannot infer an arbitrary business rationale. |
| Compare thresholds 25 and 50 | Use separate reviewed inputs and independently compare affected rows. Automatic natural-language counterfactual tracing across two revisions remains open. |
| Identify contributing sources | Inspect the analytical row, source identifiers, paths, sheets, hashes and lineage. Published audit cells expose the available ledger and evidence fields. Universal source-row navigation from every cell remains open. |
| Show every unresolved requirement | Compare the selected run’s unresolved ledger entries and recorded issues against the required population, including unfinished branches. A filtered set of published cells alone cannot establish completeness. |
| Improve speed while preserving verification | Review hardware guidance, select an appropriate worker policy and repeat the same audit. Compare outputs and elapsed time. There is no general verified optimization command. |
| Remember a deterministic preference | Try “Remember that I prefer deterministic mode for routine audits”. Test cancel, then confirm, restart and inspect both selectors. The registered command targets the global default. Conditional preferences for a type of audit remain open. |
| Compare this quarter with the previous quarter | Check quarterly grouping and the actual date boundaries returned. Use explicit current and previous start/end dates if the source spans multiple quarters. A frequency match alone cannot establish the intended periods. |
| Restore original performance settings | Try “Restore my original performance settings”. Verify the active Performance overrides are removed after confirmation and parent values become effective. This operation cannot reconstruct an arbitrary historical snapshot. |

The command vocabulary also includes theme selection and settings search. Verify persisted state after every confirmed change. The profile editor is the direct route for checking and correcting a value.

## 7. Settings centre, all 25 requested categories

The requested taxonomy and implemented editor categories differ. In the reviewed schema, deterministic mode exposes 29 fields across ten categories. Hybrid and agentic each expose 36 across eleven. `RenderWorkspaceSettings` displays factory and effective values, labels, descriptions, choices or numeric limits and an editable draft. A separate value for each inherited layer and a complete list of affected components are missing. Search also returns links by curated keywords.

| # | Requested category | Coverage and remaining work |
| --- | --- | --- |
| 1 | General | Global default mode and workspace profile actions. |
| 2 | Appearance and themes | Theme, density and chart visibility in Workspace. The system choice uses the light workspace branch in `ApplyWorkspaceAppearance`. Full OS theme synchronization remains open. |
| 3 | Language and regional formats | Analysis date format and decimal separator, OCR language code. Interface translation and application-wide regional preferences remain open. |
| 4 | Accessibility | Text sizing, wrapping, keyboard send and accessible field names. Full keyboard, screen reader, contrast and high-DPI acceptance needs direct testing. |
| 5 | Navigation and workspace personalization | Learned suggestions, profile selection and optional question replay. Arbitrary sidebar customization remains open. |
| 6 | Notifications | Inline status, activity and errors. A unified notification policy editor remains open. |
| 7 | Full Deterministic configuration | Local-only intent branch, hidden agent route fields, separate performance profile. |
| 8 | Partial Agentic configuration | Separate runtime and role overrides. Selective escalation policy remains largely prescribed. |
| 9 | Full Agentic configuration | Separate budgets and routes referencing configured providers. Requires the appropriate roles. |
| 10 | Audit and verification policies | Mode, retained budgets, evidence review, corrections and recheck. Verification invariants remain enforced. |
| 11 | Source discovery and indexing | Master search, extra roots, hidden-source policy and source preparation authorizations. |
| 12 | Report generation and publication | Audit destination, register format, workbook split controls and reviewed branch consolidation. Publication checks are enforced by the engine. |
| 13 | AI providers and credentials | Provider settings and protected storage workflow. Secrets are outside the profile editor. |
| 14 | Model selection and role routing | Runtime assignments and per-mode role references. |
| 15 | Reasoning and generation parameters | Provider-specific controls. Some expert parameters require structured editing. |
| 16 | Local models and runtimes | Dedicated local model controls and reviewed optional installations. |
| 17 | AICL algorithms | Learning dashboard, selection, evaluation and resource controls. Exhaustive graphical policy exposure remains open. |
| 18 | ALIA autonomous intelligence | Onboarding, pause, permissions, source preparation and guidance. Some internal policies lack independent graphical editors. |
| 19 | Memory and lifelong learning | Memory and Learning pages, scoped retention and forgetting, conversation and forecast deletion. |
| 20 | Hardware and performance | Hardware discovery, automatic/manual resource selection and captured limits. |
| 21 | Storage and cache management | Learning and model controls cover specific assets and caches. A unified disk and retention manager remains open. |
| 22 | Privacy and security | Network permission, scoped learning, activity, retained questions and forecast permissions. Confirm each permission independently. |
| 23 | Updates and maintenance | Update discovery, signed installation, diagnostics and recovery workflows. |
| 24 | Settings profiles and backup | Per-mode, company and shared preferences, versioned JSON export and import. A backup carries merged profile overrides for the selected mode. It is not a full application backup. |
| 25 | Factory defaults and recovery | Individual, category, profile and all-workspace-profile reset. Full application configuration reset remains open. |

## 8. Separate profiles for three modes

| Contract | Full Deterministic | Partial Agentic (hybrid) | Full Agentic |
| --- | --- | --- | --- |
| Generative agents and interaction | Local registered intents. Generative calls prohibited inside the execution boundary. | Recognized requests handled locally. An unrecognized request may use the authorized planner. | Eligible workspace operations use the configured planner for classification. Help and audit evidence can remain local. |
| AICL and ALIA | Shared, permission-dependent | Shared, permission-dependent | Shared, permission-dependent |
| Exact financial computation and independent verification | Required for accepted audit results | Same shared checks | Same shared checks |
| Worker budget and persistence | Mode-specific | Mode-specific | Mode-specific |
| Model routing and reasoning budget | Agent routing and token/tool controls omitted | Mode-specific routes and limits, provider-level reasoning options | Mode-specific routes and limits, provider-level reasoning options |
| Escalation | Unsupported work stays visible for local review | Missing assistance can leave work unresolved while preserving verified local work | Unavailable required routing surfaces an error |

Inspect `workspace._route`, `modes/controller.py`, `modes/hybrid.py` and `service.py`. The workspace classifier may choose analytics, forecast or help. Its input includes the question, so keep confidential content out of prompts sent to a provider. The classifier does not receive attached workbooks or previous conversations through this route. Audit planning uses separate evidence-handling logic. A deterministic calculation boundary does not disable independent provider administration or authorized update traffic.

Check `test_execution_modes.py` for nested deterministic isolation, `test_three_mode_application.py` for saved-report equivalence and hybrid escalation, and `test_workspace_discovery.py` for local recognition and actual mode budgets. A controlled provider fixture cannot establish the quality of arbitrary live models. Forecasts are estimates with measured errors and remain distinct from verified financial observations.

## 9. Defaults, recommendations and customization

| Layer | Actual resolution |
| --- | --- |
| 01 Factory | Versioned profile schema and base settings supply initial values. |
| 02 Hardware | The engine evaluates automatic choices using device measurements. A recommendation alone does not save a preference. |
| 03 Global | Shared runtime settings supply a base. Explicit global workspace overrides can replace applicable fields. The default mode is global within the current user and organization. |
| 04 Mode | Mode-specific overrides supersede applicable shared choices. AI routes can inherit shared assignments. |
| 05 Company and workspace | An explicitly loaded company profile specializes the selected workspace mode. This does not filter business records. Apply an explicit company filter. The audit start path resolves mode settings without a company argument. |
| 06 Current operation | Workspace fields override saved assumptions. Recognized question parameters can refine them. Audit starts capture settings and resource decisions. Retained runs have their own reconfiguration rules. |
| 07 Effective | `Profiles.values` merges the layers and validates types, options and bounds. Check the effective profile and the actual operation record, especially after automatic selection. |

**Recovery check.** Save different horizons in global, mode and company scopes. Reset the most specific setting and verify inheritance, then reset a category and profile. Reset all workspace profiles and verify audit reports, credentials and learned knowledge survive. Clear conversations and tracked forecasts separately. History retention is opt-in and keeps up to 50 question/summary entries per mode and company scope. Tracking additionally requires learning and automatic learning. Backups exclude both privacy switches. Import checks mode, schema and checksum. A checksum does not authenticate the author.

## 10. Architecture and safe composition

1. The native composer sends a structured request through `EngineClient.cs` to the private service. `workspace.capabilities` lists registered operations and their availability.
2. `workspace.py` binds supported fields, applies execution restrictions and routes approved operations. The classifier returns a restricted action enum. Native code owns control creation and event handlers.
3. Analysis runs in a separate worker. The worker requires verified analytical input before forecasting. Audit work uses the existing planning, scheduler, verification, repair and publication contracts.
4. ALIA and AICL provide guidance, evaluation and learning under their own permissions. Inspect `MainWindow.Alia.Integration.Shared.cs` and `test_behavior_background.py` for consent, isolation, replay and preference checks.
5. The engine retains scope-specific profiles, audit records, evidence, models and reports. Provider secrets have a separate storage path. Model output has no general desktop-code execution interface.

The capability registry and native renderers are bounded. Adding a new component requires implementation and tests. A registry entry alone cannot establish that a specific input will work.

## 11. Learning milestones

| Intended milestone | Acceptance exercise |
| --- | --- |
| Day 1 | Launch with a fresh user scope, no provider and no network permission. Check hardware guidance, ALIA first-use choices, bundled learning availability and a deterministic audit. |
| Week 1 | Compare repeated navigation with activity collection off and on. Review suggested actions, decline a suggestion and verify saved preferences stay unchanged. |
| Month 1 | Authorize one source and test preparation, revocation, contention with an audit and resource limits. Check an unrelated scope for leakage. |
| Year 1 and beyond | Evaluate unseen sessions and changed templates against a fixed baseline. Track recommendation quality, retrieval, errors and resource use. Check upgrade compatibility and revoked consent. |

These are evaluation scenarios. Synthetic sessions cannot prove long-term improvement. Inspect `scripts/benchmark_alia_longitudinal.py`, `test_alia_runtime.py`, `test_behavior_background.py` and `test_intelligence_lifecycle.py`.

## 12. Acceptance procedure and outstanding claims

Run from the repository root with Python 3.12, the engine requirements and the repository-compatible .NET 10 SDK. Use a disposable test user and synthetic records. The following example uses a POSIX shell and an activated Python environment.

```bash
export PYTHONPATH="$PWD:$PWD/engine:$PWD/engine/tests"
export GETITTAXED_PYTHON="$(python -c 'import sys; print(sys.executable)')"
export GETITTAXED_ENGINE_DIR="$PWD/engine"
out="$(mktemp -d)"
python -B -m unittest -v test_workspace_discovery test_execution_modes
python -B -m unittest -v test_three_mode_application test_behavior_background
python -B -m unittest -v test_scope_control test_consolidation test_audit_exports
dotnet restore desktop/GetItTaxed.CrossPlatform.Tests --locked-mode
dotnet build desktop/GetItTaxed.CrossPlatform.Tests -c Release --no-restore
dotnet restore desktop/GetItTaxed.Desktop --locked-mode
dotnet build desktop/GetItTaxed.Desktop -c Release --no-restore
dotnet run --no-build -c Release --project desktop/GetItTaxed.CrossPlatform.Tests -- "$out/workspace" --workspace-only
dotnet run --no-build -c Release --project desktop/GetItTaxed.CrossPlatform.Tests -- "$out/full"
python scripts/benchmark_alia_longitudinal.py --output "$out/longitudinal.json"
```

The three-mode fixture needs local loopback support. Record unavailable prerequisites and skipped tests. Check `headless-bindings.json` and the rendered layout in each output directory. The focused probe in `MainWindow.WorkspaceIntegration.cs` expects two verified synthetic branches, zero repairs, an analytical total of 2,676 across three groups, six monthly estimates from a question and 1,200 monthly scenario periods. It checks mode isolation, discovery, capabilities and single-setting recovery. This demonstrates century-scale calculation on the fixture. Predictive accuracy over a century remains unknown.

For each installed Windows and Linux target, repeat the following manually with the same candidate bytes and preserve independent receipts.

- Check fresh launch, upgrades, keyboard focus, scaling, contrast, screen-reader names and the first visible actions. Confirm the application reconnects after engine loss.
- Test all three selectors and inspect the actual saved run mode. Verify local-only isolation, hybrid outage behavior and agentic role errors. Use a separately authorized provider for live inference tests.
- Repeat the eight prompts in section 6. Check cancel and confirm paths, restart persistence and stale state after a scope switch.
- Compare table values and selected evidence to independently calculated results. Exercise OCR review, immutable master revision, scoped cancellation, verified register splitting and branch consolidation. Check rejected inputs and file preservation.
- Use the repository’s native build, installation, signed update and rollback gates. A cross-build and the Avalonia headless runner cannot establish native window or installer acceptance.

The remaining broad claims are unrestricted conversation, adaptive orchestration across every page, universal schema and policy discovery, complete per-mode autonomy, full application recovery, comprehensive interactive evidence, graphical access to every ALIA/AICL policy and equivalent installed usability on Windows and Linux. Preserve these as open until each has appropriate evidence.
