# AIUX acceptance and limitations for 0.7.0

This guide follows the twelve sections of the Adaptive Intelligent User Experience specification. It supplements the master requirements register. It describes the candidate source and the limits of the checks. A build, a visible control and a verified financial result provide different evidence. Record the commit, OS, CPU architecture and actual test outputs separately for each release candidate.

Paths below are relative to the repository root. Shared desktop code is under `desktop/GetItTaxed.Desktop/`. The Avalonia project links the shared `MainWindow.Workspace*.cs` and `MainWindow.Adaptive*.cs` files. Engine modules are under `engine/getittaxed/` and test modules under `engine/tests/`. The last section gives reproducible checks and open acceptance tasks.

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

### 2.1. Adaptive visual design and accessibility

The two desktops share the profile resolver and presentation logic. Inspect the active mode and scope in **Settings and profiles** before changing a setting. A preview is temporary. Save it to retain profile choices. Use **Save sidebar** after dragging the divider or changing navigation visibility. Window placement belongs to the device and is separate from the profile.

| Requirements | Implementation and expected behavior | Acceptance boundary |
| --- | --- | --- |
| AIUX-001–007 | [Platform observations](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisualPlatform.cs) and [the shell](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisualShell.cs) apply light, dark, OS or scheduled appearance in place. Platform events and a two-second refresh observe appearance and the local clock. The light interval includes its start and excludes the dark start, including overnight intervals. Equal hours fall back to OS appearance. | Verify actual OS theme and accent changes in each supported session. Windows uses system settings and the window accent. Avalonia uses its platform color service. Available signals depend on the desktop environment. |
| AIUX-008–010, AIUX-020, AIUX-083 | [Palette resolver](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisualPalette.cs) checks sRGB luminance ratios against application surfaces, including extreme backing colors. Custom text, accent and surface colors may be adjusted for readability. Normal text targets at least 4.5 to 1, high contrast 7 to 1 and control boundaries 3 to 1. | The randomized probe checks resolved colors. Inspect rendered text, disabled controls, native popups, financial values and focus states separately. Pixel contrast on every graphics stack is unproven. |
| AIUX-011–018 | [Surface styling](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisuals.cs) applies opacity, gradients, borders, corners, elevation and tint. Compatible Windows 11 builds use DWM backdrop choices. Avalonia requests blur or acrylic and checks the actual transparency level. Unavailable glass falls back to opaque rendering. Explicit tint works inside the application without a compositor. | Blur intensity controls material selection and tint strength. The compositor controls the actual blur radius. Confirm the effective material in the header and inspect native rendering in a supported session. |
| AIUX-019, AIUX-027–028, AIUX-087 | With adaptive effects enabled, high managed-memory load or sustained process CPU use suppresses motion and expensive effects. OS accessibility preferences, high contrast and user controls further constrain rendering. Windows observes text scaling, contrast, transparency and client animation. Linux can additionally read GNOME animation and text scaling preferences where available. | This is a local load heuristic. It does not measure GPU utilization. Synthetic inputs test the policy. Check an actual constrained machine and each accessibility setting on target systems. |
| AIUX-021–026, AIUX-029–030, AIUX-084 | Change family, weight, text scale, density, spacing and padding. An unavailable font falls back to a supported face. WPF uses the system message font and Avalonia bundles Inter. Resize the window, adjust navigation, enable or disable layout adaptation and reopen a saved profile. Device geometry is stored in `display-v1.json` with malformed-state fallback. | Test mixed DPI, disconnecting a monitor, cross-version restore and large text on installed builds. The probe checks 200% sizing and a synthetic placement round trip. It cannot certify every control at every font and resolution. |
| AIUX-081–082, AIUX-085–086, AIUX-089–090 | Use Tab and Shift+Tab, Ctrl+F6 for navigation visibility, Ctrl+1 through Ctrl+9 for available pages and Ctrl+comma for settings. Check the focus width, target size, explicit warning text, accessible field names and native control roles. Compare generated chart content to its exact table and evidence. | Test with a real screen reader and keyboard on each platform. Verify dialogs, learning panels, keyboard operation of generated components, and missing-renderer fallbacks. See section 10.1 for chart checks. |
| AIUX-088 | [Regional shell captions](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisualLanguage.cs) support English, Finnish, French, German, Spanish, Arabic, Hindi and Japanese. The locale sets regional formatting and automatic text direction, with manual direction choices. The header tooltip previews local dates and numbers. | Translation covers navigation and primary workspace actions. Detailed instructions and many operational labels remain English. Check installed glyph coverage and mixed-direction data. Source headers, report values and operation identifiers retain their original meaning. |

Run the focused `--visual-only` check in section 12 and inspect `adaptive_visuals` and `visual_live_audit` in `headless-bindings.json`. The [visual probe](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveVisualTests.cs) exercises live controls with simulated system observations, 512 deterministic palette trials, a synthetic audit and a temporary placement file. The `overlapped` field states whether the audit was still pending at preview time. The `--workspace-only` run additionally checks preservation of the active analytical result and draft inputs. Both checks use headless Avalonia. A WPF compile alone cannot demonstrate Windows runtime behavior.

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
| Required publisher check, one Download and install action and rollback | Update controls, `test_automatic_updates.py`, `test_updates_release.py`, `test_update_download_recovery.py` | Validate progress text and percentage, active-work protection, offline handling and recovery on installed targets. |
| Independent mode settings, search, reset, appearance, natural-language configuration | `MainWindow.WorkspaceSettings.cs`, `MainWindow.WorkspaceOptions.cs`, `MainWindow.WorkspaceCommands.cs`, `workspace_settings.py` | The scope is the registered profile fields. Sections 6–9 describe gaps and the required checks. |

## 4. Factory defaults

The Maximum Experience policy in `v07-amendments.md` governs a new installation. Profile factory version `0.7.0-maximum.1` is defined by `workspace_catalog.schema`. Compare its defaults with `config.DEFAULTS`, the fresh-file branch in `SettingsStore` and `LoadWorkspaceAsync`. The user’s saved choices, hardware, accessibility preferences and permissions determine the effective experience.

| New interactive installation | Expected value |
| --- | --- |
| Workspace, audit selector and headless runs | Full Deterministic. A saved global default can select another mode. Existing audits retain the mode captured at creation. |
| Network and remote AI | Offline, remote AI disabled |
| Worker selection and evidence page sizing | Automatic on fresh interactive initialization. The compatibility defaults for explicit programmatic settings are manual. |
| Fallback evidence page size | 11,000 bytes |
| Individual task and overall audit limits | 120 and 7,200 seconds |
| Maximum tool calls and per-run tokens | 100 and 1,000,000 |
| Provider profiles and assigned roles | Empty |
| Model catalogue and capability detection | Automatic refresh and detection enabled, interval 60 minutes |
| Update check and download | Both off |
| Persistent ALIA runtime and automatic ML provisioning | Require separate authorization |
| Workspace appearance | Follow system appearance, accent and scaling. Adaptive contrast and effects, automatic surface material and motion, size 14, comfortable spacing and charts are enabled. |
| Adaptation | Maximum, dynamic components and layouts enabled, automatic component and chart choice, frequent contextual recommendations, automatic evidence presentation |
| Personalized component suggestions | Off until enabled by the user. Local history, authorized behavioral learning and unlocked components are also required. |
| Conversation retention and forecast tracking | Both off |
| Analysis and forecast | Infer granularity from observations. Horizon zero requests an automatic period count. Automatic model selection, 90% requested interval and zero scenario change. |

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
| Visualization | Search, sort and page through tables, select a metric, inspect a numbered chart point or review the source rows. Section 10.1 covers chart types, controls, precision and the current evidence. |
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

## 7. Settings centre and category registry

`workspace.settings` returns the 50-category index, mode-specific schema and current values. `workspace_catalog.py` registers 91 editable workspace fields for deterministic mode and 98 each for hybrid and agentic mode. Provider routes, tool and token limits and planning page controls are available only in the two agent-capable modes. A category may link to an existing specialist editor. Financial verification and credential protection are mandatory.

| Categories | What to exercise |
| --- | --- |
| 01–10 | General defaults, themes, colors, materials, typography, spacing, motion, accessibility, regional display and window restoration |
| 11–20 | Adaptation level, generated components, answer preferences, personalization, recommendations, navigation, charts, dashboards, visible evidence and history |
| 21–30 | Three execution modes, audit budgets, source discovery, verification, report publication, analytics, forecasts and scenarios |
| 31–40 | Provider configuration, protected credentials, role routing, generation limits, local models, algorithm and agent policies, training, memory and background learning |
| 41–50 | Device capabilities, worker limits, storage, network policy, privacy, diagnostics, signed updates, profile backups, restoration and recovery |

`MainWindow.WorkspaceProfileTools.cs` and `MainWindow.WorkspaceSettings.cs` provide search and simple, advanced and expert views. The schema describes types, options, units, dependencies, applicable modes and valid ranges. The editor distinguishes the factory value, inherited value, selected layer’s saved value, configured value and effective result. Check the reason shown when a lock or permission suppresses an otherwise configured feature. The category index exposes selected scalar values from specialized controls without embedding credentials or account identifiers. The index alone does not establish full graphical coverage of every specialized parameter.

For AIUX-041 through AIUX-050, switch through all five adaptation levels and check the lock, frequency and permission controls. Static adaptation disables dynamic components, automatic layout changes, evidence expansion and suggestions. Lowering the level retains the user’s underlying choices for a later switch. A rejected personal suggestion stays suppressed for that task and scope until undone or reset. No acceptance or rejection changes an audit rule.

For AIUX-061 through AIUX-070, try “Make the interface dark, use a blue accent, reduce visual animations, increase the text size, make tables more compact and remember these settings for future audits.” The bounded local grammar proposes a dark theme, blue accent, reduced motion, one larger base font size and compact interface density. Review the full change list. Saving the profile grants no activity collection permissions. A conflicting, partially recognized or out-of-range request should fail without saving any part.

## 8. Separate profiles for three modes

| Contract | Full Deterministic | Partial Agentic (hybrid) | Full Agentic |
| --- | --- | --- | --- |
| Generative agents and interaction | Local registered intents. Generative calls prohibited inside the execution boundary. | Recognized requests handled locally. An unrecognized request may use the authorized planner. | Eligible workspace operations use the configured planner for classification. Help and audit evidence can remain local. |
| AICL and ALIA | Shared, permission-dependent | Shared, permission-dependent | Shared, permission-dependent |
| Exact financial computation and independent verification | Required for accepted audit results | Same shared checks | Same shared checks |
| Worker budget and persistence | Mode-specific | Mode-specific | Mode-specific |
| Model routing and reasoning budget | Agent routing and token/tool controls omitted | Mode-specific routes and limits, provider-level reasoning options | Mode-specific routes and limits, provider-level reasoning options |
| Escalation | Unsupported work stays visible for local review | Missing assistance can leave work unresolved while preserving verified local work | Unavailable required routing surfaces an error |

**Choosing a mode for new work.** When a caller omits the mode, `workspace.run`, `workspace.capabilities`, profile operations, `audit.start` and the command-line `run` command use the active account’s saved global `default_mode`. A new account starts with `deterministic`. A caller may override the choice for one operation using the exact value `deterministic`, `hybrid` or `agentic`. Workspace requests use `mode`, audits use `execution_mode`, and the CLI uses `--mode`. Nulls, empty strings, objects, conflicting aliases, duplicate JSON fields and repeated mode flags are rejected. Switching a default grants no network or credential permission.

Resumed audits and correction investigations use the original audit’s validated execution mode. Only historical records that predate mode commitments retain the implicit agentic fallback. The offline demonstration always uses deterministic execution. The separate configured-model diagnostic explicitly tests agentic execution on synthetic data and requires configured providers. Run `python -B -m unittest engine.tests.test_new_request_modes` with the engine on the Python import path to check the admission rules, restart and factory reset.

Inspect `workspace._route`, `modes/controller.py`, `modes/hybrid.py` and `service.py`. The workspace classifier may choose analytics, forecast or help. Its input includes the question, so keep confidential content out of prompts sent to a provider. The classifier does not receive attached workbooks or previous conversations through this route. Audit planning uses separate evidence-handling logic. A deterministic calculation boundary does not disable independent provider administration or authorized update traffic.

Check `test_execution_modes.py` for nested deterministic isolation, `test_three_mode_application.py` for saved-report equivalence and hybrid escalation, and `test_workspace_discovery.py` for local recognition and actual mode budgets. A controlled provider fixture cannot establish the quality of arbitrary live models. Forecasts are estimates with measured errors and remain distinct from verified financial observations.

## 9. Defaults, recommendations and recovery

**Resolution order.** Begin with the versioned schema and shared runtime settings. Apply explicit global overrides, then mode, company and finally named workspace preferences in the current user and organization namespace. The resulting configuration remains visible even when an adaptation limit or lock prevents its use. A company preference scope does not filter source rows. Apply an explicit filter for company-specific financial results. Audit starts use their captured mode and settings. Recognized workspace requests can override forecast assumptions for a single operation.

**Hardware advice.** Inspect the recommended worker count against observed CPU and available memory. Below 2 GiB available memory the recommendation can also suggest solid surfaces, reduced motion and disabling gradients when adaptive effects are allowed. A recommendation alone makes no change. Applying recommendations preserves explicit overrides. Automatic worker selection independently checks capacity when a new audit starts.

**Persistence and recovery.** AIUX-071 through AIUX-080 use `workspace_settings.Profiles`. A legacy profile is read without rewriting it. The next preference transaction writes version 2 separately, retaining the older profile file for the earlier reader. The current snapshot and one prior preference snapshot are written together through an atomic file replacement. A stale preview cannot confirm a different transaction. Reset a setting, a category, appearance, adaptation, the active layer or all workspace profiles. Undo the latest saved preference transaction from its original scope. An all-profile reset removes global, mode, company and workspace overrides for the active account. Centrally managed provider, network, update and learning settings use their own editors. A whole-application reset across those stores remains open.

**Editing shared preferences.** The editor displays the value at the selected layer. The effective value shows what the current mode will use after narrower overrides and permissions apply. For example, increasing global text size from 12 to 13 leaves a mode-specific choice of 21 intact. Resetting the global layer from deterministic mode preserves hidden AI budgets. Resetting all profiles also lists the affected global choices and any permissions that undo would restore.

**Removed providers.** If the saved provider for a role is unavailable, the profile remains editable. Open that mode and scope and select a current provider or reset the role to inherit. An execution that needs the missing assignment stops before contacting any replacement. Use `engine/tests/test_workspace_recovery.py` to check this behavior, restricted resets and consent validation across restarts.

**Shared execution limits.** The separate **Restore shared runtime limits** action uses `workspace_runtime.py`. It affects the shared worker policy and count, two timeouts, planning page policy and size, tool call limit and token budget. Check the preview even when the current profile overrides those settings. The command applies across modes and users on the installation. Profiles, in-progress work, providers, discovery, network policy, account identity, permissions and updates stay unchanged. A recovery record containing prior limits and configuration checksums is written before the atomic replacement. **Undo last shared runtime reset** works across restarts in the original account while the current settings match that record. Editing any shared setting invalidates the recovery check.

**Backups and data boundaries.** Export copies compatible non-sensitive overrides for the selected mode and scope. Credentials, privacy permissions, default mode and provider bindings are excluded. Review imported values and verify the mode, format version and checksum. A checksum cannot identify the author. Profile restoration preserves original data, audit reports, credentials, learned knowledge, saved questions and tracked forecasts. Clear history and tracked forecasts separately. History retention is opt-in and limited to the latest 50 entries for the selected scope.

Run `engine/tests/test_workspace_maximum.py` alongside `test_workspace_runtime.py`, `test_workspace_discovery.py` and `test_forecast_feedback.py`. Check the first-launch values in every mode, reject stale confirmations, interrupt a reset before and after atomic replacement, verify recovery and repeat after restarting the service. Installed Windows and Linux testing remains a separate requirement.

## 10. Architecture and safe composition

1. The native composer sends a structured request through `EngineClient.cs` to the private service. `workspace.capabilities` lists registered operations and their availability.
2. `workspace.py` binds supported fields, applies execution restrictions and routes approved operations. The classifier returns a restricted action enum. Native code owns control creation and event handlers.
3. Analysis runs in a separate worker. The worker requires verified analytical input before forecasting. Audit work uses the existing planning, scheduler, verification, repair and publication contracts.
4. ALIA and AICL provide guidance, evaluation and learning under their own permissions. Inspect `MainWindow.Alia.Integration.Shared.cs` and `test_behavior_background.py` for consent, isolation, replay and preference checks.
5. The engine retains scope-specific profiles, audit records, evidence, models and reports. Provider secrets have a separate storage path. Model output has no general desktop-code execution interface.

The capability registry and native renderers are bounded. Adding a new component requires implementation and tests. A registry entry alone cannot establish that a specific input will work.

### 10.1. Adaptive components and visualization checks

The supplemental AIUX-031–060 requirements apply to the WPF and Avalonia workspace. The following table maps each group to the code and to a meaningful check. A successful synthetic run covers the exercised paths only.

| IDs | What to exercise | Scope and limitations |
| --- | --- | --- |
| AIUX-031–034 | Compare a grouped analysis, a forecast and an audit review in [the component registry](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.cs). Inspect the selected cards, chart, timeline, table, evidence and follow-up form. | The desktop chooses built-in components from the actual result shape, task and settings. Verified calculations require both analytical verification flags. A forecast needs a successful estimate. Summary warnings stay outside the rearrangeable panels. |
| AIUX-035–037 | Select a group in the chart, inspect its exact value and evidence, choose **Use this group as a filter** and send a follow-up. Change the breakdown or displayed measure and sort the table. Inspect [contextual actions](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.Context.cs) and [result tables](../../desktop/GetItTaxed.Desktop/MainWindow.WorkspaceResults.cs). | Follow-ups use the current measure, filters, source or selected audit. A suggested question fills an editable draft. A new calculation requires explicit submission. The local grammar and available dimensions limit exploration. There is no general conversational reasoning guarantee. |
| AIUX-038–040 | Use **Arrange** to pin, move, resize, collapse and dismiss a panel. Restore it and save the layout. Withhold an expected field in a synthetic component test and inspect the fallback. | Panel sizes have three width choices. A pin keeps the component's priority when compatible data is available. The registry admits named native renderers. An unsupported chart falls back to exact tables, and a failed renderer offers the underlying engine fields. The normal probe exercises valid charts. Fault-injection coverage of every renderer remains open. |
| AIUX-041–044 | Switch among static, minimal, balanced, advanced and maximum adaptation. Disable dynamic components and check that tables and warnings remain. Change automatic layout, recommendation frequency, relevance and presentation. | [Profile policy](../../engine/getittaxed/workspace_settings.py) resolves requested and effective values. Static mode disables generation and suggestions. Maximum is the new factory choice. Styles include inline, card and compact suggestions. |
| AIUX-045–050 | Check the preferred component, layout and component locks, recommendation reasons and scope inheritance. With the required permissions, reject a learned favorite and undo the rejection. Reset the intelligence group. | [Profile tests](../../engine/tests/test_workspace_maximum.py) cover absence of permission, saved history, scope isolation, rejection, undo and reset. Company and workspace preferences do not restrict business rows. History, personalization and learning each require authorization. Navigation locking belongs to the desktop shell. |
| AIUX-051–054 | Compare automatic bars for groups and lines for dated records. Change the theme and select accessible or monochrome colors. Compare the legend, shapes and exact names of the estimate and both bounds. | [Plot drawing](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.Plot.cs) uses numbered points and distinct marks. Category positions and returned dates have equal spacing. Missing periods are not interpolated into the data. Test color distinction, screen readers and keyboard focus on installed targets. |
| AIUX-055–058 | In [chart controls](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.Chart.cs), choose bars, line or dots. Change axis, legend, labels, series, precision and units. Zoom, pan, filter and inspect a point. Compare history, verified groups, estimates and a hypothetical scenario. | Bars include zero. Precision uses half-even rounding for display. A currency caption does not change exchange rates. Actual conversion requires a valid business calculation. [Exact-number handling](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.Data.cs) keeps original strings and integer-scaled values separate from the bounded drawing coordinates. |
| AIUX-059–060 | Save the chart style and dashboard order, disable and restore dynamic generation, and check the same view and draft. Export and reimport a chart style. Inspect the original result before and after each display change. | The chart redraws as settings, filters, view or results change. The style file carries validated presentation options only. It excludes rows, paths, filters, layout and execution permissions. Save the dashboard separately. A fresh calculation gets a fresh viewport. No continuous external data feed is implied. |

**Reproducing the component checks.** Use the environment and `--workspace-only` command in section 12. Run `python -B -m unittest -v test_workspace_maximum` for the policy and preference checks. In `headless-bindings.json`, inspect `workspace.adaptive_analysis` and `workspace.adaptive_forecast`. The [component probe](../../desktop/GetItTaxed.Desktop/MainWindow.AdaptiveComponents.Integration.cs) uses ordinary controls with a private engine and disposable demonstration data.

- Check that the three-group analysis totals **2,676**. Its first displayed group, Item-2, totals **900**. Drilling into that group and submitting a follow-up must return **900** again with the same filter and successful verification.
- Check **1,200** forecast periods, the first estimate of **124** for **2022-01-01**, a separately labeled hypothetical scenario, accessible point names, zooming, panning and filtering. Inspect the exact first value independently of the indicator flags.
- Confirm that saving and restoring a style preserves the checked result and follow-up draft. The export round trip uses an in-memory stream. Native file dialogs, screen-reader announcements and installed upgrade behavior require additional exercises.

The chart and drill-through probe exercises deterministic operation. The three-mode profile checks establish which controls and defaults are available. They do not establish end-to-end rendering with every provider or native Windows and Linux accessibility behavior.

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
dotnet run --no-build -c Release --project desktop/GetItTaxed.CrossPlatform.Tests -- "$out/visual" --visual-only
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
