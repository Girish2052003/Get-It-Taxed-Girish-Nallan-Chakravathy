using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Element = System.Windows.FrameworkElement;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Element = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Dictionary<string, Func<JsonNode?>> wsReaders = new();
    private readonly Dictionary<string, Element> wsEditors = new();
    private readonly List<(Element Row, string Search)> wsSearchIndex = new();
    private Button wsSaveButton = null!;
    private bool savingWorkspace;
#if WINDOWS
    private Button advancedProfileSave = null!;
    private bool profileEdited;
    private bool wsProfileDirty
    {
        get => profileEdited;
        set
        {
            profileEdited = value;
            if (wsSaveButton != null) WsVisible(wsSaveButton, value);
            if (advancedProfileSave != null) WsVisible(advancedProfileSave, value);
        }
    }
#else
    private bool wsProfileDirty;
#endif
    private bool wsDirty => wsProfileDirty || HasSharedDrafts();
    private JsonObject WsConfigured => wsConfig["editing"] as JsonObject ?? wsConfig["configured"] as JsonObject ?? WsEffective;

    private async Task SwitchWorkspaceNamespaceAsync()
    {
#if WINDOWS
        ClearAssistantResult();
#endif
        ClearAuditPreferences();
        if (!wsBuilt || !wsConfig.ContainsKey("effective")) return;
        ResetAdaptiveDrafts(); PreviewAdaptiveVisuals(null); wsScopeName.Text = "";
        wsInstruction.Text = ""; wsChangeReview.Text = ""; wsSelectedWorkspace = ""; wsConfig = new(); wsProfileScope = "mode"; wsSelectedCompany = "";
        wsLayer.SelectedIndex = 0; wsCompany.Text = ""; wsSearch.Text = "";
        foreach (var box in new[] { wsSource, wsPrompt, wsDimension, wsMetric, wsFilter, wsDateColumn, wsStart, wsEnd, wsPriorStart, wsPriorEnd })
            box.Text = "";
        ClearWorkspaceResults(); ClearAnalysisOptions();
        wsConversation.Children.Clear(); wsSettings.Children.Clear(); wsEditors.Clear(); wsReaders.Clear(); wsSearchIndex.Clear();
        ClearAppearanceEditors();
        wsSharedDrafts.Clear();
        probeSharedInput = null;
        wsProfileDirty = false;
        wsStatus.Text = "Workspace changed. Select the data to use here.";
        RefreshWorkspaceAvailability();
        await LoadWorkspaceAsync();
    }

#if WINDOWS
    private Expander advancedPreferences = null!, fineAppearance = null!;
    private string fineAppearanceTerms = "";
    private readonly Dictionary<Expander, FrameworkElement[]> settingGroupRows = new();
#endif
    private void BuildWorkspaceSettings()
    {
        var card = WsCard(workspacePanel);
        adaptiveSettingsHost = workspacePanel.Children.OfType<Element>().Last();
        wsPreferences.Header = "Settings and profiles";
        var body = new StackPanel();
        wsPreferences.Content = body; card.Children.Add(wsPreferences);
#if WINDOWS
        var expert = OptionalSection(RuntimePage, "Advanced settings · All preferences", out advancedPreferences);
        WsField(expert, "Find a setting", wsSearch);
        var profileActions = WsRow(expert);
        advancedProfileSave = WsButton(profileActions, "Save profile changes", async () =>
        {
            await SaveWorkspaceAsync();
            if (!wsProfileDirty && currentPage == "Runtime") ShowNotice(wsStatus.Text);
        }, true);
        WsButton(profileActions, "Themes, fonts and pace", async () =>
        {
            await NavigateBehaviorPageAsync("Workspace");
            OpenWorkspacePreferences();
            var words = SearchWords(WsText(wsSearch));
            if (words.Length > 0 && words.All(term => fineAppearanceTerms.Contains(term, StringComparison.OrdinalIgnoreCase)))
            {
                fineAppearance.IsExpanded = true;
                fineAppearance.BringIntoView();
            }
        });
#else
        WsField(body, "Search settings", wsSearch);
        wsSearch.TextChanged += (_, _) => FilterWorkspaceSettings();
#endif
        var appearance = OptionalSection(body, "Appearance", out wsAppearance);
#if WINDOWS
        BuildQuickAppearance(appearance);
        appearance = OptionalSection(appearance, "Fine-tune colors, size and effects", out fineAppearance);
#endif
        appearance.Children.Add(wsThemeStrip);
        appearance.Children.Add(wsAccentStrip);
        appearance.Children.Add(wsLookFields);
        appearance.Children.Add(wsSurfaceFields);
        var appearanceActions = WsRow(appearance);
        wsLookInfo = OptionalSection(appearance, "Saved colors and sizes");
        wsSaveButton = WsButton(WsRow(body), "Save changes", SaveWorkspaceAsync, true);
        BuildProfileScope(OptionalSection(body, "Choose a profile"));
#if WINDOWS
        wsProfileDirty = false;
        BuildProfileTools(OptionalSection(body, "Customize your profile"), appearanceActions, expert);
#else
        BuildProfileTools(OptionalSection(body, "Customize your profile"), appearanceActions);
#endif
        BuildTransactionReview(body);
#if WINDOWS
        WsVisible(wsChangeSummary, false);
#endif
        var actions = WsRow(OptionalSection(body, "Back up, import or reset"));
        WsButton(actions, "Reset profile", () => ResetWorkspaceAsync(new(), "Remove this profile’s overrides for the active scope?"));
        WsButton(actions, "Reset all profiles", () => ResetWorkspaceAsync(new() { ["all_modes"] = true },
            "Restore factory values for all workspace profiles? Audit reports, provider credentials and learned knowledge are kept."));
        WsButton(actions, "Clear tracked forecasts", () => ResetWorkspaceAsync(new() { ["clear_forecasts"] = true },
            "Delete tracked forecasts for the current user, mode and company scope?"));
        WsButton(actions, "Back up profile", async () =>
        {
            var path = await WsPath("Workspace-profiles.json", "json");
            if (path is null) return;
            if (File.Exists(path)) throw new UserInputException("Choose a new backup file.");
            await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = WorkspaceMode, ["export_path"] = path }));
            wsStatus.Text = "Saved profile backed up to " + path;
        });
        WsButton(actions, "Import profile", async () =>
        {
            var chosen = new TextBox(); await WsBrowse(chosen);
            if (WsText(chosen).Length == 0 || !await WsConfirm("Replace saved workspace settings and discard unsaved profile changes with this backup?")) return;
            await ReviewWorkspaceAsync("workspace.save", new() { ["import_path"] = WsText(chosen) }, "Review profile import");
        });
#if WINDOWS
        expert.Children.Add(wsSettings);
        WsButton(WsRow(body), "All preferences", async () =>
        {
            await NavigateBehaviorPageAsync("Runtime");
            advancedPreferences.IsExpanded = true;
            wsSearch.BringIntoView();
            wsSearch.Focus();
        });
#else
        body.Children.Add(wsSettings);
#endif
    }

    private async Task LoadWorkspaceAsync()
    {
        var client = engine;
        var response = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = "deterministic" }));
        if (closing || !ReferenceEquals(client, engine)) return;
        int selected = Array.FindIndex(AuditModes, m => m.Id == response["effective"].Text("default_mode", "deterministic"));
        if (selected < 0) selected = 0;
        if (selected != 0)
            response = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = AuditModes[selected].Id }));
        if (closing || !ReferenceEquals(client, engine)) return;
        bool firstLoad = !wsConfig.ContainsKey("effective");
        AdoptWorkspaceProfile(selected, response);
        if (firstLoad && !RunIsBusy(activeRun)) auditModeButtons[WorkspaceMode].IsChecked = true;
    }

    private async Task ChangeWorkspaceModeAsync(int next)
    {
        if (workspaceBusy) return;
        SetWorkspaceBusy(true);
        var client = engine;
        try
        {
            if (wsDirty && !await WsConfirm("Discard unsaved settings and switch modes?")) return;
            var response = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = AuditModes[next].Id }));
            if (closing || !ReferenceEquals(client, engine)) return;
            AdoptWorkspaceProfile(next, response);
            wsStatus.Text = "Mode changed. Review the selected assumptions before continuing.";
        }
        finally
        {
            wsLoading = true; wsMode.SelectedIndex = wsModeIndex; wsLoading = false;
            SetWorkspaceBusy(false);
        }
    }

    private async Task ResetWorkspaceAsync(JsonObject request, string message)
    {
        if (request.Flag("clear_history") || request.Flag("clear_forecasts"))
        {
            if (await WsConfirm(message + (wsDirty ? " Unsaved settings will be discarded." : "")))
                await WriteWorkspaceAsync("workspace.reset", request);
            return;
        }
        await ReviewWorkspaceAsync("workspace.reset", request, message);
    }
    private async Task SaveWorkspaceAsync()
    {
        var values = new JsonObject();
        foreach (var (key, read) in wsReaders)
        {
            var value = read();
            if (!JsonNode.DeepEquals(value, WsConfigured[key])) values[key] = value;
        }
        if (values.Count == 0)
        {
            wsProfileDirty = false;
            wsStatus.Text = HasSharedDrafts() ? "Choose Review shared tuning to save your shared changes." : "No profile changes to save.";
            return;
        }
        if (HasSharedDrafts() && !await WsConfirm("Save the profile and discard unsaved shared settings? Cancel to keep editing.")) return;
        await WriteWorkspaceAsync("workspace.save", new() { ["values"] = values });
    }
    private async Task WriteWorkspaceAsync(string method, JsonObject request)
    {
        if (SharedReset(method, request))
        {
            CheckSharedRuntimeIdle();
            await WithSettingsWriteAsync(() => WriteWorkspaceCoreAsync(method, request));
        }
        else await WriteWorkspaceCoreAsync(method, request);
    }
    private async Task WriteWorkspaceCoreAsync(string method, JsonObject request)
    {
        bool concurrent = wsRunning && method == "workspace.save" && request["values"] is JsonObject;
        if (savingWorkspace || (workspaceBusy && !concurrent) || !ready || closing)
            throw new UserInputException("Finish the current operation before changing these settings.");
        var client = engine;
        savingWorkspace = true;
        if (concurrent) RefreshWorkspaceAvailability();
        else SetWorkspaceBusy(true);
        try
        {
            request["mode"] = WorkspaceMode;
            var response = await RequestAsync(method, ScopedProfile(request));
            if (closing || !ReferenceEquals(client, engine)) return;
            if (SharedReset(method, request))
            {
                await RefreshSharedRuntimeAsync();
                if (closing || !ReferenceEquals(client, engine)) return;
            }
            if ((method == "workspace.reset" && (!SharedReset(method, request) || request.Text("group") == "maximum_application")) || request.ContainsKey("import_path")) ResetAdaptiveDrafts();
            AdoptWorkspaceProfile(wsModeIndex, response, preserveSession: true);
            wsStatus.Text = response["factory_reset"] is JsonObject factory ?
                (factory.Text("status") == "complete" ? "All four groups of settings were reset." : "The reset stopped early. Open Settings to check what is left.") :
                response["shared_applied"] is JsonObject ? "Learning settings saved for all modes. Your permissions stayed the same." :
                SharedReset(method, request) ? "Shared runtime limits updated. Profile overrides remain in effect." :
                request.Flag("clear_history") ? "Conversation history cleared." :
                method == "workspace.save" ? "Profile saved. New work will use the displayed values." : "Overrides removed. The displayed values include any inherited settings.";
        }
        finally
        {
            savingWorkspace = false;
            if (concurrent) RefreshWorkspaceAvailability();
            else SetWorkspaceBusy(false);
        }
    }

    private void AdoptWorkspaceProfile(int index, JsonObject response, bool preserveSession = false)
    {
        if (response["effective"] is not JsonObject || response["schema"] is not JsonArray)
            throw new UserInputException("The private engine did not provide the settings schema. Reconnect and try again.");
        wsLoading = true;
        try
        {
            var before = WsEffective;
            if (!preserveSession) ClearWorkspaceResults();
            visualPreview = null; wsReviewApply = null; wsChangeReview.Text = ""; wsChangeSummary.IsExpanded = false;
#if WINDOWS
            WsVisible(wsChangeSummary, false);
#endif
            wsConfig = response; wsModeIndex = index; wsMode.SelectedIndex = index;
            wsScopeNote.Text = "Active settings scope   " + wsProfileScope + "   " + wsSelectedCompany + "   " + wsSelectedWorkspace;
            wsModeHint.Text = AuditModes[index].Description;
            if (!preserveSession) LoadWorkspaceOverrides();
            else RefreshSavedAssumptions(before);
            RenderWorkspaceSettings();
            if (preserveSession && wsLast.Count > 0 && AdaptiveResultsChanged(before))
            {
                ClearAdaptiveComponents(); wsResults.Children.Clear(); wsSuggestions.Children.Clear();
                RenderWorkspaceResults(wsLast, wsLast.Text("action")); ShowPeriodEvidence(wsLast);
            }
            RenderWorkspaceHistory(response["history"] as JsonArray ?? new());
            ApplyWorkspaceAppearance();
            wsProfileDirty = false;
#if WINDOWS
            PublishAssistantView();
#endif
        }
        finally { wsLoading = false; RefreshWorkspaceAvailability(); }
    }
    private void LoadWorkspaceOverrides()
    {
        wsFrequency.SelectedItem = WsEffective.Text("frequency", "auto");
        wsHorizon.Text = WsEffective.NumberText("horizon", "0");
        wsConfidence.Text = WsEffective.NumberText("confidence_pct", "90");
        wsScenario.Text = WsEffective["scenario_pct"]?.ToString() ?? "";
        ResetCalendarControls();
    }
    private void RenderWorkspaceHistory(JsonArray items)
    {
        wsConversation.Children.Clear();
        var panel = WsCard(wsConversation);
        WsLabel(panel, WsEffective.Flag("remember_history")
            ? "Saved locally. Choose a previous question to edit it before sending again."
            : "Saving new conversation history is off. You can enable it in settings.");
        foreach (var item in items.Entries().Reverse())
        {
            string prompt = item.Text("prompt");
            if (prompt.Length > 0) WsButton(WsRow(panel), "Use question", () => { wsPrompt.Text = prompt; wsPrompt.Focus(); wsPrompt.BringIntoView(); return Task.CompletedTask; });
            WsLabel(panel, prompt, 15); WsLabel(panel, item.Text("message"));
        }
        WsButton(WsRow(panel), "Clear conversation history", () =>
            ResetWorkspaceAsync(new() { ["clear_history"] = true }, "Delete saved workspace conversations?"));
    }

    private void RenderWorkspaceSettings()
    {
        wsSettings.Children.Clear(); wsReaders.Clear(); wsEditors.Clear(); wsSearchIndex.Clear();
        ClearAppearanceEditors();
#if WINDOWS
        settingGroupRows.Clear();
#endif
        var lookTerms = new List<string>();
        BuildSettingsIndex();
        RenderSharedTuning();
        foreach (var section in wsConfig["schema"].Entries().OfType<JsonObject>().GroupBy(row => row.Text("category", "General")))
        {
            string category = section.Key;
            var items = OptionalSection(wsSettings, category, out var group);
            var heading = WsRow(items);
            WsButton(heading, "Reset category", () => ResetWorkspaceAsync(new() { ["category"] = category }, $"Restore {category} for this profile?"));
            var terms = new List<string> { category };
            foreach (var item in section)
            {
                string key = item.Text("key"), label = item.Text("label", JsonFields.Label(key)), description = item.Text("description");
                var wrap = new StackPanel();
                if (key == "dashboard_layout")
                {
                    WsLabel(wrap, "Dashboard layout   ·   Arrange, pin or reset the cards on a results dashboard.");
                    terms.Add("dashboard layout visualization");
                    wsSearchIndex.Add((wrap, "dashboard layout visualization " + category));
                    items.Children.Add(wrap);
                    continue;
                }
                var row = WsRow(wrap);
                var value = WsConfigured[key];
                Element editor;
                if (item.Text("type") == "bool")
                {
                    var toggle = new CheckBox { Content = "Enabled", IsChecked = WsConfigured.Flag(key), Foreground = WsColor("#172E39") };
#if WINDOWS
                    toggle.Checked += (_, _) => wsProfileDirty = true; toggle.Unchecked += (_, _) => wsProfileDirty = true;
#else
                    toggle.IsCheckedChanged += (_, _) => wsProfileDirty = true;
#endif
                    editor = toggle; wsReaders[key] = () => JsonValue.Create(toggle.IsChecked is true);
                }
                else if (item["options"] is JsonArray options)
                {
                    var choice = new ComboBox { ItemsSource = options.Entries().Select(WsValue).ToArray(), SelectedItem = WsValue(value) };
                    choice.SelectionChanged += (_, _) => { if (!wsLoading) wsProfileDirty = true; };
                    editor = choice;
                    wsReaders[key] = () => options.Entries().FirstOrDefault(option => WsValue(option) == choice.SelectedItem?.ToString())?.DeepClone()
                        ?? throw new UserInputException("Choose a value for " + label);
                }
                else
                {
                    var input = new TextBox { Text = value?.ToString() ?? "" };
                    input.TextChanged += (_, _) => { if (!wsLoading && WsText(input) != (value?.ToString() ?? "")) wsProfileDirty = true; };
                    editor = input;
                    wsReaders[key] = () =>
                    {
                        if (item.Text("type") == "number")
                        {
                            if (WsText(input) == value?.ToString()) return value.DeepClone();
                            if (!decimal.TryParse(WsText(input), NumberStyles.AllowDecimalPoint | NumberStyles.AllowLeadingSign,
                                    CultureInfo.InvariantCulture, out decimal amount))
                                throw new UserInputException("Use a decimal number with a dot for " + label);
                            return JsonValue.Create(amount);
                        }
                        if (item.Text("type") != "int") return JsonValue.Create(WsText(input));
                        if (!long.TryParse(WsText(input), NumberStyles.Integer, CultureInfo.InvariantCulture, out long number))
                            throw new UserInputException("Use a whole number for " + label);
                        return JsonValue.Create(number);
                    };
                }
                wsEditors[key] = editor;
                if (wsProfileScope == "global" && key.EndsWith("_profile", StringComparison.Ordinal))
                    editor.IsEnabled = false;
                string keywords = $"{label} {key} {description} {category} {WsDetails(item["options"])}";
                if (wsSearchCatalog.TryGetValue(WsValue(item["category_id"]), out string? more)) keywords += " " + more;
                if (AddAppearanceEditor(item, key, label, editor, ref keywords))
                {
                    lookTerms.Add(keywords);
                    continue;
                }
                if (!AddAppearanceSlider(row, item, key, label, editor))
                    WsField(row, item.Flag("global_only") ? label + " (global)" : label, editor, 255);
                else keywords += " slider";
                var limits = item["min"] is null && item["max"] is null ? "" : $"   ·   Range {item["min"] ?? "…"} – {item["max"] ?? "…"}";
                var help = new StackPanel { MaxWidth = 390 };
                WsLabel(help, description);
#if WINDOWS
                var info = OptionalSection(help, "Values and reset");
#else
                var info = OptionalSection(help, "Default and saved values");
#endif
                WsLabel(info, $"Default {WsValue(wsConfig["defaults"]?[key])}   ·   In use {WsValue(WsEffective[key])}{limits}");
                DescribeSetting(info, item, key);
                row.Children.Add(help);
                wsEditorLevels[wrap] = key is "light_hour" or "dark_hour" ? "simple" : item.Text("level", "advanced");
#if WINDOWS
                WsButton(WsRow(info), "Reset " + label.ToLowerInvariant(), () => ResetWorkspaceAsync(new() { ["key"] = key }, $"Reset {label}?"));
#else
                WsButton(row, "Reset", () => ResetWorkspaceAsync(new() { ["key"] = key }, $"Reset {label}?"));
#endif
                terms.Add(keywords); wsSearchIndex.Add((wrap, keywords)); items.Children.Add(wrap);
            }
            wsSearchIndex.Add((group, string.Join(" ", terms)));
#if WINDOWS
            settingGroupRows[group] = items.Children.OfType<FrameworkElement>().Where(child => child != heading).ToArray();
#endif
        }
#if WINDOWS
        fineAppearanceTerms = string.Join(" ", lookTerms);
        RefreshQuickAppearance();
#else
        wsSearchIndex.Add((wsAppearance, string.Join(" ", lookTerms)));
#endif
        var links = new (string Page, string Hint, string Keywords)[]
        {
            ("Audit", "Choose a template, source folder and where to save reports.", "execution discovery verification ALIA permissions"),
            ("History", "Find past reports, check evidence or correct a result.", "corrections accepted baselines"),
#if WINDOWS
            ("Connections", "Manage access from ChatGPT and Codex.", "plugin assistant disconnect pause tray startup MCP"),
#endif
            ("Providers", "Add an AI service, enter an API key or test a connection.", "providers credentials endpoints model discovery reasoning generation parameters"),
            ("Local models", "Install a model on this computer or use it offline.", "runtime Ollama GGUF ML packs libraries"),
            ("Runtime", "Change internet access, work limits and display options.", "hardware workers performance timeouts roles routing token budgets network privacy"),
            ("Audit memory", "Review past examples and decide which methods to keep.", "retained knowledge backup mapping"),
            ("Learning", "Choose what the app may learn from your activity.", "AICL algorithms ML storage ALIA training cache libraries privacy"),
            ("Updates", "Check for updates or go back to an earlier version.", "signatures maintenance rollback"),
            ("Diagnostics", "Save a file to help solve a problem.", "support troubleshooting")
        };
        var destinations = OptionalSection(wsSettings, "Related pages", out var shortcuts);
        var linkTerms = new List<string>();
        foreach (var (page, hint, keywords) in links)
        {
            var row = WsRow(destinations);
            string caption = PageCaption(page);
            WsButton(row, "Open " + caption, () => NavigateBehaviorPageAsync(page));
            WsLabel(row, hint).MaxWidth = 465;
            string terms = $"{page} {caption} {hint} {keywords}";
            linkTerms.Add(terms);
            wsSearchIndex.Add((row, terms));
        }
        wsSearchIndex.Add((shortcuts, string.Join(" ", linkTerms)));
        FilterWorkspaceSettings();
    }
    private void FilterWorkspaceSettings()
    {
        string[] words = SearchWords(WsText(wsSearch));
        foreach (var (row, search) in wsSearchIndex)
        {
            bool visible = ShowSetting(row, words, search);
            WsVisible(row, visible);
            if (row is Expander group) group.IsExpanded = visible && (words.Length > 0 || group == wsAppearance);
        }
#if WINDOWS
        // Do not display empty headings containing only a category reset action.
        foreach (var (group, rows) in settingGroupRows)
            if (!rows.Any(row => row.Visibility == Visibility.Visible)) WsVisible(group, false);
#endif
    }

    private void ApplyWorkspaceAppearance() => ApplyAdaptiveVisuals();
}
