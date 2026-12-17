using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record AssistantRoute(string Page, Expander[] Path, Walkthrough? Help = null, bool Settings = false);
    private readonly Dictionary<string, AssistantRoute> assistantRoutes = new(StringComparer.Ordinal);
    private string assistantSection = "";
    private bool assistantViewQueued;

    // Capture the application shell before it can load a profile, file, result
    // or history row. Never derive public names from a live customer's text.
    private void CaptureAssistantSections()
    {
        workspacePanel.Children.Insert(workspacePanel.Children.IndexOf(wsResults), assistantResult);
        foreach (var (page, panel) in pages)
        {
            foreach (var section in LogicalDescendants(panel).OfType<Expander>())
            {
                if (section.Header is not string { Length: > 0 }) continue;
                var ancestors = new Stack<Expander>();
                for (DependencyObject? node = section; node is not null && node != panel; node = LogicalTreeHelper.GetParent(node))
                    if (node is Expander group) ancestors.Push(group);
                var key = page + " / " + string.Join(" / ", ancestors.Select(group => group.Header as string ?? "Section"));
                assistantRoutes.TryAdd(key, new(page, ancestors.ToArray()));
            }
        }
        foreach (var topic in Topics)
            assistantRoutes.TryAdd("Help / " + topic.Title, new(topic.Page, [], topic));
        assistantRoutes.Add(AppearanceDestination, new("Workspace", [wsPreferences, wsAppearance]));
        assistantRoutes.Add(AdvancedDestination, new("Runtime", [advancedPreferences]));
        AddHandler(Expander.ExpandedEvent, new RoutedEventHandler(AssistantSectionChanged));
        AddHandler(Expander.CollapsedEvent, new RoutedEventHandler(AssistantSectionChanged));
        foreach (var button in auditModeButtons.Values) button.Checked += (_, _) => PublishAssistantView();
        GuideToggle.Click += (_, _) => PublishAssistantView();
    }

    private Dictionary<string, AssistantRoute> AssistantSections()
    {
        var result = new Dictionary<string, AssistantRoute>(assistantRoutes, StringComparer.Ordinal);
        // Only top-level groups created by the trusted settings schema. Children
        // include individual editors and profile values and are never exported.
        foreach (var group in wsSettings.Children.OfType<Expander>())
            if (group.Header is string { Length: > 0 } label)
                result.TryAdd(AdvancedDestination + " / " + label, new("Runtime", [advancedPreferences, group], Settings: true));
        return result;
    }

    private void AssistantSectionChanged(object sender, RoutedEventArgs args)
    {
        if (wsLoading || args.OriginalSource is not Expander changed) return;
        var match = AssistantSections().FirstOrDefault(pair =>
            pair.Value.Page == currentPage && pair.Value.Path.LastOrDefault() == changed);
        if (match.Key is null) return;
        if (changed.IsExpanded) assistantSection = match.Key;
        else if (assistantSection == match.Key) assistantSection = "";
        PublishAssistantView();
    }

    // One RPC for a burst of related routed events. Keep registration ordered
    // even when a status or provider save is still running in the engine.
    private void PublishAssistantView()
    {
        if (assistantViewQueued || !ready || closing || connecting || installationProbe) return;
        assistantViewQueued = true;
        _ = Dispatcher.InvokeAsync(() =>
        {
            assistantViewQueued = false;
            if (ready && !closing && !connecting) _ = ExecuteUiAsync(RegisterAssistantDesktopAsync);
        });
    }

    private async Task NavigateFromAssistantAsync(string destination)
    {
        if (WsEffective.Flag("lock_navigation"))
            throw new UserInputException("Navigation is locked in your workspace preferences.");
        AssistantSections().TryGetValue(destination, out var route);
        string page = route?.Page ?? destination;
        if (!pages.ContainsKey(page)) throw new UserInputException("This page is unavailable in this version.");
        await ChoosePageAsync(page);
        if (currentPage != page) throw new UserInputException("The selected page could not open.");
        if (route?.Help is { } topic)
        {
            if (!guideOpen) GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            ShowTopic(topic, 0);
            ContentScroller.ScrollToHome();
        }
        else
        {
            if (guideOpen) ResetGuide();
            if (destination == AppearanceDestination) OpenWorkspacePreferences();
            if (route?.Settings == true)
            {
                wsSearch.Clear();
                wsView.SelectedIndex = 2;
                FilterWorkspaceSettings();
            }
            if (route is not null)
            {
                if (route.Path[^1] == assistantResult && assistantResult.Content is null)
                    throw new UserInputException("No assistant calculation is available in this session.");
                foreach (var expander in route.Path) expander.IsExpanded = true;
                var last = route.Path[^1];
                last.BringIntoView();
                if (destination == AdvancedDestination) wsSearch.BringIntoView();
            }
        }
        assistantSection = route is null ? "" : destination;
    }

    private async Task SelectFromAssistantAsync(JsonObject request)
    {
        if (WsEffective.Flag("lock_navigation"))
            throw new UserInputException("Navigation is locked in your workspace preferences.");
        if (request.Text("audit_mode") is { Length: > 0 } auditMode)
        {
            if (AuditOwnsWorkspace || !auditModeButtons.TryGetValue(auditMode, out var button) || !button.IsEnabled)
                throw new UserInputException("Choose a supported mode when the current audit finishes.");
            await NavigateFromAssistantAsync("Audit");
            button.IsChecked = true;
            return;
        }
        if (request.Text("run_id") is { Length: > 0 } run)
        {
            if (deletingHistory || plannedRemoval is not null || correctionBusy || comparingAcceptance)
                throw new UserInputException("Finish reviewing or changing the selected audit first.");
            await NavigateFromAssistantAsync("History");
            await RefreshHistoryAsync();
            if (!ready || closing || currentPage != "History" || !HistoryGrid.IsEnabled) return;
            var row = HistoryRows.FirstOrDefault(item => item.RunId == run)
                ?? throw new UserInputException("The requested audit is no longer available.");
            if (!HistoryGrid.Items.Contains(row)) HistoryFilter.Clear();
            HistoryGrid.SelectedItem = row;
            HistoryGrid.ScrollIntoView(row);
            await LoadHistoryDetailsAsync(run);
            if (SelectedHistoryId == run) HistoryDetailsTitle.BringIntoView();
            return;
        }

        string mode = request.Text("mode");
        int index = Array.FindIndex(AuditModes, candidate => candidate.Id == mode);
        if (index < 0) throw new UserInputException("Choose a supported workspace mode.");
        if (workspaceBusy || savingWorkspace || wsRunning || wsLoading || wsDirty ||
            visualPreview is not null || wsReviewApply is not null)
            throw new UserInputException("Finish the workspace task or save open preference edits before switching profiles.");
        var query = new JsonObject { ["mode"] = mode };
        if (request.ContainsKey("scope"))
        {
            foreach (var key in new[] { "scope", "company", "workspace_id" })
                if (request.ContainsKey(key)) query[key] = request[key]?.DeepClone();
        }
        else ScopedProfile(query);
        var owner = engine;
        var profile = wsConfig;
        SetWorkspaceBusy(true);
        try
        {
            var response = await RequestAsync("workspace.settings", query);
            if (!ReferenceEquals(owner, engine) || !ReferenceEquals(profile, wsConfig) || closing ||
                wsDirty || response.Text("mode") != mode || response.Text("scope") != query.Text("scope")) return;
            await NavigateFromAssistantAsync("Workspace");
            wsProfileScope = query.Text("scope");
            wsSelectedCompany = query.Text("company");
            wsSelectedWorkspace = query.Text("workspace_id");
            wsLayer.SelectedItem = wsProfileScope;
            wsCompany.Text = wsSelectedCompany;
            wsScopeName.Text = wsSelectedWorkspace;
            AdoptWorkspaceProfile(index, response);
        }
        finally { SetWorkspaceBusy(false); }
    }
}
