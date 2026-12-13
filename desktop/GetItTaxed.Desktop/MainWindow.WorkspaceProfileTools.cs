using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
#if WINDOWS
using System.Windows.Controls;
using Element = System.Windows.FrameworkElement;
#else
using Avalonia.Controls;
using Element = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly TextBox wsScopeName = new(), wsInstruction = new();
    private readonly ComboBox wsView = new(), wsCopyFrom = new();
    private readonly Dictionary<Element, string> wsEditorLevels = new();
    private readonly Dictionary<string, string> wsSearchCatalog = new();
    private readonly TextBlock wsFactoryNote = new();
    private Element? adaptiveSettingsHost;
    private string wsSelectedWorkspace = "";
    private Button wsRuntimeUndo = null!;
    private Button wsPreview = null!, wsRevertPreview = null!, wsInstructionReview = null!;

    private void BuildProfileTools(StackPanel body)
    {
        body.Children.Add(wsFactoryNote);
        var row = WsRow(body);
        wsView.ItemsSource = new[] { "Simple", "Advanced", "Expert" };
        wsView.SelectedIndex = 2;
        wsView.SelectionChanged += (_, _) => FilterWorkspaceSettings();
        WsField(row, "Detail level", wsView, 150);
        wsPreview = WsButton(row, "Preview appearance", () =>
        {
            var draft = WsEffective.DeepClone().AsObject();
            foreach (var (name, read) in wsReaders) draft[name] = read();
            PreviewAdaptiveVisuals(draft);
            wsStatus.Text = "Appearance preview only. Save the changes or end the preview.";
            return Task.CompletedTask;
        });
        wsRevertPreview = WsButton(row, "End preview", () =>
        {
            PreviewAdaptiveVisuals(null);
            wsStatus.Text = "Saved appearance restored. Your draft is unchanged.";
            return Task.CompletedTask;
        });
        WsField(body, "Describe a preference change · for example, use a blue accent and reduce motion", wsInstruction);
        wsInstructionReview = WsButton(WsRow(body), "Review proposed settings", () =>
        {
            if (WsText(wsInstruction).Length == 0) throw new UserInputException("Describe the settings to change.");
            return ReviewWorkspaceAsync("workspace.save", new() { ["instruction"] = WsText(wsInstruction) },
                "Apply the proposed settings?");
        });
        var layer = WsRow(body);
        wsCopyFrom.ItemsSource = AuditModes.Select(item => item.Id).ToArray();
        wsCopyFrom.SelectedIndex = 0;
        WsField(layer, "Copy settings from mode", wsCopyFrom, 190);
        WsButton(layer, "Review copy", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["copy_from_mode"] = wsCopyFrom.SelectedItem?.ToString() }, "Copy compatible settings into the active profile?"));
        WsButton(layer, "Use recommendations", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["preset"] = "recommended" }, "Apply the available recommendations?"));
        WsButton(layer, "Undo previous save", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["preset"] = "undo" }, "Restore the previous profile snapshot?"));
        var resets = WsRow(body);
        WsButton(resets, "Reset appearance", () => ResetWorkspaceAsync(new() { ["group"] = "appearance" }, "Restore appearance defaults?"));
        WsButton(resets, "Reset adaptation", () => ResetWorkspaceAsync(new() { ["group"] = "intelligence" }, "Restore adaptive settings?"));
        WsButton(resets, "Restore shared runtime limits", () => ResetWorkspaceAsync(new() { ["group"] = "runtime" },
            "Restore shared limits for every mode? Your profile overrides will remain in effect."));
        wsRuntimeUndo = WsButton(resets, "Undo last shared runtime reset", () => ResetWorkspaceAsync(new() { ["group"] = "runtime_undo" },
            "Restore the previous shared limits for every mode?"));
        wsRuntimeUndo.IsEnabled = false;
        WsButton(resets, "Maximum Experience", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["preset"] = "maximum" }, "Apply Maximum Experience within the current permissions?"));
    }

    private void BuildSettingsIndex()
    {
        wsRuntimeUndo.IsEnabled = wsConfig.Flag("runtime_undo_available");
        wsEditorLevels.Clear();
        wsSearchCatalog.Clear();
        var categories = wsConfig["categories"].Entries().ToArray();
        wsFactoryNote.Text = $"Maximum Experience   ·   Factory version {WsValue(wsConfig["factory_version"])}   ·   {categories.Length} settings categories";
        var list = new StackPanel();
        var picker = new Expander { Header = "Browse all settings categories", Content = list };
        wsSettings.Children.Add(picker);
        foreach (var item in categories)
        {
            string label = item.Text("label"), description = item.Text("description");
            string destination = item.Text("destination", "Workspace");
#if WINDOWS
            destination = destination switch { "Local models" => "Providers", "Audit memory" => "Runtime", _ => destination };
#else
            if (destination == "Diagnostics") destination = "Updates";
#endif
            if (item["id"] is not null) wsSearchCatalog[WsValue(item["id"])] = label + " " + description;
            var row = WsRow(list);
            WsButton(row, label, async () =>
            {
                if (destination == "Workspace" || item["keys"].Entries().Any())
                {
                    wsView.SelectedIndex = 2; wsSearch.Text = label; picker.IsExpanded = false;
                    wsSearch.Focus(); wsSearch.BringIntoView();
                }
                else await NavigateBehaviorPageAsync(destination);
            });
            if (destination != "Workspace" && item["keys"].Entries().Any())
                WsButton(row, "Open " + destination, () => NavigateBehaviorPageAsync(destination));
            WsLabel(row, description + "   ·   " + destination).MaxWidth = 470;
            if (item["controls"].Entries().Any())
            {
                var details = new StackPanel();
                foreach (var control in item["controls"].Entries())
                    WsLabel(details, $"{control.Text("label")}   ·   Factory {WsValue(control["default"])}   ·   Current {WsValue(control["effective"])}");
                row.Children.Add(new Expander { Header = "Shared settings", Content = details });
            }
            wsSearchIndex.Add((row, label + " " + description + " " + destination));
        }
    }

    private void DescribeSetting(StackPanel help, JsonObject item, string key)
    {
        var saved = wsConfig["saved"]?[key];
        var inherited = wsConfig["inherited"]?[key];
        var why = wsConfig["reasons"].Text(key);
        string info = $"Saved {WsValue(saved)}   ·   Inherited {WsValue(inherited)}   ·   {wsConfig["origins"].Text(key, "Factory")}";
        if (item.Text("unit") is { Length: > 0 } unit) info += "   ·   " + unit;
        if (item["depends_on"].Entries().Any()) info += "   ·   Requires " + WsDetails(item["depends_on"]);
        if (item["modes"].Entries().Any()) info += "   ·   " + WsDetails(item["modes"]);
        if (wsConfig["recommended"]?[key] is JsonNode recommendation)
            info += Environment.NewLine + $"Recommended {WsValue(recommendation)}   " + wsConfig["recommendation_reasons"].Text(key);
        if (why.Length > 0) info += Environment.NewLine + why;
        WsLabel(help, info);
    }

    private static string[] SearchWords(string phrase) => Regex.Matches(phrase.ToLowerInvariant(), @"[\p{L}\p{Nd}]+")
        .Select(hit => hit.Value).Where(x => x is not ("my" or "the" or "how" or "do" or "i" or "can" or "change" or "please" or "where" or "find" or "settings" or "set" or "to" or "for" or "is" or "a" or "and"))
        .Select(x => x switch { "bigger" or "larger" => "size", "colours" or "colour" => "color",
            "fonts" => "font", "colourscheme" => "theme", "periods" => "period", _ => x }).ToArray();

    private bool ShowSetting(Element row, string[] words, string search)
    {
        if (words.Length > 0)
            return words.All(word => search.Contains(word, StringComparison.OrdinalIgnoreCase));
        if (!wsEditorLevels.TryGetValue(row, out string? level)) return true;
        int tier = level switch { "simple" => 0, "advanced" => 1, _ => 2 };
        return tier <= wsView.SelectedIndex;
    }

    private void RefreshSavedAssumptions(JsonObject previous)
    {
        bool Changed(string key) => !JsonNode.DeepEquals(previous[key], WsEffective[key]);
        if (Changed("frequency")) wsFrequency.SelectedItem = WsEffective.Text("frequency", "auto");
        if (Changed("horizon")) wsHorizon.Text = WsEffective.NumberText("horizon", "0");
        if (Changed("confidence_pct")) wsConfidence.Text = WsEffective.NumberText("confidence_pct", "90");
        if (Changed("scenario_pct")) wsScenario.Text = WsValue(WsEffective["scenario_pct"]);
        if (CalendarKeys.Any(Changed)) ResetCalendarControls();
    }

    private Task SaveAdaptivePreferencesAsync(JsonObject changes, string preset = "")
    {
        if (preset.Length == 0 && !wsDirty)
            return WriteWorkspaceAsync("workspace.save", new() { ["values"] = changes });
        var request = preset.Length == 0 ? new JsonObject { ["values"] = changes } : changes;
        if (preset.Length > 0) request["preset"] = preset;
        return ReviewWorkspaceAsync("workspace.save", request, "Apply this change to your active profile?");
    }

    private static bool SharedReset(string method, JsonObject request) =>
        method == "workspace.reset" && request.Text("group") is "runtime" or "runtime_undo";

    private async Task ReviewWorkspaceAsync(string method, JsonObject request, string title)
    {
        if (workspaceBusy || !ready || closing)
            throw new UserInputException("Wait for the current operation to end before changing the profile.");
        if (SharedReset(method, request)) CheckSharedRuntimeIdle();
        var client = engine;
        wsReviewApply = null;
        request["mode"] = WorkspaceMode;
        var proposed = ScopedProfile(request.DeepClone().AsObject());
        proposed["preview"] = true;
        SetWorkspaceBusy(true);
        bool approved = false;
        try
        {
            var response = await RequestAsync(method, proposed);
            if (closing || !ReferenceEquals(client, engine)) return;
            if (response["preview"] is not JsonObject review || review.Text("token").Length == 0)
                throw new UserInputException("The private engine could not validate the proposed changes.");
            var changes = review["changes"].Entries().Select(change =>
                JsonFields.Label(change.Text("key")) + "   " + WsValue(change["before"]) + " → " + WsValue(change["after"])).ToArray();
            string warning = wsDirty ? "Unsaved profile edits will be discarded." : "";
            string overview = string.Join(Environment.NewLine, changes.Take(12));
            if (changes.Length > 12) overview += Environment.NewLine + $"Plus {changes.Length - 12} more settings. See full review in Settings.";
            wsChangeReview.Text = string.Join(Environment.NewLine, changes) + Environment.NewLine + WsDetails(review["consequences"]);
            wsChangeSummary.IsExpanded = true;
            request["confirmation"] = review.Text("token");
            if (changes.Length > 12)
            {
                wsReviewApply = (method, request.DeepClone().AsObject());
                wsPreferences.IsExpanded = true; wsChangeSummary.BringIntoView();
                wsStatus.Text = "Review all changes before applying. Nothing has been saved.";
                return;
            }
            approved = await WsConfirm(string.Join(Environment.NewLine, new[] { title, warning, overview, WsDetails(review["consequences"]) }
                .Where(x => x.Length > 0)));
        }
        finally { SetWorkspaceBusy(false); }
        if (approved && !closing && ReferenceEquals(client, engine))
            await WriteWorkspaceAsync(method, request);
    }
    private (string method, JsonObject parameters)? wsReviewApply;
    private void BuildTransactionReview(StackPanel host)
    {
        var summary = new StackPanel();
        summary.Children.Add(wsChangeReview);
        var buttons = WsRow(summary);
        WsButton(buttons, "Apply reviewed batch", async () =>
        {
            if (wsReviewApply is not { } batch) throw new UserInputException("Review a new batch first.");
            if (!await WsConfirm("Apply all these changes? Unsaved profile edits will be discarded.")) return;
            wsReviewApply = null;
            await WriteWorkspaceAsync(batch.method, batch.parameters);
        });
        WsButton(buttons, "Dismiss review", () =>
        {
            wsReviewApply = null; wsChangeSummary.IsExpanded = false; wsChangeReview.Text = "";
            return Task.CompletedTask;
        });
        wsChangeSummary.Content = summary; host.Children.Add(wsChangeSummary);
    }
    private readonly TextBox wsChangeReview = new() { IsReadOnly = true, AcceptsReturn = true, MaxHeight = 245 };
    private readonly Expander wsChangeSummary = new() { Header = "Latest settings change review" };
}
