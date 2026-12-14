using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task RefreshDesktopStateAsync()
    {
        var client = engine;
        if (!ready || closing || connecting || client is null) return;

        var failed = new List<string>();
        async Task Read(string area, Func<Task> read)
        {
            if (!ready || closing || !ReferenceEquals(client, engine)) return;
            try { await read(); }
            catch (Exception ex) when (IsUiException(ex)) { failed.Add(area); }
        }

        // The history reader owns the selected details, even for the active run.
        var reads = new List<Task> { Read("settings", () => RefreshDesktopSettingsAsync(client)) };
        if (!startingRun && changingRuns.Count == 0)
        {
            if (activeRunId is not null)
                reads.Add(Read("audit progress", () => RefreshRunAsync(activeRunId, refreshHistoryDetails: false)));
            if (!correctionBusy && !comparingAcceptance) reads.Add(Read("audit history", RefreshHistoryAsync));
        }
        if (!memoryBusy && !readingMemoryPage) reads.Add(Read("audit memory", RefreshDesktopMemoryAsync));
        if (!localModelsBusy && !readingLocalRecommendations && !readingLocalPage)
            reads.Add(Read("local models", () => RefreshLocalSnapshotAsync(client)));
        if (!mlProvisioningBusy && !mlProvisioningReading)
            reads.Add(Read("learning tools", () => RefreshPackStatusAsync(client)));
        if (!intelligenceBusy && !intelligenceRefreshing && !behaviorSaving)
            reads.Add(Read("learning", () => RefreshIntelligenceAsync(suggestions: false)));
        if (!behaviorSaving && !behaviorReading) reads.Add(Read("background tasks", RefreshBackgroundLearningAsync));
        if (!aliaBusy && !aliaReading) reads.Add(Read("learning permissions", async () =>
        {
            var status = await RequestAsync("intelligence.alia.runtime.status");
            if (!ready || closing || !ReferenceEquals(client, engine) || aliaBusy || aliaReading) return;
            ApplyAliaRuntime(status);
            UpdateAuditModeAdvice();
            aliaLastRead = DateTime.UtcNow;
        }));
        if (!measuringHardware) reads.Add(Read("computer resources", RefreshHardwareRecommendationAsync));
        try { await Task.WhenAll(reads); }
        finally { if (!closing && ReferenceEquals(client, engine)) RefreshAvailability(); }
        if (failed.Count > 0)
            throw new UserInputException($"Could not refresh {string.Join(", ", failed)}. Try again.");
    }

    private async Task RefreshDesktopMemoryAsync()
    {
        readingMemoryPage = true;
        RefreshMemoryAvailability();
        try { await RefreshMemoryAsync(); }
        finally { readingMemoryPage = false; RefreshMemoryAvailability(); }
    }

    private async Task RefreshPackStatusAsync(EngineClient client)
    {
        mlProvisioningReading = true;
        RefreshMlProvisioningAvailability();
        try
        {
            var status = await RequestAsync("intelligence.provisioning.status");
            if (ready && !closing && ReferenceEquals(client, engine) && !mlProvisioningBusy)
                ApplyMlProvisioningStatus(status);
        }
        finally { mlProvisioningReading = false; RefreshMlProvisioningAvailability(); }
    }

    private async Task RefreshLocalSnapshotAsync(EngineClient client)
    {
        // A snapshot has no live catalogue or connection result. Keep the last
        // model list and selection without contacting Ollama.
        int revision = localOptionsRevision;
        readingLocalPage = true;
        RefreshLocalModelsAvailability();
        try
        {
            var snapshot = await RequestAsync("models.local.snapshot");
            if (!ready || closing || !ReferenceEquals(client, engine) || localModelsBusy) return;
            if (revision == localOptionsRevision) ApplyLocalRuntimeOptions(snapshot);
            localSystemDetails.Text = $"Ollama address · {snapshot.Text("endpoint")}";
            localModelsStatus!.Text = snapshot.Flag("managed_running")
                ? "Ollama is running. Choose Refresh models to check the installed models."
                : "Choose Refresh models to check Ollama and see the installed models.";
            var job = snapshot["job"];
            localModelsProgress!.Text = job.Text("state") switch
            {
                "completed" => "Operation completed.",
                "failed" or "cancelled" or "interrupted" => job.Text("error", JsonFields.Label(job.Text("state"))),
                _ => job?["progress"].Text("message") ?? ""
            };
        }
        finally { readingLocalPage = false; RefreshLocalModelsAvailability(); }
    }

    private async Task RefreshDesktopSettingsAsync(EngineClient client)
    {
        var hello = await RequestAsync("hello");
        if (!ready || closing || !ReferenceEquals(client, engine)) return;
        InstalledVersion.Text = $"Installed version {hello.Text("version", "unknown")}";

        bool Writing() => savingSettings || savingWorkspace || maintenanceBusy || localModelsBusy ||
            runningModelProbe || settingsWriteGate.CurrentCount == 0;
        if (Writing()) return;
        var previous = settings;
        var previousUpdates = previous["updates"];
        var response = await RequestAsync("settings.get");
        // Provider saves replace the object. Update-source saves replace only
        // its updates section. A newer save wins over this in-flight read.
        if (!ready || closing || !ReferenceEquals(client, engine) || Writing() ||
            !ReferenceEquals(previous, settings) || !ReferenceEquals(previousUpdates, settings["updates"])) return;
        if (response["settings"] is not JsonObject saved)
            throw new UserInputException("Could not read the saved settings. Try refreshing again.");
        // LoadSettings would dispose credential drafts and start discovery.
        // Leave provider, role and consent baselines attached to their editor.
        // Only update matching runtime fields and display saved status separately.
        MergeRuntimeSnapshot(saved, runtimeOnly: true);
        if (currentProfile is { } draft && ClearProfileKey.IsChecked != true)
        {
            var profile = saved["profiles"].Entries().FirstOrDefault(p => p.Text("id") == draft.Id);
            if (profile is not null && profile.Text("base_url") == ProfileEndpoint.Text &&
                profile.Text("protocol") == ChoiceId(ProfileProtocol))
                KeyStatus.Text = profile.Text("credential_state") switch
                {
                    "present" => "A key is saved. Enter a replacement only when changing it.",
                    "missing" => "No key is saved. Leave this blank if the service does not need a key.",
                    _ => "The saved key could not be checked."
                };
        }
        if (UpdatePackagePath.Text.Length == 0 && UpdateDetails.Text.Length == 0 && lastUpdateCheckUtc == DateTime.MinValue &&
            inspectedPackage is null && !pendingUpdateAvailable)
            UpdateStatus.Text = saved["updates"].Flag("auto_check")
                ? "Automatic update checks are on." : "Automatic update checks are off.";

        if (!JsonNode.DeepEquals(previous["profiles"], saved["profiles"]) ||
            !JsonNode.DeepEquals(previous["roles"], saved["roles"]) ||
            previous.Text("network_mode") != saved.Text("network_mode") ||
            previous.Flag("allow_remote_ai") != saved.Flag("allow_remote_ai"))
        {
            if (reviewedAuditSettings is not null) InvalidateAuditPreferences();
            var hint = currentProfile is null ? ProfilesEmpty : ModelStatus;
            hint.Text = "Saved provider or network settings changed elsewhere. Review your edits before saving.";
        }
    }
}
