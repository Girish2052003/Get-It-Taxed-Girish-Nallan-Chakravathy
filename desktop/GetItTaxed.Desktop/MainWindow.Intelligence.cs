using Microsoft.Win32;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private Expander learningEventsGroup = null!, learningModelsGroup = null!;
    private readonly CheckBox intelligenceEnabled = new() { Content = "Use learning to help with audits" };
    private readonly CheckBox intelligenceAutoLearn = new() { Content = "Learn automatically from verified work and approved feedback" };
    private readonly CheckBox intelligenceAutoPromote = new() { Content = "Use improved models automatically after they pass evaluation" };
    private readonly CheckBox intelligenceAcceleration = new() { Content = "Use a compatible local GPU when its checks and resource limits pass" };
    private readonly CheckBox intelligenceSelectedAlgorithm = new() { Content = "Train only the selected algorithm" };
    private readonly CheckBox intelligenceGeneralScope = new() { Content = "Use my general learning workspace (no company)" };
    private readonly CheckBox intelligenceApproveImportedPreferences = new() { Content = "I reviewed the usefulness ratings in the file I will import" };
    private readonly TextBox intelligenceCompany = new(), intelligenceOrganization = new(), intelligenceUser = new();
    private readonly TextBox intelligenceRuntime = new(), intelligenceItems = new(), intelligenceTrainingSamples = new(), intelligenceMinimumSamples = new();
    private readonly Dictionary<string, TextBox> intelligenceBudgets = new(StringComparer.Ordinal);
    private readonly TextBox intelligenceLibraryPath = new(), intelligenceLibraryHash = new();
    private readonly ComboBox intelligenceMode = new(), intelligenceCapability = new(), intelligenceCompanyChoices = new();
    private readonly TextBlock intelligenceStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock intelligenceActionStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock intelligenceLibraryStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock intelligenceSuggestionStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly WrapPanel intelligenceSuggestionPanel = new();
    private readonly Dictionary<string, Button> intelligenceSuggestionButtons = new();
    private readonly ListBox intelligenceAlgorithms = new() { MinHeight = 120, MaxHeight = 260 };
    private readonly ListBox intelligenceModels = new() { MinHeight = 100, MaxHeight = 220 };
    private readonly ListBox intelligenceEvents = new() { MinHeight = 100, MaxHeight = 220 };
    private readonly TextBox intelligenceFeedback = LearningTextBox(65), intelligenceAdvanced = LearningTextBox(240), intelligenceDetails = LearningTextBox(220, true);
    private readonly Dictionary<string, (Button Button, Func<Task> Handler, bool Mutation, Func<bool>? Selection)> intelligenceActions = new();
    private readonly List<Control> intelligencePreferenceControls = [];
    private Button? intelligenceRefreshButton;
    private bool intelligenceInitialized;
    private bool IntelligenceProbe => installationProbe;
    private bool IntelligenceMutationButtonsEnabled => intelligenceActions.Values.Any(item => item.Mutation && item.Button.IsEnabled);
    private bool IntelligenceReadButtonEnabled => intelligenceRefreshButton?.IsEnabled is true;

    private static TextBox LearningTextBox(int height, bool readOnly = false) => new()
    {
        AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, IsReadOnly = readOnly,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MinHeight = height, MaxHeight = Math.Max(height, 400)
    };

    private StackPanel LearningSection(string title, string? explanation = null)
    {
        var panel = new StackPanel();
        panel.Children.Add(new TextBlock { Text = title, Style = (Style)FindResource("CardTitle") });
        if (explanation is not null) panel.Children.Add(new TextBlock
        {
            Text = explanation, Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 10)
        });
        LearningPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = panel });
        return panel;
    }

    private void LearningField(Panel parent, string label, Control control, bool preference = false)
    {
        AdaptiveName(control, label);
        parent.Children.Add(new TextBlock { Text = label, Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 7, 0, 4) });
        parent.Children.Add(control);
        if (preference) intelligencePreferenceControls.Add(control);
    }

    private Button LearningAction(Panel parent, string label, Func<Task> action, bool mutation = true, Func<bool>? selection = null)
    {
        Func<Task> handler = mutation ? () => RunIntelligenceMutationAsync(action) : action;
        var button = new Button { Content = label, ContentTemplate = (DataTemplate)FindResource("WrappedOption"), Margin = new Thickness(0, 5, 8, 5) };
        button.Click += async (_, _) =>
        {
            var task = ExecuteUiAsync(handler, button);
            if (installationProbe) learningProbeClick = task;
            await task;
        };
        parent.Children.Add(button);
        intelligenceActions.Add(label, (button, handler, mutation, selection));
        return button;
    }

    private void InitializeIntelligence()
    {
        if (intelligenceInitialized) return;
        intelligenceInitialized = true;
        BuildLearningEditor();
        var status = LearningSection("Learning history", "Choose a company to review its records. Choose the general workspace for preferences that apply outside a company.");
        status.Children.Add(learningScopeSummary);
        intelligenceGeneralScope.ContentTemplate = (DataTemplate)FindResource("WrappedOption");
        status.Children.Add(intelligenceGeneralScope);
        intelligenceGeneralScope.Checked += (_, _) => IntelligenceCompanyChanged();
        intelligenceGeneralScope.Unchecked += (_, _) => IntelligenceCompanyChanged();
        LearningField(learningCompanies, "Companies with learning history", intelligenceCompanyChoices);
        status.Children.Add(learningCompanies);
        intelligenceCompanyChoices.SelectionChanged += (_, _) => SelectIntelligenceCompany();
        LearningField(OptionalSection(status, "Add a different company"), "Company", intelligenceCompany);
        intelligenceCompany.TextChanged += (_, _) => IntelligenceCompanyChanged();
        status.Children.Add(new Expander { Header = "Learning details", Content = intelligenceStatus });
        var statusButtons = new WrapPanel();
        intelligenceRefreshButton = LearningAction(statusButtons, "Refresh learning", () => RefreshIntelligenceAsync(), mutation: false);
        LearningAction(statusButtons, "Check learning", CheckIntelligenceAsync);
        status.Children.Add(statusButtons);
        status.Children.Add(AliaHint("Check learning runs a sample without changing company records."));
        status.Children.Add(intelligenceActionStatus);

        var suggestions = OptionalSection(LearningPage, "Suggested next steps", "Choosing an action records a local preference when automatic learning is on.");
        suggestions.Children.Add(intelligenceSuggestionStatus);
        suggestions.Children.Add(learningSuggestionHelp);
        suggestions.Children.Add(intelligenceSuggestionPanel);
        foreach (var (id, label) in IntelligenceSafeActions)
        {
            string action = id;
            var button = LearningAction(intelligenceSuggestionPanel, "Suggested: " + label,
                () => ChooseSuggestedIntelligenceActionAsync(action), selection: () => HasIntelligenceSuggestion(action));
            button.Visibility = Visibility.Collapsed;
            intelligenceSuggestionButtons.Add(action, button);
        }
        LearningAction(suggestions, "Suggest next action", async () =>
        {
            intelligenceLastSuggestion = DateTime.MinValue;
            await RefreshIntelligenceAsync();
        }, mutation: false);

        var algorithms = OptionalSection(LearningPage, "Available algorithms", "See which tools are ready and which need more examples.");
        algorithms.Children.Add(learningAlgorithmHelp);
        AdaptiveName(intelligenceAlgorithms, "Available algorithms");
        algorithms.Children.Add(intelligenceAlgorithms);
        intelligenceAlgorithms.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceAlgorithm);
        LearningField(algorithms, "Learning job", intelligenceCapability);
        algorithms.Children.Add(intelligenceSelectedAlgorithm);
        LearningAction(algorithms, "Learn from verified examples", TrainIntelligenceAsync, selection: () => HasIntelligenceCompany);

        var events = OptionalSection(LearningPage, "Past choices and feedback", out learningEventsGroup, "Rate a choice to help the app make better suggestions. Ratings do not approve audit results.");
        events.Children.Add(learningEventHelp);
        AdaptiveName(intelligenceEvents, "Past choices");
        events.Children.Add(intelligenceEvents);
        intelligenceEvents.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceEvent);
        LearningField(events, "Why was this choice useful or unhelpful? (optional)", intelligenceFeedback);
        var feedbackButtons = new WrapPanel();
        LearningAction(feedbackButtons, "This choice was useful", () => SubmitIntelligenceFeedbackAsync(1), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);
        LearningAction(feedbackButtons, "This choice was not useful", () => SubmitIntelligenceFeedbackAsync(0), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);
        events.Children.Add(feedbackButtons);

        var models = OptionalSection(LearningPage, "Saved models", out learningModelsGroup, "Only models that pass checks can be used. You can restore an earlier version.");
        models.Children.Add(learningModelHelp);
        AdaptiveName(intelligenceModels, "Saved learning models");
        models.Children.Add(intelligenceModels);
        intelligenceModels.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceModel);
        var modelButtons = new WrapPanel();
        LearningAction(modelButtons, "Evaluate selected model", () => ChangeIntelligenceModelAsync("intelligence.evaluate"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Use selected model if checks pass", () => ChangeIntelligenceModelAsync("intelligence.promote"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Restore previous model", () => ChangeIntelligenceModelAsync("intelligence.rollback"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        models.Children.Add(modelButtons);

        var backup = OptionalSection(LearningPage, "Private backups", "Backups include private learning data for this company. Save workbooks and reports separately.");
        backup.Children.Add(learningBackupHelp);
        intelligenceApproveImportedPreferences.ContentTemplate = (DataTemplate)FindResource("WrappedOption");
        backup.Children.Add(intelligenceApproveImportedPreferences);
        backup.Children.Add(new TextBlock { Text = "Leave this off unless you reviewed the chosen file. Approving imported preferences never approves financial results or activates imported models.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        var backupButtons = new WrapPanel();
        LearningAction(backupButtons, "Export company learning", ExportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Import company learning", ImportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Forget company learning", ForgetIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Reclaim unused learning storage", CompactIntelligenceAsync, selection: () => HasIntelligenceCompany);
        backup.Children.Add(backupButtons);

        var libraries = OptionalSection(LearningPage, "Import learning tools", "Only import packs you trust. They can run code with your account’s permissions.");
        LearningField(libraries, "Local ML library pack", intelligenceLibraryPath);
        LearningField(libraries, "Expected SHA-256 from a trusted source (optional)", intelligenceLibraryHash);
        libraries.Children.Add(new TextBlock { Text = "Without an expected hash, the recorded hash identifies the file but does not establish who published it. Model weights and algorithm settings remain separate choices.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        var libraryButtons = new WrapPanel();
        LearningAction(libraryButtons, "Find suitable optional ML packs", OpenMlProvisioningAsync, mutation: false);
        LearningAction(libraryButtons, "Choose ML library pack", ChooseIntelligenceLibraryAsync, mutation: false);
        LearningAction(libraryButtons, "Show library packs", ShowIntelligenceRuntimeAsync, mutation: false);
        LearningAction(libraryButtons, "Import ML library pack", ImportIntelligenceLibraryAsync);
        libraries.Children.Add(libraryButtons);
        libraries.Children.Add(intelligenceLibraryStatus);

        var details = OptionalSection(LearningPage, "Technical details", out learningDetailsGroup, "The overview shows the latest local counts. Select an algorithm, model or past choice to inspect its record here.");
        LearningAction(details, "Show current overview", () =>
        {
            intelligenceDetails.Text = learningOverview;
            return Task.CompletedTask;
        }, mutation: false, selection: () => learningOverview.Length > 0);
        AdaptiveName(intelligenceDetails, "Learning record");
        details.Children.Add(intelligenceDetails);
        RefreshIntelligenceAvailability();
    }

    private void RefreshIntelligenceAvailability()
    {
        if (!intelligenceInitialized) return;
        bool readable = ready && !closing && !intelligenceBusy;
        bool mutable = CanRunIdleOperation && intelligenceLoaded && !behaviorSaving;
        RefreshLearningEditor(readable, mutable);
        intelligenceGeneralScope.IsEnabled = intelligenceCompanyChoices.IsEnabled = ready && !closing && !intelligenceBusy;
        intelligenceCompany.IsEnabled = ready && !closing && !intelligenceBusy && intelligenceGeneralScope.IsChecked is not true;
        intelligenceApproveImportedPreferences.IsEnabled = mutable;
        intelligenceCapability.IsEnabled = intelligenceSelectedAlgorithm.IsEnabled = mutable;
        intelligenceLibraryPath.IsEnabled = intelligenceLibraryHash.IsEnabled = ready && !closing && !intelligenceBusy;
        intelligenceAlgorithms.IsEnabled = intelligenceModels.IsEnabled = intelligenceEvents.IsEnabled = readable;
    }
    private void RefreshIntelligenceApplicationAvailability() => RefreshAvailability();
    private void RequireIntelligenceIdle()
    {
        if (!CanRunIdleOperation || intelligenceBusy || !intelligenceLoaded || behaviorSaving)
            throw new UserInputException("Finish or cancel the current audit or background change before changing learning. Read-only learning status remains available.");
    }
    private Task OpenIntelligencePageAsync() { LearningNavigation.IsChecked = true; return Task.CompletedTask; }
    private Task InvokeIntelligenceBindingAsync(string label)
    {
        if (!intelligenceActions.TryGetValue(label, out var action) || !action.Button.IsEnabled)
            throw new InvalidOperationException("The requested learning control is unavailable: " + label);
        return action.Handler();
    }
    private Task<string?> ChooseIntelligenceExportAsync()
    {
        var dialog = new SaveFileDialog { Title = "Export private company learning", Filter = "Learning JSON file|*.json", DefaultExt = ".json", FileName = "GetItTaxed-Learning-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".json" };
        return Task.FromResult(dialog.ShowDialog(this) is true ? dialog.FileName : null);
    }
    private Task<string?> ChooseIntelligenceImportAsync()
    {
        var dialog = new OpenFileDialog { Title = "Import private company learning", Filter = "Learning JSON file|*.json" };
        return Task.FromResult(dialog.ShowDialog(this) is true ? dialog.FileName : null);
    }
    private Task<bool> ConfirmForgetIntelligenceAsync(string company) => Task.FromResult(MessageBox.Show(this,
        "Forget saved models, choices and feedback for " + (company.Length == 0 ? "your general learning" : company) + " in this workspace? Original audit workbooks and reports remain available.",
        "Forget company learning", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes);
    private Task<string?> ChooseIntelligenceLibraryPackAsync()
    {
        var dialog = new OpenFileDialog { Title = "Choose a trusted local ML library pack", Filter = "ML library packs|*.zip;*.gitml|All files|*.*" };
        return Task.FromResult(dialog.ShowDialog(this) is true ? dialog.FileName : null);
    }
    private void ShowIntelligenceSuggestions(IEnumerable<string> actions)
    {
        intelligenceSuggestionPanel.Children.Clear();
        foreach (var button in intelligenceSuggestionButtons.Values) button.Visibility = Visibility.Collapsed;
        foreach (string action in actions)
            if (intelligenceSuggestionButtons.TryGetValue(action, out var button))
            { button.Visibility = Visibility.Visible; intelligenceSuggestionPanel.Children.Add(button); }
    }
    private void FocusIntelligenceSection(string section)
    {
        (section == "models" ? learningModelsGroup : learningEventsGroup).IsExpanded = true;
        var control = section == "models" ? intelligenceModels : intelligenceEvents;
        control.Focus(); control.BringIntoView();
    }
}
