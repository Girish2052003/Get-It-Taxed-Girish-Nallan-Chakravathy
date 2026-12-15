using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Each shortcut starts an independent connection. A profile name never routes a secret.
    private sealed record ServicePreset(string Name, string Protocol, string Address);
    private static readonly ServicePreset[] Services =
    [
        new("OpenAI", "openai_responses", "https://api.openai.com/v1"),
        new("Claude", "anthropic", "https://api.anthropic.com/v1"),
        new("Gemini", "gemini", "https://generativelanguage.googleapis.com/v1beta"),
        new("DeepSeek", "openai_chat", "https://api.deepseek.com"),
        new("Kimi", "openai_chat", "https://api.moonshot.ai/v1"),
        new("Qwen · Singapore", "openai_chat", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    ];

    private async void OpenGuidedPage(object sender, RoutedEventArgs args)
    {
        if (sender is Button { Tag: string page })
            await ExecuteUiAsync(async () => {
                await NavigateBehaviorPageAsync(page);
                if (page == "Workspace") OpenWorkspacePreferences();
            });
    }

    private void InitializeGuidedSetup()
    {
        foreach (var service in Services)
            AddDiscoveryButton(CompanyChoices, service.Name, () =>
            {
                StartConnection(service);
                return Task.CompletedTask;
            });
        AddDiscoveryButton(CompanyChoices, "Other service", () => { StartConnection(null); return Task.CompletedTask; });
        AddDiscoveryButton(CompanyChoices, "Use this PC", () => NavigateBehaviorPageAsync("Local models"));
        foreach (var (label, seconds) in new[] { ("30 minutes", 1800), ("2 hours", 7200), ("8 hours", 28800) })
        {
            var limit = AddDiscoveryButton(TimePresets, label, () => { RunTimeout.Text = seconds.ToString(); return Task.CompletedTask; });
            limit.SetBinding(IsEnabledProperty, new System.Windows.Data.Binding("IsEnabled") { Source = RunTimeout });
        }
        foreach (var (label, count) in new[] { ("Light · 100k", 100000), ("Standard · 1M", 1000000), ("Extended · 2M", 2000000) })
        {
            var limit = AddDiscoveryButton(UsagePresets, label, () => { MaxRunTokens.Text = count.ToString(); return Task.CompletedTask; });
            limit.SetBinding(IsEnabledProperty, new System.Windows.Data.Binding("IsEnabled") { Source = MaxRunTokens });
        }
        foreach (var choice in new[] { ("Short", "2048"), ("Balanced", "8192"), ("Long", "16384") })
            AddDiscoveryButton(LengthChoices, choice.Item1, () => { ProfileTokens.Text = choice.Item2; return Task.CompletedTask; });
        foreach (string value in new[] { "", "1024", "2048", "4096" })
            AddDiscoveryButton(ThinkingPresets, value == "" ? "Automatic" : value, () => { ProfileThinking.Text = value; return Task.CompletedTask; });
        ProfileTokens.TextChanged += (_, _) => ReplyAdvice.Text = "Up to " + ProfileTokens.Text + " tokens per reply. Set an exact limit under Advanced settings.";
        ProfileModel.SelectionChanged += (_, _) => {
            if (loadingProfile || ProfileModel.SelectedItem is not string id) return;
            var draft = currentProfile;
            Dispatcher.InvokeAsync(() => {
                if (currentProfile == draft && ProfileModel.Text == id) ApplyModelHints(id);
            });
        };
        ProfileEndpoint.TextChanged += (_, _) => AddressEdited();
        ProfileProtocol.SelectionChanged += (_, _) => AddressEdited();
        ProfileKey.PasswordChanged += (_, _) => ConnectionEdited();
        ClearProfileKey.Click += (_, _) => ConnectionEdited();
        RouteAll.Click += (_, _) =>
        {
            if (currentProfile is not { } draft) return;
            foreach (var box in new[] { PlannerRole, VerifierRole, RepairRole })
                box.SelectedValue = RouteAll.IsChecked == true ? draft.Id : settings["roles"].Text(
                    box == PlannerRole ? "planner" : box == RepairRole ? "repair" : "verifier");
        };
        foreach (var box in new[] { PlannerRole, VerifierRole, RepairRole })
            box.SelectionChanged += (_, _) => SyncRouteChoice();
    }

    private void SyncRouteChoice() => RouteAll.IsChecked = currentProfile is { } draft &&
        new[] { PlannerRole, VerifierRole, RepairRole }.All(box => ChoiceId(box) == draft.Id);

    private void StartConnection(ServicePreset? service)
    {
        if (!AddProfileButton.IsEnabled) return;
        CaptureProfile();
        var draft = profileDrafts.FirstOrDefault(p => !p.Original.ContainsKey("base_url") && string.IsNullOrWhiteSpace(p.Model));
        if (draft is not null && draft.Key is not null)
        {
            if (MessageBox.Show(this, "Changing services clears the key you just entered. Continue?", "Change service",
                MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
            draft.Key.Dispose();
        }
        var fresh = new ProfileDraft
        {
            Original = new JsonObject { ["id"] = draft?.Id ?? Guid.NewGuid().ToString("N") },
            Name = service?.Name ?? "My service", Protocol = service?.Protocol ?? "openai_chat",
            Endpoint = service?.Address ?? "", TokenField = service?.Protocol == "openai_chat" ? "max_tokens" : "max_completion_tokens"
        };
        if (draft is not null) profileDrafts[profileDrafts.IndexOf(draft)] = fresh;
        else profileDrafts.Add(fresh);
        RebuildProfileChoices(fresh.Id);
        if (profileDrafts.Count == 1) PlannerRole.SelectedValue = VerifierRole.SelectedValue = RepairRole.SelectedValue = fresh.Id;
        AdvancedConnection.IsExpanded = service is null;
        if (service is null) ProfileEndpoint.Focus(); else ProfileKey.Focus();
    }

    private void AddressEdited()
    {
        if (loadingProfile || currentProfile == null) return;
        ProfileKey.Clear();
        currentProfile.Key?.Dispose();
        currentProfile.Key = null;
        ConnectionEdited();
    }

    private void ConnectionEdited()
    {
        if (loadingProfile || currentProfile is not { } draft) return;
        draft.Models = [];
        draft.Listings = null;
        draft.CatalogueConnection = "";
        string model = ProfileModel.Text;
        ProfileModel.ItemsSource = draft.Models;
        ProfileModel.Text = model;
        ModelStatus.Text = "";
        SuggestionBar.Children.Clear();
        RefreshGuidance();
    }

    private void RefreshGuidance()
    {
        SyncRouteChoice();
        WsVisible(SavedServices, profileDrafts.Count > 1 || currentProfile?.Original.ContainsKey("base_url") == true);
        WsVisible(ApplyRetainedModelsButton, AuditModelRouting.IsPaused(activeRun));
        WsVisible(SaveEmptyProfilesButton, currentProfile == null && settings["profiles"].Entries().Any());
        if (currentProfile == null) return;
        bool web = Uri.TryCreate(ProfileEndpoint.Text, UriKind.Absolute, out var address) && !address.IsLoopback;
        ServiceAddress.Text = address is null ? "Open Advanced settings to add your server address." :
            ProfileName.Text + "   ·   " + address.Host;
        WsVisible(AllowLists, web && settings.Text("network_mode") != "online");
        AllowLists.IsEnabled = !TrackedAuditActive && !runningModelProbe;
        WsVisible(CloudChoice, web && CurrentNetworkMode == "online");
        using var secret = ProfileKey.SecurePassword;
        KeyStatus.Text = secret.Length > 0 ? "Key entered. Choose Find models to check access." :
            ClearProfileKey.IsChecked == true ? "The saved key will be removed when you save." :
            currentProfile.Original.Flag("has_api_key") ? "Key saved. Enter a new one only to replace it." :
            web ? "Paste the key from your provider. Keep it private." : "Leave this empty if your server needs no key.";
    }

    private async void AllowLists_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(EnableListsAsync, AllowLists);

    private Task EnableListsAsync()
    {
        RequireIdleOperation();
        return WithSettingsWriteAsync(async () =>
        {
            var copy = (await RequestAsync("settings.get"))["settings"]!.DeepClone().AsObject();
            copy["network_mode"] = "online";
            copy["allow_remote_ai"] = false;
            await SaveIndependentSettingsAsync(copy);
            CurrentNetworkMode = "online";
            AllowRemoteAi.IsChecked = false;
            RefreshGuidance();
            ShowNotice("Internet enabled. You can find models now. Sharing audit data is still off.");
        });
    }

    private async Task SaveIndependentSettingsAsync(JsonObject copy)
    {
        var saved = (await RequestAsync("settings.save", new() { ["settings"] = copy }))["settings"] as JsonObject
            ?? throw new UserInputException("Settings could not be confirmed. Refresh and try again.");
        settings = (JsonObject)saved.DeepClone();
        RefreshSettingsAvailability();
        AuditModeChanged();
    }

    private static string? SuggestTextModel(IEnumerable<string> models)
    {
        string[] skip = ["embed", "vision-only", "image", "tts", "transcribe", "realtime", "audio", "whisper", "moderation", "rerank", "video", "live-", "instruct-pix"];
        string[] hints = ["gpt-5.4-mini", "gpt-4.1-mini", "gpt-4o-mini", "flash", "haiku", "chat", "sonnet", "instruct", "gpt-", "gemini", "claude", "kimi", "qwen", "deepseek", "llama"];
        return models.Where(id => !skip.Any(x => id.Contains(x, StringComparison.OrdinalIgnoreCase)))
            .Select(id => (id, rank: Array.FindIndex(hints, x => id.Contains(x, StringComparison.OrdinalIgnoreCase))))
            .Where(item => item.rank >= 0).OrderBy(item => item.rank).ThenBy(item => item.id.Length)
            .Select(item => item.id).FirstOrDefault();
    }

    private void ShowListing(ProfileDraft draft, JsonObject result, bool automatic)
    {
        draft.Listings = result["models"] as JsonArray;
        SuggestionBar.Children.Clear();
        string error = result.Text("refresh_error");
        if (!result.Flag("complete") || result.Flag("stale") || draft.Models.Length == 0)
        {
            ModelStatus.Text = (error.Contains("401") || error.Contains("403")) ? "This service refused access. Check your API key and account permissions." :
                error.Contains("429") ? "The service is busy or your account reached its limit. Check usage and try later." :
                AllowLists.Visibility == Visibility.Visible ? "Enable internet above, then choose Find models." :
                result.Flag("cached") ? "Refresh failed. These are older results. Check the service and try again." :
                "No models returned. Check your key, service and internet connection. If your service has no list, enter its model name.";
            return;
        }
        ModelStatus.Text = $"{draft.Models.Length} choices. Test your selection before using it for an audit.";
        if (SuggestTextModel(draft.Models) is not { } id) return;
        ModelStatus.Text = $"{draft.Models.Length} choices. The suggestion favors text models with smaller or faster options. Test before use.";
        AddDiscoveryButton(SuggestionBar, "Suggested · " + id, () => { ProfileModel.Text = id; ApplyModelHints(id); return Task.CompletedTask; });
        if (!automatic && string.IsNullOrWhiteSpace(ProfileModel.Text)) ProfileModel.Text = id;
        if (!automatic) ApplyModelHints(ProfileModel.Text);
    }

    private void ApplyModelHints(string id)
    {
        if (autoCapabilities?.IsChecked != true || currentProfile is not { } draft || id.Length == 0) return;
        CaptureProfile();
        if (draft.Listings?.OfType<JsonObject>().FirstOrDefault(m => m.Text("id") == id) is not { } listing) return;
        if (listing["capabilities"] is JsonObject facts && facts.Count > 0) ApplyDiscoveredCapabilities(draft, listing);
        ApplyDocumentedEffort(draft);
    }

    private void ApplyDocumentedEffort(ProfileDraft draft)
    {
        string id = draft.Model;
        // Only a documented model on the official service gets this fallback.
        if (draft.Protocol == "openai_responses" && draft.Endpoint.TrimEnd('/') == Services[0].Address &&
            id == "gpt-5.4-mini" && SupportedEfforts.Text.Length == 0)
        {
            SupportedEfforts.Text = "none, low, medium, high, xhigh";
            RebuildEffortChoices(draft.Effort);
            draft.Original["capability_identity"] = CapabilityIdentity(draft);
            var evidence = draft.Original["capability_evidence"] as JsonObject;
            if (evidence == null) draft.Original["capability_evidence"] = evidence = new();
            evidence["reasoning_efforts"] = new JsonObject { ["status"] = "supported", ["source"] = "provider_documentation" };
        }
    }
}
