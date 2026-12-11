using Avalonia.Controls;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly CheckBox intelligenceEnabled = Check("Use learning to help with audits");
    private readonly CheckBox intelligenceAutoLearn = Check("Learn automatically from verified work and approved feedback");
    private readonly CheckBox intelligenceAutoPromote = Check("Use improved models automatically after they pass evaluation");
    private readonly CheckBox intelligenceAcceleration = Check("Use a compatible local GPU when its checks and resource limits pass");
    private readonly CheckBox intelligenceSelectedAlgorithm = Check("Train only the selected algorithm");
    private readonly CheckBox intelligenceGeneralScope = Check("Use my general learning workspace (no company)");
    private readonly CheckBox intelligenceApproveImportedPreferences = Check("I reviewed the usefulness ratings in the file I will import");
    private readonly TextBox intelligenceCompany = Input(), intelligenceOrganization = Input(), intelligenceUser = Input();
    private readonly TextBox intelligenceRuntime = Input(), intelligenceItems = Input(), intelligenceTrainingSamples = Input(), intelligenceMinimumSamples = Input();
    private readonly Dictionary<string, TextBox> intelligenceBudgets = new(StringComparer.Ordinal);
    private readonly TextBox intelligenceLibraryPath = Input(), intelligenceLibraryHash = Input();
    private readonly ComboBox intelligenceMode = new(), intelligenceCapability = new(), intelligenceCompanyChoices = new();
    private readonly TextBlock intelligenceStatus = Hint(""), intelligenceActionStatus = Hint("");
    private readonly TextBlock intelligenceLibraryStatus = Hint("");
    private readonly TextBlock intelligenceSuggestionStatus = Hint("");
    private readonly WrapPanel intelligenceSuggestionPanel = new();
    private readonly Dictionary<string, Button> intelligenceSuggestionButtons = new();
    private readonly ListBox intelligenceAlgorithms = new() { MinHeight = 120, MaxHeight = 260 };
    private readonly ListBox intelligenceModels = new() { MinHeight = 100, MaxHeight = 220 };
    private readonly ListBox intelligenceEvents = new() { MinHeight = 100, MaxHeight = 220 };
    private readonly TextBox intelligenceFeedback = Input(multiline: true), intelligenceAdvanced = Input(multiline: true), intelligenceDetails = Readout(220);
    private readonly List<Button> intelligenceMutationButtons = [];
    private readonly List<Control> intelligencePreferenceControls = [];
    private Button? intelligenceRefreshButton;
    private bool intelligenceInitialized;
    private bool IntelligenceProbe => probe;
    private bool IntelligenceMutationButtonsEnabled => intelligenceMutationButtons.Any(button => button.IsEnabled);
    private bool IntelligenceReadButtonEnabled => intelligenceRefreshButton?.IsEnabled is true;
    private bool IntelligenceIdle => Idle && !savingSettings && !localJobRunning && !discoveryBusy && !memoryBusy && !intelligenceBusy;

    private Button LearningAction(Panel parent, string label, Func<Task> action, bool mutation = true, Func<bool>? selection = null)
    {
        Func<Task> handler = mutation ? () => RunIntelligenceMutationAsync(action) : action;
        var button = Action(parent, label, handler,
            () => (mutation ? IntelligenceIdle && intelligenceLoaded : ready && !closing && !intelligenceBusy && !intelligenceRefreshing)
                && (selection?.Invoke() ?? true));
        if (mutation) intelligenceMutationButtons.Add(button);
        return button;
    }

    private void LearningField(Panel parent, string label, Control control, bool preference = false)
    {
        Field(parent, label, control);
        if (preference) intelligencePreferenceControls.Add(control);
    }

    private void BuildIntelligencePage()
    {
        intelligenceInitialized = true;
        var page = Page("Learning", "Learning", "See which algorithms helped, learn from checked work, and keep or restore the models that perform best. Current audit instructions, source evidence and financial verification always decide the final report.");
        BuildAliaDashboard(page);
        var status = Section(page, "Current learning", "Choose a known company, enter the same company name used by an audit, or explicitly select your general learning workspace. The overview includes all companies in this local user and organization workspace.");
        status.Children.Add(intelligenceGeneralScope);
        intelligenceGeneralScope.IsCheckedChanged += (_, _) => IntelligenceCompanyChanged();
        LearningField(status, "Companies with learning history", intelligenceCompanyChoices);
        intelligenceCompanyChoices.SelectionChanged += (_, _) => SelectIntelligenceCompany();
        LearningField(status, "Company", intelligenceCompany);
        intelligenceCompany.TextChanged += (_, _) => IntelligenceCompanyChanged();
        status.Children.Add(intelligenceStatus);
        var statusButtons = Row(status);
        intelligenceRefreshButton = LearningAction(statusButtons, "Refresh learning", () => RefreshIntelligenceAsync(), mutation: false);
        LearningAction(statusButtons, "Check learning", CheckIntelligenceAsync);
        status.Children.Add(Hint("Check learning runs an isolated synthetic example with real fitting, prediction and model checks. It does not train on or add examples to company data."));
        status.Children.Add(intelligenceActionStatus);

        var suggestions = Section(page, "Suggested next action", "The app can rank these existing actions using your earlier choices. Nothing runs until you click. Clicking a suggestion records that preference when automatic learning is on.");
        suggestions.Children.Add(intelligenceSuggestionStatus);
        suggestions.Children.Add(intelligenceSuggestionPanel);
        foreach (var (id, label) in IntelligenceSafeActions)
        {
            string action = id;
            var button = LearningAction(intelligenceSuggestionPanel, "Suggested: " + label,
                () => ChooseSuggestedIntelligenceActionAsync(action), selection: () => HasIntelligenceSuggestion(action));
            button.IsVisible = false;
            intelligenceSuggestionButtons.Add(action, button);
        }
        LearningAction(Row(suggestions), "Suggest next action", () => ReadIntelligenceSuggestionsAsync(), mutation: false);

        var preferences = Section(page, "Learning preferences", "Saving applies to future learning. Refreshing status keeps your unsaved edits. Reload saved preferences only when you want to discard those edits.");
        foreach (var control in new[] { intelligenceEnabled, intelligenceAutoLearn, intelligenceAutoPromote, intelligenceAcceleration })
        { preferences.Children.Add(control); intelligencePreferenceControls.Add(control); }
        LearningField(preferences, "Organization workspace", intelligenceOrganization, true);
        LearningField(preferences, "Learning profile", intelligenceUser, true);
        preferences.Children.Add(Hint("These labels separate learning within this local account. They do not sign in to a remote service."));
        intelligenceMode.ItemsSource = new[]
        {
            new IntelligenceChoice("adaptive", "Let measured results guide the choice"),
            new IntelligenceChoice("single", "Choose one suitable algorithm"),
            new IntelligenceChoice("ensemble", "Combine suitable algorithms"),
            new IntelligenceChoice("sequence", "Use suitable algorithms in sequence")
        };
        intelligenceMode.SelectedIndex = 0;
        LearningField(preferences, "How algorithms are chosen", intelligenceMode, true);
        var limits = new StackPanel { Spacing = 8 };
        LearningField(limits, "Time per learning request (milliseconds)", intelligenceRuntime, true);
        LearningField(limits, "Maximum items per request", intelligenceItems, true);
        LearningField(limits, "Maximum training examples", intelligenceTrainingSamples, true);
        LearningField(limits, "Minimum examples before training", intelligenceMinimumSamples, true);
        var budgets = new StackPanel { Spacing = 6 };
        foreach (var field in IntelligenceBudgetFields)
        {
            var input = Input(); intelligenceBudgets[field.Key] = input;
            LearningField(budgets, field.Label, input, true);
        }
        budgets.Children.Add(Hint("Saved defaults work automatically. Change these limits only when this computer or workload needs them; the engine checks the supported ranges."));
        limits.Children.Add(new Expander { Header = "Background learning, resources and source coverage", Content = budgets });
        preferences.Children.Add(new Expander { Header = "Learning resource limits", Content = limits });
        var preferenceButtons = Row(preferences);
        LearningAction(preferenceButtons, "Save learning preferences", () => SaveIntelligencePreferencesAsync(false));
        LearningAction(preferenceButtons, "Reload saved learning preferences", () => RefreshIntelligenceAsync(true), mutation: false);

        var algorithms = Section(page, "Available algorithms", "Ready algorithms can run now. Awaiting evaluated model means the implementation is available but still needs enough approved examples and a model that passes evaluation. Active means an evaluated learned model can be used. Unavailable entries show the reason in Details.");
        algorithms.Children.Add(intelligenceAlgorithms);
        intelligenceAlgorithms.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceAlgorithm);
        LearningField(algorithms, "Learning job", intelligenceCapability);
        algorithms.Children.Add(intelligenceSelectedAlgorithm);
        LearningAction(Row(algorithms), "Learn from verified examples", TrainIntelligenceAsync, selection: () => HasIntelligenceCompany);

        var events = Section(page, "Recorded choices and feedback", "Select a decision to see what ran and why. A usefulness rating helps future choices; it does not approve a financial answer.");
        events.Children.Add(intelligenceEvents);
        intelligenceEvents.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceEvent);
        LearningField(events, "Why was this choice useful or unhelpful? (optional)", intelligenceFeedback);
        var feedbackButtons = Row(events);
        LearningAction(feedbackButtons, "This choice was useful", () => SubmitIntelligenceFeedbackAsync(1), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);
        LearningAction(feedbackButtons, "This choice was not useful", () => SubmitIntelligenceFeedbackAsync(0), selection: () => HasIntelligenceCompany && HasIntelligenceDecision);

        var models = Section(page, "Saved learning models", "New models must pass evaluation before use. Details show the training population, held-out results and model identity. Restoring a model keeps the earlier versions available.");
        models.Children.Add(intelligenceModels);
        intelligenceModels.SelectionChanged += (_, _) => ShowIntelligenceDetails(SelectedIntelligenceModel);
        var modelButtons = Row(models);
        LearningAction(modelButtons, "Evaluate selected model", () => ChangeIntelligenceModelAsync("intelligence.evaluate"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Use selected model if checks pass", () => ChangeIntelligenceModelAsync("intelligence.promote"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);
        LearningAction(modelButtons, "Restore previous model", () => ChangeIntelligenceModelAsync("intelligence.rollback"), selection: () => HasIntelligenceCompany && HasIntelligenceModel);

        var backup = Section(page, "Private learning backups", "Backups contain this company's private learning data. Imported learning must pass the engine's checks before activation. Audit workbooks and reports remain separate.");
        backup.Children.Add(intelligenceApproveImportedPreferences);
        backup.Children.Add(Hint("Leave this off unless you reviewed the chosen file. Approving imported preferences never approves financial results or activates imported models."));
        var backupButtons = Row(backup);
        LearningAction(backupButtons, "Export company learning", ExportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Import company learning", ImportIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Forget company learning", ForgetIntelligenceAsync, selection: () => HasIntelligenceCompany);
        LearningAction(backupButtons, "Reclaim unused learning storage", CompactIntelligenceAsync, selection: () => HasIntelligenceCompany);

        var libraries = Section(page, "Optional local ML libraries", "Import only a pack from a source you trust. Its Python and native libraries can run with your account's permissions. Import reads a local file, keeps libraries in private application data, and does not download anything or change the signed app files.");
        LearningField(libraries, "Local ML library pack", intelligenceLibraryPath);
        LearningField(libraries, "Expected SHA-256 from a trusted source (optional)", intelligenceLibraryHash);
        libraries.Children.Add(Hint("Without an expected hash, the recorded hash identifies the file but does not establish who published it. Model weights and algorithm settings remain separate choices."));
        var libraryButtons = Row(libraries);
        LearningAction(libraryButtons, "Find suitable optional ML packs", OpenMlProvisioningAsync, mutation: false);
        LearningAction(libraryButtons, "Choose ML library pack", ChooseIntelligenceLibraryAsync, mutation: false);
        LearningAction(libraryButtons, "Show library packs", ShowIntelligenceRuntimeAsync, mutation: false);
        LearningAction(libraryButtons, "Import ML library pack", ImportIntelligenceLibraryAsync);
        libraries.Children.Add(intelligenceLibraryStatus);

        var advanced = Section(page, "Advanced learning settings", "The complete saved configuration includes algorithm parameters, disabled algorithms, local model assets and evaluation limits. Save here to apply the whole JSON object. The ordinary Save learning preferences button uses the simple controls above.");
        intelligenceAdvanced.MinHeight = 240; intelligenceAdvanced.MaxHeight = 420;
        advanced.Children.Add(intelligenceAdvanced); intelligencePreferenceControls.Add(intelligenceAdvanced);
        LearningAction(Row(advanced), "Save advanced learning settings", () => SaveIntelligencePreferencesAsync(true));
        var details = Section(page, "Details", "Select an algorithm, model or recorded choice to inspect its local evidence. This view does not send data to any service.");
        details.Children.Add(intelligenceDetails);
        refreshers["Learning"] = () => RefreshIntelligenceAsync();
    }

    private void RefreshIntelligencePreferenceAvailability()
    {
        if (!intelligenceInitialized) return;
        foreach (var control in intelligencePreferenceControls) control.IsEnabled = IntelligenceIdle && intelligenceLoaded;
        intelligenceGeneralScope.IsEnabled = intelligenceCompanyChoices.IsEnabled = ready && !closing && !intelligenceBusy;
        intelligenceCompany.IsEnabled = ready && !closing && !intelligenceBusy && intelligenceGeneralScope.IsChecked is not true;
        intelligenceApproveImportedPreferences.IsEnabled = IntelligenceIdle && intelligenceLoaded;
        intelligenceCapability.IsEnabled = intelligenceSelectedAlgorithm.IsEnabled = IntelligenceIdle && intelligenceLoaded;
        intelligenceLibraryPath.IsEnabled = intelligenceLibraryHash.IsEnabled = ready && !closing && !intelligenceBusy;
        intelligenceAlgorithms.IsEnabled = intelligenceModels.IsEnabled = intelligenceEvents.IsEnabled = ready && !closing && !intelligenceBusy && !intelligenceRefreshing;
    }
    private void RefreshIntelligenceAvailability() => RefreshActions();
    private void RefreshIntelligenceApplicationAvailability() => RefreshActions();
    private void RequireIntelligenceIdle()
    {
        if (!IntelligenceIdle || !intelligenceLoaded)
            throw new InvalidOperationException("Finish or cancel the current audit or background change before changing learning. Read-only learning status remains available.");
    }
    private Task OpenIntelligencePageAsync() => NavigateAsync("Learning");
    private Task InvokeIntelligenceBindingAsync(string label) => InvokeBindingAsync(label);
    private Task<string?> ChooseIntelligenceExportAsync() => SavePathAsync("Export private company learning", "GetItTaxed-Learning-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".json", "json");
    private async Task<string?> ChooseIntelligenceImportAsync()
    {
        string[] paths = await PickFilesAsync("Import private company learning", ["*.json"]);
        return paths.FirstOrDefault();
    }
    private Task<bool> ConfirmForgetIntelligenceAsync(string company) => ConfirmAsync("Forget company learning?",
        "Forget saved models, choices and feedback for " + (company.Length == 0 ? "your general learning" : company) + " in this workspace? Original audit workbooks and reports remain available.");
    private async Task<string?> ChooseIntelligenceLibraryPackAsync()
    {
        string[] paths = await PickFilesAsync("Choose a trusted local ML library pack", ["*.zip", "*.gitml"]);
        return paths.FirstOrDefault();
    }
    private void ShowIntelligenceSuggestions(IEnumerable<string> actions)
    {
        intelligenceSuggestionPanel.Children.Clear();
        foreach (var button in intelligenceSuggestionButtons.Values) button.IsVisible = false;
        foreach (string action in actions)
            if (intelligenceSuggestionButtons.TryGetValue(action, out var button))
            { button.IsVisible = true; intelligenceSuggestionPanel.Children.Add(button); }
    }
    private void FocusIntelligenceSection(string section)
    {
        var control = section == "models" ? intelligenceModels : intelligenceEvents;
        control.Focus(); control.BringIntoView();
    }
}
