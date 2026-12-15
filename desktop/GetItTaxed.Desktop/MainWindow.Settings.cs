using System.Globalization;
using System.Runtime.InteropServices;
using System.Security;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record Choice(string Value, string Label);
    private sealed record ProfileChoice(string Id, string Name);

    private sealed class ProfileDraft
    {
        internal required JsonObject Original { get; set; }
        internal string Id => Original.Text("id");
        internal string Name { get; set; } = "";
        internal string Protocol { get; set; } = "ollama";
        internal string Endpoint { get; set; } = "";
        internal string Model { get; set; } = "";
        internal string Tokens { get; set; } = "8192";
        internal string TokenField { get; set; } = "max_completion_tokens";
        internal string Timeout { get; set; } = "300";
        internal string Efforts { get; set; } = "";
        internal string Effort { get; set; } = "";
        internal string Thinking { get; set; } = "";
        internal string Temperature { get; set; } = "";
        internal string Extra { get; set; } = "{}";
        internal string Adapter { get; set; } = DefaultJsonAdapter;
        internal string Discovery { get; set; } = "{}";
        internal bool CanThink { get; set; }
        internal bool HasTemperature { get; set; }
        internal bool StructuredOutput { get; set; }
        internal bool Vision { get; set; }
        internal bool ClearKey { get; set; }
        internal SecureString? Key { get; set; }
        internal JsonArray? Listings { get; set; }
        internal string[] Models { get; set; } = [];
        internal DateTime CatalogueReadAtUtc { get; set; } = DateTime.MinValue;
        internal string CatalogueConnection { get; set; } = "";
        internal ConnectionResult? TestResult { get; set; }
        internal bool Edited { get; set; }
        internal bool ReviewAddress { get; set; }
        internal bool ReplacingKey { get; set; }

        internal static ProfileDraft FromSettings(JsonObject original)
        {
            var capabilities = original["capabilities"];
            string thinking = original.NumberText("thinking_budget");
            string temperature = original.NumberText("temperature");
            return new ProfileDraft
            {
                Original = (JsonObject)original.DeepClone(),
                Name = original.Text("name", original.Text("id")),
                Protocol = original.Text("protocol", "ollama"),
                Endpoint = original.Text("base_url"),
                Model = original.Text("model"),
                Tokens = original.NumberText("max_output_tokens", "8192"),
                TokenField = original.Text("token_limit_parameter", "max_completion_tokens"),
                Timeout = original.NumberText("timeout_seconds", "120"),
                Efforts = string.Join(", ", (capabilities as JsonObject)?["reasoning_efforts"].Entries()
                    .Select(entry => entry.TextValue()).Where(value => value.Length > 0) ?? []),
                Effort = original.Text("reasoning_effort"),
                Thinking = thinking,
                Temperature = temperature,
                Extra = original["extra_body"]?.ToJsonString(JsonFields.Indented) ?? "{}",
                Adapter = original["adapter"]?.ToJsonString(JsonFields.Indented) ?? DefaultJsonAdapter,
                Discovery = original["discovery"]?.ToJsonString(JsonFields.Indented) ?? "{}",
                CanThink = capabilities.Flag("thinking_budget") || thinking.Length > 0,
                HasTemperature = capabilities.Flag("temperature") || temperature.Length > 0,
                StructuredOutput = capabilities.Flag("structured_output"),
                Vision = capabilities.Flag("vision"),
            };
        }
    }

    private static readonly Choice[] Protocols =
    [
        new("openai_chat", "OpenAI-compatible Chat Completions"),
        new("openai_responses", "OpenAI Responses"),
        new("anthropic", "Anthropic Messages"),
        new("gemini", "Google Gemini"),
        new("ollama", "Ollama"),
        new("json_http", "Custom synchronous JSON API"),
    ];
    private static readonly Choice[] NetworkModes =
    [
        new("offline", "Offline · this computer only"),
        new("local", "Private network only"),
        new("online", "Online · allow internet access"),
    ];
    private static readonly string[] CredentialFieldNames =
    [
        "apikey", "authorization", "password", "secret", "accesstoken", "refreshtoken", "clientsecret",
    ];

    private JsonObject settings = new();
    private List<ProfileDraft> profileDrafts = [];
    private ProfileDraft? currentProfile;
    private bool loadingProfile;
    private bool changingProfileChoices;
    private bool savingSettings;
    private bool runningModelProbe;
    private readonly ProviderFieldsEditor extraFields = new();
    private readonly SemaphoreSlim settingsWriteGate = new(1, 1);

    private void InitializeSettings()
    {
        BuildRunCostControls(RunCostHost);
        ProfileProtocol.ItemsSource = Protocols;
        ProfileTokenField.ItemsSource = new Choice[]
        {
            new("max_completion_tokens", "max_completion_tokens"),
            new("max_tokens", "max_tokens"),
        };
        NetworkMode.ItemsSource = NetworkModes;
        SupportsThinking.Checked += CapabilitySelection_Changed;
        SupportsThinking.Unchecked += CapabilitySelection_Changed;
        SupportsTemperature.Checked += CapabilitySelection_Changed;
        SupportsTemperature.Unchecked += CapabilitySelection_Changed;
        NetworkMode.SelectedValue = "offline";
        ExtraFieldsHost.Content = extraFields;
        extraFields.Changed += DiscoveryInputChanged;
        InitializeJsonAdapter();
        InitializeModelDiscovery();
        InitializeGuidedSetup();
        InitializeProviderSaving();
        LoadProfile(null);
        RefreshRoleChoices("", "", "");
    }

    private void LoadSettings(JsonObject value)
    {
        providerSaveTimer.Stop();
        providerRoleEdits = false;
        loadingProfile = true;
        string? selectedProfile = currentProfile?.Id;
        DisposeCredentialDrafts();
        settings = (JsonObject)value.DeepClone();
        if (autoCatalogue is not null) autoCatalogue.IsChecked = settings["model_discovery"]?["auto_refresh"]?.GetValue<bool>() ?? true;
        if (autoCapabilities is not null) autoCapabilities.IsChecked = settings["model_discovery"]?["auto_capabilities"]?.GetValue<bool>() ?? true;
        if (catalogueMinutes is not null) catalogueMinutes.Text = settings["model_discovery"].NumberText("refresh_minutes", "60");
        profileDrafts = settings["profiles"].Entries().OfType<JsonObject>().Select(ProfileDraft.FromSettings).ToList();
        CurrentNetworkMode = settings.Text("network_mode", "offline");
        AllowRemoteAi.IsChecked = CurrentNetworkMode == "online" && settings.Flag("allow_remote_ai");
        MaxWorkers.Text = settings.NumberText("max_workers", "4");
        if (automaticWorkers is not null) automaticWorkers.IsChecked = settings.Text("worker_selection", "manual") == "automatic";
        TaskTimeout.Text = settings.NumberText("task_timeout_seconds", "120");
        RunTimeout.Text = settings.NumberText("run_timeout_seconds", "7200");
        MaxToolCalls.Text = settings.NumberText("max_tool_calls", "100");
        LoadRunCost(settings);
        MaxRunTokens.Text = settings.NumberText("max_tokens_per_run", "1000000");
        PlanningPageBytes.Text = settings.NumberText("planning_page_bytes", "11000");
        AutomaticPlanningPages.IsChecked = settings.Text("planning_page_selection", "manual") == "automatic";
        var updateSettings = settings["updates"];
        ManifestUrl.Text = updateSettings.Text("manifest_url");
        PublisherKey.Text = updateSettings.Text("trusted_public_key");
        AutomaticUpdateCheck.IsChecked = updateSettings.Flag("auto_check");
        AutomaticUpdateDownload.IsChecked = updateSettings.Flag("auto_download");
        RebuildProfileChoices(selectedProfile, settings["roles"]);
        ProviderSaveStatus.Text = profileDrafts.Count > 0 ? "Connections loaded from this PC." : "";
        RefreshSettingsAvailability();
        QueueModelDiscovery();
        AuditModeChanged();
    }

    private string CurrentNetworkMode
    {
        get => NetworkMode.SelectedValue as string ?? "offline";
        set => NetworkMode.SelectedValue = value;
    }

    private void RefreshSettingsAvailability()
    {
        bool enabled = ready && !closing && !savingSettings && !memoryBusy && !intelligenceBusy && !maintenanceBusy && !localModelsBusy && !startingRun && changingRuns.Count == 0;
        CompanyChoices.IsEnabled = enabled && !runningModelProbe;
        AddProfileButton.IsEnabled = enabled && !runningModelProbe;
        RemoveProfileButton.IsEnabled = enabled && currentProfile is not null && !runningModelProbe;
        ProfilePicker.IsEnabled = enabled && !runningModelProbe;
        ProfileEditor.IsEnabled = enabled;
        DiscoverModelsButton.IsEnabled = enabled && currentProfile is not null && !runningModelProbe;
        TestModelButton.IsEnabled = enabled && currentProfile is not null && !runningModelProbe;
        RetryProviderTest.IsEnabled = TestModelButton.IsEnabled;
        SaveProfilesButton.IsEnabled = enabled && !runningModelProbe;
        ApplyRetainedModelsButton.IsEnabled = enabled && !runningModelProbe && !TrackedAuditActive && AuditModelRouting.IsPaused(activeRun);
        SaveEmptyProfilesButton.IsEnabled = enabled && !runningModelProbe;
        SaveRuntimeButton.IsEnabled = enabled && !runningModelProbe;
        RefreshGuidance();
        bool pendingSwitch = activeRun.Flag("configuration_update_pending") || historyRun.Flag("configuration_update_pending");
        string saveLabel = TrackedAuditActive || pendingSwitch ? "Apply models to current audit" : "_Save settings";
        SaveProfilesButton.Content = saveLabel;
        SaveEmptyProfilesButton.Content = saveLabel;
        SaveRuntimeButton.Content = saveLabel;
        foreach (var control in new[] { MaxWorkers, TaskTimeout, RunTimeout, MaxToolCalls, MaxRunTokens, PlanningPageBytes })
        {
            control.IsEnabled = enabled && !TrackedAuditActive && !pendingSwitch;
            control.ToolTip = TrackedAuditActive || pendingSwitch ? "This audit retains its execution limits and consumed budgets when models change." : null;
        }
        if (automaticWorkers is not null)
        {
            automaticWorkers.IsEnabled = enabled && !TrackedAuditActive && !pendingSwitch;
            MaxWorkers.IsEnabled = MaxWorkers.IsEnabled && automaticWorkers.IsChecked is not true;
        }
        AutomaticPlanningPages.IsEnabled = enabled && !TrackedAuditActive && !pendingSwitch;
        if (recommendedWorkersButton is not null) recommendedWorkersButton.IsEnabled = CanRunIdleOperation && hardwareRecommendation is not null;
        runCostPanel.IsEnabled = enabled && !TrackedAuditActive && !pendingSwitch;
        RuntimePage.IsEnabled = enabled;
        string savedNetworkMode = settings.Text("network_mode", "offline");
        NetworkStatus.Text = !ready ? "" : savedNetworkMode switch
        {
            "online" => settings.Flag("allow_remote_ai") ? "Online · remote AI allowed" : "Online · remote AI off",
            "local" => "Private network only",
            _ => "Offline · local only",
        };
    }

    private bool HasSavedAuditRoles()
    {
        JsonNode? roles = settings["roles"];
        var profiles = settings["profiles"].Entries().Select(profile => profile.Text("id")).ToHashSet(StringComparer.Ordinal);
        return new[] { "planner", "verifier", "repair" }.All(role => profiles.Contains(roles.Text(role)) && roles.Text(role).Length > 0);
    }

    private void NetworkMode_Changed(object sender, SelectionChangedEventArgs args)
    {
        if (AllowRemoteAi is null || NetworkHint is null)
        {
            return;
        }
        AllowRemoteAi.IsEnabled = CurrentNetworkMode == "online";
        if (!AllowRemoteAi.IsEnabled)
        {
            AllowRemoteAi.IsChecked = false;
        }
        NetworkHint.Text = CurrentNetworkMode switch
        {
            "local" => "Private network model endpoints can receive audit data when a run needs AI.",
            "online" => "Remote AI requires your consent below. Online updates use the configured signed feed.",
            _ => "Models on this computer can be used. External model requests and online updates are blocked.",
        };
    }

    private IEnumerable<ProfileChoice> ProfileChoices() => profileDrafts.Select(profile =>
        new ProfileChoice(profile.Id, string.IsNullOrWhiteSpace(profile.Name) ? "Unnamed profile" : profile.Name));

    private void RebuildProfileChoices(string? selectId, JsonNode? savedRoles = null)
    {
        string planner = savedRoles is null ? ChoiceId(PlannerRole) : savedRoles.Text("planner");
        string verifier = savedRoles is null ? ChoiceId(VerifierRole) : savedRoles.Text("verifier");
        string repair = savedRoles is null ? ChoiceId(RepairRole) : savedRoles.Text("repair");
        changingProfileChoices = true;
        try
        {
            ProfilePicker.ItemsSource = ProfileChoices().ToArray();
            ProfilePicker.SelectedValue = profileDrafts.Any(profile => profile.Id == selectId)
                ? selectId
                : profileDrafts.FirstOrDefault()?.Id;
        }
        finally
        {
            changingProfileChoices = false;
        }
        RefreshRoleChoices(planner, verifier, repair);
        LoadProfile(profileDrafts.FirstOrDefault(profile => profile.Id == ChoiceId(ProfilePicker)));
    }

    private void RefreshRoleChoices(string planner, string verifier, string repair)
    {
        var choices = ProfileChoices().Prepend(new ProfileChoice("", "Unassigned")).ToArray();
        SetRoleChoice(PlannerRole, planner, choices);
        SetRoleChoice(VerifierRole, verifier, choices);
        SetRoleChoice(RepairRole, repair, choices);
    }

    private static void SetRoleChoice(ComboBox selector, string id, ProfileChoice[] choices)
    {
        selector.ItemsSource = choices;
        selector.SelectedValue = choices.Any(choice => choice.Id == id) ? id : "";
    }

    private static string ChoiceId(ComboBox selector) => selector.SelectedValue as string ?? "";

    private void ProfileSelection_Changed(object sender, SelectionChangedEventArgs args)
    {
        if (changingProfileChoices || loadingProfile)
        {
            return;
        }
        string selectedId = ChoiceId(ProfilePicker);
        try
        {
            CaptureProfile();
            RebuildProfileChoices(selectedId);
        }
        catch (UserInputException exception)
        {
            changingProfileChoices = true;
            try { ProfilePicker.SelectedValue = currentProfile?.Id; }
            finally { changingProfileChoices = false; }
            ShowNotice(UserMessage(exception), error: true);
        }
    }

    private void AddProfile_Click(object sender, RoutedEventArgs args)
    {
        try { CaptureProfile(); }
        catch (UserInputException exception) { ShowNotice(UserMessage(exception), error: true); return; }
        var profile = new ProfileDraft
        {
            Original = new JsonObject { ["id"] = Guid.NewGuid().ToString("N") },
            Name = "New provider",
            Endpoint = "http://127.0.0.1:11434",
        };
        profileDrafts.Add(profile);
        RebuildProfileChoices(profile.Id);
        if (profileDrafts.Count == 1)
        {
            PlannerRole.SelectedValue = profile.Id;
            VerifierRole.SelectedValue = profile.Id;
            RepairRole.SelectedValue = profile.Id;
            QueueProviderSave(rolesOnly: true);
        }
        QueueProviderSave();
        AdvancedConnection.IsExpanded = true;
        ProfileName.Focus();
        ProfileName.SelectAll();
    }

    private void RemoveProfile_Click(object sender, RoutedEventArgs args)
    {
        if (currentProfile is not { } profile)
        {
            return;
        }
        using var entry = ProfileKey.SecurePassword;
        if (profile.Original.ContainsKey("base_url") || entry.Length > 0)
        {
            if (MessageBox.Show(this, "Remove this connection and its key from this PC? Any audit roles using it will become unassigned.",
                "Remove connection", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
        }
        RemoveConnection(profile);
    }

    private void RemoveConnection(ProfileDraft profile)
    {
        profile.Key?.Dispose();
        profileDrafts.Remove(profile);
        RebuildProfileChoices(null);
        QueueProviderSave(rolesOnly: true);
        CompanyChoices.BringIntoView();
    }

    private void CaptureProfile()
    {
        if (currentProfile is not { } profile)
        {
            return;
        }
        profile.Name = ProfileName.Text;
        profile.Protocol = ChoiceId(ProfileProtocol);
        profile.Endpoint = ProfileEndpoint.Text;
        profile.Model = ProfileModel.Text;
        profile.Adapter = ReadProviderFields(jsonAdapterFields, "Custom API mapping", DefaultJsonAdapter);
        profile.Discovery = ReadProviderFields(metadataFields, "Model metadata mapping");
        ResetCapabilitiesForChangedModel(profile);
        profile.Tokens = ProfileTokens.Text;
        profile.TokenField = ChoiceId(ProfileTokenField);
        profile.Timeout = ProfileTimeout.Text;
        profile.Efforts = SupportedEfforts.Text;
        profile.Effort = ChoiceId(ProfileEffort);
        profile.Thinking = ProfileThinking.Text;
        profile.Temperature = ProfileTemperature.Text;
        profile.Extra = ReadProviderFields(extraFields, "Additional request fields");
        profile.CanThink = SupportsThinking.IsChecked is true;
        profile.HasTemperature = SupportsTemperature.IsChecked is true;
        profile.StructuredOutput = SupportsStructuredOutput.IsChecked is true;
        profile.Vision = SupportsVision.IsChecked is true;
        profile.ClearKey = ClearProfileKey.IsChecked is true;
        profile.Key?.Dispose();
        profile.Key = ProfileKey.SecurePassword;
        if (profile.Key.Length == 0)
        {
            profile.Key.Dispose();
            profile.Key = null;
        }
    }

    private void LoadProfile(ProfileDraft? draft)
    {
        loadingProfile = true;
        SuggestionBar.Children.Clear();
        AdvancedConnection.IsExpanded = false;
        currentProfile = draft;
        ProfileEditor.Visibility = draft is null ? Visibility.Collapsed : Visibility.Visible;
        ProfilesEmpty.Visibility = draft is null ? Visibility.Visible : Visibility.Collapsed;
        SaveEmptyProfilesButton.Visibility = ProfilesEmpty.Visibility;
        try
        {
            ProfileKey.Clear();
            ClearProfileKey.IsChecked = draft?.ClearKey == true;
            ModelStatus.Text = "";
            if (discoveryStatus is not null) discoveryStatus.Text = "";
            DisplayConnectionResult(draft?.TestResult);
            if (draft is not null)
            {
                ProfileName.Text = draft.Name;
                ProfileProtocol.SelectedValue = draft.Protocol;
                ProfileEndpoint.Text = draft.Endpoint;
                ProfileModel.ItemsSource = draft.Models;
                ProfileModel.Text = draft.Model;
                ProfileTokens.Text = draft.Tokens;
                ProfileTokenField.SelectedValue = draft.TokenField;
                ProfileTimeout.Text = draft.Timeout;
                SupportedEfforts.Text = draft.Efforts;
                RebuildEffortChoices(draft.Effort);
                ProfileThinking.Text = draft.Thinking;
                ProfileTemperature.Text = draft.Temperature;
                extraFields.Load(JsonNode.Parse(draft.Extra));
                jsonAdapterFields?.Load(JsonNode.Parse(draft.Adapter));
                metadataFields?.Load(JsonNode.Parse(draft.Discovery));
                SupportsThinking.IsChecked = draft.CanThink;
                SupportsTemperature.IsChecked = draft.HasTemperature;
                SupportsStructuredOutput.IsChecked = draft.StructuredOutput;
                SupportsVision.IsChecked = draft.Vision;
                if (draft.Key is not null)
                {
                    ProfileKey.Password = Reveal(draft.Key);
                }
                RefreshCapabilityInputs();
            }
        }
        finally
        {
            loadingProfile = false;
        }
        RefreshSettingsAvailability();
        discoveryRevision++;
        QueueModelDiscovery(catalogue: true);
    }

    private void ProtocolSelection_Changed(object sender, SelectionChangedEventArgs args) => RefreshCapabilityInputs();

    private void CapabilitySelection_Changed(object sender, RoutedEventArgs args) => RefreshCapabilityInputs();

    private void RefreshCapabilityInputs()
    {
        if (EndpointHint is null || SupportsThinking is null || ProfileThinking is null
            || ProfileTemperature is null || SupportsTemperature is null || ProfileTokenField is null)
        {
            return;
        }
        string protocol = ChoiceId(ProfileProtocol);
        EndpointHint.Text = protocol switch
        {
            "ollama" => "Enter the server address, for example http://127.0.0.1:11434.",
            "gemini" => "Enter the API base URL up to the API version, before /models.",
            "anthropic" => "Enter the API base URL up to the API version, before /messages.",
            "json_http" => "Enter the API base URL. Configure the relative inference path and response fields below.",
            _ => "Enter the API base URL, before /models, /chat/completions, or /responses.",
        };
        SupportsThinking.IsEnabled = HasThinkingBudget(protocol);
        ProfileThinking.IsEnabled = SupportsThinking.IsEnabled && SupportsThinking.IsChecked is true;
        WsVisible(ThinkingChoices, ProfileThinking.IsEnabled);
        ProfileTemperature.IsEnabled = SupportsTemperature.IsChecked is true;
        ProfileTokenField.IsEnabled = protocol == "openai_chat";
        if (jsonAdapterPanel is not null) jsonAdapterPanel.Visibility = protocol == "json_http" ? Visibility.Visible : Visibility.Collapsed;
    }

    private static bool HasThinkingBudget(string protocol) => protocol is "anthropic" or "gemini" or "json_http";

    private void SupportedEfforts_Changed(object sender, TextChangedEventArgs args)
    {
        if (!loadingProfile && ProfileEffort is not null)
        {
            RebuildEffortChoices(ChoiceId(ProfileEffort));
        }
    }

    private void RebuildEffortChoices(string selectedEffort)
    {
        var available = ParseEfforts(SupportedEfforts.Text);
        EffortAdvice.Text = available.Length == 0 ? "This service chooses automatically. If your model lists other choices, add them in Advanced settings." : "Choose low for speed or high for harder questions.";
        ProfileEffort.IsEnabled = available.Length > 0;
        ProfileEffort.ItemsSource = available.Select(effort => new Choice(effort, effort))
            .Prepend(new Choice("", "Provider default")).ToArray();
        ProfileEffort.SelectedValue = available.Contains(selectedEffort, StringComparer.Ordinal) ? selectedEffort : "";
    }

    private static string[] ParseEfforts(string raw) =>
        raw.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Distinct(StringComparer.Ordinal).ToArray();

    private async void SaveSettings_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            if (sender == SaveRuntimeButton && !TrackedAuditActive && !activeRun.Flag("configuration_update_pending") &&
                !historyRun.Flag("configuration_update_pending") && profileDrafts.Any(p =>
                    string.IsNullOrWhiteSpace(p == currentProfile ? ProfileModel.Text : p.Model)))
            {
                await WithSettingsWriteAsync(() => SaveIndependentSettingsAsync(BuildSettings(runtimeOnly: true)));
                ShowNotice("Preferences saved. Finish your connection in Connect AI to save the model.");
            }
            else await SaveSettingsAsync();
        }, sender as Button);

    private Task SaveSettingsAsync() => WithSettingsWriteAsync(SaveSettingsCoreAsync);

    private async void ApplyRetainedModels_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(ApplyRetainedModelsAsync, ApplyRetainedModelsButton);

    private Task ApplyRetainedModelsAsync()
    {
        if (TrackedAuditActive || !AuditModelRouting.IsPaused(activeRun) || activeRunId is null)
            throw new UserInputException("Choose a paused audit from Audit or History first.");
        string id = activeRunId;
        return WithSettingsWriteAsync(() => SaveSettingsCoreAsync(id));
    }

    private async Task WithSettingsWriteAsync(Func<Task> operation, bool queueDiscovery = true)
    {
        if (!await settingsWriteGate.WaitAsync(0)) throw new UserInputException("A settings save is already in progress. Wait for it to finish before saving again.");
        savingSettings = true;
        ProvidersPage.IsEnabled = false;
        RefreshAvailability();
        try
        {
            if (runningModelProbe || maintenanceBusy || memoryBusy || intelligenceBusy || localModelsBusy || startingRun || changingRuns.Count > 0)
                throw new UserInputException("Wait for the current model, maintenance, learning, memory or audit-start operation before saving settings.");
            await operation();
        }
        finally
        {
            savingSettings = false;
            ProvidersPage.IsEnabled = true;
            settingsWriteGate.Release();
            RefreshAvailability();
            if (queueDiscovery) QueueModelDiscovery(catalogue: currentPage == "Providers");
        }
    }

    private Task SaveSettingsCoreAsync() => SaveSettingsCoreAsync(null);

    private async Task SaveSettingsCoreAsync(string? retainedRunId)
    {
        CaptureProfile();
        JsonObject snapshot = BuildSettings();
        JsonObject requested = snapshot;
        try
        {
            if (retainedRunId is not null)
            {
                var retained = await RequestAsync("audit.configuration", RunParams(retainedRunId));
                if (retained.Text("run_id") != retainedRunId || activeRunId != retainedRunId)
                    throw new UserInputException("The selected retained audit changed. Select it again before applying models.");
                requested = AuditModelRouting.ForRetainedRun(retained, snapshot);
            }
            string? switchingRun = retainedRunId ?? (RunIsBusy(activeRun) || activeRun.Flag("configuration_update_pending") ? activeRunId :
                RunIsBusy(historyRun) || historyRun.Flag("configuration_update_pending") ? historyRun.Text("run_id") : null);
            var request = new JsonObject { ["settings"] = requested };
            if (switchingRun is not null)
            {
                request["run_id"] = switchingRun;
            }
            JsonObject response = await RequestAsync(switchingRun is null ? "settings.save" : "audit.reconfigure", request);
            JsonObject? saved = response["settings"] as JsonObject;
            if (saved is null)
            {
                saved = (await RequestAsync("settings.get"))["settings"] as JsonObject;
            }
            if (saved is null)
            {
                throw new EngineException("settings_response", "Settings were sent, but the audit engine did not provide the saved settings.");
            }
            var tested = currentProfile?.TestResult;
            LoadSettingsPreservingUpdateDraft(saved);
            if (currentProfile is not null) DisplayConnectionResult(currentProfile.TestResult = tested);
            ProviderSaveConfirmed();
            if (switchingRun is not null)
            {
                await RefreshRunAsync(switchingRun);
            }
            ShowNotice(switchingRun is null ? "Settings saved." : response.Flag("resumed")
                ? "New models applied. The audit resumed with its completed work and remaining budgets."
                : "The audit finished before the switch. New models are saved for the next audit.");
        }
        finally
        {
            foreach (var value in new[] { snapshot, requested })
            foreach (var profile in value["profiles"].Entries().OfType<JsonObject>())
            {
                profile.Remove("api_key");
            }
        }
    }

    private void LoadSettingsPreservingUpdateDraft(JsonObject saved)
    {
        string manifest = ManifestUrl.Text, key = PublisherKey.Text;
        bool autoCheck = AutomaticUpdateCheck.IsChecked is true, autoDownload = AutomaticUpdateDownload.IsChecked is true;
        LoadSettings(saved);
        ManifestUrl.Text = manifest; PublisherKey.Text = key;
        AutomaticUpdateCheck.IsChecked = autoCheck; AutomaticUpdateDownload.IsChecked = autoDownload;
    }

    private static string ReadProviderFields(ProviderFieldsEditor? editor, string label, string fallback = "{}")
    {
        try { return editor?.Read().ToJsonString() ?? fallback; }
        catch (InvalidOperationException exception) { throw new UserInputException(label + ": " + exception.Message); }
    }

    private JsonObject BuildSettings(bool runtimeOnly = false)
    {
        var next = (JsonObject)settings.DeepClone();
        next["version"] = 1;
        next["model_discovery"] = new JsonObject
        {
            ["auto_refresh"] = autoCatalogue?.IsChecked is true,
            ["auto_capabilities"] = autoCapabilities?.IsChecked is true,
            ["refresh_minutes"] = ReadInteger(catalogueMinutes?.Text ?? "60", "Model catalogue refresh interval")
        };
        next["network_mode"] = CurrentNetworkMode;
        next["allow_remote_ai"] = CurrentNetworkMode == "online" && AllowRemoteAi.IsChecked is true;
        next["max_workers"] = ReadInteger(MaxWorkers.Text, "Concurrent workers");
        next["worker_selection"] = automaticWorkers?.IsChecked is true ? "automatic" : "manual";
        next["task_timeout_seconds"] = ReadNumber(TaskTimeout.Text, "Task timeout", 1, 604800);
        next["run_timeout_seconds"] = ReadNumber(RunTimeout.Text, "Run timeout", 1, 604800);
        next["max_tool_calls"] = ReadInteger(MaxToolCalls.Text, "Maximum tool calls");
        StoreRunCost(next);
        next["max_tokens_per_run"] = ReadInteger(MaxRunTokens.Text, "Tokens per run");
        next["planning_page_bytes"] = ReadInteger(PlanningPageBytes.Text, "Evidence page size in bytes");
        next["planning_page_selection"] = AutomaticPlanningPages.IsChecked is true ? "automatic" : "manual";
        if (runtimeOnly) return next;
        var roles = next["roles"] as JsonObject ?? new JsonObject();
        roles["planner"] = ChoiceId(PlannerRole);
        roles["verifier"] = ChoiceId(VerifierRole);
        roles["repair"] = ChoiceId(RepairRole);
        if (next["roles"] is null)
        {
            next["roles"] = roles;
        }

        next["profiles"] = new JsonArray(profileDrafts.Select(profile => BuildProfile(profile, includeModelSettings: true)).ToArray());
        return next;
    }

    private static JsonObject BuildProfile(ProfileDraft profile, bool includeModelSettings)
    {
        string name = profile.Name.Trim();
        string endpoint = profile.Endpoint.Trim();
        string model = profile.Model.Trim();
        string description = name.Length == 0 ? "Provider profile" : name;
        if (name.Length == 0 || !Protocols.Any(choice => choice.Value == profile.Protocol))
        {
            throw new UserInputException("Give each provider a name and choose its API protocol.");
        }
        RequireHttpEndpoint(endpoint, description + " endpoint");
        if (profile.Original.Flag("has_api_key") && profile.Key is null && !profile.ClearKey &&
            (endpoint.TrimEnd('/') != profile.Original.Text("base_url").TrimEnd('/') || profile.Protocol != profile.Original.Text("protocol")))
            throw new UserInputException("The service address changed. Replace or remove the saved key before using this address.");
        if (includeModelSettings && model.Length == 0)
        {
            throw new UserInputException($"Choose Find models for {description}, then select a model. You can also enter its name.");
        }
        if (profile.ClearKey && profile.Key is not null)
        {
            throw new UserInputException($"Choose whether to replace or remove the saved key for {description}.");
        }

        var value = (JsonObject)profile.Original.DeepClone();
        value["name"] = name;
        value["protocol"] = profile.Protocol;
        value["base_url"] = endpoint;
        value["timeout_seconds"] = ReadNumber(profile.Timeout, $"{description} request timeout", double.Epsilon, 4_000_000);
        value.Remove("has_api_key");
        value.Remove("api_key");
        try
        {
            value["discovery"] = JsonNode.Parse(profile.Discovery) as JsonObject
                ?? throw new UserInputException("The metadata mapping must be a JSON object.");
        }
        catch (JsonException) { throw new UserInputException("The metadata mapping contains invalid JSON."); }
        if (profile.Protocol == "json_http")
        {
            try
            {
                value["adapter"] = JsonNode.Parse(profile.Adapter) as JsonObject
                    ?? throw new UserInputException("The custom API mapping must be a JSON object.");
                ValidateAdditionalFields(value["adapter"]!);
            }
            catch (JsonException)
            {
                throw new UserInputException("The custom API mapping contains invalid JSON.");
            }
        }
        else value.Remove("adapter");
        if (!includeModelSettings)
        {
            AddCredentialInput(value, profile);
            return value;
        }
        value["model"] = model;
        value["max_output_tokens"] = ReadInteger(profile.Tokens, $"{description} output token limit");
        if (long.TryParse(value["capabilities"].NumberText("max_output_tokens"), out long maximum)
            && maximum > 0 && value["max_output_tokens"]!.GetValue<long>() > maximum)
            throw new UserInputException($"This model reports a maximum of {maximum} output tokens. Choose a smaller reply limit.");
        if (profile.Protocol == "openai_chat") value["token_limit_parameter"] = profile.TokenField;
        else value.Remove("token_limit_parameter");
        value.Remove("reasoning_effort");
        value.Remove("thinking_budget");
        value.Remove("temperature");

        var capabilities = value["capabilities"] as JsonObject ?? new JsonObject();
        string[] efforts = ParseEfforts(profile.Efforts);
        capabilities["reasoning_efforts"] = new JsonArray(efforts.Select(effort => (JsonNode?)JsonValue.Create(effort)).ToArray());
        capabilities["thinking_budget"] = profile.CanThink && HasThinkingBudget(profile.Protocol);
        capabilities["temperature"] = profile.HasTemperature;
        capabilities["structured_output"] = profile.StructuredOutput;
        capabilities["vision"] = profile.Vision;
        if (value["capabilities"] is null)
        {
            value["capabilities"] = capabilities;
        }
        if (efforts.Contains(profile.Effort, StringComparer.Ordinal))
        {
            value["reasoning_effort"] = profile.Effort;
        }
        if (profile.CanThink && HasThinkingBudget(profile.Protocol) && !string.IsNullOrWhiteSpace(profile.Thinking))
        {
            value["thinking_budget"] = ReadInteger(profile.Thinking, $"{description} thinking budget", minimum: 0);
        }
        if (profile.HasTemperature && !string.IsNullOrWhiteSpace(profile.Temperature))
        {
            value["temperature"] = ReadNumber(profile.Temperature, $"{description} temperature", 0);
        }

        var extra = new JsonObject();
        if (!string.IsNullOrWhiteSpace(profile.Extra))
        {
            try
            {
                extra = JsonNode.Parse(profile.Extra) as JsonObject
                    ?? throw new UserInputException($"Additional request fields for {description} must be a JSON object.");
            }
            catch (JsonException)
            {
                throw new UserInputException($"Additional request fields for {description} contain invalid JSON.");
            }
            ValidateAdditionalFields(extra);
        }
        value["extra_body"] = extra;
        AddCredentialInput(value, profile);
        return value;
    }

    private static void AddCredentialInput(JsonObject value, ProfileDraft profile)
    {
        if (profile.ClearKey)
        {
            value["api_key"] = "";
        }
        else if (profile.Key is not null)
        {
            value["api_key"] = Reveal(profile.Key);
        }
    }

    private static void ValidateAdditionalFields(JsonNode node)
    {
        if (node is JsonObject fields)
        {
            foreach (var (name, value) in fields)
            {
                string normalizedName = new(name.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());
                if (CredentialFieldNames.Contains(normalizedName, StringComparer.Ordinal))
                {
                    throw new UserInputException("Enter credentials in the API key field.");
                }
                if (value is not null)
                {
                    ValidateAdditionalFields(value);
                }
            }
        }
        else if (node is JsonArray)
        {
            foreach (var value in node.Entries())
            {
                ValidateAdditionalFields(value);
            }
        }
    }

    private static void RequireHttpEndpoint(string input, string description)
    {
        if (!Uri.TryCreate(input, UriKind.Absolute, out Uri? address) ||
            address.Scheme is not ("http" or "https") || address.Host.Length == 0 ||
            address.UserInfo.Length > 0 || address.Fragment.Length > 0 || address.Query.Length > 0)
        {
            throw new UserInputException($"{description} must be an HTTP(S) URL without credentials, a query, or a fragment.");
        }
    }

    private static long ReadInteger(string text, string label, long minimum = 1)
    {
        if (!long.TryParse(text.Trim(), NumberStyles.Integer, CultureInfo.CurrentCulture, out long value) || value < minimum)
        {
            throw new UserInputException($"{label} must be a whole number of at least {minimum}.");
        }
        return value;
    }

    private static double ReadNumber(string text, string label, double minimum, double maximum = double.MaxValue)
    {
        if (!double.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.CurrentCulture, out double value)
            && !double.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out value)
            || !double.IsFinite(value) || value < minimum || value > maximum)
        {
            string interval = minimum == double.Epsilon ? "greater than zero" : $"at least {minimum}";
            if (maximum != double.MaxValue)
            {
                interval += $" and at most {maximum}";
            }
            throw new UserInputException($"{label} must be a number {interval}.");
        }
        return value;
    }

    private async void DiscoverModels_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => DiscoverSelectedAsync(catalogue: true, probe: false), DiscoverModelsButton);

    private async void TestModel_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => ProbeModelAsync(discover: false), TestModelButton);

    private sealed record ConnectionResult(string Heading, string Detail, bool Failed = false);

    private void DisplayConnectionResult(ConnectionResult? result, bool bringIntoView = false)
    {
        ConnectionTestTitle.Text = result?.Heading ?? "Connection not tested";
        ConnectionTestDetail.Text = result?.Detail ?? "Choose Test connection to check the selected model and its JSON response.";
        WsVisible(FailedTestActions, result?.Failed == true);
        ConnectionTestPanel.SetResourceReference(Border.BorderBrushProperty, result?.Failed == true ? "Danger" : result is null ? "Line" : "Accent");
        if (bringIntoView && ProvidersPage.IsVisible) ConnectionTestPanel.BringIntoView();
    }

    private void ReviewProvider_Click(object sender, RoutedEventArgs args)
    {
        AdvancedConnection.IsExpanded = true;
        ServiceAddress.BringIntoView();
    }

    private async Task ProbeModelAsync(bool discover)
    {
        if (discover)
        {
            await DiscoverSelectedAsync(catalogue: true, probe: false);
            return;
        }
        if (runningModelProbe || currentProfile is not { } profile) return;
        JsonObject? request = null;
        long expectedRevision = discoveryRevision;
        void Report(ConnectionResult result)
        {
            if (closing || currentProfile != profile || expectedRevision != discoveryRevision) return;
            profile.TestResult = result;
            DisplayConnectionResult(result, bringIntoView: true);
        }
        try
        {
            CaptureProfile();
            expectedRevision = discoveryRevision;
            request = BuildProfile(profile, includeModelSettings: true);
            var timeout = TimeSpan.FromSeconds(request["timeout_seconds"]!.GetValue<double>() + 15);
            if (profile.ReviewAddress)
            {
                profile.ReviewAddress = false;
                QueueProviderSave();
            }
            runningModelProbe = true;
            Report(new("Testing connection…", RedactKeys($"Waiting for a sample JSON reply from {request.Text("model")}.")));
            RefreshAvailability();
            JsonObject response = await RequestAsync("models.test", new JsonObject { ["profile"] = request }, timeout);
            if (!response.Flag("ok")) throw new UserInputException("The selected model did not confirm a valid sample response.");
            Report(new($"Connection passed · {DateTime.Now:T}",
                RedactKeys($"{request.Text("model")} returned the expected JSON. This sample checks connectivity only.")));
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            Report(new($"Connection test failed · {DateTime.Now:T}",
                UserMessage(exception) + " Check the service address, key, model and network permissions, then try again.", Failed: true));
        }
        finally
        {
            request?.Remove("api_key");
            runningModelProbe = false;
            RefreshAvailability();
            ResumePendingModelDiscovery();
        }
    }

    private void DisposeCredentialDrafts()
    {
        ProfileKey.Clear();
        foreach (var profile in profileDrafts)
        {
            profile.Key?.Dispose();
            profile.Key = null;
        }
    }

    private static string Reveal(SecureString secret)
    {
        IntPtr memory = Marshal.SecureStringToBSTR(secret);
        try
        {
            return Marshal.PtrToStringBSTR(memory);
        }
        finally
        {
            Marshal.ZeroFreeBSTR(memory);
        }
    }

    private string RedactKeys(string message)
    {
        using SecureString typed = ProfileKey.SecurePassword;
        if (typed.Length > 0)
        {
            message = message.Replace(Reveal(typed), "[redacted]", StringComparison.Ordinal);
        }
        foreach (var draft in profileDrafts)
        {
            if (draft.Key is { Length: > 0 } key)
            {
                message = message.Replace(Reveal(key), "[redacted]", StringComparison.Ordinal);
            }
        }
        return message;
    }
}
