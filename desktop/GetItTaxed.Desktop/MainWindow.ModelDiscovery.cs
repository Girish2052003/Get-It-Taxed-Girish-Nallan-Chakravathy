using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private CheckBox? autoCatalogue;
    private CheckBox? autoCapabilities;
    private TextBox? catalogueMinutes;
    private ProviderFieldsEditor? metadataFields;
    private TextBlock? discoveryStatus;
    private TextBlock? hardwareStatus;
    private TextBox? hardwareDetails;
    private JsonObject? measuredHardware;
    private CheckBox? automaticWorkers;
    private Button? recommendedWorkersButton;
    private JsonObject? hardwareRecommendation;
    private bool measuringHardware;
    private readonly DispatcherTimer hardwareTimer = new() { Interval = TimeSpan.FromSeconds(30) };
    private readonly DispatcherTimer catalogueTimer = new() { Interval = TimeSpan.FromMinutes(1) };
    private bool discoveringMetadata;
    private long discoveryRevision;
    private bool pendingModelDiscovery;
    private bool pendingCatalogueDiscovery;

    private bool AutomaticCatalogueEnabled => autoCatalogue?.IsChecked is true
        && (settings["model_discovery"]?["auto_refresh"]?.GetValue<bool>() ?? true);

    private void InitializeModelDiscovery()
    {
        var panel = new StackPanel();
        panel.Children.Add(new TextBlock
        {
            Text = "Refresh checks which models you can access. The sample test can use paid credits.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 8)
        });
        autoCatalogue = new CheckBox { Content = "Keep the model list up to date", IsChecked = true };
        autoCapabilities = new CheckBox { Content = "Check what a model supports when I select it", IsChecked = true };
        autoCapabilities.Checked += (_, _) => { RefreshReasoningSelection(); QueueModelDiscovery(); };
        catalogueMinutes = new TextBox { Text = "60", Width = 90, HorizontalAlignment = HorizontalAlignment.Left };
        panel.Children.Add(autoCatalogue); panel.Children.Add(autoCapabilities);
        panel.Children.Add(LocalLabel("Refresh interval in minutes")); panel.Children.Add(catalogueMinutes);
        var buttons = new WrapPanel();
        AddDiscoveryButton(buttons, "Refresh catalogue", () => DiscoverSelectedAsync(catalogue: true, probe: false));
        AddDiscoveryButton(buttons, "Read model capabilities", () => DiscoverSelectedAsync(catalogue: false, probe: false));
        AddDiscoveryButton(buttons, "Probe JSON support", () => DiscoverSelectedAsync(catalogue: false, probe: true));
        panel.Children.Add(buttons);
        discoveryStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint"), Margin = new Thickness(0, 10, 0, 0) };
        panel.Children.Add(discoveryStatus);
        AdvancedProfilePanel.Children.Add(new Expander { Header = "Find and check models", Content = panel, Margin = new Thickness(0, 4, 0, 8) });
        var mapping = new StackPanel();
        mapping.Children.Add(new TextBlock { Text = "Optional field mappings for providers with a different metadata format. Add a text field for metadata_path, and an object named capability_fields containing lists of field names. Use your provider's documented names; credentials belong in the secure API key field.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        metadataFields = new ProviderFieldsEditor();
        metadataFields.Changed += DiscoveryInputChanged;
        mapping.Children.Add(metadataFields);
        AdvancedProfilePanel.Children.Add(new Expander { Header = "Custom model metadata mapping", Content = mapping, Margin = new Thickness(0, 10, 0, 0) });
        // Ignore dropdowns opening, expanders, and role or consent updates.
        // Only edits to the actual request invalidate its test and metadata.
        foreach (var field in new[] { ProfileName, ProfileEndpoint, ProfileTokens, ProfileTimeout, SupportedEfforts, ProfileThinking, ProfileTemperature })
            field.TextChanged += (_, _) => DiscoveryInputChanged();
        foreach (var field in new[] { ProfileProtocol, ProfileTokenField, ProfileEffort })
            field.SelectionChanged += (_, _) => DiscoveryInputChanged();
        foreach (var field in new[] { SupportsThinking, SupportsTemperature, SupportsStructuredOutput, SupportsVision })
        {
            field.Checked += (_, _) => DiscoveryInputChanged();
            field.Unchecked += (_, _) => DiscoveryInputChanged();
        }
        var modelText = System.ComponentModel.DependencyPropertyDescriptor.FromProperty(ComboBox.TextProperty, typeof(ComboBox));
        EventHandler changed = (_, _) => { RefreshReasoningSelection(); DiscoveryInputChanged(); };
        ProfileEffort.SelectionChanged += (_, _) =>
        {
            if (loadingProfile) return;
            if (ChoiceId(ProfileProtocol) == "gemini" && ChoiceId(ProfileEffort).Length > 0)
                ProfileThinking.Text = "";
            UpdateEffortAdvice();
        };
        ProfileThinking.TextChanged += (_, _) =>
        {
            if (!loadingProfile && ChoiceId(ProfileProtocol) == "gemini" && !string.IsNullOrWhiteSpace(ProfileThinking.Text))
                ProfileEffort.SelectedValue = "";
        };
        modelText.AddValueChanged(ProfileModel, changed);
        Closed += (_, _) => modelText.RemoveValueChanged(ProfileModel, changed);
        ProfileKey.PasswordChanged += (_, _) => DiscoveryAccountChanged();
        catalogueTimer.Tick += async (_, _) =>
        {
            if (!ready || closing || savingSettings || currentPage != "Providers" || discoveringMetadata || runningModelProbe || !AutomaticCatalogueEnabled || currentProfile is not { } draft) return;
            if (!int.TryParse(settings["model_discovery"].NumberText("refresh_minutes", "60"), out int minutes) || minutes < 1) return;
            if (draft.CatalogueConnection == CatalogueIdentity(draft)
                && (DateTime.UtcNow - draft.CatalogueReadAtUtc).TotalMinutes < minutes) return;
            await ExecuteUiAsync(() => DiscoverSelectedAsync(catalogue: true, probe: false, automatic: true));
        };
        catalogueTimer.Start();
        Closed += (_, _) => catalogueTimer.Stop();
        var hardware = new StackPanel();
        automaticWorkers = new CheckBox { Content = "Choose how many tasks can run at once for each audit", IsChecked = true };
        automaticWorkers.Checked += (_, _) => RefreshSettingsAvailability();
        automaticWorkers.Unchecked += (_, _) => RefreshSettingsAvailability();
        hardware.Children.Add(automaticWorkers);
        hardwareStatus = new TextBlock { Text = "Open this page while connected to measure available CPU and memory.", TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint") };
        hardware.Children.Add(hardwareStatus);
        hardwareDetails = new TextBox { IsReadOnly = true, TextWrapping = TextWrapping.Wrap, AcceptsReturn = true, MaxHeight = 260, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        hardware.Children.Add(new Expander { Header = "CPU, memory, GPU, storage and acceleration measurements", Content = hardwareDetails });
        var hardwareButtons = new WrapPanel();
        AddDiscoveryButton(hardwareButtons, "Measure hardware", RefreshHardwareRecommendationAsync);
        recommendedWorkersButton = AddDiscoveryButton(hardwareButtons, "Apply recommended workers", () => { ApplyRecommendedWorkers(); return Task.CompletedTask; });
        hardware.Children.Add(hardwareButtons);
        RuntimePage.Children.Add(new Expander { Header = "Check this computer", Content = hardware, Margin = new Thickness(0, 4, 0, 8) });
        hardwareTimer.Tick += async (_, _) =>
        {
            if (ready && !closing && currentPage == "Runtime" && !measuringHardware)
                await ExecuteUiAsync(RefreshHardwareRecommendationAsync);
        };
        hardwareTimer.Start();
        Closed += (_, _) => hardwareTimer.Stop();
    }

    private void ApplyRecommendedWorkers()
    {
        RequireIdleOperation();
        if (hardwareRecommendation is null) throw new UserInputException("Measure hardware first.");
        automaticWorkers!.IsChecked = false;
        MaxWorkers.Text = hardwareRecommendation.NumberText("recommended_workers", "1");
        ShowNotice("Worker recommendation applied to the draft settings. Save to use it for new work.");
    }

    private Button AddDiscoveryButton(Panel panel, string text, Func<Task> action)
    {
        var button = new Button { Content = text, Margin = new Thickness(0, 8, 8, 0) };
        // Generated controls have no individual availability refresh. Passing
        // one to ExecuteUiAsync disabled that shortcut for the whole session.
        bool busy = false;
        button.Click += async (_, _) =>
        {
            if (busy) return;
            busy = true;
            try { await ExecuteUiAsync(action); }
            finally { busy = false; }
        };
        panel.Children.Add(button);
        return button;
    }

    private async void QueueModelDiscovery(bool catalogue = false)
    {
        if (refreshingApp || loadingProfile || savingSettings || !ready || closing || currentProfile is null) return;
        if (autoCapabilities?.IsChecked is true) pendingModelDiscovery = true;
        // Visibility changes before Navigate_Checked commits currentPage.
        if (catalogue && ProvidersPage.IsVisible && AutomaticCatalogueEnabled) pendingCatalogueDiscovery = true;
        if (!pendingModelDiscovery && !pendingCatalogueDiscovery) return;
        long revision = discoveryRevision;
        await Task.Delay(350);
        if (revision != discoveryRevision || (!pendingModelDiscovery && !pendingCatalogueDiscovery) || loadingProfile || !ready || closing
            || savingSettings || discoveringMetadata || runningModelProbe || currentProfile is null) return;
        var draft = currentProfile;
        bool readCatalogue = pendingCatalogueDiscovery && currentPage == "Providers" && AutomaticCatalogueEnabled;
        bool readCapabilities = pendingModelDiscovery && autoCapabilities?.IsChecked is true;
        pendingCatalogueDiscovery = false;
        pendingModelDiscovery = false;
        await ExecuteUiAsync(async () =>
        {
            // An unfinished draft (for example JSON still being typed) is not
            // an automatic metadata request. Explicit Save/Refresh validates it.
            try
            {
                if (readCatalogue)
                    await DiscoverSelectedAsync(catalogue: true, probe: false, refresh: false, automatic: true);
                // A selection changed while its catalogue was loading. Leave
                // its replacement's queued discovery to the current revision.
                if (revision != discoveryRevision || currentProfile != draft) return;
                if (readCapabilities)
                    await DiscoverSelectedAsync(catalogue: false, probe: false, refresh: false, automatic: true);
            }
            catch (UserInputException) { }
        });
    }

    private void DiscoveryInputChanged()
    {
        if (loadingProfile) return;
        discoveryRevision++;
        if (currentProfile is { } draft)
        {
            draft.TestResult = null;
            DisplayConnectionResult(null);
            QueueProviderSave();
        }
        QueueModelDiscovery();
    }

    private void DiscoveryAccountChanged()
    {
        if (loadingProfile) return;
        // Never keep a capability declaration bound to credentials that have
        // changed. A revision guard avoids storing or comparing plaintext keys.
        currentProfile?.Original.Remove("capability_identity");
        if (currentProfile is { } draft) draft.CatalogueConnection = "";
        RefreshReasoningSelection();
        DiscoveryInputChanged();
    }

    private void ResumePendingModelDiscovery()
    {
        if ((pendingModelDiscovery || pendingCatalogueDiscovery) && !closing) QueueModelDiscovery();
    }

    private async Task DiscoverSelectedAsync(bool catalogue, bool probe, bool refresh = true, bool automatic = false)
    {
        if (savingSettings || discoveringMetadata || runningModelProbe || currentProfile is not { } draft) return;
        if (automatic && catalogue && !AutomaticCatalogueEnabled) return;
        CaptureProfile();
        // Account/endpoint edits stay drafts until saved or explicitly refreshed.
        // Background discovery must not forward a previously saved key to a
        // different host merely because the user is still editing a text box.
        if (automatic && (draft.Key is not null || draft.ClearKey
            || draft.Original.Text("base_url").TrimEnd('/') != draft.Endpoint.Trim().TrimEnd('/')
            || draft.Original.Text("protocol") != draft.Protocol))
        {
            discoveryStatus!.Text = "Save the edited endpoint and key, or click Refresh, to use that connection for discovery.";
            return;
        }
        if (string.IsNullOrWhiteSpace(draft.Endpoint) || !catalogue && string.IsNullOrWhiteSpace(draft.Model)) return;
        JsonObject profile = BuildProfile(draft, includeModelSettings: !catalogue);
        if (!automatic && draft.ReviewAddress)
        {
            draft.ReviewAddress = false;
            QueueProviderSave();
        }
        string expectedModel = draft.Model, expectedEndpoint = draft.Endpoint, expectedProtocol = draft.Protocol;
        long expectedRevision = discoveryRevision;
        if (catalogue) pendingCatalogueDiscovery = false;
        else pendingModelDiscovery = false;
        if (catalogue && !automatic) ModelStatus.Text = "Checking the available models…";
        discoveringMetadata = true;
        runningModelProbe = true;
        RefreshAvailability();
        try
        {
            JsonObject response = await RequestAsync(catalogue ? "models.catalog" : "models.capabilities", new JsonObject
            {
                ["profile"] = profile, ["refresh"] = refresh, ["probe"] = probe
            }, TimeSpan.FromSeconds(Math.Max(60, profile["timeout_seconds"]?.GetValue<double>() ?? 120) + 10));
            if (discoveryRevision != expectedRevision || currentProfile != draft || ProfileModel.Text != expectedModel || ProfileEndpoint.Text != expectedEndpoint || ChoiceId(ProfileProtocol) != expectedProtocol)
            {
                // Editing the selected model can invalidate an in-flight
                // catalogue even with capability discovery disabled. Retain
                // that automatic read for the new revision instead of losing it.
                if (automatic && catalogue && AutomaticCatalogueEnabled) pendingCatalogueDiscovery = true;
                return;
            }
            if (catalogue)
            {
                draft.Models = response["models"].Entries().Select(m => m.Text("id")).Where(m => m.Length > 0).Distinct().ToArray();
                loadingProfile = true;
                try { ProfileModel.ItemsSource = draft.Models; ProfileModel.Text = expectedModel; }
                finally { loadingProfile = false; }
                DateTime readAtUtc = DateTime.UtcNow;
                // Opening a cached list does not restart its refresh interval.
                // Failed/stale reads retain a retry delay without claiming freshness.
                if (response.Flag("complete") && !response.Flag("stale")
                    && DateTime.TryParse(response.Text("fetched_at"), CultureInfo.InvariantCulture,
                        DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out DateTime fetchedAtUtc)
                    && fetchedAtUtc < readAtUtc) readAtUtc = fetchedAtUtc;
                draft.CatalogueReadAtUtc = readAtUtc;
                draft.CatalogueConnection = CatalogueIdentity(draft);
                discoveryStatus!.Text = response.Flag("complete")
                    ? $"{draft.Models.Length} models · {(response.Flag("cached") ? "cached" : "refreshed")} {response.Text("fetched_at")}"
                    : "A complete model catalogue is not available. You can still enter the model identifier directly.";
                if (response.Flag("stale")) discoveryStatus.Text += "\nThis catalogue is stale; a complete refresh has not succeeded.";
                if (response.Text("refresh_error").Length > 0) discoveryStatus.Text += "\n" + response.Text("refresh_error");
                ShowListing(draft, response, automatic);
            }
            else
            {
                loadingProfile = true;
                try { ApplyDiscoveredCapabilities(draft, response); }
                finally { loadingProfile = false; }
                var evidence = response["evidence"] as JsonObject;
                string[] facts = evidence?.Where(pair => pair.Value.Text("status") != "unknown")
                    .Select(pair => $"{pair.Key}: {pair.Value.Text("status")} ({pair.Value.Text("source")})").ToArray() ?? [];
                discoveryStatus!.Text = facts.Length == 0 ? "This endpoint did not provide confirmed model capabilities. Configure documented capabilities manually if needed." : string.Join("\n", facts);
                if (response.Flag("stale")) discoveryStatus.Text += "\nCached capability evidence is stale; the last metadata refresh failed.";
                foreach (string field in new[] { "metadata_error", "probe_error" })
                    if (response.Text(field).Length > 0) discoveryStatus.Text += "\n" + response.Text(field);
                if (probe) discoveryStatus.Text += "\nA synthetic JSON check tests one request. It does not certify audit interpretation.";
            }
        }
        finally
        {
            profile.Remove("api_key");
            discoveringMetadata = false;
            runningModelProbe = false;
            RefreshAvailability();
            ResumePendingModelDiscovery();
        }
    }

    private static string CapabilityIdentity(ProfileDraft draft) => JsonSerializer.Serialize(new[]
        { draft.Protocol, draft.Endpoint.Trim().TrimEnd('/'), draft.Model.Trim(), draft.Discovery, draft.Protocol == "json_http" ? draft.Adapter : "" });

    private static string CatalogueIdentity(ProfileDraft draft) => JsonSerializer.Serialize(new[]
        { draft.Protocol, draft.Endpoint.Trim().TrimEnd('/'), draft.Discovery, draft.Protocol == "json_http" ? draft.Adapter : "" });

    private void ClearDerivedCapability(JsonObject capabilities, string field)
    {
        capabilities.Remove(field);
        if (field == "vision") SupportsVision.IsChecked = false;
        if (field == "structured_output") SupportsStructuredOutput.IsChecked = false;
        if (field == "temperature") { SupportsTemperature.IsChecked = false; ProfileTemperature.Text = ""; }
        if (field == "thinking_budget") { SupportsThinking.IsChecked = false; ProfileThinking.Text = ""; }
        if (field == "reasoning_efforts") { SupportedEfforts.Text = ""; RebuildEffortChoices(""); }
    }

    private void ResetCapabilitiesForChangedModel(ProfileDraft draft)
    {
        if (draft.Original["capability_evidence"] is not JsonObject previous
            || draft.Original.Text("capability_identity") == CapabilityIdentity(draft)) return;
        if (draft.Original["capabilities"] is JsonObject capabilities)
            foreach (string field in previous.Where(pair => pair.Value.Text("status") != "unknown").Select(pair => pair.Key).ToArray())
                ClearDerivedCapability(capabilities, field);
        draft.Original.Remove("capability_evidence");
        draft.Original.Remove("capability_identity");
    }

    private void ApplyDiscoveredCapabilities(ProfileDraft draft, JsonObject result)
    {
        if (result["capabilities"]?.DeepClone() is not JsonObject detected) return;
        var evidence = result["evidence"]?.DeepClone() as JsonObject ?? new();
        // Many detail endpoints return only an identifier. A fresh catalogue
        // is still evidence for this exact connection and selection.
        if (!detected.ContainsKey("reasoning_efforts") && !result.Flag("stale") &&
            evidence["thinking"].Text("status") != "unsupported" &&
            SelectedListing(draft) is { } listing && listing["capabilities"]?["reasoning_efforts"] is JsonArray levels)
        {
            detected["reasoning_efforts"] = levels.DeepClone();
            evidence["reasoning_efforts"] = listing["evidence"]?["reasoning_efforts"]?.DeepClone();
        }
        if (evidence["thinking"].Text("status") == "unsupported" && !detected.ContainsKey("reasoning_efforts"))
        {
            detected["reasoning_efforts"] = new JsonArray();
            evidence["reasoning_efforts"] = evidence["thinking"]!.DeepClone();
        }
        if (!detected.ContainsKey("reasoning_efforts") && draft.Original.Text("capability_identity") == CapabilityIdentity(draft)
            && draft.Original["capability_evidence"]?["reasoning_efforts"].Text("source") == "provider_documentation"
            && draft.Original["capabilities"]?["reasoning_efforts"] is JsonArray documented)
        {
            detected["reasoning_efforts"] = documented.DeepClone();
            evidence["reasoning_efforts"] = draft.Original["capability_evidence"]!["reasoning_efforts"]!.DeepClone();
        }
        var capabilities = draft.Original["capabilities"] as JsonObject ?? new JsonObject();
        if (draft.Original["capabilities"] is null) draft.Original["capabilities"] = capabilities;
        // A successful fresh metadata response can withdraw an earlier declaration.
        // Only previously discovered fields are reset; unrelated manual declarations stay available.
        if (draft.Original["capability_evidence"] is JsonObject previous)
        {
            foreach (var field in previous.Where(pair => pair.Value.Text("status") != "unknown" && !detected.ContainsKey(pair.Key)).Select(pair => pair.Key).ToArray())
                ClearDerivedCapability(capabilities, field);
        }
        foreach (var pair in detected) capabilities[pair.Key] = pair.Value?.DeepClone();
        draft.Original["capability_identity"] = CapabilityIdentity(draft);
        draft.Original["capability_evidence"] = evidence;
        if (detected.ContainsKey("vision")) SupportsVision.IsChecked = detected.Flag("vision");
        if (detected.ContainsKey("structured_output")) SupportsStructuredOutput.IsChecked = detected.Flag("structured_output");
        if (detected.ContainsKey("temperature")) SupportsTemperature.IsChecked = detected.Flag("temperature");
        if (detected.ContainsKey("thinking_budget")) SupportsThinking.IsChecked = detected.Flag("thinking_budget");
        if (detected["reasoning_efforts"] is JsonArray efforts)
        {
            string selectedEffort = ChoiceId(ProfileEffort);
            SupportedEfforts.Text = string.Join(", ", efforts.Select(x => x.TextValue()));
            RebuildEffortChoices(selectedEffort);
        }
        if (detected["max_output_tokens"] is JsonValue maximum && maximum.TryGetValue<long>(out long limit)
            && long.TryParse(ProfileTokens.Text, out long current) && current > limit)
            ProfileTokens.Text = limit.ToString(CultureInfo.InvariantCulture);
        ApplyDocumentedEffort(draft);
        UpdateEffortAdvice();
        CaptureProfile();
        RefreshCapabilityInputs();
    }

    private async Task RefreshHardwareRecommendationAsync()
    {
        if (!ready || closing || measuringHardware) return;
        measuringHardware = true;
        try
        {
            hardwareRecommendation = await RequestAsync("runtime.recommendations");
            measuredHardware = await RequestAsync("hardware.discover", timeout: TimeSpan.FromMinutes(2));
            hardwareStatus!.Text = $"Recommended concurrent workers: {hardwareRecommendation.NumberText("recommended_workers", "1")}\n"
                + string.Join("\n", hardwareRecommendation["reasons"].Entries().Select(item => item.TextValue()));
            foreach (var warning in hardwareRecommendation["warnings"].Entries()) hardwareStatus.Text += "\n" + warning.TextValue();
            hardwareStatus.Text += $"\nCPU: {measuredHardware["cpu"].Text("name", "unknown")} · available cores {measuredHardware["cpu"].NumberText("available_cores", "unknown")}";
            hardwareStatus.Text += $"\nMemory: {FormatHardwareBytes(measuredHardware["memory"]?["available_bytes"])} available / {FormatHardwareBytes(measuredHardware["memory"]?["total_bytes"])} total";
            hardwareStatus.Text += $"\nStorage: {FormatHardwareBytes(measuredHardware["storage"]?["available_bytes"])} available";
            var devices = measuredHardware["gpu"]?["devices"].Entries().Select(device => device.Text("name", "Unknown device")
                + (device.Flag("unified_memory") ? " (shared system memory)" : " · " + FormatHardwareBytes(device["memory_total_bytes"]))).ToArray() ?? [];
            hardwareStatus.Text += "\nGPU: " + (devices.Length == 0 ? measuredHardware["gpu"].Text("status", "unknown") : string.Join("; ", devices));
            hardwareStatus.Text += "\nDetected acceleration is a hardware observation; successful inference is not established by detection.";
            hardwareStatus.Text += "\n" + measuredHardware["platform_support"].Text("summary", "Operating system prerequisites have not been measured.");
            hardwareDetails!.Text = measuredHardware.ToJsonString(JsonFields.Indented);
            var platform = hardwareRecommendation["platform"];
            if (platform is not null)
            {
                hardwareStatus.Text += $"\nComputer: {platform.Text("native_arch", "unknown")}; running application: {platform.Text("process_arch", "unknown")}.";
                if (platform.Flag("emulated")) hardwareStatus.Text += " Windows is running this application in compatibility mode.";
                hardwareStatus.Text += $"\nUpdates select this installation's compatible package: {platform.Text("installed_platform", "unknown")}.";
            }
            hardwareStatus.Text += "\nMeasurements refresh every 30 seconds while this page is open. Automatic mode measures again before each new audit. Current and resumed audits retain their recorded limits. Turn automatic mode off to choose your own worker count.";
        }
        finally { measuringHardware = false; }
    }

    private static string FormatHardwareBytes(JsonNode? value)
    {
        if (value is not JsonValue number || !number.TryGetValue<double>(out double bytes) || !double.IsFinite(bytes) || bytes < 0) return "unknown";
        return bytes >= 1073741824 ? $"{bytes / 1073741824:0.##} GiB" : bytes >= 1048576 ? $"{bytes / 1048576:0.##} MiB" : $"{bytes:0} bytes";
    }
}
