using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Dictionary<string, RadioButton> auditModeButtons = new();
    private readonly Dictionary<string, CheckBox> aliaChoices = new();
    private readonly Dictionary<string, (Button Button, Func<Task> Handler, Func<bool> Enabled)> aliaButtons = new();
    private readonly TextBlock auditModeHint = AliaHint(""), aliaQuickStatus = AliaHint("ALIA · checking local intelligence choices…"),
        aliaDisclosure = AliaHint(""), aliaChoiceStatus = AliaHint(""), aliaPolicyStatus = AliaHint(""), aliaCatalogue = AliaHint(""),
        aliaResultStatus = AliaHint("Choose a scoped view. Advisory models never verify financial values."), aliaAuditProgress = AliaHint("");
    private readonly TextBox aliaCompany = new(), aliaBranch = new(), aliaQuery = new(), aliaDetails = LearningTextBox(200, true);
    private readonly ComboBox aliaCapability = new() { ItemsSource = AliaCapabilities, SelectedIndex = 0 },
        aliaSearchMethod = new() { ItemsSource = new[] { "successive_halving", "hyperband", "bayesian" }, SelectedIndex = 0 };
    private readonly Expander aliaOnboarding = new() { Header = "ALIA intelligence choices", Margin = new Thickness(0, 6, 0, 15) };
    private readonly TextBlock aliaInlineStatus = AliaHint("");
    private readonly TextBlock auditModeRecommendation = AliaHint("");
    private readonly ListBox aliaSourceFolders = new() { MinHeight = 65, MaxHeight = 180 }, aliaOperationJobs = new() { MinHeight = 65, MaxHeight = 180 };
    private readonly TextBox aliaSourceRun = new(), aliaOperationsDetails = LearningTextBox(160, true);
    private readonly TextBlock aliaSourceReview = AliaHint(""), aliaOperationsStatus = AliaHint("Refresh to inspect authorized source folders and actual idle work.");
    private readonly CheckBox aliaSourceConsent = new() { Content = AliaHint("I authorize bounded preparation of the retained source folder shown above in this company and branch scope.") };
    private readonly WrapPanel aliaInlineActions = new();
    private bool AliaIdle => CanRunIdleOperation;
    private static TextBlock AliaHint(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 4) };
    private Button AliaAction(Panel parent, string label, Func<Task> handler, Func<bool>? available = null)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 4, 8, 4) };
        button.Click += async (_, _) => { Task operation = ExecuteUiAsync(handler, button); if (installationProbe) aliaProbeAction = operation; await operation; };
        aliaButtons.Add(label, (button, handler, available ?? (() => ready && !closing && !aliaBusy)));
        parent.Children.Add(button); return button;
    }
    private void BuildAliaQuickPanel(Panel parent)
    {
        var row = new WrapPanel(); parent.Children.Add(row); aliaQuickStatus.Margin = new Thickness(0, 5, 12, 5); row.Children.Add(aliaQuickStatus);
        AliaAction(row, "Pause ALIA", PauseAliaAsync, () => ready && !closing && aliaLoaded);
        AliaAction(row, "Review ALIA choices", async () => { await NavigateBehaviorPageAsync("Audit"); aliaOnboarding.IsExpanded = true; aliaOnboarding.BringIntoView(); await PollAliaAsync(true); });
        AliaAction(row, "Suggest a next step", ReadAliaInlineAsync);
        parent.Children.Add(aliaInlineStatus); parent.Children.Add(aliaInlineActions);
    }
    private void RenderAliaInlineSuggestions(IEnumerable<string> offered)
    {
        aliaInlineActions.Children.Clear();
        foreach (string action in offered)
        {
            string? page = BehaviorAvailablePages().FirstOrDefault(name => "navigate_" + BehaviorPages[name] == action); if (page is null) continue;
            var button = new Button { Content = "Open " + page, Margin = new Thickness(0, 3, 8, 3) };
            button.Click += async (_, _) => await ExecuteUiAsync(() => NavigateBehaviorPageAsync(page), button); aliaInlineActions.Children.Add(button);
        }
    }
    private void InitializeAlia()
    {
        var modes = new StackPanel(); modes.Children.Add(new TextBlock { Text = "Choose this audit's execution mode", Style = (Style)FindResource("CardTitle") });
        modes.Children.Add(AliaHint("All three choices share the source evidence, exact calculation engine, machine learning and final verification. Your choice is retained when you cancel, resume or change models."));
        var options = new WrapPanel(); modes.Children.Add(options);
        foreach (var mode in AuditModes)
        {
            var content = new StackPanel { Width = 224 }; content.Children.Add(new TextBlock { Text = mode.Label, FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
            content.Children.Add(AliaHint(mode.Description));
            var button = new RadioButton { GroupName = "AuditExecutionMode", Content = content, IsChecked = mode.Id == "deterministic", Margin = new Thickness(0, 5, 10, 5), VerticalAlignment = VerticalAlignment.Top };
            auditModeButtons.Add(mode.Id, button); options.Children.Add(button);
            button.Checked += (_, _) => AuditModeChanged();
        }
        modes.Children.Add(auditModeHint); modes.Children.Add(auditModeRecommendation);
        AliaAction(modes, "Refresh mode guidance", ReadAliaInlineAsync);
        AuditModeHost.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = modes });
        var choices = new StackPanel(); choices.Children.Add(aliaPolicyStatus); choices.Children.Add(aliaDisclosure);
        foreach (var (id, label) in AliaPrivacyChoices)
        {
            var box = new CheckBox { Content = AliaHint(label), Margin = new Thickness(0, 2, 0, 2) }; aliaChoices.Add(id, box); choices.Children.Add(box);
            box.Checked += (_, _) => AliaDraftChanged(); box.Unchecked += (_, _) => AliaDraftChanged();
        }
        choices.Children.Add(aliaCatalogue); choices.Children.Add(AliaHint("Suggestions never change the selected audit mode. Keep existing opt-outs on upgrade until you explicitly enable them. You can run audits without accepting these optional choices."));
        var operations = new WrapPanel(); choices.Children.Add(operations);
        AliaAction(operations, "Accept and save choices", SaveAliaChoicesAsync, () => AliaIdle && aliaLoaded && !aliaBusy);
        AliaAction(operations, "Reload saved ALIA choices", async () => ApplyAliaRuntime(await RequestAsync("intelligence.alia.runtime.status"), true));
        AliaAction(operations, "Start approved runtime", () => ChangeAliaRuntimeAsync("start"), () => AliaIdle && aliaRuntime["policy"].Flag("persistent_runtime") && !aliaBusy);
        AliaAction(operations, "Stop persistent runtime", () => ChangeAliaRuntimeAsync("stop"), () => AliaIdle && !aliaBusy);
        choices.Children.Add(aliaChoiceStatus); aliaOnboarding.Content = choices; AuditModeHost.Children.Add(aliaOnboarding);
        ActiveRunAliaHost.Children.Add(aliaAuditProgress);
        BuildAliaDashboard(); AuditModeChanged();
    }
    private void BuildAliaDashboard()
    {
        var panel = LearningSection("ALIA evidence and evaluated intelligence", "Inspect scoped knowledge, authored structural priors and independently evaluated experiments. Optional pretrained files are reported with their declared provenance; library availability is not evidence of model quality.");
        LearningField(panel, "Company (blank selects general workspace)", aliaCompany); LearningField(panel, "Branch (blank selects company scope)", aliaBranch);
        LearningField(panel, "Structural search text (optional)", aliaQuery);
        aliaCompany.TextChanged += (_, _) => AliaScopeChanged(); aliaBranch.TextChanged += (_, _) => AliaScopeChanged(); aliaQuery.TextChanged += (_, _) => AliaScopeChanged();
        var views = new WrapPanel(); panel.Children.Add(views);
        foreach (var (suffix, label) in new[] { ("status", "ALIA overview"), ("bootstrap", "Bootstrap and provenance"), ("knowledge", "Explore scoped knowledge"),
            ("recommendations", "Suggest workflow actions"), ("active_learning", "Review uncertain structure"), ("experiments", "Inspect experiments"),
            ("resources", "Inspect resource plan"), ("cache", "Inspect cache plan"), ("source_plan", "Inspect source refresh plan"), ("snapshot", "Inspect retained model scope") })
            AliaAction(views, label, () => ReadAliaViewAsync(suffix));
        var search = new StackPanel();
        LearningField(search, "Capability to evaluate using admitted evidence", aliaCapability); LearningField(search, "Bounded search method", aliaSearchMethod);
        search.Children.Add(AliaHint("Each search uses at most six candidate trials within the saved runtime and resource limits. Promotion also needs independent unused audit groups, replay checks and current permission. Insufficient evidence is shown explicitly."));
        var experiments = new WrapPanel(); search.Children.Add(experiments);
        AliaAction(experiments, "Evaluate bounded AutoML search", () => ReadAliaViewAsync("optimize"), () => AliaIdle && !aliaBusy);
        AliaAction(experiments, "Evaluate scoped feature transfer", () => ReadAliaViewAsync("transfer"), () => AliaIdle && !aliaBusy);
        panel.Children.Add(new Expander { Header = "Controlled experiments", Content = search }); panel.Children.Add(aliaResultStatus);
        panel.Children.Add(new Expander { Header = "Evidence, provenance and evaluation details", Content = aliaDetails });
        BuildAliaOperationsPanel(panel);
    }
    private void BuildAliaOperationsPanel(Panel parent)
    {
        var panel = new StackPanel();
        panel.Children.Add(AliaHint("These controls use the company and branch above. Each retained folder has an explicit preparation permission. Revocation cancels derived work; original audit workbooks and reports remain retained."));
        AliaAction(panel, "Refresh source permissions and jobs", RefreshAliaOperationsAsync, () => ready && !closing && !aliaOperationsReading);
        panel.Children.Add(aliaOperationsStatus); panel.Children.Add(aliaSourceFolders);
        aliaSourceFolders.SelectionChanged += (_, _) => RefreshAliaAvailability(); aliaOperationJobs.SelectionChanged += (_, _) => RefreshAliaAvailability();
        AliaAction(panel, "Revoke selected source permission", RevokeAliaSourceAsync, () => ready && !closing && aliaSourceFolders.SelectedItem is AliaSourceRow);
        LearningField(panel, "Retained audit run ID", aliaSourceRun); aliaSourceRun.TextChanged += (_, _) => AliaSourceRunChanged();
        var review = new WrapPanel(); panel.Children.Add(review);
        AliaAction(review, "Review retained source folder", () => ReviewAliaSourceAsync());
        AliaAction(review, "Use current audit source", () => ReviewAliaSourceAsync(true), () => ready && !closing && activeRun.Text("run_id").Length > 0);
        panel.Children.Add(aliaSourceReview); panel.Children.Add(aliaSourceConsent);
        aliaSourceConsent.Checked += (_, _) => RefreshAliaAvailability(); aliaSourceConsent.Unchecked += (_, _) => RefreshAliaAvailability();
        AliaAction(panel, "Authorize reviewed source preparation", AuthorizeAliaSourceAsync, () => AliaIdle && !aliaBusy && aliaSourceConsent.IsChecked is true && aliaReviewedSourceRun.Length > 0);
        panel.Children.Add(aliaOperationJobs);
        AliaAction(panel, "Cancel selected preparation job", CancelAliaOperationAsync, () => ready && !closing && aliaOperationJobs.SelectedItem is AliaOperationRow);
        panel.Children.Add(new Expander { Header = "Applied resource adaptation and job receipts", Content = aliaOperationsDetails });
        parent.Children.Add(new Expander { Header = "Authorized folders and actual preparation jobs", Content = panel });
    }
    private void RefreshAliaAvailability()
    {
        foreach (var button in auditModeButtons.Values) button.IsEnabled = ready && !closing && !AuditOwnsWorkspace;
        foreach (var choice in aliaChoices.Values) choice.IsEnabled = ready && !closing && aliaLoaded && !aliaBusy;
        foreach (var control in new Control[] { aliaCompany, aliaBranch, aliaQuery, aliaCapability, aliaSearchMethod, aliaSourceRun, aliaSourceConsent }) control.IsEnabled = ready && !closing && !aliaBusy;
        foreach (var (button, _, enabled) in aliaButtons.Values) button.IsEnabled = enabled();
    }
    private string AliaProbeNotice => NoticeText.Text ?? "";
    private void SetAliaProbeRun(System.Text.Json.Nodes.JsonObject run) { activeRun = run; activeRunId = run.Text("run_id"); RenderActiveRun(); }
    private void SetAliaProbeInputs(string template, string source, string output, string mode)
    {
        TemplatePath.Text = template; SourcePath.Text = source; OutputPath.Text = output; PlanPath.Text = "";
        auditModeButtons[mode].IsChecked = true; AuditModeChanged(); RefreshAvailability();
    }
    private async Task ClickAliaProbeAsync(string label)
    {
        RefreshAvailability(); RefreshMlProvisioningAvailability();
        Button button = label == "Start audit" ? StartAuditButton : aliaButtons.TryGetValue(label, out var item) ? item.Button
            : mlProvisioningButtons.Single(row => row.Button.Content?.ToString() == label).Button;
        if (!button.IsEnabled) throw new InvalidOperationException("The ALIA probe control is disabled: " + label);
        aliaProbeAction = null; button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        if (aliaProbeAction is null) throw new InvalidOperationException("The actual control did not dispatch its click handler: " + label);
        await aliaProbeAction; RefreshAvailability();
    }
    private async Task AssertAliaProbeHistoryAsync(string id, string mode)
    {
        await RefreshHistoryAsync();
        var item = HistoryGrid.ItemsSource.Cast<HistoryRow>().Single(row => row.RunId == id); HistoryGrid.SelectedItem = item;
        await LoadHistoryDetailsAsync(id);
        string label = AuditModes.Single(entry => entry.Id == mode).Label;
        LearningRequire(item.ModeLabel.Contains(label, StringComparison.Ordinal) && HistoryDetailsSummary.Text.Contains(label, StringComparison.Ordinal)
            && ActiveRunStatus.Text.Contains(label, StringComparison.Ordinal), "History or current status omitted the retained mode.");
    }
    private void PostAliaProbeEvent(EngineEvent signal) => Dispatcher.BeginInvoke(() => { if (IntelligenceProbe && ready) ApplyEngineEvent(signal); });
}
