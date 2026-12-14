using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly Dictionary<string, RadioButton> auditModeButtons = new();
    private readonly Dictionary<string, CheckBox> aliaChoices = new();
    private readonly Dictionary<string, Button> aliaButtons = new();
    private readonly TextBlock auditModeHint = Hint(""), aliaQuickStatus = Hint("ALIA · checking local intelligence choices…"),
        aliaDisclosure = Hint(""), aliaChoiceStatus = Hint(""), aliaPolicyStatus = Hint(""), aliaCatalogue = Hint(""),
        aliaResultStatus = Hint("Choose a scoped view. Advisory models never verify financial values."), aliaAuditProgress = Hint("");
    private readonly TextBox aliaCompany = Input(), aliaBranch = Input(), aliaQuery = Input(), aliaDetails = Readout(200);
    private readonly ComboBox aliaCapability = Choices(AliaCapabilities), aliaSearchMethod = Choices("successive_halving", "hyperband", "bayesian");
    private readonly Expander aliaOnboarding = new() { Header = "ALIA intelligence choices" };
    private readonly TextBlock aliaInlineStatus = Hint("");
    private readonly TextBlock auditModeRecommendation = Hint("");
    private readonly ListBox aliaSourceFolders = new() { MinHeight = 65, MaxHeight = 180 }, aliaOperationJobs = new() { MinHeight = 65, MaxHeight = 180 };
    private readonly TextBox aliaSourceRun = Input(), aliaOperationsDetails = Readout(160);
    private readonly TextBlock aliaSourceReview = Hint(""), aliaOperationsStatus = Hint("Refresh to inspect authorized source folders and actual idle work.");
    private readonly CheckBox aliaSourceConsent = Check("I authorize bounded preparation of the retained source folder shown above in this company and branch scope.");
    private readonly WrapPanel aliaInlineActions = new();
    private bool AliaIdle => Idle && !localJobRunning && !savingSettings && !maintenanceBusy && !memoryBusy;

    private Button AliaAction(Panel parent, string label, Func<Task> handler, Func<bool>? available = null)
    {
        var button = Action(parent, label, handler, available ?? (() => ready && !closing && !aliaBusy));
        aliaButtons.Add(label, button); return button;
    }
    private void BuildAliaQuickPanel(Panel parent)
    {
        var row = Row(parent);
        aliaQuickStatus.Margin = new Thickness(0, 5, 12, 5); row.Children.Add(aliaQuickStatus);
        AliaAction(row, "Pause ALIA", PauseAliaAsync, () => ready && !closing && aliaLoaded);
        AliaAction(row, "Review ALIA choices", async () => { await NavigateAsync("Audit"); aliaOnboarding.IsExpanded = true; aliaOnboarding.BringIntoView(); await PollAliaAsync(true); });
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
            button.Click += async (_, _) => await RunUiAsync(() => NavigateAsync(page), button); aliaInlineActions.Children.Add(button);
        }
    }
    private void BuildAuditModePanel(Panel parent)
    {
        var modes = Section(parent, "Choose this audit's execution mode", "All three choices share the source evidence, exact calculation engine, machine learning and final verification. Your choice is retained when you cancel, resume or change models.");
        var options = new WrapPanel(); modes.Children.Add(options);
        foreach (var mode in AuditModes)
        {
            var content = new StackPanel { Spacing = 3, Width = 224 }; content.Children.Add(new TextBlock { Text = mode.Label, TextWrapping = Avalonia.Media.TextWrapping.Wrap, FontWeight = Avalonia.Media.FontWeight.SemiBold });
            content.Children.Add(Hint(mode.Description));
            var button = new RadioButton { GroupName = "AuditExecutionMode", Content = content, IsChecked = mode.Id == "deterministic", Margin = new Thickness(0, 3, 10, 3), VerticalAlignment = Avalonia.Layout.VerticalAlignment.Top };
            auditModeButtons.Add(mode.Id, button); options.Children.Add(button);
            button.IsCheckedChanged += (_, _) => { if (button.IsChecked is true) AuditModeChanged(); };
        }
        modes.Children.Add(auditModeHint);
        modes.Children.Add(auditModeRecommendation);
        AliaAction(Row(modes), "Refresh mode guidance", ReadAliaInlineAsync);
        var choices = new StackPanel { Spacing = 8 };
        choices.Children.Add(aliaPolicyStatus); choices.Children.Add(aliaDisclosure);
        foreach (var (id, label) in AliaPrivacyChoices)
        {
            var box = Check(label); aliaChoices.Add(id, box); choices.Children.Add(box);
            box.IsCheckedChanged += (_, _) => AliaDraftChanged();
        }
        choices.Children.Add(aliaCatalogue);
        choices.Children.Add(Hint("Suggestions never change the selected audit mode. Keep existing opt-outs on upgrade until you explicitly enable them. You can run audits without accepting these optional choices."));
        var operations = Row(choices);
        AliaAction(operations, "Accept and save choices", SaveAliaChoicesAsync, () => AliaIdle && aliaLoaded && !aliaBusy);
        AliaAction(operations, "Reload saved ALIA choices", async () => ApplyAliaRuntime(await RequestAsync("intelligence.alia.runtime.status"), true));
        AliaAction(operations, "Start approved runtime", () => ChangeAliaRuntimeAsync("start"), () => AliaIdle && aliaRuntime["policy"].Flag("persistent_runtime") && !aliaBusy);
        AliaAction(operations, "Stop persistent runtime", () => ChangeAliaRuntimeAsync("stop"), () => AliaIdle && !aliaBusy);
        choices.Children.Add(aliaChoiceStatus); aliaOnboarding.Content = choices; parent.Children.Add(aliaOnboarding);
        AuditModeChanged();
    }
    private void BuildAliaDashboard(Panel parent)
    {
        var panel = Section(parent, "ALIA evidence and evaluated intelligence", "Inspect scoped knowledge, authored structural priors and independently evaluated experiments. Optional pretrained files are reported with their declared provenance; library availability is not evidence of model quality.");
        Field(panel, "Company (blank selects general workspace)", aliaCompany); Field(panel, "Branch (blank selects company scope)", aliaBranch);
        Field(panel, "Structural search text (optional)", aliaQuery);
        foreach (var input in new[] { aliaCompany, aliaBranch, aliaQuery })
            input.PropertyChanged += (_, change) => { if (change.Property == TextBox.TextProperty) AliaScopeChanged(); };
        var views = Row(panel);
        foreach (var (suffix, label) in new[] { ("status", "ALIA overview"), ("bootstrap", "Bootstrap and provenance"), ("knowledge", "Explore scoped knowledge"),
            ("recommendations", "Suggest workflow actions"), ("active_learning", "Review uncertain structure"), ("experiments", "Inspect experiments"),
            ("resources", "Inspect resource plan"), ("cache", "Inspect cache plan"), ("source_plan", "Inspect source refresh plan"), ("snapshot", "Inspect retained model scope") })
            AliaAction(views, label, () => ReadAliaViewAsync(suffix));
        var search = new StackPanel { Spacing = 8 };
        Field(search, "Capability to evaluate using admitted evidence", aliaCapability); Field(search, "Bounded search method", aliaSearchMethod);
        search.Children.Add(Hint("Each search uses at most six candidate trials within the saved runtime and resource limits. Promotion also needs independent unused audit groups, replay checks and current permission. Insufficient evidence is shown explicitly."));
        var experiments = Row(search);
        AliaAction(experiments, "Evaluate bounded AutoML search", () => ReadAliaViewAsync("optimize"), () => AliaIdle && !aliaBusy);
        AliaAction(experiments, "Evaluate scoped feature transfer", () => ReadAliaViewAsync("transfer"), () => AliaIdle && !aliaBusy);
        panel.Children.Add(new Expander { Header = "Controlled experiments", Content = search });
        panel.Children.Add(aliaResultStatus);
        panel.Children.Add(new Expander { Header = "Evidence, provenance and evaluation details", Content = aliaDetails });
        BuildAliaOperationsPanel(panel);
    }
    private void BuildAliaOperationsPanel(Panel parent)
    {
        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(Hint("These controls use the company and branch above. Each retained folder has an explicit preparation permission. Revocation cancels derived work; original audit workbooks and reports remain retained."));
        AliaAction(Row(panel), "Refresh source permissions and jobs", RefreshAliaOperationsAsync, () => ready && !closing && !aliaOperationsReading);
        panel.Children.Add(aliaOperationsStatus); panel.Children.Add(aliaSourceFolders);
        aliaSourceFolders.SelectionChanged += (_, _) => RefreshAliaAvailability(); aliaOperationJobs.SelectionChanged += (_, _) => RefreshAliaAvailability();
        AliaAction(Row(panel), "Revoke selected source permission", RevokeAliaSourceAsync, () => ready && !closing && aliaSourceFolders.SelectedItem is AliaSourceRow);
        Field(panel, "Retained audit run ID", aliaSourceRun);
        aliaSourceRun.PropertyChanged += (_, change) => { if (change.Property == TextBox.TextProperty) AliaSourceRunChanged(); };
        var review = Row(panel);
        AliaAction(review, "Review retained source folder", () => ReviewAliaSourceAsync());
        AliaAction(review, "Use current audit source", () => ReviewAliaSourceAsync(true), () => ready && !closing && activeRun.Text("run_id").Length > 0);
        panel.Children.Add(aliaSourceReview); panel.Children.Add(aliaSourceConsent);
        aliaSourceConsent.IsCheckedChanged += (_, _) => RefreshAliaAvailability();
        AliaAction(Row(panel), "Authorize reviewed source preparation", AuthorizeAliaSourceAsync, () => AliaIdle && !aliaBusy && aliaSourceConsent.IsChecked is true && aliaReviewedSourceRun.Length > 0);
        panel.Children.Add(aliaOperationJobs);
        AliaAction(Row(panel), "Cancel selected preparation job", CancelAliaOperationAsync, () => ready && !closing && aliaOperationJobs.SelectedItem is AliaOperationRow);
        panel.Children.Add(new Expander { Header = "Applied resource adaptation and job receipts", Content = aliaOperationsDetails });
        parent.Children.Add(new Expander { Header = "Authorized folders and actual preparation jobs", Content = panel });
    }
    private void RefreshAliaAvailability()
    {
        foreach (var button in auditModeButtons.Values) button.IsEnabled = ready && !closing && !changingRun && !RunIsBusy(activeRun);
        foreach (var choice in aliaChoices.Values) choice.IsEnabled = ready && !closing && aliaLoaded && !aliaBusy;
        foreach (var control in new Control[] { aliaCompany, aliaBranch, aliaQuery, aliaCapability, aliaSearchMethod, aliaSourceRun, aliaSourceConsent }) control.IsEnabled = ready && !closing && !aliaBusy;
        foreach (var (button, enabled) in actions) if (aliaButtons.ContainsValue(button)) button.IsEnabled = !inFlightActions.Contains(button) && enabled();
    }
    private string AliaProbeNotice => notice.Text ?? "";
    private void SetAliaProbeRun(System.Text.Json.Nodes.JsonObject run) { activeRun = run; RenderAudit(); }
    private void SetAliaProbeInputs(string template, string source, string output, string mode)
    {
        templatePath.Text = template; sourcePath.Text = source; outputPath.Text = output; planPath.Text = "";
        auditModeButtons[mode].IsChecked = true; AuditModeChanged(); RefreshActions();
    }
    private async Task ClickAliaProbeAsync(string label)
    {
        RefreshActions();
        Button button = aliaButtons.TryGetValue(label, out var selected) ? selected
            : actions.Single(item => item.Button.Content?.ToString() == label).Button;
        if (!button.IsEnabled) throw new InvalidOperationException("The ALIA probe control is disabled: " + label);
        aliaProbeAction = null; button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        if (aliaProbeAction is null) throw new InvalidOperationException("The actual control did not dispatch its click handler: " + label);
        await aliaProbeAction; RefreshActions();
    }
    private async Task AssertAliaProbeHistoryAsync(string id, string mode)
    {
        await RefreshHistoryAsync();
        var item = historyList.ItemsSource!.Cast<HistoryItem>().Single(row => row.Id == id); historyList.SelectedItem = item;
        await LoadHistoryAsync(id);
        string label = AuditModes.Single(entry => entry.Id == mode).Label;
        LearningRequire(item.Description.Contains(label, StringComparison.Ordinal) && historySummary.Text?.Contains(label, StringComparison.Ordinal) is true
            && auditStatus.Text?.Contains(label, StringComparison.Ordinal) is true, "History or current status omitted the retained mode.");
    }
    private void PostAliaProbeEvent(EngineEvent signal) => Avalonia.Threading.Dispatcher.UIThread.Post(() => { if (IntelligenceProbe && ready) ApplyEvent(signal); });
}
