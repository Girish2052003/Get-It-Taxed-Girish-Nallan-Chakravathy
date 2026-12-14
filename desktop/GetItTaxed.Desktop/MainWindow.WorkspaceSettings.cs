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
    private bool wsDirty, savingWorkspace;
    private JsonObject WsConfigured => wsConfig["editing"] as JsonObject ?? wsConfig["configured"] as JsonObject ?? WsEffective;

    private async Task SwitchWorkspaceNamespaceAsync()
    {
        ClearAuditPreferences();
        if (!wsBuilt || !wsConfig.ContainsKey("effective")) return;
        ResetAdaptiveDrafts(); PreviewAdaptiveVisuals(null); wsScopeName.Text = "";
        wsInstruction.Text = ""; wsChangeReview.Text = ""; wsSelectedWorkspace = ""; wsConfig = new(); wsProfileScope = "mode"; wsSelectedCompany = "";
        wsLayer.SelectedIndex = 0; wsCompany.Text = ""; wsSearch.Text = "";
        foreach (var box in new[] { wsSource, wsPrompt, wsDimension, wsMetric, wsFilter, wsDateColumn, wsStart, wsEnd, wsPriorStart, wsPriorEnd })
            box.Text = "";
        ClearWorkspaceResults(); ClearAnalysisOptions();
        wsConversation.Children.Clear(); wsSettings.Children.Clear(); wsEditors.Clear(); wsReaders.Clear(); wsSearchIndex.Clear();
        wsDirty = false;
        wsStatus.Text = "Workspace changed. Select the data to use here.";
        RefreshWorkspaceAvailability();
        await LoadWorkspaceAsync();
    }

    private void BuildWorkspaceSettings()
    {
        var card = WsCard(workspacePanel);
        adaptiveSettingsHost = workspacePanel.Children.OfType<Element>().Last();
        wsPreferences.Header = "Settings and profiles";
        var body = new StackPanel();
        wsPreferences.Content = body; card.Children.Add(wsPreferences);
        WsLabel(body, "Choose a category or search for a setting. Changes leave active audits untouched.");
        WsField(body, "Search settings", wsSearch);
        wsSearch.TextChanged += (_, _) => FilterWorkspaceSettings();
        BuildProfileScope(OptionalSection(body, "Choose a profile"));
        BuildProfileTools(OptionalSection(body, "Customize your profile"));
        BuildTransactionReview(body);
        wsSaveButton = WsButton(WsRow(body), "Save changes", SaveWorkspaceAsync, true);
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
        body.Children.Add(wsSettings);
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
            if (wsDirty && !await WsConfirm("Discard unsaved profile changes and switch modes?")) return;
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
            if (await WsConfirm(message + (wsDirty ? " Unsaved profile edits will be discarded." : "")))
                await WriteWorkspaceAsync("workspace.reset", request);
            return;
        }
        await ReviewWorkspaceAsync("workspace.reset", request, message);
    }
    private Task SaveWorkspaceAsync()
    {
        var values = new JsonObject();
        foreach (var (key, read) in wsReaders)
        {
            var value = read();
            if (!JsonNode.DeepEquals(value, WsConfigured[key])) values[key] = value;
        }
        if (values.Count == 0) { wsStatus.Text = "No profile changes to save."; wsDirty = false; return Task.CompletedTask; }
        return WriteWorkspaceAsync("workspace.save", new() { ["values"] = values });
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
                (factory.Text("status") == "complete" ? "Application experience restored across all four reviewed settings stores." : "Factory restoration stopped before every store was confirmed. Review the remaining changes in Settings.") :
                response["shared_applied"] is JsonObject ? "Shared intelligence settings saved for all modes. Permissions remain unchanged." :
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
            wsDirty = false;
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
                    toggle.Checked += (_, _) => wsDirty = true; toggle.Unchecked += (_, _) => wsDirty = true;
#else
                    toggle.IsCheckedChanged += (_, _) => wsDirty = true;
#endif
                    editor = toggle; wsReaders[key] = () => JsonValue.Create(toggle.IsChecked is true);
                }
                else if (item["options"] is JsonArray options)
                {
                    var choice = new ComboBox { ItemsSource = options.Entries().Select(WsValue).ToArray(), SelectedItem = WsValue(value) };
                    choice.SelectionChanged += (_, _) => { if (!wsLoading) wsDirty = true; };
                    editor = choice;
                    wsReaders[key] = () => options.Entries().FirstOrDefault(option => WsValue(option) == choice.SelectedItem?.ToString())?.DeepClone()
                        ?? throw new UserInputException("Choose a value for " + label);
                }
                else
                {
                    var input = new TextBox { Text = value?.ToString() ?? "" };
                    input.TextChanged += (_, _) => { if (!wsLoading && WsText(input) != (value?.ToString() ?? "")) wsDirty = true; };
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
                WsField(row, item.Flag("global_only") ? label + " (global)" : label, editor, 255);
                var limits = item["min"] is null && item["max"] is null ? "" : $"   ·   Range {item["min"] ?? "…"} – {item["max"] ?? "…"}";
                var help = new StackPanel { MaxWidth = 390 };
                WsLabel(help, description);
                var info = OptionalSection(help, "Default and saved values");
                WsLabel(info, $"Default {WsValue(wsConfig["defaults"]?[key])}   ·   In use {WsValue(WsEffective[key])}{limits}");
                DescribeSetting(info, item, key);
                row.Children.Add(help);
                wsEditorLevels[wrap] = item.Text("level", "advanced");
                WsButton(row, "Reset", () => ResetWorkspaceAsync(new() { ["key"] = key }, $"Reset {label}?"));
                string keywords = $"{label} {key} {description} {category} {WsDetails(item["options"])}";
                if (wsSearchCatalog.TryGetValue(WsValue(item["category_id"]), out string? more)) keywords += " " + more;
                terms.Add(keywords); wsSearchIndex.Add((wrap, keywords)); items.Children.Add(wrap);
            }
            wsSearchIndex.Add((group, string.Join(" ", terms)));
        }
        var links = new (string Page, string Keywords)[]
        {
            ("Audit", "Audit execution, templates, source discovery, verification, report destination and ALIA permissions"),
            ("History", "Reports, audit history, corrections, evidence and accepted baselines"),
            ("Providers", "AI providers, credentials, API keys, endpoints, model discovery, reasoning and generation parameters"),
            ("Runtime", "Hardware, workers, performance, timeouts, role routing, token budgets, network and privacy"),
            ("Learning", "AICL algorithms, ML, storage, learning, ALIA, training, cache and libraries"),
            ("Updates", "Updates, signatures, maintenance and rollback"),
#if WINDOWS
            ("Providers", "Local models and offline runtimes"), ("Runtime", "Audit memory and retained knowledge"),
            ("Diagnostics", "Diagnostics and troubleshooting")
#else
            ("Local models", "Local models and offline runtimes"), ("Audit memory", "Audit memory and retained knowledge"),
            ("Updates", "Diagnostics and troubleshooting")
#endif
        };
        var destinations = OptionalSection(wsSettings, "Related pages", out var shortcuts);
        foreach (var (page, keywords) in links)
        {
            var row = WsRow(destinations);
            string name = page switch { "Audit" => "New audit", "History" => "Audit history", "Providers" => "AI providers", "Runtime" => "Settings", "Diagnostics" => "Help & diagnostics", _ => page };
            WsButton(row, "Open " + name, () => NavigateBehaviorPageAsync(page));
            WsLabel(row, keywords).MaxWidth = 465; wsSearchIndex.Add((row, keywords + " " + page));
        }
        wsSearchIndex.Add((shortcuts, string.Join(" ", links.Select(link => link.Page + " " + link.Keywords))));
        FilterWorkspaceSettings();
    }
    private void FilterWorkspaceSettings()
    {
        string[] words = SearchWords(WsText(wsSearch));
        foreach (var (row, search) in wsSearchIndex)
        {
            bool visible = ShowSetting(row, words, search);
            WsVisible(row, visible);
            if (row is Expander group) group.IsExpanded = words.Length > 0 && visible;
        }
    }

    private void ApplyWorkspaceAppearance() => ApplyAdaptiveVisuals();
}
