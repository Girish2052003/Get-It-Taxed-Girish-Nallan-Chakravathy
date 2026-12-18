using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // This explicit installed-application probe uses the displayed production
    // window and its real private engine. It never substitutes financial values
    // or treats the controlled HTTP error as successful model inference.
    internal async Task<JsonObject> ExerciseControlBindingsAsync(EngineClient client, JsonObject demonstration, string dataDirectory)
    {
        if (!installationProbe || !demonstration.Flag("demonstration") || demonstration.Text("status") != "verified" || RunIsBusy(demonstration))
            throw new InvalidOperationException("Windows form checks require a completed synthetic demonstration in the explicit installation probe.");
        engine = client; ready = true; activeRunId = demonstration.Text("run_id"); activeRun = (JsonObject)demonstration.DeepClone();
        var original = (JsonObject)((await RequestAsync("settings.get"))["settings"]?.DeepClone()
            ?? throw new InvalidOperationException("The form probe could not read its isolated settings."));
        var evidence = new JsonObject
        {
            ["synthetic_only"] = true, ["displayed_native_wpf_window"] = IsVisible,
            ["real_private_engine"] = true, ["model_inference_tested"] = false,
            ["signed_update_activation_tested_by_forms"] = false,
        };
        try
        {
            LoadSettings(original);
            await TaskbarShortcut.VerifyWindowAsync(this);
            evidence["taskbar_minimize_restore"] = true;
            evidence["taskbar_restore_hidden"] = true;
            evidence["notification_icon_callbacks"] = await TrayIcon.VerifyIsolatedAsync(this, RestoreDesktop);
            await VerifyHiddenStartupAsync();
            evidence["hidden_startup_restore"] = true;
            evidence["taskbar_background_fallback"] = true;
            BackgroundOptions.VerifyIsolated();
            evidence["background_preference_roundtrip"] = true;
            VerifyBackgroundExitGuards();
            evidence["background_exit_guards"] = true;
            evidence["live_activity"] = await ExerciseRunCardAsync(original);
            evidence["provider_workflow"] = await ExerciseProviderWorkflowAsync();
            autoCatalogue!.IsChecked = false; autoCapabilities!.IsChecked = false;
            ProvidersNavigation.IsChecked = true;
            BindingRequire(ProvidersPage.IsVisible, "The actual provider navigation did not open its native controls.");
            AddProfile_Click(AddProfileButton, new RoutedEventArgs());
            StartConnection(Services[0]);
            BindingRequire(ProfileEndpoint.Text == "https://api.openai.com/v1" && ChoiceId(ProfileProtocol) == "openai_responses" &&
                ProfileModel.Text.Length == 0 && profileDrafts.Count == 1, "The OpenAI shortcut must replace an empty local draft.");
            CaptureProfile();
            BindingRequire(BuildProfile(currentProfile!, false).Text("base_url") == Services[0].Address &&
                SuggestTextModel(["text-embedding-3-small", "gpt-5.4-mini", "gpt-audio"]) == "gpt-5.4-mini" &&
                !BuildSettings(runtimeOnly: true)["profiles"].Entries().Any(), "Discovery and internet settings must work before model selection.");
            evidence["provider_setup_before_model_selection"] = true;
            string id = currentProfile!.Id;
            await EnableListsAsync();
            BindingRequire(settings.Text("network_mode") == "online" && !settings.Flag("allow_remote_ai") &&
                currentProfile?.Id == id && ProfileModel.Text.Length == 0, "Internet setup changed sharing permission or lost the model draft.");
            await SaveIndependentSettingsAsync(original.DeepClone().AsObject());
            CurrentNetworkMode = "offline";
            using (var catalogue = new TcpListener(IPAddress.Loopback, 0))
            {
                catalogue.Start();
                using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(25));
                ProfileEndpoint.Text = $"http://127.0.0.1:{((IPEndPoint)catalogue.LocalEndpoint).Port}/v1";
                ProfileKey.Password = "synthetic-catalogue-key";
                Task finding = DiscoverSelectedAsync(catalogue: true, probe: false);
                using var socket = await catalogue.AcceptTcpClientAsync(limit.Token);
                await using var stream = socket.GetStream();
                using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
                string header = "";
                while (await reader.ReadLineAsync(limit.Token) is { Length: > 0 } line) header += line + "\n";
                BindingRequire(header.StartsWith("GET /v1/models ", StringComparison.Ordinal) &&
                    header.Contains("Authorization: Bearer synthetic-catalogue-key", StringComparison.OrdinalIgnoreCase),
                    "The catalogue did not use the draft key at the selected service.");
                var data = Encoding.UTF8.GetBytes("{\"data\":[{\"id\":\"text-embedding-test\"},{\"id\":\"gpt-test-mini\"}]}");
                var reply = Encoding.ASCII.GetBytes($"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {data.Length}\r\nConnection: close\r\n\r\n");
                await stream.WriteAsync(reply, limit.Token);
                await stream.WriteAsync(data, limit.Token);
                await finding.WaitAsync(limit.Token);
                BindingRequire(ProfileModel.Items.Count == 2 && ProfileModel.Text == "gpt-test-mini", "The model picker did not suggest an available chat model.");
                ProfileKey.Clear();
                ProfileModel.Text = "";
                evidence["catalogue_with_unsaved_key_and_blank_model"] = true;
            }
            // Expected validation must remain actionable, while arbitrary
            // operation failures retain the generic error boundary. Exercise
            // the actual UI wrapper and secret redaction using synthetic text.
            const string syntheticKey = "synthetic-ui-guidance-credential";
            ProfileKey.Password = syntheticKey;
            try
            {
                await ExecuteUiAsync(() => Task.FromException(new UserInputException("Authorize the selected source: " + syntheticKey)));
                BindingRequire(NoticeText.Text.Contains("Authorize", StringComparison.Ordinal)
                    && NoticeText.Text.Contains("[redacted]", StringComparison.Ordinal)
                    && !NoticeText.Text.Contains(syntheticKey, StringComparison.Ordinal),
                    "Expected validation guidance was hidden or exposed the typed credential.");
                await ExecuteUiAsync(() => Task.FromException(new InvalidOperationException("Unexpected private detail: " + syntheticKey)));
                BindingRequire(NoticeText.Text == "The requested action could not be completed.",
                    "An unexpected operation failure exposed internal exception details.");
                BindingRequire(NoticeSeverity.Visibility == Visibility.Visible
                    && NoticeSeverity.Text == "Attention ·"
                    && !NoticeText.Text.Contains(syntheticKey, StringComparison.Ordinal),
                    "The visible warning and sanitized message must remain separate.");
                ShowNotice("Ready");
                BindingRequire(NoticeSeverity.Visibility == Visibility.Collapsed && NoticeText.Text == "Ready",
                    "The warning label persisted on an informational notice.");
                evidence["warning_label_and_message_separated"] = true;
                evidence["expected_user_guidance_preserves_credential_redaction"] = true;
                evidence["unexpected_operation_errors_remain_generic"] = true;
            }
            finally { ProfileKey.Clear(); }
            ProfileName.Text = "Synthetic Windows profile"; ProfileProtocol.SelectedValue = "openai_chat";
            ProfileEndpoint.Text = "http://127.0.0.1:9/v1"; ProfileModel.Text = "synthetic-uncontacted-model";
            ProfileTokens.Text = "1536"; ProfileTokenField.SelectedValue = "max_tokens"; ProfileTimeout.Text = "17";
            CurrentNetworkMode = "offline"; AllowRemoteAi.IsChecked = false;
            automaticWorkers!.IsChecked = false; MaxWorkers.Text = "2";
            TaskTimeout.Text = "90"; RunTimeout.Text = "600"; MaxToolCalls.Text = "30"; MaxRunTokens.Text = "200000";
            var extension = new JsonObject
            {
                ["top_p"] = .8,
                ["options"] = new JsonObject { ["enabled"] = true, ["repeat_penalty"] = 1.1, ["optional"] = null },
                ["stop"] = new JsonArray("END", "STOP")
            };
            extraFields.Load(extension);
            foreach (var selector in new[] { PlannerRole, VerifierRole, RepairRole }) selector.SelectedValue = id;
            await SaveSettingsAsync();
            var persisted = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")))!;
            var profile = persisted["profiles"].Entries().Single(item => item.Text("id") == id);
            BindingRequire(profile.Text("token_limit_parameter") == "max_tokens" && profile.Number("max_output_tokens") == 1536
                && profile.Number("timeout_seconds") == 17 && profile.Text("model") == "synthetic-uncontacted-model"
                && JsonNode.DeepEquals(profile["extra_body"], extension) && persisted.Number("max_workers") == 2
                && persisted["roles"].Text("planner") == id && persisted["roles"].Text("repair") == id,
                "Windows provider form values did not survive the settings-file round trip.");
            evidence["provider_settings_file_round_trip"] = true;

            Task saving = SaveSettingsAsync();
            bool concurrentRejected = false;
            try { await SaveUpdateSourceAsync(); }
            catch (UserInputException exception) when (exception.Message.Contains("save is already in progress", StringComparison.Ordinal)) { concurrentRejected = true; }
            await saving;
            BindingRequire(concurrentRejected, "Concurrent full-settings writes were not rejected.");
            evidence["concurrent_settings_write_rejected"] = true;

            ProfileProtocol.SelectedValue = "json_http";
            metadataFields!.Load(new JsonObject
            {
                ["metadata_path"] = "/models/{model}",
                ["capability_fields"] = new JsonObject { ["vision"] = new JsonArray("supports", "vision") }
            });
            await SaveSettingsAsync();
            persisted = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")))!;
            profile = persisted["profiles"].Entries().Single(item => item.Text("id") == id);
            BindingRequire(profile.Text("protocol") == "json_http" && profile["adapter"]?["request"]?["system"].Text("$input") == "system"
                && profile["adapter"]?["request"]?["max_new_tokens"].Text("$input") == "max_output_tokens"
                && profile["discovery"].Text("metadata_path") == "/models/{model}" && profile["token_limit_parameter"] is null,
                "Typed custom-provider and metadata controls lost their current-request bindings.");
            evidence["typed_adapter_and_metadata_round_trip"] = true;

            // Raw JSON remains an explicit expert choice. Leaving invalid JSON
            // must not silently replace the previously edited typed fields.
            var rawChoice = extraFields.Children.OfType<CheckBox>().Single();
            var rawInput = extraFields.Children.OfType<TextBox>().Single();
            rawChoice.IsChecked = true; rawInput.Text = "{invalid";
            bool rejectedRaw = false;
            try { extraFields.Read(); } catch (InvalidOperationException) { rejectedRaw = true; }
            BindingRequire(rejectedRaw, "Invalid advanced JSON was accepted.");
            rawInput.Text = extension.ToJsonString(); rawChoice.IsChecked = false;
            BindingRequire(JsonNode.DeepEquals(extraFields.Read(), extension), "Switching editor modes changed nulls, booleans, arrays or numerical fields.");
            evidence["typed_and_optional_json_modes_preserve_values"] = true;

            // The provider debounce survives page switches. Complete this edit
            // before introducing a *different*, deliberately unsaved draft below.
            // Otherwise a delayed write can capture that draft and disable the
            // worker and model controls while their probes are using them.
            const string savedProviderName = "Synthetic Windows profile after editing";
            ProfileName.Text = savedProviderName;
            BindingRequire(providerSaveTimer.IsEnabled, "Editing a provider did not schedule autosave.");
            await FlushProviderEditsAsync();
            BindingRequire(!providerSaveTimer.IsEnabled && providerWrite.IsCompletedSuccessfully && !savingSettings &&
                settings["profiles"].Entries().Single(item => item.Text("id") == id).Text("name") == savedProviderName,
                "The pending provider save did not complete before the next settings action.");

            ShowNotice("Fix this entry before saving.", error: true);
            UpdatesNavigation.IsChecked = true;
            BindingRequire(UpdatesPage.IsVisible && !NoticeBar.IsVisible && !UpdateMore.IsExpanded,
                "The update page retained an unrelated error or exposed technical details.");
            ShowNotice("Audit status unavailable.", error: true, applicationWide: true);
            ProvidersNavigation.IsChecked = true;
            BindingRequire(NoticeBar.IsVisible, "Switching pages hid an application warning.");
            DismissNotice_Click(this, new RoutedEventArgs());
            UpdatesNavigation.IsChecked = true;
            BindingRequire(!NoticeBar.IsVisible, "A dismissed warning reappeared on navigation.");
            evidence["page_notices_and_application_alerts"] = true;
            ExerciseBackNavigation();
            evidence["page_back_navigation"] = true;
            BindingRequire(AutomaticUpdateCheck.IsChecked == true && AutomaticUpdateDownload.IsChecked == true &&
                !AutomaticUpdateCheck.IsEnabled && !AutomaticUpdateDownload.IsEnabled,
                "The installed app must display mandatory signed update checks and automatic installation.");
            string draftName = "Unsaved provider draft retained"; ProfileName.Text = draftName;
            await SaveUpdateSourceAsync();
            persisted = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json")))!;
            BindingRequire(persisted["updates"].Flag("auto_check") && persisted["updates"].Flag("auto_download") &&
                persisted["profiles"].Entries().Single(item => item.Text("id") == id).Text("name") == savedProviderName &&
                ProfileName.Text == draftName,
                "Update preference saving lost its values or overwrote the provider draft.");
            DateTime previousCheck = lastUpdateCheckUtc;
            await MaybeCheckUpdatesAsync();
            BindingRequire(CheckUpdatesButton.IsVisible && CheckUpdatesButton.Content?.ToString() == "_Check online",
                "The official manual check is missing from Updates.");
            CheckUpdatesButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(!updateTimer.IsEnabled && lastUpdateCheckUtc == previousCheck,
                "An installation probe started the live publisher updater.");
            evidence["mandatory_update_controls_and_probe_isolation"] = true;

            // Exercise the real WPF controls with an isolated display-only event.
            // No package is downloaded or activated during this installation probe.
            requiredVersion = "1.2.3";
            try
            {
                ShowPublisherCheck();
                BindingRequire(UpdateCurtain.IsVisible && !VisualShell.IsEnabled && RequiredUpdateProgress.IsIndeterminate,
                    "The startup check left the audit window interactive.");
                int beforeBack = backPages.Count;
                BindingRequire(!PageBack.IsEnabled && !GoBack() && currentPage == "Updates" && backPages.Count == beforeBack,
                    "Back bypassed the required update or lost navigation history.");
                evidence["page_back_update_guard"] = true;
                ShowRequiredUpdate();
                await AwaitProbeLayoutAsync();
                BindingRequire(RequiredUpdateButton.IsVisible && RequiredUpdateButton.IsEnabled &&
                    RequiredUpdateButton.ActualWidth > 0 && RequiredUpdateButton.ActualHeight > 0 &&
                    RequiredUpdateButton.Content?.ToString() == "Download and install"
                    && RequiredUpdateVersions.Text.Contains(requiredVersion),
                    $"Update prompt visible={RequiredUpdateButton.IsVisible}, enabled={RequiredUpdateButton.IsEnabled}, " +
                    $"action={RequiredUpdateButton.Content}, versions={RequiredUpdateVersions.Text}.");
                applyingMandatoryUpdate = true;
                ApplyEngineEvent(new EngineEvent("updates.progress", null, new JsonObject
                {
                    ["stage"] = "download", ["message"] = "Read 37 of 100 bytes", ["percent"] = 37, ["indeterminate"] = false
                }));
                BindingRequire(RequiredUpdatePercent.Text == "37%" && RequiredUpdateProgress.Value == 37
                    && RequiredUpdateDetail.Text.Contains("37 of 100"), "Live update progress did not reach the user.");
                applyingMandatoryUpdate = false;
                PublisherFailure("Trial connection failed");
                BindingRequire(RequiredUpdateButton.Content?.ToString() == "Try again" && !VisualShell.IsEnabled,
                    "A failed update lost retry or allowed continued use.");
                recoveryHold = true;
                ShowRequiredUpdate();
                BindingRequire(RequiredUpdateStep.Text.Contains(RunningVersion) && RequiredUpdateButton.Content?.ToString() == "Try again",
                    "Recovery did not identify the version still running.");
                evidence["mandatory_update_display_progress_and_retry"] = true;
            }
            finally
            {
                applyingMandatoryUpdate = recoveryHold = false;
                requiredVersion = null;
                ShowUpdatePanel(false);
            }

            // A terminal report still owned by its invocation must keep idle
            // mutations unavailable. This is an explicit control-state fixture,
            // separate from the completed real audit and its unchanged ledger.
            activeRun = (JsonObject)demonstration.DeepClone(); activeRun["invocation_active"] = true;
            RefreshAvailability();
            requiredVersion = "1.2.3";
            OfferUpdateWhenIdle();
            await AwaitProbeLayoutAsync();
            BindingRequire(RequiredUpdateBanner.IsVisible && VisualShell.IsEnabled && !ResumeUpdateButton.IsEnabled,
                "The required update did not wait for the audit to release the workspace.");
            requiredVersion = null;
            ShowUpdatePanel(false);
            BindingRequire(ChatGptButton.IsEnabled && LocalAssistantButton.IsEnabled,
                "Active work must not block opening the emergency stop and revocation controls.");
            BindingRequire(!StartAuditButton.IsEnabled && !StartDemoButton.IsEnabled && !ResumeAuditButton.IsEnabled
                && localMutationButtons.All(button => !button.IsEnabled) && memoryButtons.All(button => !button.IsEnabled)
                && !InstallUpdateButton.IsEnabled && !RollbackButton.IsEnabled && !SaveUpdateSettingsButton.IsEnabled
                && !MaxWorkers.IsEnabled && SaveProfilesButton.IsEnabled,
                "The terminal-but-owned audit snapshot enabled an idle-only mutation or disabled safe model reconfiguration.");
            settings["network_mode"] = "online";
            BindingRequire(!CanRestartForAutomaticUpdate, "Automatic restart ignored active invocation ownership.");
            evidence["automatic_restart_waits_for_audit_release"] = true;
            bool startBlocked = false;
            try { await StartRunAsync("demo.start"); } catch (UserInputException) { startBlocked = true; }
            BindingRequire(startBlocked, "A second audit start bypassed the ownership guard.");
            activeRun = (JsonObject)demonstration.DeepClone(); settings["network_mode"] = "offline"; RefreshAvailability();
            BindingRequire(ResumeAuditButton.IsEnabled && ResumeAuditButton.Content?.ToString() == "Recheck audit",
                "A completed unowned audit did not expose current-verifier rechecking.");
            evidence["completed_audit_recheck_binding"] = true;
            evidence["history_controls"] = await ExerciseHistoryControlsAsync(demonstration);
            evidence["terminal_invocation_control_snapshot_guards"] = true;

            RuntimeNavigation.IsChecked = true;
            using (var hardwareDeadline = new CancellationTokenSource(TimeSpan.FromMinutes(2)))
                while (measuringHardware) await Task.Delay(50, hardwareDeadline.Token);
            if (measuredHardware is null) await RefreshHardwareRecommendationAsync();
            BindingRequire(measuredHardware is not null && measuredHardware["cpu"] is JsonObject
                && measuredHardware["gpu"] is JsonObject && hardwareDetails!.Text.Length > 0,
                "The hardware discovery route did not reach the Windows controls.");
            automaticWorkers.IsChecked = true;
            BindingRequire(recommendedWorkersButton?.IsEnabled == true && !savingSettings && !providerSaveTimer.IsEnabled,
                "The worker choice is unavailable after provider autosave. " + IdleBlocker);
            recommendedWorkersButton!.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(MaxWorkers.Text == hardwareRecommendation!.NumberText("recommended_workers") && automaticWorkers.IsChecked is false,
                "The measured worker recommendation did not reach the manual worker controls.");
            evidence["provider_autosave_before_worker_selection"] = true;
            evidence["measured_hardware_and_worker_binding"] = true;
            LocalModelsNavigation.IsChecked = true;
            using (var readDeadline = new CancellationTokenSource(TimeSpan.FromMinutes(2)))
                while (readingLocalPage) await Task.Delay(20, readDeadline.Token);
            BindingRequire(currentPage == "Local models" && localModelsStatus!.IsVisible &&
                (localInstalledModels!.Items.Count > 0 ? localInstalledModels.IsVisible : !localInstalledModels.IsVisible) &&
                !ProvidersPage.IsVisible && !RuntimePage.IsVisible && !memoryEnabled.IsVisible &&
                mlPackSection.IsVisible && !mlPackSection.IsExpanded && pages.Values.Count(p => p.IsVisible) == 1,
                "Local models and optional packs do not have a dedicated page.");
            var initialLocal = await RequestAsync("models.local.status");
            ApplyLocalModelsStatus(new JsonObject { ["reachable"] = false }, -1);
            BindingRequire(installRuntime.IsVisible && !localDownloads.IsVisible && !localSelection.IsVisible &&
                !localCancelButton!.IsVisible, "A new local setup should show only the installation step.");
            try
            {
                localModelsBusy = true;
                RefreshLocalModelsAvailability();
                BindingRequire(localCancelButton!.IsVisible && localCancelButton.IsEnabled,
                    "Installing Ollama must offer cancellation even before any models are available.");
            }
            finally { localModelsBusy = false; RefreshLocalModelsAvailability(); }
            ApplyLocalModelsStatus(new JsonObject { ["reachable"] = true, ["models"] = new JsonArray() }, -1);
            BindingRequire(localDownloads.IsVisible && !localSelection.IsVisible && !installRuntime.IsVisible,
                "A running local service without a model must offer download or import.");
            ApplyLocalModelsStatus(new JsonObject { ["reachable"] = true, ["models"] = new JsonArray(new JsonObject { ["name"] = "sample" }) }, -1);
            BindingRequire(localInstalledModels!.IsVisible && SelectedLocalModel() == "sample", "Installed choices did not open on the local setup page.");
            ApplyLocalModelsStatus(initialLocal, localOptionsRevision);
            await RefreshLocalModelRecommendationsAsync();
            BindingRequire(localRecommendationDetails!.Text.Length > 0, "The local model recommendation result was not rendered.");
            evidence["measured_local_model_recommendation_read"] = true;
            evidence["model_weights_installation_or_assignment_tested_by_forms"] = false;
            var originalRuntime = await RequestAsync("models.local.status");
            try
            {
                string settingsBeforeRuntimeChange = await File.ReadAllTextAsync(Path.Combine(dataDirectory, "settings.json"));
                localStartupTimeout!.Text = "90";
                await SaveLocalRuntimeOptionsAsync();
                var registry = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "local-models", "registry.json")))!;
                BindingRequire(registry.NumberText("startup_timeout_seconds") == "90" && localStartupTimeout.Text == "90",
                    "The runtime startup timeout control did not persist through the real engine.");
                localStartupTimeout.Text = "120";
                await RefreshLocalModelsAsync();
                BindingRequire(localStartupTimeout.Text == "120", "Runtime status refresh erased an unsaved startup timeout.");
                localStartupTimeout.Text = "301";
                bool rejectedTimeout = false;
                try { await SaveLocalRuntimeOptionsAsync(); } catch (UserInputException) { rejectedTimeout = true; }
                registry = JsonNode.Parse(await File.ReadAllTextAsync(Path.Combine(dataDirectory, "local-models", "registry.json")))!;
                BindingRequire(rejectedTimeout && registry.NumberText("startup_timeout_seconds") == "90"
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

            AuditMemoryNavigation.IsChecked = true;
            using (var readDeadline = new CancellationTokenSource(TimeSpan.FromMinutes(2)))
                while (readingMemoryPage) await Task.Delay(20, readDeadline.Token);
            BindingRequire(currentPage == "Audit memory" && memoryEnabled.IsVisible && savedMemoryChoices.HasValue &&
                !RuntimePage.IsVisible && !localInstalledModels!.IsVisible && !historicalReports.IsVisible &&
                !selectedMemoryActions.IsVisible && pages.Values.Count(p => p.IsVisible) == 1,
                "Audit memory did not load on its own page or exposed unrelated controls.");
            bool previousChoice = memoryEnabled.IsChecked is true;
            memoryEnabled.IsChecked = !previousChoice;
            UpdatesNavigation.IsChecked = true;
            await NavigateBehaviorPageAsync("Audit memory");
            using (var readDeadline = new CancellationTokenSource(TimeSpan.FromMinutes(2)))
                while (readingMemoryPage) await Task.Delay(20, readDeadline.Token);
            BindingRequire(memoryEnabled.IsChecked == !previousChoice && memoryEnabled.IsVisible,
                "Returning to the memory page erased an unsaved preference.");
            memoryEnabled.IsChecked = previousChoice;
            memoryImports.IsExpanded = true;
            await AwaitProbeLayoutAsync();
            evidence["distinct_model_and_memory_pages_keep_drafts"] = true;
            memoryCompany.Text = "Example Trading"; memoryHistoryTitle.Text = "Synthetic Windows report-only example";
            historicalTemplate.Text = ""; historicalSource.Text = "";
            historicalReports.Text = string.Join(Environment.NewLine, demonstration["reports"].Entries().Select(r => r.TextValue(r.Text("path"))));
            BindingRequire(historicalTemplate.IsVisible && historicalSource.IsVisible && historicalReports.IsVisible,
                "Optional historical input controls were not attached to the displayed Windows page.");
            await ImportHistoricalMemoryAsync();
            var importedReport = memoryEntries.ItemsSource.Cast<MemoryRow>().Single(row => row.Layer == "episodic" && row.Title == "Synthetic Windows report-only example");
            var importedDetails = await RequestAsync("memory.get", new JsonObject { ["id"] = importedReport.Id });
            BindingRequire(importedDetails.Text("trust") == "pending" && !importedDetails["payload"].Flag("independently_verified")
                && importedDetails["provenance"]?["historical_context"].Text("template") == "not_provided"
                && importedDetails["provenance"]?["historical_context"].Text("source") == "not_provided"
                && importedDetails["provenance"]?["template_sha256"] is null && importedDetails["provenance"]?["source_sha256"] is null,
                "Windows report-only import lost missing historical context or granted premature trust.");
            evidence["report_only_memory_optional_controls_and_real_import"] = true;

            var ratedMapping = await RequestAsync("memory.add_mapping", new JsonObject
            {
                ["company"] = "Example Trading", ["mapping_kind"] = "field", ["logical"] = "Learning control probe", ["physical"] = "Mapped source heading"
            });
            await RefreshMemoryAsync();
            memoryEntries.SelectedItem = memoryEntries.ItemsSource.Cast<MemoryRow>().Single(row => row.Id == ratedMapping.Text("id"));
            RefreshMemoryAvailability();
            BindingRequire(selectedMemoryActions.IsVisible && memoryUsefulButton?.IsEnabled is true && memoryNotUsefulButton?.IsEnabled is true,
                "Approved memory usefulness controls are unavailable.");
            await SubmitMemoryUsefulnessAsync(true);
            await SubmitMemoryUsefulnessAsync(false);
            var ratedMemory = await RequestAsync("memory.get", new JsonObject { ["id"] = ratedMapping.Text("id") });
            var ratings = ratedMemory["history"].Entries().Where(item => item.Text("action") == "ranking_feedback").ToArray();
            BindingRequire(ratings.Length == 2 && ratings[0]["details"].Flag("useful") && !ratings[1]["details"].Flag("useful")
                && ratings.All(item => !item["details"].Flag("financial_correctness_claim")), "Windows memory feedback did not retain both relevance preferences.");
            evidence["memory_usefulness_feedback_controls"] = true;

            ProfileProtocol.SelectedValue = "openai_chat"; ProfileModel.Text = "synthetic-old-model"; ProfileTimeout.Text = "10";
            await VerifyStaleFailedProbeAsync();
            evidence["stale_failed_model_test_discarded"] = true;
            await VerifyRejectedCompletedRecheckAsync(demonstration, dataDirectory);
            evidence["rejected_completed_recheck_refreshes_current_reports"] = true;
            evidence["terminal_event_ownership_reconciled"] = true;
            evidence["learning"] = await ExerciseIntelligenceBindingsAsync(client, demonstration);
            evidence["learning_controls"] = await ExerciseLearningControlsAsync(client, demonstration);
            evidence["adaptive_workspace"] = await ExerciseAdaptiveWorkspaceBindingsAsync(client, demonstration);
            evidence["workspace"] = await ExerciseWorkspaceAsync(client, demonstration, dataDirectory, original);
            evidence["guide_navigation"] = true; // ExerciseWorkspaceAsync runs CheckGuideConversation on the displayed window.
            evidence["alia"] = await ExerciseAliaBindingsAsync(client, demonstration, dataDirectory);
            return evidence;
        }
        finally
        {
            activeRun = (JsonObject)demonstration.DeepClone();
            await client.RequestAsync("settings.save", new JsonObject { ["settings"] = original.DeepClone() });
            LoadSettings(original); ready = false; engine = null;
        }
    }

    private async Task VerifyRejectedCompletedRecheckAsync(JsonObject demonstration, string dataDirectory)
    {
        string id = demonstration.Text("run_id");
        activeRunId = id; activeRun = (JsonObject)demonstration.DeepClone();
        await RefreshHistoryAsync();
        HistoryGrid.SelectedItem = HistoryGrid.ItemsSource.Cast<HistoryRow>().Single(row => row.RunId == id);
        await LoadHistoryDetailsAsync(id); RefreshAvailability();
        BindingRequire(HistoryResumeButton.IsEnabled, "The completed audit recheck action is unavailable.");
        string inventoryPath = Path.Combine(dataDirectory, "runs", id, "source-inventory.json");
        byte[] inventory = await File.ReadAllBytesAsync(inventoryPath);
        var reports = new Dictionary<string, byte[]>();
        foreach (var report in demonstration["reports"].Entries())
        {
            string path = report.TextValue(report.Text("path"));
            reports[path] = await File.ReadAllBytesAsync(path);
        }
        try
        {
            await File.WriteAllBytesAsync(inventoryPath, inventory.Concat(new byte[] { 10 }).ToArray());
            // Reproduce a completion callback queued behind a newer status read.
            // The real engine is idle, so recheck must reach its integrity check.
            BindingRequire(activeRunId == id && activeRun is not null && !RunIsBusy(activeRun),
                "The installed probe lost its completed demonstration before recheck.");
            activeRun!["invocation_active"] = true;
            BindingRequire(!CanRunIdleOperation, "A pending completion bypassed the idle guard.");
            bool rejected = false;
            try { await ChangeRunAsync("audit.resume", id); }
            catch (Exception exception) when (exception.Message.Contains("integrity commitment", StringComparison.Ordinal)) { rejected = true; }
            BindingRequire(rejected && activeRun.Text("status") == "waiting" && !activeRun["reports"].Entries().Any()
                && historyRun is not null && historyRun.Text("status") == "waiting" && !historyRun["reports"].Entries().Any()
                && ReportsList.Items.Count == 0,
                "A rejected completed-run recheck left an earlier verified report displayed as current. "
                + $"Observed: rejected={rejected}; active={activeRun.Text("status")}; activeReports={activeRun?["reports"].Entries().Count()}; "
                + $"historyLoaded={historyRun is not null}; history={historyRun.Text("status")}; historyReports={historyRun?["reports"].Entries().Count()}; "
                + $"selectedRunMatches={SelectedHistoryId == id}; visibleReports={ReportsList.Items.Count}.");
            foreach (var report in reports)
            {
                byte[] currentBytes = await File.ReadAllBytesAsync(report.Key);
                BindingRequire(report.Value.SequenceEqual(currentBytes), "Rechecking rewrote an original saved workbook.");
            }
        }
        finally { await File.WriteAllBytesAsync(inventoryPath, inventory); }
        await ChangeRunAsync("audit.resume", id);
        using var deadline = new CancellationTokenSource(TimeSpan.FromMinutes(2));
        while (RunIsBusy(activeRun)) { await Task.Delay(100, deadline.Token); await RefreshRunAsync(id); }
        BindingRequire(activeRun.Text("status") == "verified" && activeRun["reports"].Entries().Count() == reports.Count,
            "Restoring the original synthetic input did not readmit its unchanged completed reports.");
        foreach (var report in reports)
        {
            byte[] currentBytes = await File.ReadAllBytesAsync(report.Key);
            BindingRequire(report.Value.SequenceEqual(currentBytes), "Readmission rewrote an original saved workbook.");
        }
    }

    private async Task VerifyStaleFailedProbeAsync()
    {
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var accepted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        Task server = ServeFailureAsync();
        ProfileEndpoint.Text = $"http://127.0.0.1:{((IPEndPoint)listener.LocalEndpoint).Port}/v1";
        Task probe = ProbeModelAsync(discover: false);
        try
        {
            await accepted.Task.WaitAsync(timeout.Token);
            ProfileModel.Text = "synthetic-replacement-model";
            ModelStatus.Text = "Current replacement model has not been tested.";
            release.TrySetResult();
            await probe.WaitAsync(timeout.Token); await server.WaitAsync(timeout.Token);
            BindingRequire(ModelStatus.Text == "Current replacement model has not been tested.", "A failed old request was displayed against an edited model.");
        }
        finally
        {
            release.TrySetResult(); timeout.Cancel(); listener.Stop();
            try { await server; } catch (Exception exception) when (exception is OperationCanceledException or SocketException or IOException) { }
        }

        async Task ServeFailureAsync()
        {
            using var connection = await listener.AcceptTcpClientAsync(timeout.Token);
            await using var stream = connection.GetStream();
            using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
            string? line;
            do { line = await reader.ReadLineAsync(timeout.Token); } while (!string.IsNullOrEmpty(line));
            accepted.TrySetResult();
            await release.Task.WaitAsync(timeout.Token);
            byte[] body = Encoding.UTF8.GetBytes("{\"error\":{\"message\":\"Synthetic old request failed\"}}");
            byte[] headers = Encoding.ASCII.GetBytes($"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: {body.Length}\r\nConnection: close\r\n\r\n");
            await stream.WriteAsync(headers, timeout.Token); await stream.WriteAsync(body, timeout.Token); await stream.FlushAsync(timeout.Token);
        }
    }

    private void ExerciseBackNavigation()
    {
        var saved = backPages.ToArray();
        bool connected = ready;
        var draft = ProfileName.Text;
        try
        {
            // Use the real page controls without triggering catalogue downloads
            // or refresh jobs while walking back through every destination.
            ready = false;
            backPages.Clear();
            UpdateBackButton();
            BindingRequire(currentPage == "Updates" && !PageBack.IsEnabled && !GoBack(),
                "Back must be disabled until a previous location exists.");
            var destinations = menuItems.Keys.Where(key => key != currentPage).ToArray();
            foreach (var key in destinations) menuItems[key].IsChecked = true;
            menuItems[destinations[^1]].IsChecked = true;
            BindingRequire(PageBack.IsVisible && PageBack.IsEnabled && backPages.Count == destinations.Length,
                "Page changes, including repeated selections, did not populate Back correctly.");
            BindingRequire(IsBackShortcut(Key.Left, ModifierKeys.Alt) && IsBackShortcut(Key.BrowserBack, ModifierKeys.None)
                && !IsBackShortcut(Key.Left, ModifierKeys.None) && !IsBackShortcut(Key.Z, ModifierKeys.Control),
                "Back must leave cursor movement and text undo alone.");
            GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            PageBack.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(!guideOpen && backPages.Count == destinations.Length,
                "Closing help with Back lost the previous page.");
            var mouse = new MouseButtonEventArgs(Mouse.PrimaryDevice, Environment.TickCount, MouseButton.XButton1)
                { RoutedEvent = Mouse.PreviewMouseDownEvent };
            RaiseEvent(mouse);
            BindingRequire(mouse.Handled && currentPage == destinations[^2], "The mouse Back button did not return one page.");
            foreach (var page in destinations.SkipLast(2).Reverse().Append("Updates"))
            {
                PageBack.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                BindingRequire(currentPage == page && pages[page].IsVisible && menuItems[page].IsChecked == true,
                    "Back lost its place in the navigation history.");
            }
            BindingRequire(backPages.Count == 0 && !PageBack.IsEnabled && ProfileName.Text == draft,
                "Back created a navigation loop or changed an open provider draft.");
        }
        finally
        {
            ready = connected;
            backPages.Clear();
            backPages.AddRange(saved);
            UpdateBackButton();
        }
    }

    private static void BindingRequire(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }
}
