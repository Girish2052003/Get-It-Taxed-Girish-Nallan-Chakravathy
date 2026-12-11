using Microsoft.Win32;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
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
        parent.Children.Add(new TextBlock { Text = label, Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 7, 0, 4) });
        parent.Children.Add(control);
        if (preference) intelligencePreferenceControls.Add(control);
    }

    private Button LearningAction(Panel parent, string label, Func<Task> action, bool mutation = true, Func<bool>? selection = null)
    {
        Func<Task> handler = mutation ? () => RunIntelligenceMutationAsync(action) : action;
        var button = new Button { Content = label, Margin = new Thickness(0, 5, 8, 5) };
        button.Click += async (_, _) => await ExecuteUiAsync(handler);
        parent.Children.Add(button);
        intelligenceActions.Add(label, (button, handler, mutation, selection));
        return button;
    }

    private void InitializeIntelligence()
    {
        if (intelligenceInitialized) return;
        intelligenceInitialized = true;
        LearningPage.Children.Add(new TextBlock { Text = "Learning", Style = (Style)FindResource("PageTitle") });
        LearningPage.Children.Add(new TextBlock
        {
            Text = "See which algorithms helped, learn from checked work, and keep or restore the models that perform best. Current audit instructions, source evidence and financial verification always decide the final report.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 20)
        });
        var status = LearningSection("Current learning", "Choose a known company, enter the same company name used by an audit, or explicitly select your general learning workspace. The overview includes all companies in this local user and organization workspace.");
        status.Children.Add(intelligenceGeneralScope);
        intelligenceGeneralScope.Checked += (_, _) => IntelligenceCompanyChanged();
        intelligenceGeneralScope.Unchecked += (_, _) => IntelligenceCompanyChanged();
        LearningField(status, "Companies with learning history", intelligenceCompanyChoices);
        intelligenceCompanyChoices.SelectionChanged += (_, _) => SelectIntelligenceCompany();
        LearningField(status, "Company", intelligenceCompany);
        intelligenceCompany.TextChanged += (_, _) => IntelligenceCompanyChanged();
        status.Children.Add(intelligenceStatus);
        var statusButtons = new WrapPanel();
        intelligenceRefreshButton = LearningAction(statusButtons, "Refresh learning", () => RefreshIntelligenceAsync(), mutation: false);
        LearningAction(statusButtons, "Check learning", CheckIntelligenceAsync);
        status.Children.Add(statusButtons);
        status.Children.Add(new TextBlock
        {
            Text = "Check learning runs an isolated synthetic example with real fitting, prediction and model checks. It does not train on or add examples to company data.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        status.Children.Add(intelligenceActionStatus);

        var suggestions = LearningSection("Suggested next action", "The app can rank these existing actions using your earlier choices. Nothing runs until you click. Clicking a suggestion records that preference when automatic learning is on.");
        suggestions.Children.Add(intelligenceSuggestionStatus);
        suggestions.Children.Add(intelligenceSuggestionPanel);
        foreach (var (id, label) in IntelligenceSafeActions)
        {
            string action = id;
            var button = LearningAction(intelligenceSuggestionPanel, "Suggested: " + label,
                () => ChooseSuggestedIntelligenceActionAsync(action), selection: () => HasIntelligenceSuggestion(action));
            button.Visibility = Visibility.Collapsed;
            intelligenceSuggestionButtons.Add(action, button);
        }
        LearningAction(suggestions, "Suggest next action", () => ReadIntelligenceSuggestionsAsync(), mutation: false);

        var preferences = LearningSection("Learning preferences", "Saving applies to future learning. Refreshing status keeps your unsaved edits. Reload saved preferences only when you want to discard those edits.");
        foreach (var control in new[] { intelligenceEnabled, intelligenceAutoLearn, intelligenceAutoPromote, intelligenceAcceleration })
        { preferences.Children.Add(control); intelligencePreferenceControls.Add(control); }
        LearningField(preferences, "Organization workspace", intelligenceOrganization, true);
        LearningField(preferences, "Learning profile", intelligenceUser, true);
        preferences.Children.Add(new TextBlock { Text = "These labels separate learning within this local account. They do not sign in to a remote service.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        intelligenceMode.ItemsSource = new[]
        {
            new IntelligenceChoice("adaptive", "Let measured results guide the choice"),
            new IntelligenceChoice("single", "Choose one suitable algorithm"),
            new IntelligenceChoice("ensemble", "Combine suitable algorithms"),
            new IntelligenceChoice("sequence", "Use suitable algorithms in sequence")
        };
        intelligenceMode.SelectedIndex = 0;
        LearningField(preferences, "How algorithms are chosen", intelligenceMode, true);
        var limits = new StackPanel();
        LearningField(limits, "Time per learning request (milliseconds)", intelligenceRuntime, true);
        LearningField(limits, "Maximum items per request", intelligenceItems, true);
        LearningField(limits, "Maximum training examples", intelligenceTrainingSamples, true);
        LearningField(limits, "Minimum examples before training", intelligenceMinimumSamples, true);
        var budgets = new StackPanel();
        foreach (var field in IntelligenceBudgetFields)
        {
            var input = new TextBox(); intelligenceBudgets[field.Key] = input;
            LearningField(budgets, field.Label, input, true);
        }
        budgets.Children.Add(new TextBlock { Text = "Saved defaults work automatically. Change these limits only when this computer or workload needs them; the engine checks the supported ranges.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        limits.Children.Add(new Expander { Header = "Background learning, resources and source coverage", Content = budgets });
        preferences.Children.Add(new Expander { Header = "Learning resource limits", Content = limits, Margin = new Thickness(0, 10, 0, 5) });
        var preferenceButtons = new WrapPanel();
        LearningAction(preferenceButtons, "Save learning preferences", () => SaveIntelligencePreferencesAsync(false));
        LearningAction(preferenceButtons, "Reload saved learning preferences", () => RefreshIntelligenceAsync(true), mutation: false);
        preferences.Children.Add(preferenceButtons);

        var algorithms = LearningSection("Available algorithms", "Ready algorithms can run now. Awaiting evaluated model means the implementation is available but still needs enough approved examples and a model that passes evaluation. Active means an evaluated learned model can be used. Unavailable entries show the reason in Details.");
        algorithms.Children.Add(intelligenceAlgorithms);
        intelligenceAlgorithms.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceAlgorithm);
        LearningField(algorithms, "Learning job", intelligenceCapability);
        algorithms.Children.Add(intelligenceSelectedAlgorithm);
        LearningAction(algorithms, "Learn from verified examples", TrainIntelligenceAsync, selection: () => HasIntelligenceCompany);

        var events = LearningSection("Recorded choices and feedback", "Select a decision to see what ran and why. A usefulness rating helps future choices; it does not approve a financial answer.");
        events.Children.Add(intelligenceEvents);
        intelligenceEvents.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceEvent);
        LearningField(events, "Why was this choice useful or unhelpful? (optional)", intelligenceFeedback);
        var feedbackButtons = new WrapPanel();
        LearningAction(feedbackButtons, "This choice was useful", () => SubmitIntelligenceFeedbackAsync(1), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);
        LearningAction(feedbackButtons, "This choice was not useful", () => SubmitIntelligenceFeedbackAsync(0), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);
        events.Children.Add(feedbackButtons);

        var models = LearningSection("Saved learning models", "New models must pass evaluation before use. Details show the training population, held-out results and model identity. Restoring a model keeps the earlier versions available.");
        models.Children.Add(intelligenceModels);
        intelligenceModels.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceModel);
        var modelButtons = new WrapPanel();
        LearningAction(modelButtons, "Evaluate selected model", () => ChangeIntelligenceModelAsync("intelligence.evaluate"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Use selected model if checks pass", () => ChangeIntelligenceModelAsync("intelligence.promote"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Restore previous model", () => ChangeIntelligenceModelAsync("intelligence.rollback"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        models.Children.Add(modelButtons);

        var backup = LearningSection("Private learning backups", "Backups contain this company's private learning data. Imported learning must pass the engine's checks before activation. Audit workbooks and reports remain separate.");
        backup.Children.Add(intelligenceApproveImportedPreferences);
        backup.Children.Add(new TextBlock { Text = "Leave this off unless you reviewed the chosen file. Approving imported preferences never approves financial results or activates imported models.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        var backupButtons = new WrapPanel();
        LearningAction(backupButtons, "Export company learning", ExportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Import company learning", ImportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Forget company learning", ForgetIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Reclaim unused learning storage", CompactIntelligenceAsync, selection: () => HasIntelligenceCompany);
        backup.Children.Add(backupButtons);

        var libraries = LearningSection("Optional local ML libraries", "Import only a pack from a source you trust. Its Python and native libraries can run with your account's permissions. Import reads a local file, keeps libraries in private application data, and does not download anything or change the signed app files.");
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

        var advanced = LearningSection("Advanced learning settings", "The complete saved configuration includes algorithm parameters, disabled algorithms, local model assets and evaluation limits. Save here to apply the whole JSON object. The ordinary Save learning preferences button uses the simple controls above.");
        advanced.Children.Add(intelligenceAdvanced); intelligencePreferenceControls.Add(intelligenceAdvanced);
        LearningAction(advanced, "Save advanced learning settings", () => SaveIntelligencePreferencesAsync(true));
        var details = LearningSection("Details", "Select an algorithm, model or recorded choice to inspect its local evidence. This view does not send data to any service.");
        details.Children.Add(intelligenceDetails);
        RefreshIntelligenceAvailability();
    }

    private void RefreshIntelligenceAvailability()
    {
        if (!intelligenceInitialized) return;
        bool readable = ready && !closing && !intelligenceBusy && !intelligenceRefreshing;
        bool mutable = CanRunIdleOperation && intelligenceLoaded && !intelligenceBusy;
        foreach (var action in intelligenceActions.Values)
            action.Button.IsEnabled = (action.Mutation ? mutable : readable) && (action.Selection?.Invoke() ?? true);
        foreach (var control in intelligencePreferenceControls) control.IsEnabled = mutable;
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
        if (!CanRunIdleOperation || intelligenceBusy || !intelligenceLoaded)
            throw new InvalidOperationException("Finish or cancel the current audit or background change before changing learning. Read-only learning status remains available.");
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
        "Forget company learning", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes);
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
        var control = section == "models" ? intelligenceModels : intelligenceEvents;
        control.Focus(); control.BringIntoView();
    }
}
