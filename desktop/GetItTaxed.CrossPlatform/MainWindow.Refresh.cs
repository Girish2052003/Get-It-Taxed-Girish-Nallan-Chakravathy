using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    // The shared command handles re-entry, progress, Workspace and ordinary polling.
    // Visiting each page here would start provider discovery and probe Ollama.
    private async Task RefreshDesktopStateAsync()
    {
        var client = engine ?? throw new UserInputException("Reconnect before refreshing the app.");
        var failed = new List<string>();
        void CheckConnection()
        {
            if (!ready || closing || !ReferenceEquals(client, engine))
                throw new UserInputException("The connection changed. Reconnect and refresh again.");
        }
        async Task Read(string area, Func<Task> read)
        {
            CheckConnection();
            try { await read(); }
            catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
            {
                // One unavailable optional service must not prevent the other views updating.
                failed.Add(area);
            }
            CheckConnection();
        }

        if (!changingRun)
        {
            await Read("audit history", RefreshHistorySelectionAsync);
            if (!changingRun) await Read("audit progress", RefreshActiveAsync);
        }
        if (!savingSettings && !maintenanceBusy)
            await Read("settings", () => RefreshSavedStatusAsync(client));
        if (!refreshingLocal) await Read("local models", () => RefreshRuntimeSnapshotAsync(client));
        if (!memoryBusy && !refreshingMemory)
        {
            // Before its first load the two choices start unchecked. A user may tick
            // one while the initial read is pending, so use the same draft check then.
            savedMemoryChoices ??= (false, false);
            await Read("audit memory", RefreshMemoryAsync);
        }
        if (!intelligenceBusy && !intelligenceRefreshing)
            await Read("learning", () => RefreshIntelligenceAsync(suggestions: false));
        if (!behaviorSaving) await Read("background tasks", RefreshBackgroundLearningAsync);
        if (!aliaBusy && !aliaReading) await Read("learning permissions", async () =>
        {
            var status = await client.RequestAsync("intelligence.alia.runtime.status");
            CheckConnection();
            if (aliaBusy || aliaReading) return;
            ApplyAliaRuntime(status);
            UpdateAuditModeAdvice();
            aliaLastRead = DateTime.UtcNow;
        });
        if (!mlProvisioningBusy && !mlProvisioningReading) await Read("learning tools", async () =>
        {
            var status = await client.RequestAsync("intelligence.provisioning.status");
            CheckConnection();
            if (!mlProvisioningBusy && !mlProvisioningReading) ApplyMlProvisioningStatus(status);
        });
        await Read("computer resources", RefreshHardwareAsync);
        RefreshActions();
        if (failed.Count > 0)
            throw new UserInputException("Some information could not be refreshed (" + string.Join(", ", failed) + "). Try again.");
    }

    private async Task RefreshHistorySelectionAsync()
    {
        var client = engine;
        // Existing list refresh suppresses selection events while it restores the chosen row.
        // Prevent a click in that short interval from being silently undone by the response.
        bool wasEnabled = historyList.IsEnabled;
        historyList.IsEnabled = false;
        try { await RefreshHistoryAsync(); }
        finally { historyList.IsEnabled = wasEnabled; }
        if (closing || !ReferenceEquals(client, engine) || changingRun || correctionBusy ||
            historyList.SelectedItem is not HistoryItem row || !selectedAuditPanel.IsVisible ||
            row.Id != CorrectionRunId) return;

        long revision = historyRevision;
        string scope = behaviorScope;
        var record = await RequestAsync("run.details", new() { ["run_id"] = row.Id });
        if (closing || !ReferenceEquals(client, engine) || changingRun || correctionBusy ||
            revision != historyRevision || scope != behaviorScope || row.Id != CorrectionRunId ||
            (historyList.SelectedItem as HistoryItem)?.Id != row.Id) return;
        record["run_id"] ??= row.Id;
        if (record.Text("run_id") != row.Id) throw new InvalidOperationException("The selected audit changed.");
        if (record.Text("status") != selectedRun.Text("status") ||
            !JsonNode.DeepEquals(record["reports"], selectedRun["reports"]))
            correctionConfirmed.IsChecked = false;
        selectedRun = record;
        historySummary.Text = Summary(record) + Environment.NewLine + record.Text("message");
        historyDetails.Text = record.ToJsonString(JsonFields.Indented);

        // Rebinding unchanged reports resets the comparison form and the evidence under review.
        var reports = record["reports"].Entries().Select(report => new ReportItem(report.TextValue(report.Text("path"))))
            .Where(item => item.Path.Length > 0).ToArray();
        if (!reportList.Items.OfType<ReportItem>().SequenceEqual(reports))
        {
            string path = CorrectionReportPath, filter = comparisonSheet.Text ?? "";
            reportList.ItemsSource = reports;
            reportList.SelectedItem = reports.FirstOrDefault(item => item.Path == path);
            comparisonSheet.Text = filter;
            if (path != CorrectionReportPath) correctionConfirmed.IsChecked = false;
        }
        if (correctionReading) return;
        // The ordinary correction list refresh resets the approval checkbox. Keep
        // it only while the same review and its evidence are still current.
        if (correctionConfirmed.IsChecked == true && SelectedCorrection is { } choice)
        {
            long previousRevision = correctionRevision;
            var result = await RequestAsync("corrections.list", new() { ["run_id"] = row.Id });
            if (closing || !ReferenceEquals(client, engine) || scope != behaviorScope ||
                revision != historyRevision || previousRevision != correctionRevision ||
                correctionBusy || correctionReading || row.Id != CorrectionRunId || choice != SelectedCorrection) return;
            if (result["reviews"].Entries().Any(item => JsonNode.DeepEquals(item, choice.Value))) return;
            correctionConfirmed.IsChecked = false;
        }
        await RefreshCorrectionsAsync();
    }

    private async Task RefreshSavedStatusAsync(EngineClient client)
    {
        var hello = await client.RequestAsync("hello");
        long revision = profileRevision;
        var previous = settings;
        var saved = (await client.RequestAsync("settings.get"))["settings"] as JsonObject
            ?? throw new InvalidOperationException("Saved settings were unavailable.");
        if (closing || !ReferenceEquals(client, engine) || !ReferenceEquals(previous, settings) ||
            revision != profileRevision || savingSettings || maintenanceBusy) return;

        // Never call LoadSettings here. It destroys API key drafts and rebuilds all
        // selectors. Merge only the limits, leaving all profile and network baselines
        // in place, even if a different client saved a new configuration.
        MergeRuntimeSnapshot(saved, runtimeOnly: true);
        connection.Text = $"Ready · {hello.Text("version")}";
        if (saved["credential_storage"] is JsonObject storage) RenderCredentialStorage(storage);
        if (currentProfile is { } draft && string.IsNullOrEmpty(profileKey.Text) && clearProfileKey.IsChecked != true)
        {
            var profile = saved["profiles"].Entries().FirstOrDefault(item => item.Text("id") == draft.Id);
            if (profile is not null && profile.Text("base_url") == Text(profileEndpoint) &&
                profile.Text("protocol") == Choice(protocol))
                credentialStatus.Text = "Saved key · " + JsonFields.Label(profile.Text("credential_state", "unknown"));
        }
        if (Text(updatePackage).Length == 0 && Text(updateDetails).Length == 0 && lastUpdateCheck == DateTime.MinValue)
        {
            string checks = saved["updates"].Flag("auto_check") ? "on" : "off";
            updateStatus.Text = $"Installed version {hello.Text("version")}. Automatic update checks are {checks}.";
        }
    }

    private async Task RefreshRuntimeSnapshotAsync(EngineClient client)
    {
        // The ordinary local-model refresh probes the configured endpoint. Keep its
        // last model list and selection while updating only the managed process and job.
        string priorJob = localJobId;
        var status = await client.RequestAsync("models.local.snapshot");
        if (closing || !ReferenceEquals(client, engine) || refreshingLocal || localJobId != priorJob) return;
        localStatus.Text = status.Flag("managed_running") ? "The app is running Ollama on this computer."
            : "The app has not started Ollama. Choose Refresh models to check your local server.";
        var job = status["job"];
        localJobRunning = job.Text("state") == "running";
        localJobId = job.Text("id");
        localProgress.Text = job is null ? "" : job.Text("error", job["progress"].Text("message", JsonFields.Label(job.Text("state"))));
    }
}
