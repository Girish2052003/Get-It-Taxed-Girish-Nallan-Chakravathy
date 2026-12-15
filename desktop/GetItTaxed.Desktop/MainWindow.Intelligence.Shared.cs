using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

// Shared by WPF and Avalonia. This file owns request correlation, draft
// preservation and lifecycle actions; the two view builders contain only
// framework-specific controls and dialogs.
public partial class MainWindow
{
    private bool intelligenceBusy, intelligenceRefreshing, intelligenceLoaded;
    private long intelligenceRevision;
    private readonly SemaphoreSlim intelligenceRefreshGate = new(1, 1);
    private DateTime intelligenceLastRead = DateTime.MinValue;
    private JsonObject intelligenceSavedConfig = new();
    private JsonObject intelligenceLastCheck = new();
    private JsonObject intelligenceLastRuntimeStatus = new();
    private JsonObject intelligenceRecommendation = new();
    private string intelligenceRecommendationCompany = "", intelligenceRecommendationTenant = "";
    private DateTime intelligenceLastSuggestion = DateTime.MinValue;
    private static readonly IReadOnlyDictionary<string, string> IntelligenceSafeActions = new Dictionary<string, string>
    {
        ["review_decisions"] = "Review recorded choices",
        ["review_models"] = "Review saved models",
        ["train"] = "Learn from checked examples",
        ["check_learning"] = "Run the learning check"
    };
    private static readonly (string Key, string Label, bool AllowZero)[] IntelligenceBudgetFields =
    [
        ("worker_startup_timeout_ms", "Time to start a local learning worker (milliseconds)", false),
        ("training_timeout_ms", "Time per training job (milliseconds)", false),
        ("background_idle_seconds", "App idle time before training (seconds)", false),
        ("background_poll_seconds", "Background check interval (seconds)", false),
        ("background_max_cpu_percent", "Defer training above CPU use (percent)", false),
        ("background_min_battery_percent", "Defer training below battery charge (percent)", true),
        ("background_min_memory_mb", "Free memory required for background work (MiB)", false),
        ("background_retry_seconds", "Delay before retrying interrupted training (seconds)", false),
        ("background_max_attempts", "Maximum automatic attempts per training job", false),
        ("max_memory_mb", "Learning memory budget (MiB)", false),
        ("memory_reserve_mb", "Memory reserved for other work (MiB)", true),
        ("max_vram_mb", "Maximum GPU memory for local learning (MiB)", false),
        ("vram_reserve_mb", "GPU memory reserved for other work (MiB)", true),
        ("gpu_min_batch_items", "Minimum text items before trying a GPU", false),
        ("sample_rows_per_table", "Representative rows per source table", false),
        ("source_scan_rows", "Source rows scanned per incremental pass", false),
        ("source_index_max_items", "Maximum items retained in the source index", false),
        ("source_index_timeout_ms", "Time per source indexing pass (milliseconds)", false),
        ("strategy_max_candidates", "Maximum strategy candidates per evaluation", false),
        ("max_events", "Maximum retained learning events per workspace", false)
    ];
    private string intelligenceTenantKey = "";
    private bool intelligenceApplyingCompanyChoices;
    private Func<Task>? beforeIntelligenceApplyProbeSnapshot;
    private IntelligenceEntry[] intelligenceAlgorithmRows = [], intelligenceModelRows = [], intelligenceEventRows = [];

    private sealed record IntelligenceChoice(string Id, string Label)
    {
        public override string ToString() => Label;
    }
    private sealed record IntelligenceEntry(JsonObject Value, string Company, string TenantKey, string Label)
    {
        public string Id => Value.Text("id");
        public override string ToString() => Label;
    }

    private string IntelligenceCompany => intelligenceGeneralScope.IsChecked is true ? "" : (intelligenceCompany.Text ?? "").Trim();
    private string IntelligenceCapability => (intelligenceCapability.SelectedItem as IntelligenceChoice)?.Id ?? "";
    private IntelligenceEntry? SelectedIntelligenceModel => intelligenceModels.SelectedItem as IntelligenceEntry;
    private IntelligenceEntry? SelectedIntelligenceEvent => intelligenceEvents.SelectedItem as IntelligenceEntry;
    private IntelligenceEntry? SelectedIntelligenceAlgorithm => intelligenceAlgorithms.SelectedItem as IntelligenceEntry;
    private bool HasIntelligenceCompany => IntelligenceCompany.Length > 0 || intelligenceGeneralScope.IsChecked is true;
    private bool HasIntelligenceModel => SelectedIntelligenceModel is { } row && IntelligenceRowIsCurrent(row);
    private bool HasIntelligenceDecision => SelectedIntelligenceEvent is { } row && IntelligenceRowIsCurrent(row)
        && row.Value.Text("kind") == "decision";

    private bool IntelligenceRowIsCurrent(IntelligenceEntry row) => row.Company == IntelligenceCompany
        && row.TenantKey == intelligenceTenantKey;

    private JsonObject IntelligenceParameters(bool companyRequired = false)
    {
        string company = IntelligenceCompany;
        if (companyRequired && !HasIntelligenceCompany)
            throw new UserInputException("Enter the company used by the audit, or explicitly select your general learning workspace.");
        return company.Length == 0 && intelligenceGeneralScope.IsChecked is not true ? new JsonObject() : new JsonObject { ["company"] = company };
    }

    private void SelectIntelligenceCompany()
    {
        if (intelligenceApplyingCompanyChoices || intelligenceCompanyChoices.SelectedItem is not string company) return;
        intelligenceGeneralScope.IsChecked = false;
        intelligenceCompany.Text = company;
    }

    private void IntelligenceCompanyChanged()
    {
        intelligenceRevision++;
        intelligenceTenantKey = "";
        ClearIntelligenceSuggestions();
        intelligenceLastRead = DateTime.MinValue;
        intelligenceAlgorithms.ItemsSource = Array.Empty<IntelligenceEntry>();
        intelligenceModels.ItemsSource = Array.Empty<IntelligenceEntry>();
        intelligenceEvents.ItemsSource = Array.Empty<IntelligenceEntry>();
        intelligenceStatus.Text = "The workspace changed. Choose Refresh learning to load its records now.";
#if WINDOWS
        learningOverview = "";
        learningScopeSummary.Text = intelligenceStatus.Text;
        intelligenceActionStatus.Text = "";
        intelligenceApproveImportedPreferences.IsChecked = false;
        intelligenceFeedback.Clear();
#endif
        intelligenceDetails.Text = intelligenceStatus.Text;
        RefreshIntelligenceAvailability();
    }

    private void ClearIntelligenceSuggestions()
    {
        intelligenceRecommendation = new JsonObject();
        intelligenceRecommendationCompany = intelligenceRecommendationTenant = "";
        intelligenceLastSuggestion = DateTime.MinValue;
        ShowIntelligenceSuggestions(Array.Empty<string>());
        intelligenceSuggestionStatus.Text = "Refresh suggestions for the current learning workspace.";
    }

    private async Task RefreshIntelligenceAsync(bool reloadPreferences = false, bool suggestions = true)
    {
        await intelligenceRefreshGate.WaitAsync();
        try
        {
            if (!ready || closing) return;
            intelligenceRefreshing = true;
            RefreshIntelligenceAvailability();
            long revision = intelligenceRevision;
            string company = IntelligenceCompany;
            var connected = engine;
            var parameters = IntelligenceParameters();
            Task<JsonObject> statusRead = RequestAsync("intelligence.status", (JsonObject)parameters.DeepClone());
            Task<JsonObject> algorithmsRead = RequestAsync("intelligence.algorithms", (JsonObject)parameters.DeepClone());
            var eventParameters = (JsonObject)parameters.DeepClone(); eventParameters["limit"] = 50;
            Task<JsonObject> eventsRead = RequestAsync("intelligence.events", eventParameters);
            Task<JsonObject> modelsRead = RequestAsync("intelligence.models", (JsonObject)parameters.DeepClone());
            await Task.WhenAll(statusRead, algorithmsRead, eventsRead, modelsRead);
            if (IntelligenceProbe && beforeIntelligenceApplyProbeSnapshot is not null)
                await beforeIntelligenceApplyProbeSnapshot();
            if (closing || !ReferenceEquals(connected, engine) || company != IntelligenceCompany || revision != intelligenceRevision) return;
            JsonObject status = await statusRead;
#if WINDOWS
            if (intelligenceTenantKey.Length > 0 && intelligenceTenantKey != status["scope"].Text("key"))
                IntelligenceCompanyChanged();
#endif
            intelligenceTenantKey = status["scope"].Text("key");
            RenderIntelligenceStatus(status);
            var config = status["config"] as JsonObject
                ?? throw new InvalidOperationException("The engine did not return learning preferences.");
#if WINDOWS
            RenderLearningOverview(status);
            if (ShouldLoadLearningEditor(config, reloadPreferences))
#else
            if (!intelligenceLoaded || reloadPreferences)
#endif
                LoadIntelligencePreferences(config);
            RenderIntelligenceRows(await algorithmsRead, await modelsRead, await eventsRead, company);
            intelligenceLastRead = DateTime.UtcNow;
            if (suggestions && !intelligenceBusy && (DateTime.UtcNow - intelligenceLastSuggestion).TotalMinutes >= 1)
                await ReadIntelligenceSuggestionsAsync(status);
        }
#if WINDOWS
        catch (Exception ex) when (IsUiException(ex))
        {
            learningScopeSummary.Text = "Could not refresh learning. " + UserMessage(ex) + " Choose Refresh learning to try again.";
            throw;
        }
#endif
        finally
        {
            intelligenceRefreshing = false;
            intelligenceRefreshGate.Release();
            RefreshIntelligenceAvailability();
        }
    }

    private Task PollIntelligenceAsync() => !intelligenceBusy && !intelligenceRefreshing
        && (DateTime.UtcNow - intelligenceLastRead).TotalSeconds >= 5
        ? RefreshIntelligenceAsync() : Task.CompletedTask;

    private void RenderIntelligenceStatus(JsonObject status)
    {
        if (!status.Flag("enabled"))
        {
            ClearIntelligenceSuggestions();
            intelligenceSuggestionStatus.Text = "Learning is off. Turn it on in Learning settings and save to get suggestions.";
        }
        var counts = status["counts"];
        var all = status["namespace_counts"];
        var scope = status["scope"];
        intelligenceStatus.Text = $"Learning help: {(status.Flag("enabled") ? "on" : "off")} · "
            + $"{counts.NumberText("decisions", "0")} recorded choices · {counts.NumberText("feedback", "0")} feedback records · "
            + $"{counts.NumberText("active_models", "0")} active learned models · {counts.NumberText("available_algorithms", "0")} available algorithms.\n"
            + $"Saved workspace: {scope.Text("organization_id")} / {scope.Text("user_id")} · "
            + (scope.Text("company").Length > 0 ? "Company: " + scope.Text("company") : "General learning for this user and organization.")
            + $"\nAcross this workspace: {all.NumberText("decisions", "0")} choices · {all.NumberText("feedback", "0")} feedback records · {all.NumberText("models", "0")} saved models · {all.NumberText("active_models", "0")} active models."
            + "\n" + status.Text("message");
        intelligenceApplyingCompanyChoices = true;
        try
        {
            string[] companies = status["companies"].Entries().Select(item => item.TextValue()).Where(value => value.Length > 0).ToArray();
            intelligenceCompanyChoices.ItemsSource = companies;
            intelligenceCompanyChoices.SelectedItem = companies.FirstOrDefault(value => string.Equals(value, IntelligenceCompany, StringComparison.OrdinalIgnoreCase));
        }
        finally { intelligenceApplyingCompanyChoices = false; }
    }

    private void LoadIntelligencePreferences(JsonObject config)
    {
#if WINDOWS
        learningApplying = true;
        learningResourceAdaptation.IsChecked = config.Flag("resource_adaptation");
        learningStrategies.IsChecked = config.Flag("strategy_learning");
#endif
        intelligenceSavedConfig = (JsonObject)config.DeepClone();
        intelligenceEnabled.IsChecked = config.Flag("enabled");
        intelligenceAutoLearn.IsChecked = config.Flag("auto_learn");
        intelligenceAutoPromote.IsChecked = config.Flag("auto_promote");
        intelligenceAcceleration.IsChecked = config.Flag("neural_acceleration");
        intelligenceOrganization.Text = config.Text("organization_id");
        intelligenceUser.Text = config.Text("user_id");
        string mode = config.Text("selection_mode", "adaptive");
        intelligenceMode.SelectedItem = intelligenceMode.ItemsSource!.Cast<IntelligenceChoice>().FirstOrDefault(item => item.Id == mode);
        intelligenceRuntime.Text = config.NumberText("max_runtime_ms", "1000");
        intelligenceItems.Text = config.NumberText("max_items", "256");
        intelligenceTrainingSamples.Text = config.NumberText("max_training_samples", "512");
        intelligenceMinimumSamples.Text = config.NumberText("min_training_samples", "8");
        foreach (var field in IntelligenceBudgetFields)
            intelligenceBudgets[field.Key].Text = config.NumberText(field.Key);
        intelligenceAdvanced.Text = config.ToJsonString(JsonFields.Indented);
        intelligenceLoaded = true;
#if WINDOWS
        FinishLoadingLearningEditor();
#endif
    }

    private JsonObject ReadIntelligencePreferences(bool advanced)
    {
        if (!intelligenceLoaded) throw new UserInputException("Read the saved learning preferences first.");
        if (advanced)
        {
            try
            {
                return JsonNode.Parse(intelligenceAdvanced.Text ?? "", documentOptions: new JsonDocumentOptions { AllowDuplicateProperties = false }) as JsonObject
                    ?? throw new UserInputException("Advanced learning settings must be a JSON object.");
            }
            catch (JsonException ex)
            {
                if (ex.LineNumber is null)
                    throw new UserInputException("Check the JSON for duplicate field names. Each setting needs a single value.");
                throw new UserInputException($"Check the JSON at line {(ex.LineNumber ?? 0) + 1}, byte {(ex.BytePositionInLine ?? 0) + 1}. Use double quotes and a single value for each setting.");
            }
        }
        var next = (JsonObject)intelligenceSavedConfig.DeepClone();
        next["enabled"] = intelligenceEnabled.IsChecked is true;
        next["auto_learn"] = intelligenceAutoLearn.IsChecked is true;
        next["auto_promote"] = intelligenceAutoPromote.IsChecked is true;
        next["neural_acceleration"] = intelligenceAcceleration.IsChecked is true;
#if WINDOWS
        next["resource_adaptation"] = learningResourceAdaptation.IsChecked is true;
        next["strategy_learning"] = learningStrategies.IsChecked is true;
#endif
        next["organization_id"] = (intelligenceOrganization.Text ?? "").Trim();
        next["user_id"] = (intelligenceUser.Text ?? "").Trim();
        next["selection_mode"] = (intelligenceMode.SelectedItem as IntelligenceChoice)?.Id
            ?? throw new UserInputException("Choose how learning algorithms are selected.");
        next["max_runtime_ms"] = LearningInteger(intelligenceRuntime.Text, "Learning time limit");
        next["max_items"] = LearningInteger(intelligenceItems.Text, "Items per learning request");
        next["max_training_samples"] = LearningInteger(intelligenceTrainingSamples.Text, "Training sample limit");
        next["min_training_samples"] = LearningInteger(intelligenceMinimumSamples.Text, "Minimum training examples");
        foreach (var field in IntelligenceBudgetFields)
            next[field.Key] = LearningInteger(intelligenceBudgets[field.Key].Text, field.Label, field.AllowZero);
        return next;
    }

    private static long LearningInteger(string? text, string label, bool allowZero = false)
    {
        if (!long.TryParse(text, NumberStyles.Integer, CultureInfo.InvariantCulture, out long value) || value < (allowZero ? 0 : 1))
            throw new UserInputException(label + (allowZero ? " must be zero or a positive whole number." : " must be a positive whole number."));
        return value;
    }

    private async Task SaveIntelligencePreferencesAsync(bool advanced, JsonObject? changes = null)
    {
        var previous = intelligenceSavedConfig;
        var response = await RequestAsync("intelligence.configure", new JsonObject { ["config"] = changes ?? ReadIntelligencePreferences(advanced) });
        LoadIntelligencePreferences(response["config"] as JsonObject
            ?? throw new InvalidOperationException("The engine did not return its saved learning preferences."));
        if (previous.Text("organization_id") != intelligenceSavedConfig.Text("organization_id")
            || previous.Text("user_id") != intelligenceSavedConfig.Text("user_id"))
        {
#if WINDOWS
            IntelligenceCompanyChanged();
            memoryEntries.ItemsSource = null;
            memoryDetails.Clear();
            memoryOffset = 0;
            memoryNextOffset = null;
#endif
            await SwitchWorkspaceNamespaceAsync();
        }
        intelligenceRevision++;
        ClearIntelligenceSuggestions();
        await RefreshBehaviorConfigurationAsync(reloadControls: !behaviorDirty);
        await RefreshIntelligenceAsync();
        ShowNotice("Learning preferences saved. Existing audit requirements, evidence and checks still apply.");
    }

    private void RenderIntelligenceRows(JsonObject algorithms, JsonObject models, JsonObject events, string company)
    {
        string selectedAlgorithm = SelectedIntelligenceAlgorithm?.Id ?? "";
        string selectedModel = SelectedIntelligenceModel?.Id ?? "";
        string selectedEvent = SelectedIntelligenceEvent?.Id ?? "";
        string selectedCapability = IntelligenceCapability;
        intelligenceAlgorithmRows = algorithms["algorithms"].Entries().OfType<JsonObject>().Select(item => new IntelligenceEntry(
            (JsonObject)item.DeepClone(), company, intelligenceTenantKey,
            $"{JsonFields.Label(item.Text("name", item.Text("id")))} · {JsonFields.Label(item.Text("domain"))} · "
            + JsonFields.Label(item.Text("learning_state", item.Flag("available") ? "ready" : "unavailable"))
            + $" · {item.NumberText("executions", "0")} executions · {item.NumberText("trained_models", "0")} trained models · {item.NumberText("active_models", "0")} active")).ToArray();
        intelligenceModelRows = models["models"].Entries().OfType<JsonObject>().Select(item => new IntelligenceEntry(
            (JsonObject)item.DeepClone(), company, intelligenceTenantKey,
            $"{JsonFields.Label(item.Text("algorithm_id"))} · {JsonFields.Label(item.Text("capability"))} · {JsonFields.Label(item.Text("status"))} · "
            + $"{item.NumberText("training_count", "0")} training / {item.NumberText("holdout_count", "0")} held-out examples · {item.Text("id")}")).ToArray();
        intelligenceEventRows = events["events"].Entries().OfType<JsonObject>().Select(item => new IntelligenceEntry(
            (JsonObject)item.DeepClone(), company, intelligenceTenantKey,
            $"{item.Text("created_at")} · {JsonFields.Label(item.Text("kind"))} · {JsonFields.Label(item.Text("capability"))} · {item.Text("summary")}")).ToArray();
        // Restoring selections after a poll must not replace a more recent
        // action result with a different row's technical detail.
        string? details = intelligenceDetails.Text;
        intelligenceAlgorithms.ItemsSource = intelligenceAlgorithmRows;
        intelligenceModels.ItemsSource = intelligenceModelRows;
        intelligenceEvents.ItemsSource = intelligenceEventRows;
        intelligenceAlgorithms.SelectedItem = intelligenceAlgorithmRows.FirstOrDefault(row => row.Id == selectedAlgorithm);
        intelligenceModels.SelectedItem = intelligenceModelRows.FirstOrDefault(row => row.Id == selectedModel);
        intelligenceEvents.SelectedItem = intelligenceEventRows.FirstOrDefault(row => row.Id == selectedEvent);
        intelligenceDetails.Text = details;
        var capabilities = new[] { new IntelligenceChoice("", "Choose automatically from available learning jobs") }
            .Concat(intelligenceAlgorithmRows.SelectMany(row => row.Value["capabilities"].Entries()).Select(item => item.TextValue())
                .Where(value => value.Length > 0).Distinct().OrderBy(value => value).Select(value => new IntelligenceChoice(value, JsonFields.Label(value)))).ToArray();
        intelligenceCapability.ItemsSource = capabilities;
        intelligenceCapability.SelectedItem = capabilities.FirstOrDefault(choice => choice.Id == selectedCapability) ?? capabilities[0];
    }

    private void ShowIntelligenceDetails(IntelligenceEntry? row)
    {
        RefreshIntelligenceAvailability();
        if (row is null || !IntelligenceRowIsCurrent(row)) return;
        intelligenceDetails.Text = LearningDetails(row.Value);
    }

    private static string LearningDetails(JsonObject value)
    {
        string text = value.ToJsonString(JsonFields.Indented);
        return text.Length <= 60000 ? text : text[..60000] + "\n[Display shortened; the full record remains in local learning history.]";
    }

    private async Task RunIntelligenceMutationAsync(Func<Task> action)
    {
        RequireIntelligenceIdle();
        intelligenceBusy = true;
        intelligenceRevision++;
        RefreshIntelligenceApplicationAvailability();
        try { await action(); }
        finally { intelligenceBusy = false; RefreshIntelligenceApplicationAvailability(); }
    }

    private async Task IntelligenceActionAsync(string method, JsonObject parameters)
    {
        long revision = intelligenceRevision;
        string company = IntelligenceCompany;
        var connected = engine;
        var result = await RequestAsync(method, parameters, TimeSpan.FromMinutes(10));
        if (closing || !ReferenceEquals(connected, engine) || company != IntelligenceCompany || revision != intelligenceRevision) return;
        intelligenceActionStatus.Text = result.Text("summary", result.Text("status", "Learning action completed."));
        intelligenceDetails.Text = LearningDetails(result);
        await RefreshIntelligenceAsync();
    }

    private Task TrainIntelligenceAsync()
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        if (IntelligenceCapability.Length > 0) parameters["capability"] = IntelligenceCapability;
        if (intelligenceSelectedAlgorithm.IsChecked is true)
        {
            var selected = SelectedIntelligenceAlgorithm;
            if (selected is null || !IntelligenceRowIsCurrent(selected) || !selected.Value.Flag("available"))
                throw new UserInputException("Select an available algorithm, or let the app choose automatically.");
            parameters["algorithm_id"] = selected.Id;
        }
        return IntelligenceActionAsync("intelligence.train", parameters);
    }

    private Task ChangeIntelligenceModelAsync(string method)
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        var selected = SelectedIntelligenceModel;
        if (selected is null || !IntelligenceRowIsCurrent(selected))
            throw new UserInputException("Select a model from the current company and workspace.");
        if (method == "intelligence.rollback")
            parameters["capability"] = selected.Value.Text("capability");
        else parameters["model_id"] = selected.Id;
        return IntelligenceActionAsync(method, parameters);
    }

    private Task SubmitIntelligenceFeedbackAsync(double score)
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        var selected = SelectedIntelligenceEvent;
        if (selected is null || !IntelligenceRowIsCurrent(selected) || selected.Value.Text("kind") != "decision")
            throw new UserInputException("Select a recorded decision for this company before rating it.");
        parameters["decision_id"] = selected.Id;
        parameters["score"] = score;
        parameters["reason"] = (intelligenceFeedback.Text ?? "").Trim();
        return IntelligenceActionAsync("intelligence.feedback", parameters);
    }

    private async Task CheckIntelligenceAsync()
    {
        JsonObject result;
        try { result = await RequestAsync("intelligence.demo", timeout: TimeSpan.FromMinutes(10)); }
        catch (EngineException exception)
        {
            // Installed acceptance receipts retain the safe engine message and
            // this stage, without copying private worker stderr or form data.
            throw new InvalidOperationException("The isolated learning self-check failed: " + exception.Message, exception);
        }
        intelligenceLastCheck = (JsonObject)result.DeepClone();
        intelligenceActionStatus.Text = result.Text("summary", result.Text("status"));
        intelligenceDetails.Text = LearningDetails(result);
        if (result.Text("status") != "passed" || result["checks"] is not JsonObject checks || checks.Count == 0
            || checks.Any(pair => pair.Value is not JsonValue value || !value.TryGetValue<bool>(out bool passed) || !passed)
            || !result["algorithms_executed"].Entries().Any())
            throw new InvalidOperationException("The learning check did not pass every required check. Read the result details.");
        await RefreshIntelligenceAsync();
        ShowNotice("The isolated learning check passed. It trained and used real algorithms with synthetic data; company learning was not changed.");
    }

    private async Task ExportIntelligenceAsync()
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        string? path = await ChooseIntelligenceExportAsync();
        if (path is null) return;
        parameters["path"] = path;
        await IntelligenceActionAsync("intelligence.export", parameters);
    }

    private async Task ImportIntelligenceAsync()
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        string? path = await ChooseIntelligenceImportAsync();
        if (path is null) return;
        parameters["path"] = path;
        if (intelligenceApproveImportedPreferences.IsChecked is true) parameters["approve_preferences"] = true;
        await IntelligenceActionAsync("intelligence.import", parameters);
        intelligenceApproveImportedPreferences.IsChecked = false;
    }

    private async Task ForgetIntelligenceAsync()
    {
        var parameters = IntelligenceParameters(companyRequired: true);
        if (!await ConfirmForgetIntelligenceAsync(IntelligenceCompany)) return;
        await IntelligenceActionAsync("intelligence.forget", parameters);
    }

    private Task CompactIntelligenceAsync() => IntelligenceActionAsync("intelligence.compact",
        IntelligenceParameters(companyRequired: true));

    private bool HasIntelligenceSuggestion(string action) => intelligenceRecommendation.Text("decision_id").Length > 0
        && intelligenceRecommendationCompany == IntelligenceCompany && intelligenceRecommendationTenant == intelligenceTenantKey
        && intelligenceRecommendation["ranking"].Entries().Any(value => value.TextValue() == action)
        && (action != "train" || HasIntelligenceCompany);

    private async Task ReadIntelligenceSuggestionsAsync(JsonObject? currentStatus = null)
    {
        long revision = intelligenceRevision;
        string company = IntelligenceCompany;
        var connected = engine;
        currentStatus ??= await RequestAsync("intelligence.status", IntelligenceParameters());
        if (closing || !ReferenceEquals(connected, engine) || revision != intelligenceRevision || company != IntelligenceCompany) return;
        if (!currentStatus.Flag("enabled"))
        {
            intelligenceRecommendation = new JsonObject();
            ShowIntelligenceSuggestions(Array.Empty<string>());
            intelligenceSuggestionStatus.Text = "Learning is off. Turn it on in Learning settings and save to get suggestions.";
            intelligenceLastSuggestion = DateTime.UtcNow;
            return;
        }
        var parameters = IntelligenceParameters();
        parameters["company"] = company;
        parameters["actions"] = new JsonArray(IntelligenceSafeActions.Where(pair => pair.Key != "train" || HasIntelligenceCompany)
            .Select(pair => (JsonNode)new JsonObject { ["id"] = pair.Key, ["label"] = pair.Value }).ToArray());
        parameters["context"] = new JsonObject
        {
            ["has_company"] = company.Length > 0,
            ["feedback_count"] = currentStatus["counts"]?["feedback"]?.DeepClone() ?? JsonValue.Create(0),
            ["model_count"] = currentStatus["counts"]?["models"]?.DeepClone() ?? JsonValue.Create(0),
            ["active_model_count"] = currentStatus["counts"]?["active_models"]?.DeepClone() ?? JsonValue.Create(0),
            ["decision_count"] = currentStatus["counts"]?["decisions"]?.DeepClone() ?? JsonValue.Create(0)
        };
        var result = await RequestAsync("intelligence.recommendations", parameters, TimeSpan.FromMinutes(2));
        if (closing || !ReferenceEquals(connected, engine) || revision != intelligenceRevision || company != IntelligenceCompany) return;
        intelligenceRecommendation = (JsonObject)result.DeepClone();
        intelligenceRecommendationCompany = company;
        intelligenceRecommendationTenant = currentStatus["scope"].Text("key");
        if (result.Text("decision_id").Length == 0 || intelligenceRecommendationTenant != intelligenceTenantKey)
        {
            ClearIntelligenceSuggestions();
            intelligenceSuggestionStatus.Text = "No suggestion was recorded. Try Suggest next action again or review the saved choices and models below.";
            intelligenceLastSuggestion = DateTime.UtcNow;
            return;
        }
        var ranking = result["ranking"].Entries().Select(value => value.TextValue()).Where(IntelligenceSafeActions.ContainsKey).Distinct().ToArray();
        ShowIntelligenceSuggestions(ranking);
        intelligenceSuggestionStatus.Text = ranking.Length == 0 ? "No algorithm supplied a suggestion. Use the existing actions below."
            : result.Flag("learned") ? "These suggestions use evaluated models learned from earlier choices."
            : result.Text("presentation") == "original_order" ? "Available actions are shown in their original order. Your choices can teach the app what you find useful; no learned ordering is active yet."
            : "These are starting suggestions. Your choices can teach the app what you find useful.";
        intelligenceLastSuggestion = DateTime.UtcNow;
        RefreshIntelligenceAvailability();
    }

    private async Task ChooseSuggestedIntelligenceActionAsync(string action)
    {
        if (!IntelligenceSafeActions.ContainsKey(action) || !HasIntelligenceSuggestion(action))
            throw new UserInputException("Refresh suggestions for the current learning workspace before choosing an action.");
        string company = IntelligenceCompany;
        long revision = intelligenceRevision;
        var connected = engine;
        intelligenceActionStatus.Text = "Saving your choice and opening the selected action…";
        var result = await RequestAsync("intelligence.preference", new JsonObject
        {
            ["company"] = company, ["decision_id"] = intelligenceRecommendation.Text("decision_id"),
            ["action_id"] = action, ["reason"] = "User selected a suggested action on the Learning page."
        }, TimeSpan.FromMinutes(2));
        if (closing || !ReferenceEquals(connected, engine) || revision != intelligenceRevision || company != IntelligenceCompany) return;
        intelligenceActionStatus.Text = result.Text("summary", result.Text("status"));
        switch (action)
        {
            case "review_decisions":
                var priority = await RequestAsync("intelligence.label_candidates", new JsonObject { ["company"] = company });
                if (closing || !ReferenceEquals(connected, engine) || revision != intelligenceRevision || company != IntelligenceCompany) return;
                await RefreshIntelligenceAsync();
                string suggestedDecision = priority["ranking"].Entries().FirstOrDefault()?.TextValue() ?? "";
                intelligenceEvents.SelectedItem = intelligenceEventRows.FirstOrDefault(row => row.Id == suggestedDecision)
                    ?? intelligenceEventRows.FirstOrDefault(row => row.Value.Text("kind") == "decision");
                intelligenceActionStatus.Text = priority.Text("summary");
                ShowIntelligenceDetails(SelectedIntelligenceEvent);
                FocusIntelligenceSection("decisions");
                break;
            case "review_models":
                await RefreshIntelligenceAsync();
                intelligenceModels.SelectedItem = intelligenceModelRows.FirstOrDefault();
                ShowIntelligenceDetails(SelectedIntelligenceModel);
                FocusIntelligenceSection("models");
                break;
            case "train": await TrainIntelligenceAsync(); break;
            case "check_learning": await CheckIntelligenceAsync(); break;
        }
        intelligenceLastSuggestion = DateTime.MinValue;
    }

    private async Task ShowIntelligenceRuntimeAsync()
    {
        var connected = engine;
        var result = await RequestAsync("intelligence.runtime.status");
        if (closing || !ReferenceEquals(connected, engine)) return;
        intelligenceLastRuntimeStatus = (JsonObject)result.DeepClone();
        intelligenceLibraryStatus.Text = $"{result["packs"].Entries().Count()} local library packs. " + result.Text("summary", result.Text("message"));
        intelligenceDetails.Text = LearningDetails(result);
    }

    private async Task ChooseIntelligenceLibraryAsync()
    {
        string? path = await ChooseIntelligenceLibraryPackAsync();
        if (path is not null) intelligenceLibraryPath.Text = path;
    }

    private async Task ImportIntelligenceLibraryAsync()
    {
        string path = (intelligenceLibraryPath.Text ?? "").Trim();
        string hash = (intelligenceLibraryHash.Text ?? "").Trim();
        if (path.Length == 0) throw new UserInputException("Choose a trusted local ML library pack before importing it.");
        if (hash.Length > 0 && !System.Text.RegularExpressions.Regex.IsMatch(hash, "^[A-Fa-f0-9]{64}$"))
            throw new UserInputException("An expected SHA-256 must contain exactly 64 hexadecimal characters.");
        var parameters = new JsonObject { ["path"] = path };
        if (hash.Length > 0) parameters["sha256"] = hash;
        var result = await RequestAsync("intelligence.runtime.import", parameters, TimeSpan.FromMinutes(10));
        intelligenceActionStatus.Text = result.Text("summary", result.Text("status"));
        await ShowIntelligenceRuntimeAsync();
        await RefreshIntelligenceAsync();
    }

    internal async Task<JsonObject> ExerciseIntelligenceBindingsAsync(EngineClient client, JsonObject demonstration)
    {
        if (!IntelligenceProbe || !demonstration.Flag("demonstration") || demonstration.Text("status") != "verified"
            || RunIsBusy(demonstration))
            throw new InvalidOperationException("Learning form checks require the completed synthetic audit and an explicit probe window.");
        var previousClient = engine;
        bool previousReady = ready;
        var previousRun = activeRun;
        engine = client; ready = true; activeRun = (JsonObject)demonstration.DeepClone();
        var originalStatus = await RequestAsync("intelligence.status");
        var original = (JsonObject)(originalStatus["config"]?.DeepClone()
            ?? throw new InvalidOperationException("Learning preferences are unavailable."));
        var beforeSettings = (await RequestAsync("settings.get"))["settings"]?.DeepClone();
        LoadSettings(beforeSettings as JsonObject ?? throw new InvalidOperationException("The probe could not read execution settings."));
        var evidence = new JsonObject { ["real_engine"] = true, ["synthetic_only"] = true };
        try
        {
            await OpenIntelligencePageAsync();
            await RefreshIntelligenceAsync(reloadPreferences: true);
            LearningRequire(intelligenceLoaded && intelligenceAlgorithmRows.Length > 0 && intelligenceAlgorithmRows.Any(row => row.Value.Flag("available")),
                "Learning controls did not load the real executable algorithm catalog.");
            evidence["real_algorithm_catalog_rendered"] = true;
            intelligenceEnabled.IsChecked = false;
            intelligenceAutoLearn.IsChecked = false;
            intelligenceBudgets["worker_startup_timeout_ms"].Text = "16000";
            await InvokeIntelligenceBindingAsync("Save learning preferences");
            var saved = await RequestAsync("intelligence.status");
            LearningRequire(!saved.Flag("enabled") && !saved["config"].Flag("auto_learn"), "Learning control values did not survive engine persistence.");
            LearningRequire(saved["config"].Number("worker_startup_timeout_ms") == 16000, "The local worker startup budget did not survive the ordinary numeric control round trip.");
            LearningRequire(!IntelligenceSafeActions.Keys.Any(HasIntelligenceSuggestion), "Disabled learning retained actionable algorithm suggestions.");
            LearningRequire(JsonNode.DeepEquals(beforeSettings, (await RequestAsync("settings.get"))["settings"]),
                "Saving learning preferences modified provider or execution settings.");
            evidence["learning_preferences_round_trip"] = true;
            evidence["background_resource_budget_round_trip"] = true;
            evidence["disabled_learning_hides_suggestions"] = true;
            evidence["provider_settings_preserved"] = true;

            intelligenceRuntime.Text = "17";
            intelligenceAdvanced.Text = "{invalid";
            await RefreshIntelligenceAsync();
            LearningRequire(intelligenceRuntime.Text == "17" && intelligenceAdvanced.Text == "{invalid", "Status refresh erased unsaved learning settings.");
            bool badJsonRejected = false;
            try { await InvokeIntelligenceBindingAsync("Save advanced learning settings"); }
            catch (InvalidOperationException) { badJsonRejected = true; }
            LearningRequire(badJsonRejected, "The learning editor accepted invalid JSON.");
            evidence["refresh_preserves_drafts"] = true;
            evidence["invalid_advanced_json_rejected"] = true;

            var advanced = (JsonObject)original.DeepClone(); advanced["selection_mode"] = "ensemble";
            advanced["enabled"] = true; advanced["auto_learn"] = true;
            intelligenceAdvanced.Text = advanced.ToJsonString();
            await InvokeIntelligenceBindingAsync("Save advanced learning settings");
            LearningRequire((await RequestAsync("intelligence.status"))["config"].Text("selection_mode") == "ensemble",
                "Advanced learning settings did not reach the engine.");
            evidence["advanced_settings_round_trip"] = true;

            await InvokeIntelligenceBindingAsync("Suggest next action");
            LearningRequire(intelligenceRecommendation.Text("decision_id").Length > 0
                && intelligenceRecommendation.Text("status") == "fallback"
                && intelligenceRecommendation.Text("presentation") == "original_order"
                && !intelligenceRecommendation.Flag("learned")
                && !intelligenceRecommendation["algorithms"].Entries().Any()
                && intelligenceRecommendation["ranking"].Entries().Any()
                && intelligenceRecommendation.Number("actions_performed", -1) == 0,
                "Fresh learning did not honestly present original actions without claiming learned ordering or executing them.");
            evidence["cold_start_actions_presented_without_ml_claim"] = true;
            var beforeChoice = await RequestAsync("intelligence.status", IntelligenceParameters());
            await InvokeIntelligenceBindingAsync("Suggested: Review recorded choices");
            var afterChoice = await RequestAsync("intelligence.status", IntelligenceParameters());
            LearningRequire(afterChoice["counts"].Number("feedback") > beforeChoice["counts"].Number("feedback"),
                "Clicking an actual suggested control did not record scoped preference feedback.");
            evidence["learned_ui_suggestion_click_records_preference"] = true;

            await InvokeIntelligenceBindingAsync("Show library packs");
            LearningRequire(intelligenceLastRuntimeStatus["packs"] is JsonArray,
                "The actual runtime pack endpoint did not return its local pack list.");
            var beforePacks = intelligenceLastRuntimeStatus["packs"]?.DeepClone();
            intelligenceLibraryPath.Text = System.IO.Path.Combine(System.IO.Path.GetTempPath(),
                "get-it-taxed-missing-library-pack-" + Guid.NewGuid().ToString("N") + ".zip");
            intelligenceLibraryHash.Text = "";
            bool missingPackRejected = false;
            try { await InvokeIntelligenceBindingAsync("Import ML library pack"); }
            catch (EngineException exception) when (exception.Code == "FileNotFoundError"
                || exception.Code == "ValueError" && (exception.Message.Contains("not found", StringComparison.OrdinalIgnoreCase)
                    || exception.Message.Contains("does not exist", StringComparison.OrdinalIgnoreCase)
                    || exception.Message.Contains("unavailable", StringComparison.OrdinalIgnoreCase)))
            { missingPackRejected = true; }
            LearningRequire(missingPackRejected, "A nonexistent runtime pack was not rejected through the real import endpoint.");
            await InvokeIntelligenceBindingAsync("Show library packs");
            LearningRequire(JsonNode.DeepEquals(beforePacks, intelligenceLastRuntimeStatus["packs"]),
                "A rejected library import changed the installed runtime pack population.");
            intelligenceLibraryPath.Text = "";
            evidence["library_pack_status_and_missing_file_rejection"] = true;

            string priorCompany = IntelligenceCompany;
            var captured = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            beforeIntelligenceApplyProbeSnapshot = async () => { captured.TrySetResult(); await release.Task; };
            Task oldRefresh = RefreshIntelligenceAsync();
            await captured.Task.WaitAsync(TimeSpan.FromSeconds(30));
            try
            {
                intelligenceCompany.Text = "Synthetic learning scope changed while reading";
                await Task.Delay(20);
                release.TrySetResult();
                await oldRefresh;
                LearningRequire(intelligenceTenantKey.Length == 0,
                    "A delayed learning response replaced a newly selected company scope.");
                evidence["stale_company_refresh_rejected"] = true;
            }
            finally { beforeIntelligenceApplyProbeSnapshot = null; release.TrySetResult(); await oldRefresh; }
            intelligenceCompany.Text = priorCompany;
            await RefreshIntelligenceAsync();

            var beforeDemo = (await RequestAsync("intelligence.status"))["counts"]?.DeepClone();
            await InvokeIntelligenceBindingAsync("Check learning");
            var afterDemo = (await RequestAsync("intelligence.status"))["counts"];
            LearningRequire(JsonNode.DeepEquals(beforeDemo, afterDemo), "The synthetic learning check contaminated the user's learning history.");
            evidence["isolated_fit_predict_evaluate_promote_rollback"] = intelligenceLastCheck.DeepClone();
            evidence["statistical_model_learning_tested"] = true;
            evidence["synthetic_check_preserves_client_learning"] = true;

            activeRun["invocation_active"] = true;
            RefreshIntelligenceApplicationAvailability();
            LearningRequire(!IntelligenceMutationButtonsEnabled && IntelligenceReadButtonEnabled,
                "Learning action states do not distinguish active audit ownership from safe read-only inspection.");
            bool auditBlocked = false;
            try { await RunIntelligenceMutationAsync(() => Task.CompletedTask); }
            catch (InvalidOperationException) { auditBlocked = true; }
            LearningRequire(auditBlocked, "An idle-only learning action bypassed the UI audit-ownership guard.");
            evidence["active_audit_mutations_blocked_reads_available"] = true;
            return evidence;
        }
        finally
        {
            activeRun = (JsonObject)demonstration.DeepClone();
            await RequestAsync("intelligence.configure", new JsonObject { ["config"] = original });
            intelligenceLoaded = false;
            engine = previousClient; ready = previousReady; activeRun = previousRun;
            RefreshIntelligenceApplicationAvailability();
        }
    }

    private static void LearningRequire(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }
}
