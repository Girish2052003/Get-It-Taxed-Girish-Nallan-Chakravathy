using Avalonia.Controls;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private sealed class ProfileDraft(JsonObject data)
    {
        internal JsonObject Data = data;
        internal JsonObject Saved = (JsonObject)data.DeepClone();
        internal string Secret = "";
        internal bool ClearKey;
        internal DateTime CatalogueRead;
        internal string CapabilityRead = "";
        internal string Id => Data.Text("id");
        public override string ToString() => Data.Text("name", Id);
    }
    private sealed record RoleItem(string Id, string Label) { public override string ToString() => Label; }
    private readonly List<ProfileDraft> profileDrafts = [];
    private ProfileDraft? currentProfile;
    private bool loadingProfile, savingSettings, discoveryBusy;
    private readonly SemaphoreSlim settingsWriteGate = new(1, 1);
    private long profileRevision;
    private readonly ComboBox profileList = new(), protocol = Choices("openai_chat", "openai_responses", "anthropic", "gemini", "ollama", "json_http");
    private readonly TextBox profileName = Input(), profileEndpoint = Input(), profileModel = Input(), profileKey = Input();
    private readonly TextBox profileTokens = Input("8192"), profileTimeout = Input("120"), profileEfforts = Input(), profileThinking = Input(), profileTemperature = Input();
    private readonly ComboBox profileEffort = Choices(""), profileTokenField = Choices("max_completion_tokens", "max_tokens"), catalogue = new();
    private readonly CheckBox clearProfileKey = Check("Remove the saved credential"), supportsThinking = Check("Model supports a thinking budget"), supportsTemperature = Check("Model supports temperature");
    private readonly CheckBox supportsStructured = Check("Model supports structured output"), supportsVision = Check("Model supports vision");
    private readonly TextBlock credentialStatus = Hint("Credentials are kept in the operating system's protected credential store."), discoveryStatus = Hint("");
    private readonly TextBlock connectionSummary = Hint("");
    private readonly TextBox connectionDetails = Readout(72);
    private readonly Expander connectionMore = new() { Header = "Connection details", HorizontalAlignment = Avalonia.Layout.HorizontalAlignment.Stretch };
    private readonly TextBlock credentialStorage = Hint("Secure storage availability is reported by the operating system.");
    private readonly StructuredFields extraFields = new(), adapterFields = new(bindings: true), discoveryFields = new();
    private readonly ComboBox plannerRole = new(), verifierRole = new(), repairRole = new();
    private readonly CheckBox autoCatalogue = Check("Automatically refresh the selected provider catalogue", true), autoCapabilities = Check("Discover capabilities when the selected model changes", true);
    private readonly TextBox catalogueMinutes = Input("60");
    private readonly ComboBox networkMode = Choices("offline", "local", "online");
    private readonly CheckBox allowRemote = Check("Allow my chosen online AI services to receive audit instructions and evidence");
    private readonly CheckBox automaticWorkers = Check("Choose recommended workers automatically for each new audit", true);
    private readonly TextBox maxWorkers = Input("4"), taskTimeout = Input("120"), runTimeout = Input("7200"), maxCalls = Input("100"), maxRunTokens = Input("1000000");
    private readonly TextBox planningPageBytes = Input("11000");
    private readonly CheckBox automaticPlanningPages = Check("Automatically fit evidence to model context when supported", true);
    private readonly TextBlock hardwareSummary = Hint("Measure hardware to see available resources and conservative worker guidance.");
    private readonly TextBox hardwareDetails = Readout();
    private JsonObject? hardwareRecommendation;

    private void BuildProvidersPage()
    {
        var page = Page("Providers", "AI providers", "Choose a model and test your connection. To allow remote AI, open Settings.");
        // Change only the labels. Profiles and capability checks keep their stable IDs.
        protocol.ItemTemplate = new Avalonia.Controls.Templates.FuncDataTemplate<string>((id, _) =>
            new TextBlock { Text = id switch
            {
                "openai_chat" => "OpenAI-compatible chat", "openai_responses" => "OpenAI Responses",
                "anthropic" => "Anthropic Messages", "gemini" => "Google Gemini",
                "ollama" => "Ollama", "json_http" => "Custom JSON service", _ => id
            }, TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        var profiles = Section(page, "Provider profiles");
        Field(profiles, "Selected profile", profileList);
        var profileButtons = Row(profiles);
        Action(profileButtons, "Add profile", () =>
        {
            CaptureProfile();
            var draft = new ProfileDraft(new JsonObject { ["id"] = "profile-" + Guid.NewGuid().ToString("N")[..12], ["name"] = "New provider",
                ["protocol"] = "ollama", ["base_url"] = "http://127.0.0.1:11434", ["model"] = "", ["timeout_seconds"] = 120, ["max_output_tokens"] = 8192 });
            profileDrafts.Add(draft); RebuildProfiles(draft); return Task.CompletedTask;
        }, () => ready && !savingSettings && !discoveryBusy);
        Action(profileButtons, "Remove selected profile", async () =>
        {
            if (currentProfile is null) return;
            if (!await ConfirmAsync("Remove provider?", "Remove this profile from the draft settings? Save settings to apply the removal and select replacement agent roles.")) return;
            currentProfile.Secret = ""; profileDrafts.Remove(currentProfile); currentProfile = null; RebuildProfiles(profileDrafts.FirstOrDefault());
        }, () => ready && currentProfile is not null && !savingSettings && !discoveryBusy);
        profileList.SelectionChanged += async (_, _) =>
        {
            if (loadingProfile) return;
            try { CaptureProfile(); LoadProfile(profileList.SelectedItem as ProfileDraft); }
            catch (Exception exception) { loadingProfile = true; profileList.SelectedItem = currentProfile; loadingProfile = false; ShowNotice(SafeMessage(exception), true); }
            await MaybeDiscoverAutomaticallyAsync();
        };
        Field(profiles, "Profile name", profileName); Field(profiles, "Connection type", protocol);
        Field(profiles, "Server address (HTTP or HTTPS)", profileEndpoint);
        profileKey.PasswordChar = '●'; Field(profiles, "New API key (leave blank to keep the stored key)", profileKey);
        profiles.Children.Add(credentialStatus);
        var storage = OptionalSection(profiles, "Manage saved keys");
        storage.Children.Add(clearProfileKey); storage.Children.Add(credentialStorage);
        var credentialButtons = Row(storage);
        Action(credentialButtons, "Check secure storage", () => RefreshCredentialStorageAsync(false));
        Action(credentialButtons, "Unlock secure storage", () => RefreshCredentialStorageAsync(true));
        storage.Children.Add(Hint("Use your computer’s own prompt to unlock saved keys. Never enter your computer password here."));
        Field(profiles, "Model name or ID", profileModel);
        Field(profiles, "Available models", catalogue);
        catalogue.SelectionChanged += (_, _) => { if (!loadingProfile && catalogue.SelectedItem is string value) profileModel.Text = value; };
        var capability = OptionalSection(profiles, "Model options and limits");
        Field(capability, "Maximum output tokens", profileTokens); Field(capability, "Request timeout in seconds", profileTimeout);
        Field(capability, "Chat Completions output-limit field", profileTokenField);
        capability.Children.Add(Hint("Use values declared by the provider. Unknown capabilities remain unknown until metadata or a synthetic probe confirms them."));
        Field(capability, "Supported reasoning efforts (comma separated)", profileEfforts); Field(capability, "Selected reasoning effort", profileEffort);
        capability.Children.Add(supportsThinking); Field(capability, "Thinking budget", profileThinking);
        capability.Children.Add(supportsTemperature); Field(capability, "Temperature", profileTemperature);
        capability.Children.Add(supportsStructured); capability.Children.Add(supportsVision);
        var custom = OptionalSection(profiles, "Custom API settings");
        custom.Children.Add(new Expander { Header = "Additional provider request fields", Content = extraFields });
        custom.Children.Add(new Expander { Header = "Custom synchronous JSON API mapping", Content = adapterFields });
        custom.Children.Add(new Expander { Header = "Custom catalogue metadata mapping", Content = discoveryFields });
        custom.Children.Add(Hint("Keep API keys in the API key field. Additional request fields cannot hold credentials."));
        profileEfforts.TextChanged += (_, _) =>
        {
            if (loadingProfile) return;
            string previous = Choice(profileEffort); var efforts = Efforts(); profileEffort.ItemsSource = new[] { "" }.Concat(efforts).ToArray();
            profileEffort.SelectedItem = efforts.Contains(previous) ? previous : "";
        };
        void DraftChanged()
        {
            if (loadingProfile) return;
            profileRevision++;
            ShowConnectionResult("");
        }
        foreach (TextBox field in new[] { profileName, profileEndpoint, profileModel, profileKey, profileTokens, profileTimeout, profileEfforts, profileThinking, profileTemperature })
            field.PropertyChanged += (_, change) => { if (change.Property == TextBox.TextProperty) DraftChanged(); };
        foreach (ComboBox field in new[] { protocol, profileEffort, profileTokenField }) field.SelectionChanged += (_, _) => DraftChanged();
        foreach (CheckBox field in new[] { clearProfileKey, supportsThinking, supportsTemperature, supportsStructured, supportsVision })
            field.IsCheckedChanged += (_, _) => DraftChanged();
        extraFields.Changed += DraftChanged; adapterFields.Changed += DraftChanged; discoveryFields.Changed += DraftChanged;

        var discovery = Section(page, "Check your connection");
        var automatic = OptionalSection(discovery, "Automatic model checks");
        automatic.Children.Add(autoCatalogue); automatic.Children.Add(autoCapabilities); Field(automatic, "Catalogue refresh interval (minutes)", catalogueMinutes);
        var discover = Row(discovery);
        Action(discover, "Refresh catalogue", () => DiscoverAsync(true, false), () => ready && currentProfile is not null && !discoveryBusy);
        Action(discover, "Read capabilities", () => DiscoverAsync(false, false), () => ready && currentProfile is not null && !discoveryBusy);
        Action(discover, "Probe JSON support", () => DiscoverAsync(false, true), () => ready && currentProfile is not null && !discoveryBusy);
        Action(discover, "Test connection", TestConnectionAsync, () => ready && currentProfile is not null && !discoveryBusy);
        connectionMore.Content = connectionDetails;
        discovery.Children.Add(connectionSummary);
        discovery.Children.Add(connectionMore);
        ShowConnectionResult("");
        discovery.Children.Add(discoveryStatus);
        var roles = Section(page, "Agent roles", "Choose who plans, checks and fixes the work. Saving during an audit requests a model change.");
        Field(roles, "Planner", plannerRole); Field(roles, "Independent verifier", verifierRole); Field(roles, "Repair agent", repairRole);
        Action(Row(roles), "Save providers and execution settings", SaveSettingsAsync, () => ready && !savingSettings && !intelligenceBusy && !localJobRunning && !discoveryBusy);
        Action(Row(roles), "Apply models and resume retained audit", ApplyRetainedModelsAsync,
            () => Idle && !savingSettings && !localJobRunning && !discoveryBusy && AuditModelRouting.IsPaused(activeRun));
        roles.Children.Add(Hint("To resume a paused audit, select it in Audit history, then return here. Your progress and remaining limits stay the same."));
        refreshers["Providers"] = MaybeDiscoverAutomaticallyAsync;
    }

    private string[] Efforts() => Text(profileEfforts).Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries).Distinct(StringComparer.Ordinal).ToArray();
    private void LoadSettings(JsonObject value)
    {
        string? selected = currentProfile?.Id;
        ClearProfileSecrets(); settings = (JsonObject)value.DeepClone(); profileDrafts.Clear();
        profileDrafts.AddRange(value["profiles"].Entries().OfType<JsonObject>().Select(item => new ProfileDraft((JsonObject)item.DeepClone())));
        networkMode.SelectedItem = value.Text("network_mode", "offline"); allowRemote.IsChecked = Choice(networkMode) == "online" && value.Flag("allow_remote_ai");
        maxWorkers.Text = value.NumberText("max_workers", "4"); automaticWorkers.IsChecked = value.Text("worker_selection", "manual") == "automatic";
        taskTimeout.Text = value.NumberText("task_timeout_seconds", "120"); runTimeout.Text = value.NumberText("run_timeout_seconds", "7200");
        LoadRunCost(value);
        maxCalls.Text = value.NumberText("max_tool_calls", "100"); maxRunTokens.Text = value.NumberText("max_tokens_per_run", "1000000");
        planningPageBytes.Text = value.NumberText("planning_page_bytes", "11000");
        automaticPlanningPages.IsChecked = value.Text("planning_page_selection", "manual") == "automatic";
        autoCatalogue.IsChecked = value["model_discovery"]?["auto_refresh"]?.GetValue<bool>() ?? true;
        autoCapabilities.IsChecked = value["model_discovery"]?["auto_capabilities"]?.GetValue<bool>() ?? true;
        catalogueMinutes.Text = value["model_discovery"].NumberText("refresh_minutes", "60");
        updateUrl.Text = value["updates"].Text("manifest_url"); publisherKey.Text = value["updates"].Text("trusted_public_key");
        updateAutoCheck.IsChecked = value["updates"].Flag("auto_check");
        updateAutoDownload.IsChecked = value["updates"].Flag("auto_download");
        if (value["credential_storage"] is JsonObject storage) RenderCredentialStorage(storage);
        RebuildProfiles(profileDrafts.FirstOrDefault(p => p.Id == selected) ?? profileDrafts.FirstOrDefault(), value["roles"]);
        AuditModeChanged();
    }
    private void ClearProfileSecrets() { foreach (var draft in profileDrafts) draft.Secret = ""; profileKey.Text = ""; }
    private static string RoleId(ComboBox input) => (input.SelectedItem as RoleItem)?.Id ?? "";
    private void RebuildProfiles(ProfileDraft? selected, JsonNode? roles = null)
    {
        string planner = roles?.Text("planner") ?? RoleId(plannerRole), verifier = roles?.Text("verifier") ?? RoleId(verifierRole), repair = roles?.Text("repair") ?? RoleId(repairRole);
        loadingProfile = true; profileList.ItemsSource = profileDrafts.ToArray(); profileList.SelectedItem = selected; loadingProfile = false;
        foreach (var (selector, id) in new[] { (plannerRole, planner), (verifierRole, verifier), (repairRole, repair) })
        {
            var choices = new[] { new RoleItem("", "Choose a profile") }.Concat(profileDrafts.Select(p => new RoleItem(p.Id, p.ToString()))).ToArray();
            selector.ItemsSource = choices; selector.SelectedItem = choices.FirstOrDefault(p => p.Id == id) ?? choices[0];
        }
        LoadProfile(selected);
    }
    private void LoadProfile(ProfileDraft? draft)
    {
        loadingProfile = true; currentProfile = draft; profileRevision++;
        var profile = draft?.Data ?? new JsonObject();
        profileName.Text = profile.Text("name"); protocol.SelectedItem = profile.Text("protocol", "ollama");
        profileEndpoint.Text = profile.Text("base_url"); profileModel.Text = profile.Text("model");
        profileKey.Text = draft?.Secret ?? ""; clearProfileKey.IsChecked = draft?.ClearKey ?? false;
        credentialStatus.Text = profile.Text("credential_state") switch
        {
            "locked" => "The profile's protected credential is locked. Unlock secure storage before using it.",
            "unavailable" => "Secure storage is unavailable. Your saved key has not been erased; restore the native credential service.",
            "unknown" => "The credential's presence could not be established. Check or unlock secure storage.",
            _ => profile.Flag("has_api_key") ? "A protected credential is saved. Leave the new key blank to keep it." : "No credential is saved for this profile. Local endpoints may not need one."
        };
        profileTokens.Text = profile.NumberText("max_output_tokens", "8192"); profileTimeout.Text = profile.NumberText("timeout_seconds", "120");
        profileTokenField.SelectedItem = profile.Text("token_limit_parameter", "max_completion_tokens");
        var capabilities = profile["capabilities"];
        profileEfforts.Text = string.Join(", ", capabilities?["reasoning_efforts"].Entries().Select(v => v.TextValue()) ?? []);
        profileEffort.ItemsSource = new[] { "" }.Concat(Efforts()).ToArray(); profileEffort.SelectedItem = profile.Text("reasoning_effort");
        supportsThinking.IsChecked = capabilities.Flag("thinking_budget"); supportsTemperature.IsChecked = capabilities.Flag("temperature");
        supportsStructured.IsChecked = capabilities.Flag("structured_output"); supportsVision.IsChecked = capabilities.Flag("vision");
        profileThinking.Text = profile.NumberText("thinking_budget"); profileTemperature.Text = profile.NumberText("temperature");
        extraFields.Load(profile["extra_body"] ?? new JsonObject()); discoveryFields.Load(profile["discovery"] ?? new JsonObject());
        adapterFields.Load(profile["adapter"] ?? new JsonObject { ["path"] = "/infer", ["request"] = new JsonObject
        {
            ["model"] = new JsonObject { ["$input"] = "model" }, ["system"] = new JsonObject { ["$input"] = "system" },
            ["prompt"] = new JsonObject { ["$input"] = "user" }, ["max_new_tokens"] = new JsonObject { ["$input"] = "max_output_tokens" }
        }, ["response_path"] = new JsonArray("text") });
        catalogue.ItemsSource = Array.Empty<string>(); discoveryStatus.Text = ""; ShowConnectionResult(""); loadingProfile = false; RefreshActions();
    }

    private void CaptureProfile()
    {
        if (loadingProfile || currentProfile is null) return;
        string capabilityIdentity = CurrentCapabilityIdentity();
        if (currentProfile.Data["capability_evidence"] is JsonObject previousEvidence && currentProfile.Data.Text("capability_identity") != capabilityIdentity)
        {
            foreach (string field in previousEvidence.Where(pair => pair.Value.Text("status") != "unknown").Select(pair => pair.Key).ToArray())
                ClearDerivedCapability(field);
            currentProfile.Data.Remove("capability_evidence"); currentProfile.Data.Remove("capability_identity");
        }
        var value = (JsonObject)currentProfile.Data.DeepClone();
        value["name"] = Text(profileName); value["protocol"] = Choice(protocol); value["base_url"] = Text(profileEndpoint); value["model"] = Text(profileModel);
        value["max_output_tokens"] = Integer(profileTokens, "Output token limit"); value["timeout_seconds"] = Number(profileTimeout, "Request timeout", double.Epsilon);
        if (Choice(protocol) == "openai_chat") value["token_limit_parameter"] = Choice(profileTokenField); else value.Remove("token_limit_parameter");
        var capabilities = value["capabilities"] as JsonObject ?? new JsonObject();
        capabilities["reasoning_efforts"] = new JsonArray(Efforts().Select(e => (JsonNode?)JsonValue.Create(e)).ToArray());
        capabilities["thinking_budget"] = supportsThinking.IsChecked is true; capabilities["temperature"] = supportsTemperature.IsChecked is true;
        capabilities["structured_output"] = supportsStructured.IsChecked is true; capabilities["vision"] = supportsVision.IsChecked is true;
        value["capabilities"] = capabilities.DeepClone(); value.Remove("reasoning_effort"); value.Remove("thinking_budget"); value.Remove("temperature");
        if (Efforts().Contains(Choice(profileEffort))) value["reasoning_effort"] = Choice(profileEffort);
        if (supportsThinking.IsChecked is true && Text(profileThinking).Length > 0 && Choice(protocol) is "anthropic" or "gemini" or "json_http")
            value["thinking_budget"] = Integer(profileThinking, "Thinking budget", 0);
        if (supportsTemperature.IsChecked is true && Text(profileTemperature).Length > 0) value["temperature"] = Number(profileTemperature, "Temperature");
        value["extra_body"] = extraFields.Read(); value["discovery"] = discoveryFields.Read();
        if (Choice(protocol) == "json_http") value["adapter"] = adapterFields.Read(); else value.Remove("adapter");
        currentProfile.Data = value; currentProfile.Secret = profileKey.Text ?? ""; currentProfile.ClearKey = clearProfileKey.IsChecked is true;
    }
    private static JsonObject BuildProfile(ProfileDraft draft, bool requireModel = true)
    {
        var value = (JsonObject)draft.Data.DeepClone();
        if (value.Text("name").Length == 0) throw new InvalidOperationException("Give every provider profile a name.");
        if (!Uri.TryCreate(value.Text("base_url"), UriKind.Absolute, out var uri) || uri.Scheme is not ("http" or "https") ||
            uri.UserInfo.Length > 0 || uri.Query.Length > 0 || uri.Fragment.Length > 0)
            throw new InvalidOperationException("Use an HTTP(S) endpoint without credentials, query parameters or a fragment.");
        if (requireModel && value.Text("model").Length == 0) throw new InvalidOperationException("Choose or enter a model identifier for " + value.Text("name") + ".");
        if (draft.ClearKey && draft.Secret.Length > 0) throw new InvalidOperationException("Choose whether to replace or remove the saved credential.");
        value.Remove("has_api_key"); value.Remove("api_key");
        if (draft.ClearKey) value["api_key"] = ""; else if (draft.Secret.Length > 0) value["api_key"] = draft.Secret;
        return value;
    }
    private JsonObject BuildSettings()
    {
        CaptureProfile(); var next = (JsonObject)settings.DeepClone();
        next["version"] = 1; next["network_mode"] = Choice(networkMode); next["allow_remote_ai"] = Choice(networkMode) == "online" && allowRemote.IsChecked is true;
        next["worker_selection"] = automaticWorkers.IsChecked is true ? "automatic" : "manual"; next["max_workers"] = Integer(maxWorkers, "Concurrent workers");
        next["task_timeout_seconds"] = Number(taskTimeout, "Task deadline", 1); next["run_timeout_seconds"] = Number(runTimeout, "Audit deadline", 1);
        StoreRunCost(next);
        next["max_tool_calls"] = Integer(maxCalls, "Maximum model calls"); next["max_tokens_per_run"] = Integer(maxRunTokens, "Audit token budget");
        next["planning_page_bytes"] = Integer(planningPageBytes, "Evidence page size in bytes");
        next["planning_page_selection"] = automaticPlanningPages.IsChecked is true ? "automatic" : "manual";
        next["model_discovery"] = new JsonObject { ["auto_refresh"] = autoCatalogue.IsChecked is true, ["auto_capabilities"] = autoCapabilities.IsChecked is true,
            ["refresh_minutes"] = Integer(catalogueMinutes, "Catalogue refresh interval") };
        next["roles"] = new JsonObject { ["planner"] = RoleId(plannerRole), ["verifier"] = RoleId(verifierRole), ["repair"] = RoleId(repairRole) };
        next["profiles"] = new JsonArray(profileDrafts.Select(draft => (JsonNode?)BuildProfile(draft)).ToArray()); return next;
    }
    private async Task SaveSettingsAsync()
        => await WithSettingsWriteAsync(SaveSettingsCoreAsync);
    private async Task WithSettingsWriteAsync(Func<Task> operation)
    {
        if (!await settingsWriteGate.WaitAsync(0)) throw new InvalidOperationException("A settings save is already in progress. Wait for it to finish before making another settings change.");
        savingSettings = true;
        foreach (string page in new[] { "Providers", "Runtime", "Updates" }) pages[page].IsEnabled = false;
        RefreshActions();
        try
        {
            if (intelligenceBusy) throw new InvalidOperationException("Wait for the current learning operation before saving provider and execution settings.");
            await operation();
        }
        finally
        {
            savingSettings = false; settingsWriteGate.Release();
            foreach (string page in new[] { "Providers", "Runtime", "Updates" }) pages[page].IsEnabled = true;
            RefreshActions();
        }
    }
    private Task SaveSettingsCoreAsync() => SaveSettingsCoreAsync(null);
    private async Task ApplyRetainedModelsAsync()
    {
        if (!Idle || !AuditModelRouting.IsPaused(activeRun)) throw new InvalidOperationException("Choose a paused audit from Audit or History first.");
        string id = activeRun.Text("run_id");
        await WithSettingsWriteAsync(async () =>
        {
            changingRun = true; activeGeneration++; activeRequestRevision++; RefreshActions();
            try { await SaveSettingsCoreAsync(id); }
            finally { changingRun = false; RefreshActions(); }
        });
    }
    private async Task SaveSettingsCoreAsync(string? retainedRunId)
    {
        JsonObject snapshot = BuildSettings();
        JsonObject requested = snapshot;
        try
        {
            if (retainedRunId is not null)
            {
                var retained = await RequestAsync("audit.configuration", new JsonObject { ["run_id"] = retainedRunId });
                if (retained.Text("run_id") != retainedRunId || activeRun.Text("run_id") != retainedRunId)
                    throw new InvalidOperationException("The selected retained audit changed. Select it again before applying models.");
                requested = AuditModelRouting.ForRetainedRun(retained, snapshot);
            }
            bool switchRun = retainedRunId is not null || RunIsBusy(activeRun) || activeRun.Flag("configuration_update_pending");
            var parameters = new JsonObject { ["settings"] = requested };
            if (switchRun) parameters["run_id"] = retainedRunId ?? activeRun.Text("run_id");
            var response = await RequestAsync(switchRun ? "audit.reconfigure" : "settings.save", parameters, TimeSpan.FromMinutes(2));
            var saved = response["settings"] as JsonObject ?? (await RequestAsync("settings.get"))["settings"] as JsonObject
                ?? throw new InvalidOperationException("The engine did not return saved settings.");
            LoadSettingsPreservingUpdateDraft(saved); if (switchRun) await RefreshActiveAsync();
            ShowNotice(switchRun ? "Models updated with existing work and remaining audit budgets retained." : "Provider and execution settings saved.");
        }
        finally
        {
            foreach (var value in new[] { snapshot, requested })
                foreach (var p in value["profiles"].Entries().OfType<JsonObject>()) p.Remove("api_key");
        }
    }
    private void LoadSettingsPreservingUpdateDraft(JsonObject saved)
    {
        var draft = (updateUrl.Text, publisherKey.Text, updateAutoCheck.IsChecked, updateAutoDownload.IsChecked);
        LoadSettings(saved);
        updateUrl.Text = draft.Item1; publisherKey.Text = draft.Item2; updateAutoCheck.IsChecked = draft.Item3; updateAutoDownload.IsChecked = draft.Item4;
    }

    private static string DiscoveryIdentity(ProfileDraft draft) => JsonSerializer.Serialize(new[] { draft.Id, draft.Data.Text("protocol"),
        draft.Data.Text("base_url").TrimEnd('/'), draft.Data.Text("model"), draft.Data["discovery"]?.ToJsonString() ?? "{}", draft.Data["adapter"]?.ToJsonString() ?? "" });
    private string CurrentCapabilityIdentity() => JsonSerializer.Serialize(new[] { Choice(protocol), Text(profileEndpoint).TrimEnd('/'), Text(profileModel),
        discoveryFields.Read().ToJsonString(), Choice(protocol) == "json_http" ? adapterFields.Read().ToJsonString() : "" });
    private void ClearDerivedCapability(string field)
    {
        (currentProfile?.Data["capabilities"] as JsonObject)?.Remove(field);
        switch (field)
        {
            case "thinking_budget": supportsThinking.IsChecked = false; profileThinking.Text = ""; break;
            case "temperature": supportsTemperature.IsChecked = false; profileTemperature.Text = ""; break;
            case "structured_output": supportsStructured.IsChecked = false; break;
            case "vision": supportsVision.IsChecked = false; break;
            case "reasoning_efforts": profileEfforts.Text = ""; profileEffort.ItemsSource = new[] { "" }; profileEffort.SelectedIndex = 0; break;
        }
    }
    private async Task MaybeDiscoverAutomaticallyAsync()
    {
        if (!ready || closing || refreshingApp || savingSettings || discoveryBusy || pageName != "Providers" || currentProfile is null) return;
        try { CaptureProfile(); } catch (InvalidOperationException) { return; }
        var draft = currentProfile;
        if (draft.Secret.Length > 0 || draft.ClearKey || draft.Data.Text("base_url").TrimEnd('/') != draft.Saved.Text("base_url").TrimEnd('/') || draft.Data.Text("protocol") != draft.Saved.Text("protocol"))
        { discoveryStatus.Text = "Save the new address or key, or choose Refresh catalogue to check it now."; return; }
        if (draft.Data.Text("base_url").Length == 0) return;
        int minutes = settings["model_discovery"].Number("refresh_minutes", 60);
        if (autoCatalogue.IsChecked is true && (settings["model_discovery"]?["auto_refresh"]?.GetValue<bool>() ?? true) &&
            (DateTime.UtcNow - draft.CatalogueRead).TotalMinutes >= minutes)
            await DiscoverAsync(true, false, false);
        if (currentProfile != draft) return;
        if (autoCapabilities.IsChecked is true && (settings["model_discovery"]?["auto_capabilities"]?.GetValue<bool>() ?? true) &&
            draft.Data.Text("model").Length > 0 && draft.CapabilityRead != DiscoveryIdentity(draft))
            await DiscoverAsync(false, false, false);
    }
    private async Task DiscoverAsync(bool list, bool probeCapabilities, bool refresh = true)
    {
        if (discoveryBusy || currentProfile is null) return;
        CaptureProfile(); var draft = currentProfile; var profile = BuildProfile(draft, !list);
        long revision = profileRevision; string identity = DiscoveryIdentity(draft); discoveryBusy = true; RefreshActions();
        try
        {
            var response = await RequestAsync(list ? "models.catalog" : "models.capabilities", new JsonObject
            { ["profile"] = profile, ["refresh"] = refresh, ["probe"] = probeCapabilities }, TimeSpan.FromSeconds(Math.Max(60, Number(profileTimeout, "Request timeout", 1)) + 10));
            if (revision != profileRevision || currentProfile != draft || identity != DiscoveryIdentity(draft)) return;
            loadingProfile = true;
            try
            {
                if (list)
                {
                    string[] models = response["models"].Entries().Select(m => m.Text("id")).Where(m => m.Length > 0).Distinct().ToArray();
                    catalogue.ItemsSource = models;
                    draft.CatalogueRead = DateTime.UtcNow;
                    if (response.Flag("complete") && !response.Flag("stale") && DateTime.TryParse(response.Text("fetched_at"), CultureInfo.InvariantCulture,
                        DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out DateTime fetched)) draft.CatalogueRead = fetched;
                    discoveryStatus.Text = response.Flag("complete") ? $"{models.Length} models · {(response.Flag("cached") ? "saved list" : "updated")} {response.Text("fetched_at")}" : "The model list is incomplete. You can enter the model name yourself.";
                }
                else
                {
                    draft.CapabilityRead = identity;
                    ApplyCapabilities(response);
                    discoveryStatus.Text = response["evidence"] is JsonObject evidence
                        ? string.Join(Environment.NewLine, evidence.Select(pair => $"{JsonFields.Label(pair.Key)} · {JsonFields.Label(pair.Value.Text("status", "unknown"))} ({JsonFields.Label(pair.Value.Text("source", "not provided"))})"))
                        : "The provider did not confirm which features this model supports.";
                    if (probeCapabilities) discoveryStatus.Text += "\nThis test checks the reply format. Check audit accuracy separately.";
                }
                if (response.Flag("stale")) discoveryStatus.Text += "\nThe update failed. These saved results may be out of date.";
                foreach (string field in new[] { "refresh_error", "metadata_error", "probe_error" }) if (response.Text(field).Length > 0) discoveryStatus.Text += "\n" + RedactDraftKeys(response.Text(field));
            }
            finally { loadingProfile = false; }
        }
        finally { profile.Remove("api_key"); discoveryBusy = false; RefreshActions(); }
    }
    private void ApplyCapabilities(JsonObject response)
    {
        var known = response["capabilities"] as JsonObject;
        if (known is null || currentProfile is null) return;
        if (currentProfile.Data["capability_evidence"] is JsonObject previous)
            foreach (string field in previous.Where(pair => pair.Value.Text("status") != "unknown" && !known.ContainsKey(pair.Key)).Select(pair => pair.Key).ToArray())
                ClearDerivedCapability(field);
        var capabilities = currentProfile.Data["capabilities"] as JsonObject ?? new JsonObject();
        foreach (var pair in known) capabilities[pair.Key] = pair.Value?.DeepClone();
        currentProfile.Data["capabilities"] = capabilities.DeepClone();
        currentProfile.Data["capability_evidence"] = response["evidence"]?.DeepClone();
        currentProfile.Data["capability_identity"] = CurrentCapabilityIdentity();
        foreach (var (field, control) in new[] { ("thinking_budget", supportsThinking), ("temperature", supportsTemperature), ("structured_output", supportsStructured), ("vision", supportsVision) })
            if (known[field] is JsonValue value && value.TryGetValue<bool>(out bool flag)) control.IsChecked = flag;
        if (known["reasoning_efforts"] is JsonArray efforts)
        {
            string selected = Choice(profileEffort); string[] allowed = efforts.Select(v => v.TextValue()).ToArray();
            profileEfforts.Text = string.Join(", ", allowed); profileEffort.ItemsSource = new[] { "" }.Concat(allowed).ToArray(); profileEffort.SelectedItem = allowed.Contains(selected) ? selected : "";
        }
        if (known["max_output_tokens"] is JsonValue maximum && maximum.TryGetValue<long>(out long limit) &&
            long.TryParse(Text(profileTokens), out long current) && current > limit) profileTokens.Text = limit.ToString(CultureInfo.InvariantCulture);
    }
    // Keep an explicit connection test separate from automatic model-list updates.
    private void ShowConnectionResult(string summary, string details = "")
    {
        connectionSummary.Text = summary.Length == 0 ? "" : RedactDraftKeys(summary);
        connectionSummary.IsVisible = summary.Length > 0;
        connectionMore.IsExpanded = false;
        connectionDetails.Text = details.Length == 0 ? "" : RedactDraftKeys(details);
        connectionMore.IsVisible = details.Length > 0;
    }

    private void ShowConnectionTest(JsonObject result)
    {
        string model = result.Text("model", "the selected model");
        ShowConnectionResult(result.Flag("ok")
            ? $"Connected to {model}. The reply passed the format check. Test a sample audit before using this model for client work."
            : "The model did not pass the connection test. Check the model and try again.",
            string.Join(Environment.NewLine, new[] { result.Text("model"), result.Text("protocol"), result.Text("message") }
                .Where(value => value.Length > 0)));
    }

    private async Task TestConnectionAsync()
    {
        CaptureProfile(); if (currentProfile is null) throw new InvalidOperationException("Select a provider profile.");
        var draft = currentProfile; long revision = profileRevision; string identity = DiscoveryIdentity(draft);
        var value = BuildProfile(draft); discoveryBusy = true;
        bool StillCurrent() => currentProfile == draft && revision == profileRevision && identity == DiscoveryIdentity(draft);
        try
        {
            ShowConnectionResult("Testing the connection…");
            RefreshActions();
            var result = await RequestAsync("models.test", new JsonObject { ["profile"] = value }, TimeSpan.FromSeconds(Math.Max(60, Number(profileTimeout, "Request timeout")) + 10));
            if (StillCurrent()) ShowConnectionTest(result);
        }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        {
            if (StillCurrent()) ShowConnectionResult("The connection test failed. Check the address, model, key and network settings.",
                SafeMessage(exception));
        }
        finally { value.Remove("api_key"); discoveryBusy = false; RefreshActions(); }
    }
    private void RenderCredentialStorage(JsonObject status)
    {
        credentialStorage.Text = $"{JsonFields.Label(status.Text("backend", "unknown"))} · " +
            (status.Flag("locked") ? "locked" : status.Flag("available") ? "available" : "unavailable") +
            (status.Flag("persistent") ? " · persistent protected storage" : " · persistence is unavailable") + "\n" + status.Text("message");
    }
    private async Task RefreshCredentialStorageAsync(bool unlock)
    {
        var result = await RequestAsync(unlock ? "credentials.unlock" : "credentials.status", timeout: TimeSpan.FromMinutes(3));
        RenderCredentialStorage(result["credential_storage"] as JsonObject ?? result);
        // Refresh only saved credential indicators. Never reload the draft or its input text here.
        var current = (await RequestAsync("settings.get"))["settings"] as JsonObject;
        foreach (var draft in profileDrafts)
        {
            var saved = current?["profiles"].Entries().FirstOrDefault(profile => profile.Text("id") == draft.Id);
            if (saved is not null)
            {
                draft.Data["credential_state"] = saved["credential_state"]?.DeepClone();
                draft.Data["has_api_key"] = saved["has_api_key"]?.DeepClone();
            }
        }
        if (currentProfile is not null) credentialStatus.Text = "Selected profile credential: " + JsonFields.Label(currentProfile.Data.Text("credential_state", "unknown"));
    }

    private void BuildRuntimePage()
    {
        var page = Page("Runtime", "Settings", "Choose where the app can connect and set limits for new audits.");
        networkMode.ItemTemplate = new Avalonia.Controls.Templates.FuncDataTemplate<string>((id, _) =>
            new TextBlock { Text = id switch
            {
                "offline" => "Offline", "local" => "Local network", "online" => "Online", _ => id
            } });
        var policy = Section(page, "Connections"); Field(policy, "Network access", networkMode); policy.Children.Add(allowRemote);
        var networkHelp = Hint(""); policy.Children.Add(networkHelp);
        void ExplainNetwork()
        {
            string mode = Choice(networkMode);
            allowRemote.IsVisible = allowRemote.IsEnabled = mode == "online";
            if (!allowRemote.IsEnabled) allowRemote.IsChecked = false;
            networkHelp.Text = mode switch
            {
                "online" => "Online updates are available. Tick the box above to allow the online AI services you choose.",
                "local" => "AI services on your private network may receive audit data when you use them.",
                _ => "Work stays on this computer. You can use local models. Online updates are off."
            };
        }
        networkMode.SelectionChanged += (_, _) => ExplainNetwork();
        ExplainNetwork();
        var execution = OptionalSection(page, "Audit limits"); execution.Children.Add(automaticWorkers);
        Field(execution, "Manual concurrent workers", maxWorkers); Field(execution, "Task deadline (seconds)", taskTimeout); Field(execution, "Whole-audit deadline (seconds)", runTimeout);
        Field(execution, "Maximum model/tool requests per audit", maxCalls); Field(execution, "Reserved token budget per audit", maxRunTokens);
        execution.Children.Add(automaticPlanningPages);
        Field(execution, "Evidence per model request (page bytes)", planningPageBytes);
        execution.Children.Add(Hint("Automatic sizing uses your provider’s token count and some of the audit request limit. If unavailable, the app uses your saved size. Choose 2,048–22,000 bytes. Smaller pages need more requests."));
        BuildRunCostControls(execution);
        Action(Row(page), "Save providers and execution settings", SaveSettingsAsync, () => ready && !savingSettings && !intelligenceBusy && !localJobRunning && !discoveryBusy);
        var hardware = OptionalSection(page, "Check this computer"); hardware.Children.Add(hardwareSummary); var buttons = Row(hardware);
        Action(buttons, "Measure available resources", RefreshHardwareAsync);
        Action(buttons, "Use recommended worker count", () =>
        {
            if (hardwareRecommendation is null) throw new InvalidOperationException("Measure the hardware first.");
            maxWorkers.Text = hardwareRecommendation.NumberText("recommended_workers", "1"); automaticWorkers.IsChecked = false;
            ShowNotice("The measured recommendation is applied to your draft. Save settings to use it for new audits."); return Task.CompletedTask;
        }, () => Idle && hardwareRecommendation is not null);
        hardware.Children.Add(new Expander { Header = "Measurements, constraints and uncertainty", Content = hardwareDetails });
        refreshers["Runtime"] = RefreshHardwareAsync;
    }
    private async Task RefreshHardwareAsync()
    {
        hardwareRecommendation = await RequestAsync("runtime.recommendations");
        var devices = await RequestAsync("hardware.discover");
        hardwareSummary.Text = $"Recommended workers: {hardwareRecommendation.NumberText("recommended_workers", "unknown")} · native architecture: {devices["platform"].Text("native_arch", "unknown")} · process: {devices["platform"].Text("process_arch", "unknown")}\n" +
            devices["platform_support"].Text("summary", "Operating system prerequisites have not been measured.") + "\n" + devices.Text("note", "Available memory and processor limits are measured for this process. GPU detection does not prove inference support.");
        hardwareDetails.Text = new JsonObject { ["workers"] = hardwareRecommendation.DeepClone(), ["hardware"] = devices.DeepClone() }.ToJsonString(JsonFields.Indented);
    }
}
