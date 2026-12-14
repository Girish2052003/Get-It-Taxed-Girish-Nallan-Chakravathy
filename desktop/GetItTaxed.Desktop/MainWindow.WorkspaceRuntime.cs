using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Match the eight shared runtime keys. Avoid BuildSettings and LoadSettings
    // here: both also touch unsaved provider fields and credential inputs.
    private (string Key, TextBox Input)[] RuntimeLimitFields() =>
    [
#if WINDOWS
        ("max_workers", MaxWorkers), ("task_timeout_seconds", TaskTimeout), ("run_timeout_seconds", RunTimeout),
        ("max_tool_calls", MaxToolCalls), ("max_tokens_per_run", MaxRunTokens), ("planning_page_bytes", PlanningPageBytes)
#else
        ("max_workers", maxWorkers), ("task_timeout_seconds", taskTimeout), ("run_timeout_seconds", runTimeout),
        ("max_tool_calls", maxCalls), ("max_tokens_per_run", maxRunTokens), ("planning_page_bytes", planningPageBytes)
#endif
    ];

    private (string Key, CheckBox Input)[] RuntimeChoiceFields() =>
    [
        ("worker_selection", automaticWorkers ?? throw new UserInputException("Wait for runtime settings to load.")),
#if WINDOWS
        ("planning_page_selection", AutomaticPlanningPages)
#else
        ("planning_page_selection", automaticPlanningPages)
#endif
    ];

    private void ValidateRuntimeSnapshot(JsonObject snapshot)
    {
        if (RuntimeLimitFields().Any(pair => snapshot.NumberText(pair.Key).Length == 0) ||
            RuntimeChoiceFields().Any(pair => snapshot.Text(pair.Key) is not ("manual" or "automatic")))
            throw new UserInputException("The shared runtime settings are incomplete. Reconnect before changing limits.");
    }

    private bool RuntimeFieldsMatch(JsonObject snapshot) =>
        RuntimeLimitFields().All(pair => pair.Input.Text == snapshot.NumberText(pair.Key)) &&
        RuntimeChoiceFields().All(pair => pair.Input.IsChecked == (snapshot.Text(pair.Key) == "automatic"));

    // Called before preview and again immediately before acquiring the native
    // settings gate. The gate disables the runtime editors while writing.
    private void CheckSharedRuntimeIdle()
    {
        if (!ready || closing || connecting || engine is null || workspaceBusy || savingWorkspace || wsRunning ||
            savingSettings || settingsWriteGate.CurrentCount == 0 || maintenanceBusy || memoryBusy || intelligenceBusy ||
            mlProvisioningBusy || mlProvisioningRunning || correctionBusy || aliaBusy ||
#if WINDOWS
            AuditOwnsWorkspace || localModelsBusy || runningModelProbe || discoveringMetadata)
#else
            changingRun || RunIsBusy(activeRun) || RunIsBusy(selectedRun) ||
            activeRun.Flag("configuration_update_pending") || selectedRun.Flag("configuration_update_pending") ||
            localJobRunning || discoveryBusy)
#endif
            throw new UserInputException("Wait for the current audit, settings, maintenance, model or background operation to finish before changing shared runtime limits.");
        ValidateRuntimeSnapshot(settings);
        if (!RuntimeFieldsMatch(settings) || !RunCostMatches(settings))
            throw new UserInputException("Runtime has unsaved limits. Save your changes or restore the original values before changing shared limits.");
        if (wsDirty)
            throw new UserInputException("Save or discard the current workspace profile edits before changing shared runtime limits.");
    }

    private async Task RefreshSharedRuntimeAsync()
    {
        var client = engine;
        var reply = await RequestAsync("settings.get");
        if (closing || !ReferenceEquals(client, engine)) return;
        if (reply["settings"] is not JsonObject saved)
            throw new UserInputException("The engine did not return the saved runtime limits. Reconnect before saving settings.");
        if (MergeRuntimeSnapshot(saved))
            throw new UserInputException("Shared limits changed. An edit made during refresh was preserved. Review the Runtime page before saving.");
    }

    private bool MergeRuntimeSnapshot(JsonObject saved, bool runtimeOnly = false)
    {
        ValidateRuntimeSnapshot(saved);
        // Keep malformed or incomplete edits as entered, even if an external
        // change to a disabled editor arrives while settings.get is in flight.
        bool costDraft = !RunCostMatches(settings);
        bool edited = !RuntimeFieldsMatch(settings) || costDraft;
        var previous = settings;
        settings = (runtimeOnly ? previous : saved).DeepClone().AsObject();
        if (runtimeOnly)
        {
            // A refresh must not acknowledge unrelated changes behind an open provider editor.
            foreach (string key in RuntimeLimitFields().Select(x => x.Key).Concat(RuntimeChoiceFields().Select(x => x.Key))
                .Append(CostKey).Append(PriceKey))
            {
                if (saved.TryGetPropertyValue(key, out var value)) settings[key] = value?.DeepClone();
                else settings.Remove(key);
            }
        }
        if (!costDraft) LoadRunCost(saved);
        foreach (var (key, input) in RuntimeLimitFields())
            if (input.Text == previous.NumberText(key)) input.Text = saved.NumberText(key);
        foreach (var (key, input) in RuntimeChoiceFields())
            if (input.IsChecked == (previous.Text(key) == "automatic")) input.IsChecked = saved.Text(key) == "automatic";
#if WINDOWS
        RefreshSettingsAvailability();
#else
        RefreshActions();
#endif
        return edited;
    }

    // Only the isolated desktop acceptance probe can change a synthetic
    // installation's execution budgets or approve its synthetic preview.
    private async Task<JsonObject> ExerciseSharedRuntimeAsync(JsonObject? cleanSettings)
    {
        if (!IntelligenceProbe || !ready || engine is null)
            throw new InvalidOperationException("The runtime check requires an isolated desktop probe.");
        async Task<JsonObject> Snapshot() =>
            (await RequestAsync("settings.get"))["settings"]?.DeepClone().AsObject() ??
                throw new InvalidOperationException("The runtime probe could not read settings.");
        async Task<JsonObject> SaveFixture(JsonObject values) =>
            (await RequestAsync("settings.save", new() { ["settings"] = values.DeepClone() }))["settings"]?.DeepClone().AsObject() ??
                throw new InvalidOperationException("The synthetic runtime configuration was not saved.");
        async Task<string> Preview(string group)
        {
            CheckSharedRuntimeIdle();
            var response = await RequestAsync("workspace.reset", ScopedProfile(new()
                { ["mode"] = WorkspaceMode, ["group"] = group, ["preview"] = true }));
            var review = response["preview"];
            var keys = RuntimeLimitFields().Select(p => p.Key).Concat(RuntimeChoiceFields().Select(p => p.Key));
            LearningRequire(review.Text("scope") == "application" && review.Text("token").Length == 64 &&
                review?["changes"].Entries().Select(change => change.Text("key")).ToHashSet().SetEquals(keys) == true,
                "Shared runtime review did not describe exactly eight limits.");
            return review.Text("token");
        }
        void MustBlock(string operation)
        {
            try { CheckSharedRuntimeIdle(); }
            catch (UserInputException) { return; }
            throw new InvalidOperationException("Runtime guard missed " + operation + ".");
        }
        var original = await Snapshot();
        // The complete suite has already exercised an isolated local provider.
        // Compare reset values with the initial clean state, then undo to the
        // exact post-provider snapshot, including every provider setting.
        var initial = cleanSettings ?? original;
        LearningRequire(!initial["profiles"].Entries().Any() && original.Text("network_mode") == "offline" &&
            !original.Flag("allow_remote_ai") && original["profiles"].Entries().All(p =>
                !p.Flag("has_api_key") && p.Text("model").StartsWith("synthetic-", StringComparison.Ordinal) &&
                Uri.TryCreate(p.Text("base_url"), UriKind.Absolute, out var url) && url.IsLoopback),
            "The runtime test requires clean initial settings and an isolated offline fixture.");
        var previousOverride = wsConfig["saved"]?["run_timeout_seconds"]?.DeepClone();
        var seeded = original.DeepClone().AsObject();
        seeded["worker_selection"] = "manual"; seeded["max_workers"] = 7;
        seeded["task_timeout_seconds"] = 71.5; seeded["run_timeout_seconds"] = 8132;
        seeded["max_tool_calls"] = 141; seeded["max_tokens_per_run"] = 65536;
        seeded["planning_page_selection"] = "manual"; seeded["planning_page_bytes"] = 9312;
        seeded[CostKey] = "2.75"; seeded[PriceKey] = "21.125";
        try
        {
            var costProbe = await ExerciseRunCostAsync(original, Snapshot);
            var saved = await SaveFixture(seeded);
            LoadSettings(saved);
            await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject { ["run_timeout_seconds"] = 8550 } });
            CheckSharedRuntimeIdle();
#if WINDOWS
            var provider = ProfileName;
            var updates = ManifestUrl;
#else
            var provider = profileName;
            var updates = updateUrl;
#endif
            const string providerDraft = "Provider draft retained", updateDraft = "https://example.invalid/fixture";
            provider.Text = providerDraft; updates.Text = updateDraft;
            var before = wsConfig["overrides"]?.DeepClone();
            bool OverrideRetained() => JsonNode.DeepEquals(before, wsConfig["overrides"]) &&
                wsConfig["configured"].Number("run_timeout_seconds") == 8550 && wsConfig["effective"].Number("run_timeout_seconds") == 8550;
            string token = await Preview("runtime");
            LearningRequire(RuntimeFieldsMatch(saved) && JsonNode.DeepEquals(saved, await Snapshot()),
                "A runtime preview changed central controls or persisted settings.");

            // Make an edit after preview. Even a valid token cannot erase it.
            var field = RuntimeLimitFields().First().Input;
            string? oldText = field.Text;
            field.Text = "unfinished";
            bool blocked = false;
            try { await WriteWorkspaceAsync("workspace.reset", new() { ["group"] = "runtime", ["confirmation"] = token }); }
            catch (UserInputException) { blocked = true; }
            LearningRequire(blocked && field.Text == "unfinished" && JsonNode.DeepEquals(saved, await Snapshot()),
                "Runtime confirmation overwrote a pending limit or saved a change despite the draft.");
            field.Text = oldText;
            var toggle = RuntimeChoiceFields().First().Input;
            bool? oldToggle = toggle.IsChecked;
            toggle.IsChecked = !oldToggle;
            MustBlock("an unsaved worker policy");
            toggle.IsChecked = oldToggle;
            runCostLimit.Text = "0.5";
            MustBlock("an unsaved cost limit");
            LoadRunCost(settings);
            var oldRun = activeRun;
            try
            {
                activeRun = new() { ["status"] = "running" };
                MustBlock("an executing audit");
                activeRun = oldRun;
                maintenanceBusy = true; MustBlock("maintenance"); maintenanceBusy = false;
#if WINDOWS
                localModelsBusy = true; MustBlock("local model provisioning");
#else
                localJobRunning = true; MustBlock("local model provisioning");
#endif
            }
            finally
            {
                activeRun = oldRun; maintenanceBusy = false;
#if WINDOWS
                localModelsBusy = false;
#else
                localJobRunning = false;
#endif
            }
            await WriteWorkspaceAsync("workspace.reset", new() { ["group"] = "runtime", ["confirmation"] = token });
            var factory = await Snapshot();
            LearningRequire(factory.Text(CostKey) == "2.75" && factory.Text(PriceKey) == "21.125" &&
                runCostLimit.Text == "2.75" && runTokenPrice.Text == "21.125",
                "Restoring central performance limits changed the saved cost guard.");
            LearningRequire(RuntimeFieldsMatch(factory) && RuntimeFieldsMatch(initial) &&
                JsonNode.DeepEquals(original["profiles"], factory["profiles"]) && JsonNode.DeepEquals(original["roles"], factory["roles"]) && wsRuntimeUndo.IsEnabled &&
                provider.Text == providerDraft && updates.Text == updateDraft && OverrideRetained(),
                "Restored limits, edit preservation, profile isolation or runtime undo availability failed.");
            token = await Preview("runtime_undo");
            await WriteWorkspaceAsync("workspace.reset", new() { ["group"] = "runtime_undo", ["confirmation"] = token });
            LearningRequire(RuntimeFieldsMatch(saved), "Runtime undo did not restore all eight displayed limits.");
            var recovered = await Snapshot();
            LearningRequire(JsonNode.DeepEquals(saved, recovered), "Runtime undo changed saved fields: " +
                string.Join(", ", saved.Where(pair => !JsonNode.DeepEquals(pair.Value, recovered[pair.Key])).Select(pair => pair.Key)));
            LearningRequire(!wsRuntimeUndo.IsEnabled, "Undo remained available after consuming its recovery record.");
            LearningRequire(provider.Text == providerDraft && updates.Text == updateDraft,
                "Undo replaced an unrelated provider or update draft.");
            LearningRequire(OverrideRetained(), "Runtime undo changed workspace overrides.");
            LearningRequire(JsonNode.DeepEquals(wsReaders["task_timeout_seconds"](), saved["task_timeout_seconds"]),
                "The profile editor did not preserve the fractional inherited timeout.");
            return new JsonObject
            {
                ["run_cost"] = costProbe, ["cost_guard_survived_reset"] = true,
                ["runtime_limits"] = 8, ["fractional_deadline_preserved"] = true, ["review_before_write"] = true, ["reset_controls"] = true, ["undo_controls"] = true,
                ["draft_after_review_blocked"] = true, ["audit_maintenance_model_guards"] = true,
                ["provider_and_update_drafts_preserved"] = true, ["workspace_overrides_preserved"] = true
            };
        }
        finally
        {
            LoadSettings(await SaveFixture(original));
            if (previousOverride is null)
                await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "run_timeout_seconds" });
            else
                await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject { ["run_timeout_seconds"] = previousOverride } });
        }
    }
}
