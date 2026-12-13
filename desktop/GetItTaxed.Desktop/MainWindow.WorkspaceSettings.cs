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
    private bool wsDirty;

    private async Task SwitchWorkspaceNamespaceAsync()
    {
        if (!wsBuilt || !wsConfig.ContainsKey("effective")) return;
        wsConfig = new(); wsProfileScope = "mode"; wsSelectedCompany = "";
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
        wsPreferences.Header = "Settings and profiles";
        var body = new StackPanel();
        wsPreferences.Content = body; card.Children.Add(wsPreferences);
        WsLabel(body, "The selected workspace mode has its own profile. The default mode is used for new sessions. Current runs keep their original settings.");
        WsField(body, "Search settings by name, category or purpose", wsSearch);
        wsSearch.TextChanged += (_, _) => FilterWorkspaceSettings();
        BuildProfileScope(body);
        var actions = WsRow(body);
        wsSaveButton = WsButton(actions, "Save changes", SaveWorkspaceAsync, true);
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
            await WriteWorkspaceAsync("workspace.save", new() { ["import_path"] = WsText(chosen) });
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
        if (await WsConfirm(message + (wsDirty ? " Unsaved profile edits will be discarded." : "")))
            await WriteWorkspaceAsync("workspace.reset", request);
    }
    private Task SaveWorkspaceAsync()
    {
        var values = new JsonObject();
        foreach (var (key, read) in wsReaders)
        {
            var value = read();
            if (!JsonNode.DeepEquals(value, WsEffective[key])) values[key] = value;
        }
        if (values.Count == 0) { wsStatus.Text = "No profile changes to save."; wsDirty = false; return Task.CompletedTask; }
        return WriteWorkspaceAsync("workspace.save", new() { ["values"] = values });
    }
    private async Task WriteWorkspaceAsync(string method, JsonObject request)
    {
        if (workspaceBusy || !ready || closing) return;
        var client = engine;
        SetWorkspaceBusy(true);
        try
        {
            request["mode"] = WorkspaceMode;
            var response = await RequestAsync(method, ScopedProfile(request));
            if (closing || !ReferenceEquals(client, engine)) return;
            AdoptWorkspaceProfile(wsModeIndex, response);
            wsStatus.Text = request.Flag("clear_history") ? "Conversation history cleared." :
                method == "workspace.save" ? "Profile saved. New work will use the displayed values." : "Overrides removed. The displayed values include any inherited settings.";
        }
        finally { SetWorkspaceBusy(false); }
    }

    private void AdoptWorkspaceProfile(int index, JsonObject response)
    {
        if (response["effective"] is not JsonObject || response["schema"] is not JsonArray)
            throw new UserInputException("The private engine did not provide the settings schema. Reconnect and try again.");
        wsLoading = true;
        try
        {
            ClearWorkspaceResults();
            wsConfig = response; wsModeIndex = index; wsMode.SelectedIndex = index;
            wsScopeNote.Text = "Active settings scope   " + wsProfileScope + "   " + wsSelectedCompany;
            wsModeHint.Text = AuditModes[index].Description;
            LoadWorkspaceOverrides(); RenderWorkspaceSettings();
            RenderWorkspaceHistory(response["history"] as JsonArray ?? new());
            ApplyWorkspaceAppearance();
            wsDirty = false;
        }
        finally { wsLoading = false; RefreshWorkspaceAvailability(); }
    }
    private void LoadWorkspaceOverrides()
    {
        wsFrequency.SelectedItem = WsEffective.Text("frequency", "monthly");
        wsHorizon.Text = WsEffective.NumberText("horizon", "6");
        wsConfidence.Text = WsEffective.NumberText("confidence_pct", "90");
        wsScenario.Text = WsEffective["scenario_pct"]?.ToString() ?? "";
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
        foreach (var section in wsConfig["schema"].Entries().OfType<JsonObject>().GroupBy(row => row.Text("category", "General")))
        {
            string category = section.Key;
            var heading = WsRow(wsSettings);
            WsLabel(heading, category, 17);
            WsButton(heading, "Reset category", () => ResetWorkspaceAsync(new() { ["category"] = category }, $"Restore {category} for this profile?"));
            var terms = new List<string> { category };
            foreach (var item in section)
            {
                string key = item.Text("key"), label = item.Text("label", JsonFields.Label(key)), description = item.Text("description");
                var wrap = new StackPanel();
                var row = WsRow(wrap);
                var value = WsEffective[key];
                Element editor;
                if (item.Text("type") == "bool")
                {
                    var toggle = new CheckBox { Content = "Enabled", IsChecked = WsEffective.Flag(key), Foreground = WsColor("#172E39") };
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
                WsLabel(help, $"Factory {WsValue(wsConfig["defaults"]?[key])}   ·   Effective {WsValue(value)}{limits}");
                row.Children.Add(help);
                WsButton(row, "Reset", () => ResetWorkspaceAsync(new() { ["key"] = key }, $"Reset {label}?"));
                string keywords = $"{label} {key} {description} {category} {WsDetails(item["options"])}";
                terms.Add(keywords); wsSearchIndex.Add((wrap, keywords)); wsSettings.Children.Add(wrap);
            }
            wsSearchIndex.Add((heading, string.Join(" ", terms)));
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
        foreach (var (page, keywords) in links)
        {
            var row = WsRow(wsSettings);
            WsButton(row, "Open " + page, () => NavigateBehaviorPageAsync(page));
            WsLabel(row, keywords).MaxWidth = 465; wsSearchIndex.Add((row, keywords + " " + page));
        }
        FilterWorkspaceSettings();
    }
    private void FilterWorkspaceSettings()
    {
        string[] words = WsText(wsSearch).Split(' ', StringSplitOptions.RemoveEmptyEntries);
        foreach (var (row, search) in wsSearchIndex)
            WsVisible(row, words.All(word => search.Contains(word, StringComparison.OrdinalIgnoreCase)));
    }

    private void ApplyWorkspaceAppearance()
    {
        bool dark = WsEffective.Text("theme") == "dark";
        int size = Math.Clamp(WsEffective.Number("font_size", 14), 10, 40);
        bool compact = WsEffective.Text("density") == "compact";
        void Apply(Element node)
        {
            switch (node)
            {
                case Border { Child: StackPanel child } border:
                    border.Background = WsColor(dark ? "#172C36" : "#FFFFFF");
                    border.Padding = new Thickness(compact ? 9 : 18);
                    Apply(child);
                    break;
                case Panel panel:
                    foreach (Element item in panel.Children.OfType<Element>()) Apply(item);
                    break;
                case Expander { Content: Element content } expander:
                    expander.Foreground = WsColor(dark && !ReferenceEquals(expander, wsHistory) ? "#F1FAFC" : "#172C36");
                    Apply(content);
                    break;
                case TextBlock block:
                    block.Foreground = WsColor(dark ? "#F3FBFF" : "#1C3845");
                    block.FontSize = block.Tag is int n && n > 0 ? Math.Max(n, size) : size;
                    break;
                case CheckBox toggle:
                    toggle.Foreground = WsColor(dark ? "#F3FBFF" : "#1C3845");
                    break;
                #if WINDOWS
                case Control control:
#else
                case Avalonia.Controls.Primitives.TemplatedControl control:
#endif
                    control.FontSize = size;
                    break;
            }
        }
        Apply(workspacePanel);
    }
}
