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

    private void BuildProfileTools(StackPanel body, WrapPanel appearanceActions, StackPanel? details = null)
    {
        (details ?? body).Children.Add(wsFactoryNote);
        var row = WsRow(details ?? body);
        wsView.ItemsSource = new[] { "Simple", "Advanced", "Expert" };
        wsView.SelectedIndex = 0;
        wsView.SelectionChanged += (_, _) => FilterWorkspaceSettings();
        WsField(row, "Detail level", wsView, 150);
        wsPreview = WsButton(appearanceActions, "Preview appearance", () =>
        {
            var draft = WsEffective.DeepClone().AsObject();
#if WINDOWS
            // Match the profile's appearance group. An incomplete audit limit
            // or forecast input must not block a visual preview.
            foreach (var item in wsConfig["schema"].Entries())
                if (item.Number("category_id") is >= 2 and <= 10 && wsReaders.TryGetValue(item.Text("key"), out var read))
                    draft[item.Text("key")] = read();
#else
            foreach (var (name, read) in wsReaders) draft[name] = read();
#endif
            PreviewAdaptiveVisuals(draft);
            wsStatus.Text = "Appearance preview only. Save the changes or end the preview.";
            return Task.CompletedTask;
        });
        wsRevertPreview = WsButton(appearanceActions, "End preview", () =>
        {
            PreviewAdaptiveVisuals(null);
            wsStatus.Text = "Saved appearance restored. Your draft is unchanged.";
            return Task.CompletedTask;
        });
        WsField(body, "What would you like to change? Try “Use blue and reduce motion”", wsInstruction);
        wsInstructionReview = WsButton(WsRow(body), "Review proposed settings", () =>
        {
            if (WsText(wsInstruction).Length == 0) throw new UserInputException("Describe the settings to change.");
            return ReviewWorkspaceAsync("workspace.save", new() { ["instruction"] = WsText(wsInstruction) },
                "Apply the proposed settings?");
        });
        var layer = WsRow(body);
        wsCopyFrom.ItemsSource = WorkspaceModeNames;
        wsCopyFrom.SelectedIndex = 0;
        WsField(layer, "Copy settings from mode", wsCopyFrom, 190);
        WsButton(layer, "Review copy", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["copy_from_mode"] = wsCopyFrom.SelectedIndex >= 0 ? AuditModes[wsCopyFrom.SelectedIndex].Id : null }, "Copy compatible settings into the active profile?"));
        WsButton(layer, "Use recommendations", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["preset"] = "recommended" }, "Apply the available recommendations?"));
        WsButton(layer, "Undo previous save", () => ReviewWorkspaceAsync("workspace.save",
            new() { ["preset"] = "undo" }, "Restore the previous profile snapshot?"));
#if WINDOWS
        var resets = WsRow(OptionalSection(body, "Reset shared limits, adaptation or app settings"));
#else
        var resets = WsRow(body);
#endif
        WsButton(appearanceActions, "Reset appearance", () => ResetWorkspaceAsync(new() { ["group"] = "appearance" }, "Restore appearance defaults?"));
        WsButton(resets, "Reset adaptation", () => ResetWorkspaceAsync(new() { ["group"] = "intelligence" }, "Restore adaptive settings?"));
        WsButton(resets, "Reset app settings", () => ResetWorkspaceAsync(new() { ["group"] = "maximum_application" },
            "Reset all workspace profiles, shared limits and learning settings? Review all four steps first. This keeps your saved audits and permissions."));
        WsButton(resets, "Restore shared runtime limits", () => ResetWorkspaceAsync(new() { ["group"] = "runtime" },
            "Restore shared limits for every mode? Your profile overrides will remain in effect."));
        wsRuntimeUndo = WsButton(resets, "Undo shared limit reset", () => ResetWorkspaceAsync(new() { ["group"] = "runtime_undo" },
            "Restore the previous shared limits for every mode?"));
        wsRuntimeUndo.IsEnabled = false;
        WsButton(resets, "Forget learned views in this workspace", async () =>
        {
            if (!await WsConfirm("Clear the learned view choices for this mode and workspace? Your saved settings, reports and other learning stay unchanged.")) return;
            var request = new JsonObject { ["mode"] = WorkspaceMode };
            if (wsSelectedCompany.Length > 0) request["company"] = wsSelectedCompany;
            if (wsSelectedWorkspace.Length > 0) request["workspace_id"] = wsSelectedWorkspace;
            await RequestAsync("workspace.ui.forget", request);
            wsStatus.Text = "Learned view choices cleared for this workspace. Saved preferences are unchanged.";
        });
#if WINDOWS
        WsButton(layer, "Maximum Experience", () => ReviewWorkspaceAsync("workspace.save",
#else
        WsButton(resets, "Maximum Experience", () => ReviewWorkspaceAsync("workspace.save",
#endif
            new() { ["preset"] = "maximum" }, "Apply Maximum Experience within the current permissions?"));
    }

    private void BuildSettingsIndex()
    {
        wsRuntimeUndo.IsEnabled = wsConfig.Flag("runtime_undo_available");
        wsEditorLevels.Clear();
        wsSearchCatalog.Clear();
        var categories = wsConfig["categories"].Entries().ToArray();
        wsFactoryNote.Text = "Search by name to find a setting, including advanced options.";
        if (wsConfig["factory_reset_progress"].Text("status") is "running" or "incomplete")
            wsFactoryNote.Text += " A reset stopped early. Choose Reset app settings to review what is left.";
        var list = new StackPanel();
        var picker = new Expander { Header = "Browse all settings categories", Content = list };
        wsSettings.Children.Add(picker);
        foreach (var item in categories)
        {
            string label = item.Text("label"), description = item.Text("description");
            string destination = item.Text("destination", "Workspace");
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
                WsButton(row, "Open " + PageCaption(destination), () => NavigateBehaviorPageAsync(destination));
            WsLabel(row, description + "   ·   " + PageCaption(destination)).MaxWidth = 470;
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

    // Read the current controls before a profile reload. This also catches unfinished
    // numeric edits and the method list, which has no text-change event.
    private readonly Dictionary<string, List<Func<bool>>> wsSharedDrafts = new();
    private TextBox? probeSharedInput;
    private bool HasSharedDrafts(string? except = null) =>
        wsSharedDrafts.Any(section => section.Key != except && section.Value.Any(changed => changed()));

    // These controls are delegated to the owning stores, not saved as workspace
    // overrides. The existing reviewed-change dialog handles exact confirmation.
    private void RenderSharedTuning()
    {
        wsSharedDrafts.Clear();
        probeSharedInput = null;
        foreach (var section in wsConfig["shared_configuration"].Entries())
        {
            string subsystem = section.Text("id"), label = section.Text("label");
            if (subsystem is not ("aicl" or "alia")) continue;
            var body = OptionalSection(wsSettings, label, out var group);
            WsLabel(body, "These shared settings apply to all modes. Review and apply here, separately from profile changes. Permissions and installed assets stay unchanged.");
            wsEditorLevels[group] = "expert";
            var terms = new List<string> { label, subsystem, "learning intelligence resources settings" };
            if (!section.Flag("available"))
            {
                WsLabel(body, section.Text("reason"));
                wsSearchIndex.Add((group, string.Join(" ", terms)));
                continue;
            }
            var readers = new Dictionary<string, Func<JsonNode?>>();
            var initial = new JsonObject();
            var edits = wsSharedDrafts[subsystem] = new List<Func<bool>>();
            foreach (var item in section["fields"].Entries())
            {
                string key = item.Text("key"), title = item.Text("label"), kind = item.Text("type");
                var wrap = new StackPanel();
                var row = WsRow(wrap);
                initial[key] = item["current"]?.DeepClone();
                Element editor;
                if (kind == "algorithm_exclusions")
                {
                    editor = BuildAlgorithmExclusions(item, out var read);
                    readers[key] = read;
                    edits.Add(() => !JsonNode.DeepEquals(read(), initial[key]));
                }
                else if (kind == "choice")
                {
                    var choices = item["options"].Entries().Select(WsValue).ToArray();
                    var choice = new ComboBox { ItemsSource = choices, SelectedItem = WsValue(item["current"]) };
                    edits.Add(() => choice.SelectedItem?.ToString() != WsValue(initial[key]));
                    editor = choice;
                    readers[key] = () => JsonValue.Create(choice.SelectedItem?.ToString()
                        ?? throw new UserInputException("Choose a value for " + title));
                }
                else if (kind == "bool")
                {
                    var toggle = new CheckBox { Content = "Enabled", IsChecked = item.Flag("current") };
                    edits.Add(() => toggle.IsChecked != item.Flag("current"));
                    editor = toggle; readers[key] = () => JsonValue.Create(toggle.IsChecked is true);
                }
                else
                {
                    var input = new TextBox { Text = WsValue(item["current"]) };
                    if (IntelligenceProbe) probeSharedInput ??= input;
                    edits.Add(() => WsText(input) != WsValue(initial[key]));
                    editor = input;
                    readers[key] = () =>
                    {
                        if (kind == "int" && long.TryParse(WsText(input), System.Globalization.NumberStyles.Integer,
                                System.Globalization.CultureInfo.InvariantCulture, out long whole))
                            return JsonValue.Create(whole);
                        if (kind == "number" && decimal.TryParse(WsText(input), System.Globalization.NumberStyles.AllowDecimalPoint |
                                System.Globalization.NumberStyles.AllowLeadingSign, System.Globalization.CultureInfo.InvariantCulture, out decimal amount))
                            return JsonValue.Create(amount);
                        throw new UserInputException("Use a valid number for " + title);
                    };
                }
                WsField(row, title, editor, 255);
                var help = new StackPanel { MaxWidth = 390 };
                WsLabel(help, item.Text("description"));
                WsLabel(help, $"Factory {WsValue(item["factory"])} · Current {WsValue(item["current"])} {item.Text("unit")}");
                if (item["min"] is not null) WsLabel(help, $"Range {item["min"]} – {item["max"]}");
                row.Children.Add(help);
                body.Children.Add(wrap);
                string words = $"{label} {key} {title} {item.Text("description")} {item.Text("unit")}";
                terms.Add(words); wsSearchIndex.Add((wrap, words));
            }
            var controls = WsRow(body);
            WsButton(controls, "Review shared tuning", () =>
            {
                var values = new JsonObject();
                foreach (var (key, read) in readers)
                {
                    JsonNode? value = read();
                    if (!JsonNode.DeepEquals(value, initial[key])) values[key] = value;
                }
                if (values.Count == 0) { wsStatus.Text = "No shared tuning changes to review."; return Task.CompletedTask; }
                return ReviewWorkspaceAsync("workspace.save", new() { ["shared_settings"] = new JsonObject
                    { ["subsystem"] = subsystem, ["values"] = values } }, "Apply these shared intelligence settings?");
            });
            WsButton(controls, "Restore shared defaults", () => ReviewWorkspaceAsync("workspace.reset",
                new() { ["group"] = subsystem == "aicl" ? "aicl_tuning" : "alia_resources" },
                "Restore this subsystem's tuning defaults without changing permissions?"));
            var permissions = OptionalSection(body, "Permissions (managed separately)");
            foreach (var item in section["permissions"].Entries())
                WsLabel(permissions, $"{JsonFields.Label(item.Text("key"))}: {WsValue(item["current"])}");
            WsButton(WsRow(permissions), "Open Learning", () => NavigateBehaviorPageAsync("Learning"));
            wsSearchIndex.Add((group, string.Join(" ", terms)));
            wsSearchIndex.Add((controls, string.Join(" ", terms)));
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
        method == "workspace.reset" && request.Text("group") is "runtime" or "runtime_undo" or "maximum_application";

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
            string warning = HasSharedDrafts(request["shared_settings"].Text("subsystem"))
                ? "Other unsaved settings, including shared changes, will be discarded."
                : wsProfileDirty ? "Unsaved profile edits will be discarded." : "";
            string overview = string.Join(Environment.NewLine, changes.Take(12));
            if (changes.Length > 12) overview += Environment.NewLine + $"Plus {changes.Length - 12} more settings. See full review in Settings.";
            wsChangeReview.Text = string.Join(Environment.NewLine, changes) + Environment.NewLine + WsDetails(review["consequences"]);
#if WINDOWS
            WsVisible(wsChangeSummary, changes.Length > 12);
#endif
            wsChangeSummary.IsExpanded = true;
            request["confirmation"] = review.Text("token");
            if (changes.Length > 12)
            {
                wsReviewApply = (method, request.DeepClone().AsObject());
#if WINDOWS
                if (currentPage != "Workspace") await NavigateBehaviorPageAsync("Workspace");
#endif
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
            if (!await WsConfirm("Apply all reviewed changes? Other unsaved settings will be discarded.")) return;
            wsReviewApply = null;
            await WriteWorkspaceAsync(batch.method, batch.parameters);
        });
        WsButton(buttons, "Dismiss review", () =>
        {
            wsReviewApply = null; wsChangeSummary.IsExpanded = false; wsChangeReview.Text = "";
#if WINDOWS
            WsVisible(wsChangeSummary, false);
#endif
            return Task.CompletedTask;
        });
        wsChangeSummary.Content = summary; host.Children.Add(wsChangeSummary);
    }
    private readonly TextBox wsChangeReview = new() { IsReadOnly = true, AcceptsReturn = true, MaxHeight = 245 };
    private readonly Expander wsChangeSummary = new() { Header = "Latest settings change review" };
}
