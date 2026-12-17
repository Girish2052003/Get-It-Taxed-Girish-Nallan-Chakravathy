using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Send only app-defined destinations and public selectors. Even a client
    // with no financial access can discover the desktop navigation schema.
    private const string AppearanceDestination = "Customize workspace";
    private const string AdvancedDestination = "Advanced settings";
    private readonly SemaphoreSlim assistantChangeGate = new(1, 1);
    private readonly SemaphoreSlim assistantRegistrationGate = new(1, 1);
    private long assistantViewRevision;

    private JsonObject AssistantDesktopState()
    {
        var choices = new JsonArray();
        foreach (var key in pages.Keys) choices.Add(key);
        var sections = AssistantSections();
        foreach (var key in sections.Keys) choices.Add(key);
        string section = sections.TryGetValue(assistantSection, out var route) && route.Page == currentPage &&
            (route.Help is null ? route.Path.All(item => item.IsExpanded) : guideOpen && guideTopic == route.Help)
            ? assistantSection : "";
        return new JsonObject
        {
            ["pages"] = choices, ["current_page"] = currentPage, ["current_section"] = section,
            ["mode"] = WorkspaceMode, ["audit_mode"] = SelectedAuditMode, ["scope"] = wsProfileScope,
            ["navigation_locked"] = WsEffective.Flag("lock_navigation"), ["pace"] = interactionPace.ToString()
        };
    }

    private async Task RegisterAssistantDesktopAsync()
    {
        if (closing || !ready || engine is null) return;
        var revision = ++assistantViewRevision;
        await assistantRegistrationGate.WaitAsync();
        try
        {
            if (revision == assistantViewRevision && ready && !closing)
                await RequestAsync("assistant.desktop", AssistantDesktopState());
        }
        finally { assistantRegistrationGate.Release(); }
    }

    private void QueueAssistantChange(EngineEvent signal)
    {
        if (closing || engine is not { } client) return;
        long resultRevision = assistantResultRevision;
        _ = ExecuteUiAsync(async () =>
        {
            await assistantChangeGate.WaitAsync();
            try
            {
                // The first local command may launch a cold desktop. Let its normal
                // profile initialization finish before applying a refresh.
                while (connecting && !closing && ReferenceEquals(client, engine)) await Task.Delay(50);
                if (!ready || closing || !ReferenceEquals(client, engine)) return;
                if (resultRevision != assistantResultRevision && signal.Data.Text("method") == "workspace.run") return;
                await ApplyAssistantChangeAsync(client, signal.Data, signal.RunId);
            }
            finally { assistantChangeGate.Release(); }
        });
    }

    private bool AssistantSettingsDraft()
    {
        using var key = ProfileKey.SecurePassword;
        return key.Length != 0 || providerRoleEdits || providerSaveTimer.IsEnabled ||
            profileDrafts.Any(draft => draft.Edited || draft.Key is not null || draft.ClearKey || draft.ReplacingKey ||
                draft.ReviewAddress || !draft.Original.ContainsKey("base_url")) ||
            CurrentNetworkMode != settings.Text("network_mode") ||
            (AllowRemoteAi.IsChecked == true) != settings.Flag("allow_remote_ai") ||
            !RuntimeFieldsMatch(settings) || !RunCostMatches(settings) ||
            (autoCatalogue?.IsChecked == true) != settings["model_discovery"].Flag("auto_refresh") ||
            (autoCapabilities?.IsChecked == true) != settings["model_discovery"].Flag("auto_capabilities") ||
            catalogueMinutes?.Text != settings["model_discovery"].NumberText("refresh_minutes", "60");
    }

    private async Task RefreshAssistantSettingsAsync(EngineClient client)
    {
        var before = settings;
        var saved = (await RequestAsync("settings.get"))["settings"] as JsonObject;
        if (saved is null || closing || !ready || !ReferenceEquals(client, engine) ||
            !ReferenceEquals(before, settings) || JsonNode.DeepEquals(before, saved)) return;
        if (reviewedAuditSettings is not null) InvalidateAuditPreferences();
        if (savingSettings || savingWorkspace || runningModelProbe || discoveringMetadata || AssistantSettingsDraft())
        {
            await RefreshDesktopSettingsAsync(client);
            ShowNotice("ChatGPT changed saved settings. Your open edits are still here. Review them before saving.");
            return;
        }
        LoadSettingsPreservingUpdateDraft(saved);
    }

    private async Task ApplyAssistantChangeAsync(EngineClient client, JsonObject data, string? eventRun)
    {
        // Changes have already passed the engine's validation. Never execute
        // client-supplied method names, UI automation, paths or arbitrary values.
        string method = data.Text("method");
        string run = data.Text("run_id", eventRun ?? "");
        bool Connected() => !closing && ready && ReferenceEquals(client, engine);
        if (method == "workspace.run" && data["result"] is JsonObject result) ShowAssistantResult(result);
        if (method is "assistant.disconnect" or "assistant.stop" or "history.clear" or "history.delete" or "workspace.reset")
            ClearAssistantResult();
        if (method is "desktop.navigate" or "desktop.select")
        {
            if (method == "desktop.navigate") await NavigateFromAssistantAsync(data.Text("page"));
            else await SelectFromAssistantAsync(data);
            if (Connected()) await RegisterAssistantDesktopAsync();
            return;
        }
        if (method == "desktop.pace")
        {
            string pace = data.Text("pace");
            if (!Enum.GetNames<InteractionPace>().Contains(pace))
                throw new UserInputException("Choose a supported interaction pace.");
            pacePicker.SelectedItem = pace;
            return;
        }
        if (method is "updates.install" or "updates.automatic.install" or "updates.rollback" && data.Flag("restart_required"))
        {
            // Staging has already taken exclusive engine ownership. Do not
            // recheck a potentially stale UI snapshot after the journal commit.
            maintenanceBusy = true;
            UpdateStatus.Text = "Restarting after the signed update…";
            RefreshAvailability();
            try { await ActivateVersionAsync(data); }
            finally { maintenanceBusy = false; RefreshAvailability(); }
            return;
        }
        if (method is "history.clear" or "history.delete")
        {
            var ids = data["run_ids"].Entries().Select(e => e.TextValue()).ToHashSet(StringComparer.Ordinal);
            if (run.Length > 0) ids.Add(run);
            if (method == "history.clear" && ids.Count == 0)
            {
                ids.UnionWith(HistoryRows.Select(row => row.RunId));
                if (activeRunId is not null) ids.Add(activeRunId);
            }
            if (ids.Count > 0) ForgetRemovedAudits(ids);
            if (historyRefresh is { IsCompleted: false } pending) await pending;
            if (Connected()) await RefreshHistoryAsync();
            return;
        }
        if (run.Length > 0 && method is "audit.start" or "audit.resume" or "audit.reconfigure" or
            "corrections.investigate" or "demo.start" or "models.acceptance.start")
        {
            activeRequestRevision++;
            activeEventRevision++;
            activeRunId = run;
            activeRun = new JsonObject { ["run_id"] = run, ["status"] = "queued", ["invocation_active"] = true,
                ["execution_mode"] = data.Text("execution_mode") };
            aliaAuditProgress.Text = "";
            RefreshAvailability();
            await RefreshRunAsync(run);
            if (Connected() && currentPage == "History") await RefreshHistoryAsync();
        }
        if (!Connected()) return;
        if (method == "appearance" || method.StartsWith("workspace.", StringComparison.Ordinal))
        {
            if (reviewedAuditSettings is not null) InvalidateAuditPreferences();
            if (workspaceBusy || savingWorkspace || wsRunning || wsLoading || wsDirty ||
                visualPreview is not null || wsReviewApply is not null)
                ShowNotice("The saved workspace changed. Finish your current work, then choose Refresh.");
            else
            {
                await RefreshWorkspaceStateAsync();
                if (!Connected()) return;
                UpdateResponsiveLayout();
                await RegisterAssistantDesktopAsync();
            }
        }
        if (!Connected()) return;
        if (method.StartsWith("settings.", StringComparison.Ordinal) ||
            method is "workspace.reset" or "workspace.save" or "models.local.use" or "audit.reconfigure")
            await RefreshAssistantSettingsAsync(client);
        if (!Connected()) return;
        if (method.StartsWith("intelligence.", StringComparison.Ordinal))
        {
            if (!aliaBusy && !aliaReading) await PollAliaAsync(true);
            if (Connected() && currentPage == "Learning") await RefreshIntelligenceAsync(suggestions: false);
        }
        else if (method.StartsWith("models.local.", StringComparison.Ordinal) && currentPage == "Local models" && !localModelsBusy)
            await RefreshLocalModelsAsync();
        else if (method.StartsWith("memory.", StringComparison.Ordinal) && currentPage == "Audit memory" && !memoryBusy)
            await RefreshMemoryAsync();
    }
}
