using Avalonia.Controls;
using System.Diagnostics;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    // Called only by the explicit synthetic installation probe or the separate
    // headless form harness. The ordinary event handlers and native controls are
    // used here; no substitute financial implementation or accepted AI plan is added.
    internal async Task<JsonObject> ExerciseControlBindingsAsync(EngineClient client, JsonObject demo, string dataDirectory,
        Func<string, Task>? memoryObserver = null)
    {
        if (!probe || !demo.Flag("demonstration") || demo.Text("status") != "verified")
            throw new InvalidOperationException("Desktop binding checks require a completed synthetic demonstration in the explicit probe window.");
        engine = client; ready = true; activeRun = (JsonObject)demo.DeepClone();
        var original = (JsonObject)((await RequestAsync("settings.get"))["settings"]?.DeepClone()
            ?? throw new InvalidOperationException("The probe could not read settings."));
        var originalMemory = await RequestAsync("memory.status");
        var evidence = new JsonObject { ["synthetic_only"] = true, ["native_form_pages"] = pages.Count,
            ["uses_real_engine"] = true, ["model_inference_tested"] = false };
        try
        {
            LoadSettings(original); await NavigateAsync("Providers");
            await InvokeBindingAsync("Add profile");
            string profileId = currentProfile!.Id;
            // Exercise the display contract without sending a provider request.
            const string privateKey = "synthetic-hidden-test-key";
            profileKey.Text = privateKey;
            ShowConnectionTest(new JsonObject { ["ok"] = true, ["model"] = "Example model",
                ["protocol"] = "example_protocol", ["message"] = "Checked " + privateKey });
            Require(connectionSummary.IsVisible && connectionSummary.Text is string summary &&
                summary.Contains("Example model") && summary.Contains("sample audit") && !summary.Contains("example_protocol")
                && !summary.Contains('{') && connectionMore.IsVisible && !connectionMore.IsExpanded
                && Text(connectionDetails).Contains("example_protocol") && !Text(connectionDetails).Contains(privateKey),
                "The model check must explain its limits and keep technical details separate and redacted.");
            connectionMore.IsExpanded = true;
            profileKey.Text = "";
            Require(!connectionSummary.IsVisible && !connectionMore.IsVisible && !connectionMore.IsExpanded &&
                Text(connectionDetails).Length == 0, "Editing a connection kept the previous test result.");
            ShowConnectionTest(new JsonObject { ["message"] = "Missing confirmation" });
            Require(connectionSummary.Text?.Contains("did not pass") == true && !connectionMore.IsExpanded,
                "A missing success flag was treated as a successful connection.");
            evidence["provider_response_display_only"] = true;
            profileName.Text = "Synthetic desktop profile"; protocol.SelectedItem = "openai_chat";
            profileEndpoint.Text = "http://127.0.0.1:9/v1"; profileModel.Text = "synthetic-uncontacted-model";
            profileTokens.Text = "1536"; profileTimeout.Text = "17"; profileTokenField.SelectedItem = "max_tokens";
            autoCatalogue.IsChecked = false; autoCapabilities.IsChecked = false;
            networkMode.SelectedItem = "online";
            Require(allowRemote.IsEnabled && allowRemote.IsVisible, "Online AI permission was unavailable.");
            allowRemote.IsChecked = true;
            networkMode.SelectedItem = "local";
            Require(!allowRemote.IsVisible && allowRemote.IsChecked is false, "Online permission carried into private network mode.");
            networkMode.SelectedItem = "offline";
            Require(!allowRemote.IsEnabled && !allowRemote.IsVisible, "Offline mode offered online AI permission.");
            evidence["network_permission_follows_mode"] = true;
            automaticWorkers.IsChecked = false; maxWorkers.Text = "2"; taskTimeout.Text = "90"; runTimeout.Text = "600";
            maxCalls.Text = "30"; maxRunTokens.Text = "200000";
            planningPageBytes.Text = "4096";
            automaticPlanningPages.IsChecked = true;
            extraFields.Load(new JsonObject { ["top_p"] = 0.8, ["options"] = new JsonObject { ["repeat_penalty"] = 1.1, ["enabled"] = true }, ["stop"] = new JsonArray("END", "STOP") });
            foreach (var selector in new[] { plannerRole, verifierRole, repairRole })
                selector.SelectedItem = selector.ItemsSource!.Cast<RoleItem>().Single(item => item.Id == profileId);
            await InvokeBindingAsync("Save providers and execution settings");
            var persisted = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")))!;
            var profile = persisted["profiles"].Entries().Single(p => p.Text("id") == profileId);
            Require(profile.Text("token_limit_parameter") == "max_tokens" && profile.Number("max_output_tokens") == 1536 &&
                profile.Number("timeout_seconds") == 17 && profile.Text("model") == "synthetic-uncontacted-model" &&
                profile["extra_body"]?["options"]?.Flag("enabled") == true && profile["extra_body"]?["stop"] is JsonArray { Count: 2 } &&
                persisted.Number("max_workers") == 2 && persisted.Number("planning_page_bytes") == 4096 && Text(planningPageBytes) == "4096" &&
                persisted.Text("planning_page_selection") == "automatic" && automaticPlanningPages.IsChecked is true &&
                persisted["roles"].Text("repair") == profileId && !persisted.Flag("allow_remote_ai"), "Provider form values did not survive the actual settings-file round trip.");
            evidence["provider_settings_file_round_trip"] = true;
            evidence["evidence_page_control_round_trip"] = true;
            evidence["automatic_context_control_round_trip"] = true;

            // Both buttons write complete settings objects. The second must
            // explicitly reject overlap rather than overwrite the first save.
            Task providerSave = SaveSettingsAsync();
            bool rejectedConcurrentWrite = false;
            try { await SaveUpdateSourceAsync(); }
            catch (InvalidOperationException exception) when (exception.Message.Contains("save is already in progress", StringComparison.Ordinal))
            { rejectedConcurrentWrite = true; }
            await providerSave;
            Require(rejectedConcurrentWrite, "Concurrent full-settings writes were not serialized.");
            evidence["concurrent_settings_write_rejected"] = true;

            protocol.SelectedItem = "json_http";
            discoveryFields.Load(new JsonObject { ["metadata_path"] = "/models/{model}", ["capability_fields"] = new JsonObject { ["vision"] = new JsonArray("supports", "vision") } });
            await InvokeBindingAsync("Save providers and execution settings");
            persisted = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")))!;
            profile = persisted["profiles"].Entries().Single(p => p.Text("id") == profileId);
            Require(profile.Text("protocol") == "json_http" && profile["adapter"]?["request"]?["max_new_tokens"].Text("$input") == "max_output_tokens" &&
                profile["adapter"]?["request"]?["system"].Text("$input") == "system" && profile["discovery"].Text("metadata_path") == "/models/{model}" &&
                profile["token_limit_parameter"] is null, "Typed custom-provider and metadata mappings did not persist correctly.");
            evidence["typed_custom_provider_mapping"] = true;

            profileKey.Text = "synthetic-unsaved-credential"; profileName.Text = "Unsaved draft is retained";
            await InvokeBindingAsync("Check secure storage");
            Require(profileKey.Text == "synthetic-unsaved-credential" && profileName.Text == "Unsaved draft is retained", "Secure-storage status erased a provider draft.");
            profileKey.Text = ""; evidence["credential_status_preserves_draft"] = true;
            await RequestAsync("settings.save", new JsonObject { ["settings"] = original.DeepClone() }); LoadSettings(original);
            Require(Text(planningPageBytes) == original.NumberText("planning_page_bytes", "11000"), "Evidence page size did not reload the saved audit configuration.");

            ShowError(new IOException("Synthetic file read failure"), applicationWide: false);
            Require(VisualAlerts.IsVisible && noticeMore.IsVisible && !noticeMore.IsExpanded &&
                Text(noticeDetails).Contains("Synthetic file") && notice.Text?.Contains("Synthetic file") == false,
                "A file error was missing or exposed its technical details by default.");
            await NavigateAsync("Runtime");
            Require(!VisualAlerts.IsVisible && Text(noticeDetails).Length == 0, "A page error remained on an unrelated page.");
            await InvokeBindingAsync("Use recommended worker count");
            Require(hardwareRecommendation is not null && Text(maxWorkers) == hardwareRecommendation.NumberText("recommended_workers"), "Hardware worker guidance did not reach its actual control.");
            evidence["hardware_and_worker_controls"] = true;
            ShowNotice("Synthetic application alert", true, applicationWide: true);
            await NavigateAsync("Local models");
            Require(VisualAlerts.IsVisible && visualError && notice.Text?.Contains("Synthetic application alert") == true,
                "Navigation lost an application alert.");
            dismissNotice.RaiseEvent(new Avalonia.Interactivity.RoutedEventArgs(Button.ClickEvent));
            Require(!VisualAlerts.IsVisible && !visualError && notice.Text == "", "The Dismiss button left a stale alert.");
            evidence["page_and_application_notice_controls"] = true;
            await InvokeBindingAsync("Measure and rank installed models");
            Require(recommendationDetails.Text?.Length > 0, "Local-model recommendation controls did not render the measured engine response.");
            evidence["local_model_status_and_recommendation_read"] = true;
            evidence["local_model_installation_or_inference_tested_by_forms"] = false;
            var originalRuntime = await RequestAsync("models.local.status");
            try
            {
                string settingsBeforeRuntimeChange = await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json"));
                localStartupTimeout.Text = "90";
                await InvokeBindingAsync("Save runtime options");
                var registry = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "local-models", "registry.json")))!;
                Require(registry.NumberText("startup_timeout_seconds") == "90" && Text(localStartupTimeout) == "90",
                    "The runtime startup policy control did not persist through the real engine.");
                localStartupTimeout.Text = "120";
                await RefreshLocalModelsAsync();
                Require(Text(localStartupTimeout) == "120", "Runtime status refresh erased an unsaved startup timeout.");
                localStartupTimeout.Text = "301";
                bool rejectedTimeout = false;
                try { await InvokeBindingAsync("Save runtime options"); } catch (InvalidOperationException) { rejectedTimeout = true; }
                registry = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "local-models", "registry.json")))!;
                Require(rejectedTimeout && registry.NumberText("startup_timeout_seconds") == "90"
                    && await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")) == settingsBeforeRuntimeChange,
                    "Invalid runtime timeout changed the saved policy or financial/provider settings.");
                evidence["runtime_startup_policy_round_trip_validation_and_draft_preservation"] = true;
            }
            finally
            {
                await RequestAsync("models.local.configure", new JsonObject { ["endpoint"] = originalRuntime.Text("endpoint"),
                    ["startup_timeout_seconds"] = originalRuntime["startup_timeout_seconds"]!.DeepClone() });
                localOptionsDirty = false; localOptionsRevision++; ApplyLocalRuntimeOptions(originalRuntime);
            }
            LoadSettings(original);

            await NavigateAsync("Audit memory");
            Require(!memoryImports.IsExpanded && !selectedMemoryActions.IsVisible, "Memory tools appeared before selection.");
            memoryEnabled.IsChecked = !originalMemory.Flag("enabled");
            await NavigateAsync("Diagnostics");
            await NavigateAsync("Audit memory");
            Require(memoryEnabled.IsChecked == !originalMemory.Flag("enabled"), "A page change erased unsaved memory choices.");
            memoryImports.IsExpanded = true;
            memoryEnabled.IsChecked = true; memoryAutoLearn.IsChecked = false;
            await InvokeBindingAsync("Save memory preferences");
            memoryCompany.Text = "Example Trading"; memoryTitle.Text = "Synthetic desktop historical example";
            historicalTemplate.Text = demo.Text("template_path"); historicalSource.Text = demo.Text("source_path");
            historicalReports.Text = string.Join(Environment.NewLine, demo["reports"].Entries().Select(r => r.TextValue(r.Text("path"))));
            await InvokeBindingAsync("Import historical audit…");
            memoryEntries.SelectedItem = memoryEntries.ItemsSource!.Cast<MemoryItem>().Single(entry => entry.Layer == "episodic" && entry.Title == "Synthetic desktop historical example");
            Require(selectedMemoryActions.IsVisible, "Choosing an example did not reveal its actions.");
            string episode = MemoryId();
            var pending = await RequestAsync("memory.get", new JsonObject { ["id"] = episode });
            Require(pending.Text("trust") == "pending", "Imported historical evidence was trusted before review.");
            if (memoryObserver is not null) await memoryObserver("pending");
            await InvokeBindingAsync("Approve selected example");
            var approved = await RequestAsync("memory.get", new JsonObject { ["id"] = episode });
            Require(approved.Text("trust") == "user_approved", "The approval control did not persist user trust.");
            if (memoryObserver is not null) await memoryObserver("approved");
            memoryNote.Text = "Synthetic desktop contract invalidation";
            await InvokeBindingAsync("Invalidate entry and derived methods");
            Require((await RequestAsync("memory.get", new JsonObject { ["id"] = episode })).Text("state") == "invalidated", "The invalidation control did not revoke the example.");
            if (memoryObserver is not null) await memoryObserver("invalidated");
            evidence["historical_import_pending_approval_invalidation"] = true;
            evidence["retrieval_observed_externally"] = memoryObserver is not null;

            historicalTemplate.Text = ""; historicalSource.Text = "";
            memoryTitle.Text = "Synthetic desktop report-only example";
            await InvokeBindingAsync("Import historical audit…");
            memoryEntries.SelectedItem = memoryEntries.ItemsSource!.Cast<MemoryItem>().Single(entry => entry.Layer == "episodic" && entry.Title == "Synthetic desktop report-only example");
            string reportOnlyId = MemoryId();
            var reportOnly = await RequestAsync("memory.get", new JsonObject { ["id"] = reportOnlyId });
            Require(reportOnly.Text("trust") == "pending" && !reportOnly["payload"].Flag("independently_verified")
                && reportOnly["provenance"]?["historical_context"].Text("template") == "not_provided"
                && reportOnly["provenance"]?["historical_context"].Text("source") == "not_provided"
                && reportOnly["provenance"]?["template_sha256"] is null && reportOnly["provenance"]?["source_sha256"] is null,
                "Blank optional historical inputs were rejected, silently replaced or falsely reconciled.");
            if (memoryObserver is not null) await memoryObserver("report_only_pending");
            await InvokeBindingAsync("Approve selected example");
            if (memoryObserver is not null) await memoryObserver("report_only_approved");
            await InvokeBindingAsync("Invalidate entry and derived methods");
            if (memoryObserver is not null) await memoryObserver("report_only_invalidated");
            evidence["report_only_import_optional_controls_and_lifecycle"] = true;

            mappingKind.SelectedItem = "field"; memoryLogical.Text = "Purchase value"; memoryPhysical.Text = "Amount";
            await InvokeBindingAsync("Approve company mapping");
            memoryEntries.SelectedItem = memoryEntries.ItemsSource!.Cast<MemoryItem>().First(entry => entry.Layer == "semantic" && entry.State == "active");
            string ratedMemoryId = MemoryId();
            await InvokeBindingAsync("This memory was useful");
            await InvokeBindingAsync("This memory was not useful");
            var ratedMemory = await RequestAsync("memory.get", new JsonObject { ["id"] = ratedMemoryId });
            var ratings = ratedMemory["history"].Entries().Where(item => item.Text("action") == "ranking_feedback").ToArray();
            Require(ratings.Length == 2 && ratings[0]["details"].Flag("useful") && !ratings[1]["details"].Flag("useful")
                && ratings.All(item => !item["details"].Flag("financial_correctness_claim")), "Memory usefulness controls did not record explicit ranking preferences.");
            evidence["memory_usefulness_feedback_controls"] = true;
            memoryNote.Text = "Exclude freight from purchase value; historical threshold 25 must use the current template instead.";
            correctionCategory.SelectedItem = "source_population";
            await InvokeBindingAsync("Approve correction and invalidate the old method");
            var corrected = memoryEntries.ItemsSource!.Cast<MemoryItem>().First(entry => entry.Layer == "corrective" && entry.State == "active");
            var correction = await RequestAsync("memory.get", new JsonObject { ["id"] = corrected.Id });
            string guidance = correction["payload"].Text("guidance");
            Require(correction.Text("trust") == "user_approved" && guidance.Contains("Exclude freight", StringComparison.Ordinal) && !guidance.Contains("25", StringComparison.Ordinal), "The correction form lost method meaning or retained a historical threshold.");
            evidence["company_mapping_and_current_binding_correction"] = true;
            memoryEnabled.IsChecked = false; await InvokeBindingAsync("Save memory preferences");
            Require(!(await RequestAsync("memory.status")).Flag("enabled"), "The learning control did not persist its disabled state.");
            evidence["memory_preferences_round_trip"] = true;
            await NavigateAsync("History");
            historyList.SelectedItem = historyList.ItemsSource!.Cast<HistoryItem>().Single(item => item.Id == demo.Text("run_id"));
            await LoadHistoryAsync(demo.Text("run_id"));
            Require(reportList.ItemCount == 2 && selectedRun.Text("status") == "verified", "The history controls did not load the actual saved branch reports.");
            Require(actions.Single(item => item.Button.Content?.ToString() == "Resume or recheck selected audit").Button.IsEnabled,
                "A completed unowned audit did not expose current-verifier rechecking.");
            evidence["completed_audit_recheck_binding"] = true;
            evidence["history_report_bindings"] = true;

            // Hold a genuine completed-A status response at the UI boundary,
            // start a genuine new audit B, then let the stale response finish.
            var captured = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            beforeApplyProbeSnapshot = async () => { beforeApplyProbeSnapshot = null; captured.SetResult(); await release.Task; };
            Task oldResponse = RefreshActiveAsync();
            await captured.Task.WaitAsync(TimeSpan.FromSeconds(30));
            try
            {
                await StartRunAsync("demo.start"); string newId = activeRun.Text("run_id");
                Require(newId.Length > 0 && newId != demo.Text("run_id"), "The stale-response test did not start a new real audit.");
                release.SetResult(); await oldResponse;
                Require(activeRun.Text("run_id") == newId, "A stale prior audit response replaced the newly active audit.");
                var deadline = Stopwatch.StartNew();
                while (RunIsBusy(activeRun))
                {
                    if (deadline.Elapsed > TimeSpan.FromMinutes(3)) throw new TimeoutException("The second synthetic audit did not finish.");
                    await Task.Delay(150); await RefreshActiveAsync();
                }
                Require(activeRun.Text("status") == "verified", "The real audit used by the refresh regression did not verify.");
                evidence["stale_audit_response_cannot_replace_new_run"] = true;
            }
            finally { beforeApplyProbeSnapshot = null; release.TrySetResult(); await oldResponse; }
            await VerifyRetainedModelControlsAsync(demo, dataDirectory);
            evidence["paused_model_switch_explicit_action_and_future_settings_separation"] = true;
            await VerifyRejectedCompletedRecheckAsync(demo, dataDirectory);
            evidence["rejected_completed_recheck_refreshes_current_reports"] = true;
            evidence["learning"] = await ExerciseIntelligenceBindingsAsync(client, demo);
            evidence["adaptive_workspace"] = await ExerciseAdaptiveWorkspaceBindingsAsync(client, demo);
            evidence["workspace"] = await ExerciseWorkspaceAsync(client, demo, dataDirectory, original);
            evidence["alia"] = await ExerciseAliaBindingsAsync(client, demo, dataDirectory);
            return evidence;
        }
        finally
        {
            ClearProfileSecrets();
            await RequestAsync("settings.save", new JsonObject { ["settings"] = original });
            await RequestAsync("memory.configure", new JsonObject { ["enabled"] = originalMemory.Flag("enabled"), ["auto_learn"] = originalMemory.Flag("auto_learn") });
            ready = false; engine = null; RefreshActions();
        }
    }
    private async Task VerifyRejectedCompletedRecheckAsync(JsonObject demo, string dataDirectory)
    {
        string id = demo.Text("run_id");
        activeGeneration++; activeRequestRevision++; activeRun = (JsonObject)demo.DeepClone();
        await RefreshHistoryAsync();
        historyList.SelectedItem = historyList.ItemsSource!.Cast<HistoryItem>().Single(item => item.Id == id);
        await LoadHistoryAsync(id); RefreshActions();
        string inventoryPath = Path.Combine(dataDirectory, "runs", id, "source-inventory.json");
        byte[] inventory = await File.ReadAllBytesAsync(inventoryPath);
        var reports = new Dictionary<string, byte[]>();
        foreach (var report in demo["reports"].Entries())
        {
            string path = report.TextValue(report.Text("path"));
            reports[path] = await File.ReadAllBytesAsync(path);
        }
        try
        {
            await File.WriteAllBytesAsync(inventoryPath, inventory.Concat(new byte[] { 10 }).ToArray());
            bool rejected = false;
            try { await InvokeBindingAsync("Resume or recheck selected audit"); }
            catch (Exception exception) when (exception.Message.Contains("integrity commitment", StringComparison.Ordinal)) { rejected = true; }
            Require(rejected && activeRun.Text("status") == "waiting" && !activeRun["reports"].Entries().Any()
                && selectedRun.Text("status") == "waiting" && !selectedRun["reports"].Entries().Any() && reportList.ItemCount == 0,
                "A rejected completed-run recheck left an earlier verified report displayed as current.");
            foreach (var report in reports)
            {
                byte[] currentBytes = await File.ReadAllBytesAsync(report.Key);
                Require(report.Value.SequenceEqual(currentBytes), "Rechecking rewrote an original saved workbook.");
            }
        }
        finally { await File.WriteAllBytesAsync(inventoryPath, inventory); }
        await InvokeBindingAsync("Resume or recheck selected audit");
        var deadline = Stopwatch.StartNew();
        while (RunIsBusy(activeRun))
        {
            if (deadline.Elapsed > TimeSpan.FromMinutes(2)) throw new TimeoutException("The completed synthetic recheck did not finish.");
            await Task.Delay(100); await RefreshActiveAsync();
        }
        Require(activeRun.Text("status") == "verified" && activeRun["reports"].Entries().Count() == reports.Count,
            "Restoring the original synthetic input did not readmit its unchanged completed reports.");
        foreach (var report in reports)
        {
            byte[] currentBytes = await File.ReadAllBytesAsync(report.Key);
            Require(report.Value.SequenceEqual(currentBytes), "Readmission rewrote an original saved workbook.");
        }
    }

    private async Task VerifyRetainedModelControlsAsync(JsonObject demo, string dataDirectory)
    {
        await using var unavailable = new UnavailableModelProbe();
        await NavigateAsync("Providers");
        await InvokeBindingAsync("Add profile");
        string profileId = currentProfile!.Id;
        protocol.SelectedItem = "openai_chat"; profileEndpoint.Text = unavailable.Endpoint;
        profileModel.Text = "synthetic-unavailable-before-switch"; profileTokens.Text = "512"; profileTimeout.Text = "5";
        profileTokenField.SelectedItem = "max_tokens"; extraFields.Load(new JsonObject());
        autoCatalogue.IsChecked = false; autoCapabilities.IsChecked = false;
        networkMode.SelectedItem = "offline"; allowRemote.IsChecked = false;
        automaticPlanningPages.IsChecked = false;
        foreach (var selector in new[] { plannerRole, verifierRole, repairRole })
            selector.SelectedItem = selector.ItemsSource!.Cast<RoleItem>().Single(item => item.Id == profileId);
        await InvokeBindingAsync("Save providers and execution settings");
        templatePath.Text = demo.Text("template_path"); sourcePath.Text = demo.Text("source_path");
        outputPath.Text = Path.Combine(dataDirectory, "paused-model-probe"); planPath.Text = "";
        await NavigateAsync("Audit"); auditModeButtons["agentic"].IsChecked = true;
        Require(SelectedAuditMode == "agentic", "Transport checks require an explicit agentic run.");
        await InvokeBindingAsync("Start audit");
        await WaitForProbePauseAsync();
        string id = activeRun.Text("run_id");
        Require(activeRun.Text("status") == "waiting" && AuditModelRouting.IsPaused(activeRun) && !RunIsBusy(activeRun),
            "A model transport failure was not represented as a paused audit.");
        var configuration = await RequestAsync("audit.configuration", new JsonObject { ["run_id"] = id });
        var retainedSettings = configuration["settings"]!.DeepClone();
        string commitmentPath = Path.Combine(dataDirectory, "runs", id, "input-commitment.json");
        string commitment = await File.ReadAllTextAsync(commitmentPath);
        int calls = unavailable.Calls;
        await NavigateAsync("Providers"); profileModel.Text = "synthetic-unavailable-after-switch";
        runTimeout.Text = (retainedSettings.Number("run_timeout_seconds") + 1).ToString();
        await InvokeBindingAsync("Save providers and execution settings");
        var untouched = await RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
        Require(untouched.Text("status") == "waiting" && untouched["configuration_revisions"] is JsonArray { Count: 0 }
            && unavailable.Calls == calls, "An ordinary idle settings save unexpectedly resumed the paused audit.");
        await InvokeBindingAsync("Apply models and resume retained audit");
        await WaitForProbePauseAsync();
        var afterConfiguration = await RequestAsync("audit.configuration", new JsonObject { ["run_id"] = id });
        var futureSettings = (await RequestAsync("settings.get"))["settings"];
        Require(activeRun.Text("run_id") == id && activeRun.Text("status") == "waiting"
            && activeRun["configuration_revisions"] is JsonArray { Count: 1 }
            && afterConfiguration["settings"]?["profiles"].Entries().Single(p => p.Text("id") == profileId).Text("model") == "synthetic-unavailable-after-switch"
            && afterConfiguration["settings"].Number("run_timeout_seconds") == retainedSettings.Number("run_timeout_seconds")
            && futureSettings.Number("run_timeout_seconds") == retainedSettings.Number("run_timeout_seconds") + 1
            && runTimeout.Text == futureSettings.Number("run_timeout_seconds").ToString()
            && await File.ReadAllTextAsync(commitmentPath) == commitment && unavailable.Calls > calls,
            "The explicit retained-audit action changed its identity/limits/input commitment, replaced future settings, or failed to apply the selected model.");
    }

    private async Task WaitForProbePauseAsync()
    {
        var deadline = Stopwatch.StartNew();
        while (RunIsBusy(activeRun))
        {
            if (deadline.Elapsed > TimeSpan.FromSeconds(30)) throw new TimeoutException("The synthetic unavailable-model run did not pause.");
            await Task.Delay(100); await RefreshActiveAsync();
        }
    }
    private async Task InvokeBindingAsync(string label)
    {
        RefreshActions();
        var match = actions.FirstOrDefault(item => item.Button.Content?.ToString() == label);
        if (match.Button is null || !match.Button.IsEnabled) throw new InvalidOperationException("The desktop action is unavailable: " + label);
        await actionHandlers[match.Button]();
        RefreshActions();
    }
    private static void Require(bool condition, string message) { if (!condition) throw new InvalidOperationException(message); }
}
