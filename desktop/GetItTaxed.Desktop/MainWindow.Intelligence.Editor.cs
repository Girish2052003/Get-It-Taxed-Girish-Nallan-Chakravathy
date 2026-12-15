using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly CheckBox learningResourceAdaptation = new() { Content = "Adjust work to available memory and processing power" };
    private readonly CheckBox learningStrategies = new() { Content = "Use past outcomes to improve how the app chooses methods" };
    private readonly TextBlock learningScopeSummary = AliaHint("Loading local records…"), learningProgress = AliaHint(""),
        learningEditorStatus = AliaHint(""), learningJsonStatus = AliaHint(""), learningSuggestionHelp = AliaHint(""),
        learningAlgorithmHelp = AliaHint(""), learningModelHelp = AliaHint(""), learningEventHelp = AliaHint(""),
        learningBackupHelp = AliaHint("");
    private readonly StackPanel learningCompanies = new();
    private Expander learningJsonGroup = null!, learningDetailsGroup = null!;
    private bool learningApplying, learningFormEdited, learningJsonEdited, learningChecking, learningStale;
    private string learningOverview = "", learningFormJson = "";
    private Task? learningProbeClick;

    private void BuildLearningEditor()
    {
        var preferences = LearningSection("Learning settings",
            "Choose how this computer learns from checked work. Each audit still verifies the current files.");
        preferences.Children.Add(learningProgress);
        void Option(Panel panel, CheckBox box)
        {
            box.ContentTemplate = (DataTemplate)FindResource("WrappedOption");
            panel.Children.Add(box);
            intelligencePreferenceControls.Add(box);
        }
        Option(preferences, intelligenceEnabled);
        Option(preferences, intelligenceAutoLearn);
        Option(preferences, intelligenceAutoPromote);
        var tuning = OptionalSection(preferences, "Methods and resources",
            "These choices apply across audit modes. Keep the saved limits unless you want to change resource use.");
        Option(tuning, learningStrategies);
        Option(tuning, learningResourceAdaptation);
        Option(tuning, intelligenceAcceleration);
        intelligenceMode.ItemsSource = new[]
        {
            new IntelligenceChoice("adaptive", "Choose based on measured results"),
            new IntelligenceChoice("single", "Use one suitable method"),
            new IntelligenceChoice("ensemble", "Combine suitable methods"),
            new IntelligenceChoice("sequence", "Use methods in sequence")
        };
        LearningField(tuning, "How to choose a method", intelligenceMode, true);
        LearningField(tuning, "Time per request (milliseconds)", intelligenceRuntime, true);
        LearningField(tuning, "Maximum items per request", intelligenceItems, true);
        LearningField(tuning, "Minimum examples before training", intelligenceMinimumSamples, true);
        LearningField(tuning, "Maximum training examples", intelligenceTrainingSamples, true);
        var limits = OptionalSection(tuning, "Background work and source coverage");
        foreach (var field in IntelligenceBudgetFields)
        {
            var input = new TextBox();
            intelligenceBudgets[field.Key] = input;
            LearningField(limits, field.Label, input, true);
        }
        var identity = OptionalSection(preferences, "Organization and profile",
            "Changing either name switches the local workspace for learning and audit memory. Your existing records stay with the original profile.");
        LearningField(identity, "Organization", intelligenceOrganization, true);
        LearningField(identity, "Learning profile", intelligenceUser, true);

        var actions = new WrapPanel();
        LearningAction(actions, "Save learning preferences", () => SaveLearningEditorAsync(false)).Style = (Style)FindResource("PrimaryButton");
        LearningAction(actions, "Reload saved learning preferences", () => RefreshIntelligenceAsync(true), mutation: false);
        preferences.Children.Add(actions);
        preferences.Children.Add(learningEditorStatus);

        var json = OptionalSection(preferences, "Advanced settings · JSON", out learningJsonGroup,
            "The editor starts with the form values. Check the JSON without saving, then save to apply the edited fields. Keep passwords and API keys out of learning settings.");
        AdaptiveName(intelligenceAdvanced, "Advanced learning settings JSON");
        intelligenceAdvanced.VerticalContentAlignment = VerticalAlignment.Top;
        intelligenceAdvanced.TextWrapping = TextWrapping.NoWrap;
        intelligenceAdvanced.HorizontalScrollBarVisibility = ScrollBarVisibility.Auto;
        json.Children.Add(intelligenceAdvanced);
        var buttons = new WrapPanel();
        LearningAction(buttons, "Validate JSON", ValidateLearningJsonAsync, mutation: false);
        LearningAction(buttons, "Save advanced learning settings", () => SaveLearningEditorAsync(true));
        LearningAction(buttons, "Discard JSON edits", () =>
        {
            intelligenceAdvanced.Text = learningFormJson;
            return Task.CompletedTask;
        }, mutation: false, selection: () => learningJsonEdited);
        json.Children.Add(buttons);
        json.Children.Add(learningJsonStatus);
        foreach (var field in intelligencePreferenceControls)
        {
            if (field is CheckBox option)
            {
                option.Checked += (_, _) => LearningFormChanged();
                option.Unchecked += (_, _) => LearningFormChanged();
            }
            if (field is TextBox input) input.TextChanged += (_, _) => LearningFormChanged();
            if (field is ComboBox choice) choice.SelectionChanged += (_, _) => LearningFormChanged();
        }
        intelligenceAdvanced.TextChanged += (_, _) =>
        {
            if (learningApplying) return;
            learningJsonEdited = intelligenceAdvanced.Text != learningFormJson;
            learningJsonStatus.Text = learningJsonEdited ? "Unsaved JSON. Validate it or discard your edits to return to the form." : "";
            RefreshIntelligenceAvailability();
        };
    }

    private void FinishLoadingLearningEditor()
    {
        learningFormJson = intelligenceAdvanced.Text;
        learningFormEdited = learningJsonEdited = learningApplying = learningStale = false;
        learningJsonStatus.Text = "";
        learningEditorStatus.Text = "Showing saved preferences. Reload discards unsaved edits.";
    }

    private bool ShouldLoadLearningEditor(JsonObject config, bool reload)
    {
        if (reload || intelligenceSavedConfig.Count == 0) return true;
        bool changed = !JsonNode.DeepEquals(config, intelligenceSavedConfig);
        if (!learningFormEdited && !learningJsonEdited) return !intelligenceLoaded || changed;
        // A privacy or tuning change on another page must neither erase a draft
        // nor allow it to overwrite newer saved choices.
        intelligenceLoaded = true;
        learningStale = changed;
        return false;
    }

    private void LearningFormChanged()
    {
        if (learningApplying || !intelligenceLoaded || learningJsonEdited) return;
        learningFormEdited = true;
        try
        {
            var draft = ReadIntelligencePreferences(false);
            learningFormEdited = !JsonNode.DeepEquals(draft, intelligenceSavedConfig);
            learningApplying = true;
            intelligenceAdvanced.Text = draft.ToJsonString(JsonFields.Indented);
            learningFormJson = intelligenceAdvanced.Text;
            learningJsonStatus.Text = "";
            learningEditorStatus.Text = learningFormEdited
                ? "Unsaved preferences. Save to apply or reload to discard them."
                : "Showing saved preferences.";
        }
        catch (UserInputException ex)
        {
            learningEditorStatus.Text = UserMessage(ex);
            learningJsonStatus.Text = "Showing the last complete form. Correct the unfinished field to update the JSON.";
        }
        finally { learningApplying = false; }
    }

    private JsonObject LearningChanges(bool advanced)
    {
        var draft = ReadIntelligencePreferences(advanced);
        if (advanced && intelligenceSavedConfig.Any(pair => !draft.ContainsKey(pair.Key)))
            throw new UserInputException("Keep all saved fields in the JSON. Discard JSON edits to restore the complete form.");
        // Send only intentional edits, never a stale copy of a permission or asset.
        var changes = new JsonObject();
        foreach (var (key, value) in draft)
            if (!intelligenceSavedConfig.ContainsKey(key) || !JsonNode.DeepEquals(intelligenceSavedConfig[key], value))
                changes[key] = value?.DeepClone();
        return changes;
    }

    private async Task ValidateLearningJsonAsync()
    {
        learningChecking = true;
        RefreshIntelligenceAvailability();
        learningJsonStatus.Text = "Checking the settings on this computer…";
        try
        {
            var changes = LearningChanges(true);
            var result = await RequestAsync("intelligence.validate", new JsonObject { ["config"] = changes });
            if (!result.Flag("valid")) throw new UserInputException("The engine could not validate the settings.");
            learningJsonStatus.Text = changes.Count == 0 ? "Valid JSON. No changes to save."
                : $"Valid settings. Nothing saved. Changed fields · {string.Join(", ", changes.Select(pair => pair.Key))}";
        }
        catch (Exception ex) when (IsUiException(ex))
        {
            learningJsonStatus.Text = "Validation failed. " + UserMessage(ex);
            throw;
        }
        finally { learningChecking = false; RefreshIntelligenceAvailability(); }
    }

    private async Task SaveLearningEditorAsync(bool advanced)
    {
        var status = advanced ? learningJsonStatus : learningEditorStatus;
        try
        {
            if (learningStale) throw new UserInputException("Saved choices changed elsewhere. Review your edits, then reload the saved preferences.");
            var changes = LearningChanges(advanced);
            if (changes.Count == 0)
            {
                LoadIntelligencePreferences(intelligenceSavedConfig);
                status.Text = "No changes to save.";
                return;
            }
            status.Text = "Checking and saving learning settings…";
            await SaveIntelligencePreferencesAsync(advanced, changes);
            status.Text = "Learning settings saved. The form and JSON show the saved values.";
            if (aliaLoaded && !aliaDirty) aliaDraftLoaded = false;
        }
        catch (Exception ex) when (IsUiException(ex))
        {
            status.Text = UserMessage(ex);
            throw;
        }
    }

    private void RenderLearningOverview(JsonObject status)
    {
        var counts = status["counts"];
        var scope = status["scope"];
        var overview = new JsonObject();
        foreach (var key in new[] { "enabled", "scope", "counts", "namespace_counts", "last_decision", "background", "worker_startup" })
            overview[key] = status[key]?.DeepClone();
        bool showingOverview = learningOverview.Length == 0 || intelligenceDetails.Text == learningOverview;
        learningOverview = LearningDetails(overview);
        if (showingOverview) intelligenceDetails.Text = learningOverview;
        string name = scope.Text("company").Length > 0 ? scope.Text("company") : "General workspace";
        learningScopeSummary.Text = $"{name} · {counts.NumberText("decisions", "unknown")} choices · "
            + $"{counts.NumberText("feedback", "unknown")} ratings and outcomes · {counts.NumberText("active_models", "unknown")} active models";
        if (status["last_decision"] is JsonObject decision && decision.Text("summary").Length > 0)
            learningScopeSummary.Text += "\nLatest choice · " + decision.Text("summary");
        bool anyCompanies = intelligenceCompanyChoices.Items.Count > 0;
        WsVisible(learningCompanies, anyCompanies);
        if (!anyCompanies) learningScopeSummary.Text += "\nNo company history yet. You can enter a company below.";
        if (!HasIntelligenceCompany) learningScopeSummary.Text += "\nTo train, rate or manage backups, select the general workspace or a company.";
    }

    private string LearningBusyReason()
    {
        if (closing) return "The app is closing.";
        if (!ready) return "Waiting for the local audit engine. If disconnected, choose Reconnect.";
        if (AuditOwnsWorkspace) return "An audit is active or changing settings. You can review records now and save changes after it finishes.";
        if (memoryBusy) return "An audit memory action is in progress.";
        if (intelligenceBusy || aliaBusy) return "A learning action is in progress.";
        if (mlProvisioningBusy || mlProvisioningRunning || localModelsBusy) return "Wait for the current model or learning tool operation to finish.";
        if (runningModelProbe) return "Wait for the model check to finish.";
        if (maintenanceBusy) return "Wait for maintenance to finish.";
        if (savingSettings) return "Settings are being saved.";
        if (correctionBusy) return "Wait for the report review to finish.";
        if (workspaceBusy) return "Wait for the workspace task to finish.";
        return "";
    }

    private static void ExplainLearningControl(Control control, bool enabled, string reason)
    {
        control.IsEnabled = enabled;
        string help = enabled ? "" : reason;
        if (AutomationProperties.GetHelpText(control) == help) return;
        AutomationProperties.SetHelpText(control, help);
        ToolTipService.SetShowOnDisabled(control, true);
        control.ToolTip = enabled ? null : help;
    }

    private void RefreshLearningEditor(bool readable, bool mutable)
    {
        string wait = LearningBusyReason();
        if (wait.Length == 0 && behaviorSaving) wait = "Saving your activity choices…";
        if (wait.Length == 0 && !intelligenceLoaded)
            wait = intelligenceRefreshing ? "Loading learning settings…" : "Choose Refresh learning to load the settings.";
        const string stale = "Saved settings changed elsewhere. Review your edits and reload before saving.";
        const string json = "Save or discard the edits in Advanced settings to return to the form.";
        bool canEdit = readable && intelligenceLoaded && !learningChecking;
        string editorReason = learningChecking ? "Checking the JSON…" : learningStale ? stale : wait.Length > 0 ? wait : learningJsonEdited ? json : "";
        learningProgress.Text = editorReason;
        WsVisible(learningProgress, editorReason.Length > 0);
        foreach (var field in intelligencePreferenceControls)
            ExplainLearningControl(field, canEdit && !learningJsonEdited && !learningStale, editorReason);
        intelligenceAdvanced.IsReadOnly = !canEdit || learningStale;
        bool scope = HasIntelligenceCompany && intelligenceTenantKey.Length > 0;
        string needScope = HasIntelligenceCompany ? "Choose Refresh learning to load this workspace." : "Select the general workspace or a company in Learning history first.";
        string selection = !mutable ? wait : !scope ? needScope : "";
        bool disabled = intelligenceLoaded && !intelligenceSavedConfig.Flag("enabled");
        const string off = "Turn on learning and save the settings before training or rating a choice.";
        learningSuggestionHelp.Text = wait;
        WsVisible(learningSuggestionHelp, wait.Length > 0 && intelligenceSuggestionPanel.Children.Count > 0);
        learningBackupHelp.Text = selection;
        WsVisible(learningBackupHelp, selection.Length > 0);
        learningAlgorithmHelp.Text = selection.Length > 0 ? selection : disabled ? off : "Select a method to inspect its availability in Technical details.";
        learningEventHelp.Text = intelligenceEvents.Items.Count == 0 ? "No recorded choices in this workspace yet."
            : selection.Length > 0 ? selection : disabled ? off : HasIntelligenceDecision ? "This decision is ready to rate." : "Select a decision to rate it. Other records are for review.";
        learningModelHelp.Text = intelligenceModels.Items.Count == 0 ? "No models saved here yet. Training needs enough verified examples."
            : selection.Length > 0 ? selection : HasIntelligenceModel ? "The selected model can be evaluated." : "Select a model to see available actions.";
        WsVisible(intelligenceEvents, intelligenceEvents.Items.Count > 0);
        WsVisible(intelligenceModels, intelligenceModels.Items.Count > 0);
        foreach (var (name, action) in intelligenceActions)
        {
            bool enabled = action.Mutation ? mutable : readable;
            string reason = wait;
            switch (name)
            {
                case "Save learning preferences":
                case "Save advanced learning settings":
                    enabled &= !learningChecking && !learningStale && (!learningJsonEdited || name == "Save advanced learning settings");
                    reason = editorReason;
                    break;
                case "Validate JSON":
                case "Discard JSON edits":
                    enabled &= canEdit && !learningStale;
                    reason = learningStale ? stale : learningChecking ? "Checking the JSON…" : "There are no JSON edits to discard.";
                    break;
                case "Reload saved learning preferences":
                case "Refresh learning":
                case "Suggest next action":
                    enabled &= !intelligenceRefreshing && !learningChecking;
                    if (intelligenceRefreshing) reason = "Reading local learning records…";
                    break;
                case "Show current overview":
                    reason = "Refresh learning to load the overview.";
                    break;
                case "Learn from verified examples":
                case "This choice was useful":
                case "This choice was not useful":
                    enabled &= !disabled;
                    if (disabled) reason = off;
                    break;
            }
            if (enabled && name == "Learn from verified examples" && !scope)
            {
                enabled = false;
                reason = needScope;
            }
            if (enabled && action.Selection is not null && !action.Selection())
            {
                enabled = false;
                if (action.Mutation) reason = !scope ? needScope : name.StartsWith("This choice", StringComparison.Ordinal)
                    ? learningEventHelp.Text : learningModelHelp.Text;
            }
            ExplainLearningControl(action.Button, enabled, reason);
        }
    }
}
