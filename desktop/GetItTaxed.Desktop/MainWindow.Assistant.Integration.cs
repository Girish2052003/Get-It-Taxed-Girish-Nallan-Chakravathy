using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task ExerciseAssistantSectionsAsync(EngineClient client)
    {
        var old = (SelectedAuditMode, wsView.SelectedIndex, WorkspaceMode, wsScopeName.Text, Company: wsCompany.Text,
            Layer: wsLayer.SelectedItem);
        var options = AssistantSections();
        var company = options.Single(pair => pair.Value.Path.FirstOrDefault() == wsTools &&
            pair.Key.EndsWith(" / Company and dates", StringComparison.Ordinal));
        var settings = options.First(pair => pair.Value.Settings && settingGroupRows.ContainsKey(pair.Value.Path.Last()) &&
            pair.Value.Path.Last().Visibility == Visibility.Visible);
        var section = company.Value.Path.Last();
        bool expanded = section.IsExpanded;
        try
        {
            await NavigateFromAssistantAsync(company.Key);
            BindingRequire(wsTools.IsExpanded && section.IsExpanded &&
                AssistantDesktopState().Text("current_section") == company.Key,
                "The registered data section failed to open with its parent.");
            await NavigateFromAssistantAsync(settings.Key);
            BindingRequire(currentPage == "Runtime" && settings.Value.Path.All(item => item.IsExpanded),
                "The live settings schema did not publish a usable category.");
            await NavigateFromAssistantAsync("Help / Start an audit");
            BindingRequire(currentPage == "Audit" && guideOpen && guideTopic?.Title == "Start an audit",
                "The assistant did not reach the native guide.");
            string audit = old.SelectedAuditMode == "hybrid" ? "deterministic" : "hybrid";
            await ApplyAssistantChangeAsync(client, new() { ["method"] = "desktop.select", ["audit_mode"] = audit }, null);
            BindingRequire(currentPage == "Audit" && AssistantDesktopState().Text("audit_mode") == audit,
                "An authorized audit mode did not reach the selector.");
            string mode = old.WorkspaceMode == "hybrid" ? "deterministic" : "hybrid";
            await ApplyAssistantChangeAsync(client, new() { ["method"] = "desktop.select", ["mode"] = mode,
                ["scope"] = "workspace", ["workspace_id"] = wsSelectedWorkspace }, null);
            var snapshot = AssistantDesktopState();
            BindingRequire(currentPage == "Workspace" && snapshot.Text("mode") == mode && snapshot.Text("scope") == "workspace" &&
                !snapshot.ToJsonString().Contains(wsSelectedWorkspace, StringComparison.Ordinal),
                "Workspace selection failed or published a private profile name.");
            var prompt = wsPrompt.Text;
            var manualResult = wsLast;
            await ApplyAssistantChangeAsync(client, new() { ["method"] = "workspace.run", ["result"] = new JsonObject
            {
                ["analytics"] = new JsonObject { ["total"] = "12.750", ["verified"] = true,
                    ["verification"] = new JsonObject { ["passed"] = true } },
                ["forecast"] = new JsonObject { ["status"] = "ok", ["warnings"] = new JsonArray("Synthetic uncertainty") }
            } }, null);
            await NavigateFromAssistantAsync(options.Single(pair => pair.Value.Path.LastOrDefault() == assistantResult).Key);
            var lines = LogicalDescendants(assistantResult).OfType<TextBlock>().Select(block => block.Text).ToArray();
            BindingRequire(assistantResult.IsExpanded && lines.Any(line => line.Contains("12.750")) &&
                lines.Contains("Synthetic uncertainty") && lines.Any(line => line.Contains("estimates only")) &&
                prompt == wsPrompt.Text && ReferenceEquals(manualResult, wsLast),
                "The assistant preview lost a warning, changed the precision or overwrote the desktop draft.");
        }
        finally
        {
            ClearAssistantResult();
            if (guideOpen) ResetGuide();
            auditModeButtons[old.SelectedAuditMode].IsChecked = true;
            section.IsExpanded = expanded;
            wsTools.IsExpanded = advancedPreferences.IsExpanded = false;
            wsView.SelectedIndex = old.SelectedIndex;
            wsScopeName.Text = old.Text;
            wsCompany.Text = old.Company;
            wsLayer.SelectedItem = old.Layer;
            await NavigateBehaviorPageAsync("Workspace");
        }
    }

    // Use real displayed WPF controls, with a recorded transport and shell. A
    // release probe must never modify the signed-in user's plugins or clipboard.
    private async Task ExerciseAssistantPairingAsync()
    {
        if (!installationProbe) throw new InvalidOperationException("This probe requires an isolated installation test.");
        const string home = @"C:\Users\Synthetic & Test";
        const string file = home + @"\.agents\plugins\marketplace.json";
        const string link = "codex://plugins/get-it-taxed?marketplacePath=C%3A%5CUsers%5CSynthetic%20%26%20Test%5C.agents%5Cplugins%5Cmarketplace.json";
        JsonObject Prepared() => new()
        {
            ["connected"] = true, ["full_control"] = true, ["share_results"] = true, ["autonomous"] = true,
            ["state"] = "prepared", ["marketplace"] = true, ["marketplace_path"] = file, ["install_url"] = link
        };
        var proposed = Prepared();
        BindingRequire(AssistantInstallLink(proposed, home) == link, "The setup link lost its escaped user path.");
        foreach (var invalid in new[] { link + "&other=1", link.Replace("codex:", "https:"), link.Replace("get-it-taxed", "other") })
        {
            proposed["install_url"] = invalid;
            BindingRequire(AssistantInstallLink(proposed, home) is null, "Accepted an unrelated plugin link.");
        }
        BindingRequire(AssistantInstallLink(Prepared(), @"C:\Users\Other") is null,
            "The installer accepted another Windows account's marketplace.");

        string tabLink = "https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site/#bridge=53211." + new string('A', 43);
        BindingRequire(IsChatSessionLink(tabLink), "A correctly formed browser handoff was rejected.");
        foreach (var invalid in new[] { tabLink.Replace("https:", "http:"), tabLink.Replace(".site/", ".site.example/"),
            tabLink.Replace(".site/", ".site@other/"), tabLink.Replace("#bridge", "?bridge"),
            tabLink.Replace("53211", "65536"), tabLink.Replace("53211", "80"), tabLink[..^1], tabLink + "\n" })
            BindingRequire(!IsChatSessionLink(invalid), "An unsafe browser handoff was accepted.");

        const string template = @"Z:\Synthetic\Moved.xlsx";
        const string source = @"Z:\Synthetic\Unavailable";
        const string output = @"Z:\Synthetic\Reports";
        const string warning = "The selected files are unavailable. Choose the exact files again.";
        var stale = AssistantPairingSelection(template, source, output, "", "", out var problem);
        BindingRequire(stale is not null && problem.Length == 0 &&
            AssistantPairingSelection(template, "", output, "", "", out var partial) is null && partial.Length > 0,
            "Pairing must not probe a drive or silently substitute an incomplete selection.");
        var state = new JsonObject { ["connected"] = true, ["state"] = "legacy", ["package"] = "legacy.zip" };
        int opened = 0, exported = 0, stopped = 0, tabs = 0;
        bool active = false, connected = false, browserFailure = false, statusFailure = false;
        string handoff = tabLink;
        bool includePaths = false;
        TaskCompletionSource<JsonObject>? delayed = null, delayedTab = null;
        Task<JsonObject> Send(string method, JsonObject parameters)
        {
            switch (method)
            {
                case "assistant.chat.start":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed") && state.Flag("autonomous"),
                        "A browser session requires an explicit local approval.");
                    if (delayedTab is not null) return delayedTab.Task;
                    active = true;
                    connected = false;
                    return Task.FromResult(new JsonObject { ["active"] = true, ["url"] = handoff });
                case "assistant.chat.status":
                case "assistant.chat.stop":
                    BindingRequire(parameters.Count == 0, "A session check or stop included extra fields.");
                    if (method == "assistant.chat.stop") active = connected = false;
                    else if (statusFailure) throw new InvalidOperationException("Simulated unavailable browser status");
                    return Task.FromResult(new JsonObject { ["active"] = active, ["connected"] = connected });
                case "assistant.status":
                case "assistant.export":
                    BindingRequire(parameters.Count == 0, "A read or ZIP export changed authorization.");
                    break;
                case "assistant.pair":
                    BindingRequire(parameters.Flag("confirmed") && parameters.Flag("full_control") &&
                        parameters.Flag("share_results") && parameters.Flag("first_row_headings") == includePaths &&
                        parameters.Text("template_path") == (includePaths ? template : "") &&
                        parameters.Text("source_path") == (includePaths ? source : "") &&
                        parameters.Text("output_dir") == (includePaths ? output : ""),
                        "One-click authorization requested the wrong access.");
                    if (delayed is not null) return delayed.Task;
                    state = Prepared();
                    if (includePaths) state["selection_warning"] = warning;
                    break;
                case "assistant.repair":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Repair requested new permissions.");
                    state = Prepared();
                    break;
                case "assistant.disconnect":
                case "assistant.stop":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Unconfirmed disconnection.");
                    active = connected = false;
                    if (method == "assistant.stop") stopped++;
                    state = new() { ["connected"] = false, ["state"] = "disconnected" };
                    break;
                default: throw new InvalidOperationException("Unexpected connection method.");
            }
            return Task.FromResult(state.DeepClone().AsObject());
        }
        var dialog = new AssistantDialog(this, stale, true, Send,
            status => { if (AssistantInstallLink(status, home) == link) opened++; return ""; },
            path => { if (path == "legacy.zip") exported++; return ""; },
            openTab: value =>
            {
                if (browserFailure) throw new InvalidOperationException(value);
                if (value == tabLink) tabs++;
            });
        var loaded = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        dialog.Loaded += (_, _) => loaded.TrySetResult();
        Task Click(Button button)
        {
            BindingRequire(button.IsEnabled && button.IsVisible, "Unavailable connection action " + button.Content);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            return dialog.Pending;
        }
        try
        {
            dialog.Show();
            await loaded.Task.WaitAsync(TimeSpan.FromSeconds(15));
            await dialog.Pending;
            await Click(dialog.Export);
            BindingRequire(exported == 1 && opened == 0 && !dialog.Setup.IsVisible && !dialog.ChatStart.IsVisible &&
                state.Text("state") == "legacy",
                "Exporting a legacy plugin expanded its access.");
            await Click(dialog.Revoke);
            BindingRequire(!state.Flag("connected"), "The disconnect button did not revoke access.");
            BindingRequire(dialog.WithoutFiles.IsVisible && dialog.WithoutFiles.IsEnabled,
                "The user cannot skip an unavailable selection.");
            dialog.WithoutFiles.IsChecked = true;
            await Click(dialog.Connect);
            BindingRequire(opened == 0 && tabs == 0 && dialog.LocalText.Contains("No verified plugin call") &&
                dialog.ChatText == "Chat session off", "Granting app access launched a client or implied a tool call.");
            await Click(dialog.ChatStart);
            BindingRequire(active && tabs == 1 && dialog.ChatText.StartsWith("Waiting") && !dialog.FeedbackText.Contains("#bridge") &&
                AutomationProperties.GetName(dialog.ChatStart) == "Reopen chat tab",
                "A browser launch implied a connection or exposed its credential.");
            connected = true;
            await Click(dialog.Refresh);
            BindingRequire(dialog.ChatText.StartsWith("Browser tab reached") && dialog.LocalText.Contains("No verified plugin call"),
                "Browser activity was mistaken for a local call.");
            await Click(dialog.ChatStart);
            BindingRequire(tabs == 2 && dialog.ChatText.StartsWith("Waiting"), "Reopening after sign-in kept stale status.");
            await Click(dialog.ChatStop);
            BindingRequire(!active && dialog.ChatText == "Chat session off" && state.Flag("connected"),
                "Stopping a session changed local permissions or left browser access open.");
            handoff = tabLink.Replace("https:", "http:");
            await Click(dialog.ChatStart);
            BindingRequire(!active && tabs == 2, "A failed handoff left browser access open.");
            handoff = tabLink;
            browserFailure = true;
            await Click(dialog.ChatStart);
            BindingRequire(!active && !dialog.FeedbackText.Contains("#bridge"), "A shell failure left a live or exposed session.");
            browserFailure = false;
            statusFailure = true;
            await Click(dialog.Refresh);
            BindingRequire(!dialog.ChatStart.IsEnabled && dialog.Setup.IsEnabled && dialog.Revoke.IsEnabled,
                "A browser status failure disabled local controls or left stale browser status.");
            statusFailure = false;
            state["state"] = "repair";
            state["marketplace"] = false;
            await Click(dialog.Refresh);
            BindingRequire(dialog.Export.IsVisible && !dialog.Setup.IsVisible && !dialog.Connect.IsVisible,
                "Broken marketplace recovery lost the ZIP fallback or offered an unsafe link.");
            await Click(dialog.Repair);
            await Click(dialog.Setup);
            state["state"] = "active";
            await Click(dialog.Refresh);
            BindingRequire(!dialog.LocalText.StartsWith("Recent"), "An empty timestamp implied client activity.");
            state["last_seen_utc"] = DateTimeOffset.UtcNow.AddSeconds(-1).ToString("O");
            await Click(dialog.Refresh);
            BindingRequire(opened == 1 && dialog.LocalText.StartsWith("Recent local plugin call verified") &&
                dialog.ChatText == "Chat session off",
                "A successful plugin call did not update the displayed status.");
            delayedTab = new(TaskCreationOptions.RunContinuationsAsynchronously);
            var pendingTab = Click(dialog.ChatStart);
            await Click(dialog.Stop);
            delayedTab.SetResult(new() { ["active"] = true, ["url"] = tabLink });
            await pendingTab;
            BindingRequire(tabs == 2 && !dialog.ChatStart.IsVisible, "A stale handoff reopened browser access after stop.");
            includePaths = true;
            dialog.WithoutFiles.IsChecked = false;
            await Click(dialog.Connect);
            BindingRequire(dialog.SelectionWarning == warning && opened == 1,
                "The assistant hid a file warning or blocked pairing with a stale selection.");
            await Click(dialog.Revoke);
            delayed = new(TaskCreationOptions.RunContinuationsAsynchronously);
            var pending = Click(dialog.Connect);
            await Click(dialog.Stop);
            delayed.SetResult(Prepared());
            await pending;
            BindingRequire(stopped == 2 && opened == 1 && dialog.StatusText == "No access granted",
                "A delayed pairing response reopened the plugin after emergency stop.");
        }
        finally { dialog.Close(); }
    }
}
