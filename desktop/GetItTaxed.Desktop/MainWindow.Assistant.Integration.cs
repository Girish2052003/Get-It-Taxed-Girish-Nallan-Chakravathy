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

    private sealed class ProbeChatHost : IChatAccountHost
    {
        public FrameworkElement View { get; } = new Border { Height = 50 };
        public int Connections, Forgets;
        public bool Valid = true;
        public bool AutoReconnect { get; set; }
        public bool NeedsAttention { get; private set; }
        public bool IsOnline { get; private set; }
        public string Status => NeedsAttention ? "Sign in" : "";
        public event Action? Changed;
        public Task ConnectAsync(string handoffUrl, bool remember, bool autoReconnect, string grantId = "")
        {
            Connections++;
            Valid &= IsChatSessionLink(handoffUrl) && remember && grantId == new string('a', 32);
            AutoReconnect = autoReconnect;
            NeedsAttention = true;
            Changed?.Invoke();
            return Task.CompletedTask;
        }
        public void Online() { IsOnline = true; NeedsAttention = false; Changed?.Invoke(); }
        public void Stop(bool forget = false)
        {
            if (forget) Forgets++;
            IsOnline = NeedsAttention = false;
            Changed?.Invoke();
        }
        public void Dispose() => Stop();
    }

    // Use real displayed WPF controls, with a recorded transport and shell. A
    // release probe must never modify the signed-in user's plugins or clipboard.
    private async Task ExerciseAssistantPairingAsync()
    {
        if (!installationProbe) throw new InvalidOperationException("This probe requires an isolated installation test.");
        await ChatAccountHost.ExerciseIsolatedTransportAsync();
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
        const string personal = "https://get-it-taxed-chat-2.synthetic123.chatgpt.site";
        string personalLink = tabLink.Replace(DefaultChatSite, personal);
        BindingRequire(IsChatSessionLink(personalLink, personal) && !IsChatSessionLink(personalLink) &&
            !IsChatSessionLink(tabLink, personal) && !IsChatSite(personal + "/") && !IsChatSite(personal + ".example") &&
            !IsChatSite(personal.Replace("synthetic123", "test.example")) && !IsChatSite(personal + ":443"),
            "The handoff failed to bind the approved Site exactly.");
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
        int reads = 0, repairs = 0, grants = 0, sitePrompts = 0;
        bool confirmPersonal = false, repairFails = false;
        string savedOrigin = DefaultChatSite;
        string browserContact = "", browserCall = "";
        string Now(int seconds = 1) => DateTimeOffset.UtcNow.AddSeconds(-seconds).ToString("O");
        bool active = false, connected = false, browserFailure = false, statusFailure = false;
        bool remembered = false, paused = false, autoConnect = true, expired = false;
        int resumes = 0, restores = 0, saves = 0;
        JsonObject lifetime = new() { ["value"] = "0", ["unit"] = "years" };
        JsonObject idle = new() { ["value"] = "0", ["unit"] = "minutes" };
        string handoff = tabLink;
        JsonObject Session() => new()
        {
            ["active"] = active, ["connected"] = connected, ["remembered"] = remembered,
            ["paused"] = paused, ["auto_reconnect"] = autoConnect, ["expired"] = expired,
            ["lifetime"] = lifetime.DeepClone(), ["idle"] = idle.DeepClone(),
            ["last_contact_utc"] = browserContact, ["tool_success_recent"] = browserCall.Length > 0,
            ["last_verified_utc"] = browserCall, ["site_origin"] = savedOrigin
        };
        JsonObject Handoff()
        {
            var result = new JsonObject { ["active"] = true, ["url"] = handoff };
            if (remembered) result["grant_id"] = new string('a', 32);
            return result;
        }
        bool includePaths = false;
        TaskCompletionSource<JsonObject>? delayed = null, delayedTab = null;
        TaskCompletionSource? automaticRefresh = null;
        Task<JsonObject> Send(string method, JsonObject parameters)
        {
            switch (method)
            {
                case "assistant.chat.start":
                    string origin = parameters.Text("site_origin", DefaultChatSite);
                    BindingRequire((origin == DefaultChatSite && parameters.Count == 2 ||
                        origin == personal && confirmPersonal && parameters.Count == 3) &&
                        parameters.Flag("confirmed") && state.Flag("autonomous"),
                        "A browser session requires an explicit local approval.");
                    if (delayedTab is not null) return delayedTab.Task;
                    remembered = parameters.Flag("remember");
                    expired = paused = false;
                    savedOrigin = origin;
                    browserContact = browserCall = "";
                    active = true;
                    connected = false;
                    return Task.FromResult(Handoff());
                case "assistant.chat.configure":
                    BindingRequire(parameters.Count == 4 && parameters.Flag("confirmed"), "Preferences must be locally confirmed.");
                    saves++;
                    lifetime = parameters["lifetime"]!.DeepClone().AsObject();
                    idle = parameters["idle"]!.DeepClone().AsObject();
                    autoConnect = parameters.Flag("auto_reconnect");
                    return Task.FromResult(Session());
                case "assistant.chat.resume":
                case "assistant.chat.restore":
                    BindingRequire(parameters.Count == 0 && remembered && !expired, "No approval to restore.");
                    if (method == "assistant.chat.resume") resumes++;
                    else restores++;
                    active = true;
                    connected = paused = false;
                    browserCall = browserContact = "";
                    return Task.FromResult(Handoff());
                case "assistant.chat.pause":
                    BindingRequire(parameters.Count == 0, "Pause changed approval.");
                    paused = true;
                    active = connected = false;
                    return Task.FromResult(Session());
                case "assistant.chat.status":
                case "assistant.chat.stop":
                    BindingRequire(parameters.Count == 0, "A session check or stop included extra fields.");
                    if (method == "assistant.chat.stop") remembered = active = paused = connected = false;
                    else if (statusFailure) throw new InvalidOperationException("Simulated unavailable browser status");
                    return Task.FromResult(Session());
                case "assistant.status":
                case "assistant.export":
                    BindingRequire(parameters.Count == 0, "A read or ZIP export changed authorization.");
                    if (method == "assistant.status")
                    {
                        reads++;
                        automaticRefresh?.TrySetResult();
                    }
                    break;
                case "assistant.pair":
                    grants++;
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
                    repairs++;
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Repair requested new permissions.");
                    if (!repairFails) state = Prepared();
                    break;
                case "assistant.disconnect":
                case "assistant.stop":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Unconfirmed disconnection.");
                    remembered = active = paused = connected = false;
                    if (method == "assistant.stop") stopped++;
                    state = new() { ["connected"] = false, ["state"] = "disconnected" };
                    break;
                default: throw new InvalidOperationException("Unexpected connection method.");
            }
            return Task.FromResult(state.DeepClone().AsObject());
        }
        var embedded = new ProbeChatHost();
        var previousPage = currentPage;
        var previousSummary = AssistantSummary.Text;
        var dialog = new ConnectionsView(this, stale, true, Send,
            status => { if (AssistantInstallLink(status, home) == link) opened++; return ""; },
            path => { if (path == "legacy.zip") exported++; return ""; },
            openTab: value =>
            {
                if (browserFailure) throw new InvalidOperationException(value);
                if (value == tabLink || value == personalLink) tabs++;
            }, confirmSite: origin => { sitePrompts++; return confirmPersonal && origin == personal; }, embedded: embedded);
        var loaded = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        dialog.Loaded += (_, _) => loaded.TrySetResult();
        async Task Click(Button button)
        {
            dialog.UpdateLayout();
            BindingRequire(button.IsEnabled && button.IsVisible, "Unavailable connection action " + button.Content);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await dialog.Pending;
            dialog.UpdateLayout();
        }
        try
        {
            BindingRequire(PresentationSource.FromVisual(connections) is not null,
                "The background connection requires a presentation source before the first visit.");
            ConnectionsHost.Children.Clear();
            ConnectionsHost.Children.Add(dialog);
            await OpenConnectionsAsync();
            await loaded.Task.WaitAsync(TimeSpan.FromSeconds(15));
            await dialog.CheckAsync();
            BindingRequire(currentPage == "Connections" && dialog.IsVisible && Window.GetWindow(dialog) == this &&
                PageBack.IsEnabled && MatchingPages().Contains("Connections"), "Connections must use the existing page and Back control.");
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
            BindingRequire(opened == 0 && tabs == 0 && dialog.LocalText.Contains("No verified tool call") &&
                dialog.ChatText == "Chat session off", "Granting app access launched a client or implied a tool call.");
            await Click(dialog.ChangeFiles);
            BindingRequire(dialog.WithoutFiles.IsChecked == true && dialog.CancelFiles.IsVisible &&
                AutomationProperties.GetName(dialog.Connect) == "Save audit access", "A revoked path was reselected.");
            dialog.WithoutFiles.IsChecked = false;
            dialog.TemplateField.Text = template;
            await Click(dialog.Connect);
            BindingRequire(grants == 1 && dialog.FeedbackText.Contains("source folder") && dialog.Source.IsVisible,
                "The editor submitted a partial selection or hid the missing field.");
            await Click(dialog.CancelFiles);
            BindingRequire(grants == 1 && !dialog.Connect.IsVisible, "Cancel changed the current grant.");
            await Click(dialog.ChangeFiles);
            dialog.WithoutFiles.IsChecked = false;
            dialog.TemplateField.Text = template;
            dialog.Source.Text = source;
            dialog.Output.Text = output;
            dialog.ColumnHeadings.IsChecked = includePaths = true;
            await Click(dialog.Connect);
            BindingRequire(grants == 2 && dialog.SelectionWarning == warning && dialog.ChangeFiles.IsVisible,
                "Saving changed paths lost the unavailable-file warning.");
            includePaths = false;
            await Click(dialog.ChangeFiles);
            await Click(dialog.Connect);
            BindingRequire(grants == 3 && dialog.FeedbackText.Contains("without audit files"),
                "Saving without files failed to replace the grant.");
            BindingRequire(!dialog.Browser.IsExpanded && !dialog.Account.IsExpanded && !dialog.Preferences.IsExpanded &&
                dialog.LinkChat.IsVisible && !dialog.ChatStart.IsVisible && dialog.UseTray.IsVisible && dialog.UseTray.IsChecked == true, "Advanced setup obscured the normal connection path.");
            await Click(dialog.LinkChat);
            BindingRequire(active && remembered && embedded.Valid && embedded.Connections == 1 && embedded.View.IsVisible &&
                !dialog.ChatStart.IsEnabled && tabs == 0 && !dialog.FeedbackText.Contains("#bridge"),
                "One-time setup used an external browser, leaked the handoff or hid sign-in.");
            embedded.Online();
            connected = true;
            browserContact = Now();
            await Click(dialog.Refresh);
            BindingRequire(!embedded.View.IsVisible && dialog.ChatText.StartsWith("Connected") &&
                dialog.ChatText.Contains("No verified") && AssistantSummary.Text.Contains("ChatGPT · Connected"),
                "Account status must reflect live contact and still require an actual tool call.");
            browserCall = Now();
            await Click(dialog.Refresh);
            BindingRequire(dialog.ChatText.Contains("Tool call verified") && !dialog.LocalText.Contains("Tool call verified"),
                "An embedded tool call was mistaken for a local call.");
            BindingRequire(GoBack() && currentPage == previousPage && embedded.IsOnline, "Back stopped the account.");
            await OpenConnectionsAsync();
            await Click(dialog.Refresh);
            BindingRequire(embedded.IsOnline && embedded.Connections == 1 && restores == 0 && resumes == 0,
                "Refreshing or changing pages restarted the account.");

            dialog.Preferences.IsExpanded = true;
            BindingRequire(dialog.Lifetime.Enabled.IsChecked == true && dialog.Idle.Enabled.IsChecked == false,
                "Initial preferences imposed a deadline.");
            dialog.Lifetime.Enabled.IsChecked = false;
            dialog.Lifetime.Value.Text = "1000000";
            dialog.Lifetime.Unit.SelectedItem = "years";
            dialog.Idle.Enabled.IsChecked = true;
            dialog.Idle.Value.Text = "2";
            dialog.Idle.Unit.SelectedItem = "days";
            await Click(dialog.Refresh);
            await Click(dialog.SaveLimits);
            BindingRequire(saves == 1 && lifetime.Text("value") == "1000000" && lifetime.Text("unit") == "years" &&
                idle.Text("value") == "2" && idle.Text("unit") == "days" && embedded.IsOnline,
                "Refresh discarded the exact duration or saving preferences disconnected the account.");
            dialog.Lifetime.Value.Text = "-1";
            await Click(dialog.SaveLimits);
            BindingRequire(saves == 1 && dialog.FeedbackText.Contains("positive whole"), "An invalid duration reached the engine.");
            dialog.Lifetime.Value.Text = new string('9', 90);
            dialog.Lifetime.Unit.SelectedItem = "minutes";
            dialog.Idle.Unit.SelectedItem = "hours";
            await Click(dialog.SaveLimits);
            BindingRequire(saves == 2 && lifetime.Text("value") == new string('9', 90) && idle.Text("unit") == "hours",
                "Duration was truncated or overflowed.");
            dialog.Lifetime.Value.Text = "1";
            dialog.Lifetime.Enabled.IsChecked = true;
            dialog.Idle.Enabled.IsChecked = false;
            dialog.AutoReconnect.IsChecked = false;
            await Click(dialog.SaveLimits);
            BindingRequire(saves == 3 && !embedded.AutoReconnect && lifetime.Text("value") == "0" && idle.Text("value") == "0",
                "Clearing limits or disabling automatic reconnect failed.");
            dialog.Offline();
            active = connected = false;
            await dialog.CheckAsync();
            BindingRequire(restores == 0 && !active, "Startup ignored disabled reconnection.");
            await Click(dialog.LinkChat);
            BindingRequire(resumes == 1 && embedded.Connections == 2, "Manual reconnect failed.");
            dialog.AutoReconnect.IsChecked = true;
            dialog.Lifetime.Unit.SelectedItem = "years";
            await Click(dialog.SaveLimits);
            await Click(dialog.Pause);
            dialog.Offline();
            await dialog.CheckAsync();
            BindingRequire(paused && !active && restores == 0 && dialog.ChatText.Contains("Paused"),
                "Pause did not survive engine restart.");
            await Click(dialog.LinkChat);
            BindingRequire(resumes == 2 && active && !paused, "Resume required another grant.");
            dialog.Offline();
            active = connected = false;
            await dialog.CheckAsync();
            await Click(dialog.Refresh);
            BindingRequire(restores == 1 && active && embedded.AutoReconnect && embedded.Connections == 4,
                "Saved approval did not restore exactly once after restart.");
            expired = true;
            active = remembered = false;
            await Click(dialog.Refresh);
            BindingRequire(!embedded.View.IsVisible && dialog.ChatText.Contains("limit") && restores == 1,
                "Expiry kept the embedded connection alive or silently renewed it.");
            await Click(dialog.LinkChat);
            int forgotten = embedded.Forgets;
            await Click(dialog.ChatStop);
            BindingRequire(!active && !remembered && embedded.Forgets > forgotten && state.Flag("connected"),
                "Forgetting ChatGPT failed or revoked local access.");
            dialog.Preferences.IsExpanded = false;
            dialog.Browser.IsExpanded = true;
            await Click(dialog.ChatStart);
            BindingRequire(active && tabs == 1 && dialog.ChatText.StartsWith("Waiting") && !dialog.FeedbackText.Contains("#bridge") &&
                AutomationProperties.GetName(dialog.ChatStart) == "Reopen chat tab",
                "A browser launch implied a connection or exposed its credential.");
            connected = true;
            browserContact = Now();
            await Click(dialog.Refresh);
            BindingRequire(dialog.ChatText.StartsWith("Browser connected") && dialog.ChatText.Contains("No verified tool call") &&
                dialog.LocalText.Contains("No verified tool call"),
                "Browser activity was mistaken for a local call.");
            browserCall = Now();
            await Click(dialog.Refresh);
            BindingRequire(dialog.ChatText.Contains("Tool call verified") && !dialog.LocalText.Contains("Tool call verified"),
                "A successful browser tool was not distinguished from local calls.");
            browserContact = browserCall = Now(180);
            await Click(dialog.Refresh);
            BindingRequire(dialog.ChatText.StartsWith("Offline") && !dialog.ChatText.Contains("Tool call verified") &&
                AutomationProperties.GetName(dialog.ChatStart) == "Reconnect ChatGPT", "Stale contact still looked live.");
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
            dialog.Account.IsExpanded = true;
            dialog.SiteOrigin.Text = personal;
            await Click(dialog.Refresh);
            BindingRequire(dialog.SiteOrigin.Text == personal, "Automatic status refresh erased the pending Site.");
            await Click(dialog.ChatStart);
            BindingRequire(sitePrompts == 1 && !active && tabs == 2, "A denied Site started a session.");
            confirmPersonal = true;
            await Click(dialog.ChatStart);
            BindingRequire(sitePrompts == 2 && !active && tabs == 2, "Browser opened for a mismatched account.");
            handoff = personalLink;
            await Click(dialog.ChatStart);
            BindingRequire(sitePrompts == 3 && active && tabs == 3 && savedOrigin == personal,
                "The independently approved Site did not open.");
            await Click(dialog.ChatStop);
            dialog.SiteOrigin.Text = DefaultChatSite;
            handoff = tabLink;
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
            repairFails = true;
            int beforeRepair = reads;
            await Click(dialog.Repair);
            BindingRequire(reads > beforeRepair && !dialog.Setup.IsVisible && dialog.FeedbackText.Contains("could not be verified"),
                "A failed repair implied success or omitted the follow-up check.");
            repairFails = false;
            await Click(dialog.Repair);
            BindingRequire(repairs == 2 && dialog.FeedbackText.Contains("registration verified") && dialog.Setup.IsVisible,
                "Repair did not restore and verify the local registration.");
            await Click(dialog.Setup);
            state["state"] = "active";
            state["cache_state"] = "current";
            // Let the displayed page detect a new installation without clicking Refresh.
            automaticRefresh = new(TaskCreationOptions.RunContinuationsAsynchronously);
            await automaticRefresh.Task.WaitAsync(TimeSpan.FromSeconds(15));
            BindingRequire(dialog.InstallationText.StartsWith("Installed local copy") &&
                dialog.LocalText.StartsWith("Waiting") && dialog.CheckText.Contains("Automatic refresh"),
                "Installation alone was mistaken for client activity.");
            state["plugin_contact_recent"] = true;
            state["last_contact_utc"] = Now();
            await Click(dialog.Refresh);
            BindingRequire(dialog.LocalText.StartsWith("Local client connected") && dialog.LocalText.Contains("No verified tool call"),
                "A local handshake implied a successful call.");
            state["tool_success_recent"] = true;
            state["last_seen_utc"] = Now();
            await Click(dialog.Refresh);
            BindingRequire(opened == 1 && dialog.LocalText.Contains("Tool call verified") &&
                dialog.ChatText == "Chat session off",
                "A successful plugin call did not update the displayed status.");
            state["last_contact_utc"] = Now(180);
            state["last_seen_utc"] = Now(180);
            await Click(dialog.Refresh);
            BindingRequire(dialog.LocalText.StartsWith("No recent contact") && !dialog.LocalText.Contains("Tool call verified"),
                "Old local receipts continued to appear live.");
            delayedTab = new(TaskCreationOptions.RunContinuationsAsynchronously);
            var pendingTab = Click(dialog.ChatStart);
            await Click(dialog.Stop);
            delayedTab.SetResult(new() { ["active"] = true, ["url"] = tabLink });
            await pendingTab;
            BindingRequire(tabs == 3 && !dialog.ChatStart.IsVisible, "A stale handoff reopened browser access after stop.");
            includePaths = true;
            dialog.WithoutFiles.IsChecked = false;
            dialog.TemplateField.Text = template;
            dialog.Source.Text = source;
            dialog.Output.Text = output;
            dialog.ColumnHeadings.IsChecked = true;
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
        finally
        {
            dialog.Shutdown();
            ConnectionsHost.Children.Clear();
            ConnectionsHost.Children.Add(connections);
            AssistantSummary.Text = previousSummary;
            if (currentPage == "Connections") GoBack();
        }
    }
}
