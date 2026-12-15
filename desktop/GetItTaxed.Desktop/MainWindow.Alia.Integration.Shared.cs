using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Used by the headless control runner and both installed native probes.
    // Clicks traverse the displayed production buttons and private JSON-RPC.
    internal async Task<JsonObject> ExerciseAliaBindingsAsync(EngineClient client, JsonObject demonstration, string dataDirectory, bool provisioningOnly = false)
    {
        if (!IntelligenceProbe || !demonstration.Flag("demonstration") || RunIsBusy(demonstration))
            throw new InvalidOperationException("ALIA form checks need an explicit synthetic probe window.");
        var oldClient = engine; bool oldReady = ready; var oldRun = activeRun;
        engine = client; ready = true; SetAliaProbeRun((JsonObject)demonstration.DeepClone());
        var originalSettings = (JsonObject)(await client.RequestAsync("settings.get"))["settings"]!.DeepClone();
        var originalIntelligence = (JsonObject)(await client.RequestAsync("intelligence.status"))["config"]!.DeepClone();
        var evidence = new JsonObject { ["actual_button_clicks"] = true, ["real_private_engine"] = true,
            ["synthetic_only"] = true, ["model_inference_tested"] = false, ["persistent_startup_tested"] = false };
        foreach (var (method, mode) in new[] { ("demo.start", "deterministic"), ("models.acceptance.start", "agentic"),
                     ("audit.start", "deterministic"), ("audit.start", "hybrid"), ("audit.start", "agentic") })
        {
            var queued = new JsonObject { ["run_id"] = "queued-probe", ["status"] = "queued" };
            var input = method == "audit.start" ? new JsonObject { ["execution_mode"] = mode } : null;
            LearningRequire(SetQueuedAuditMode(queued, method, input) == mode
                && AuditModeLabel(queued) == AuditModes.Single(item => item.Id == mode).Label,
                "The pending audit showed a different execution mode.");
        }
        evidence["queued_mode_matches_sample_and_audit"] = true;
        Action<EngineEvent> observe = signal => PostAliaProbeEvent(signal);
        client.EventReceived += observe;
        try
        {
            var modes = await client.RequestAsync("audit.modes");
            LearningRequire(modes.Number("version") == 1 && modes["modes"].Entries().Select(mode => mode.Text("id")).ToHashSet().SetEquals(AuditModes.Select(mode => mode.Id)), "The three UI choices differ from the engine's versioned catalogue.");
            evidence["mode_catalog_matches_controls"] = true;
            var actual = await client.RequestAsync("intelligence.alia.runtime.status");
            var initialPolicy = actual["policy"]!.DeepClone();
            var fresh = (JsonObject)actual.DeepClone(); fresh["fresh_install"] = true; fresh["onboarding_required"] = true;
            ApplyAliaRuntime(fresh, true);
            LearningRequire(aliaChoices["persistent_runtime"].IsChecked is true && aliaChoices["login_startup"].IsChecked is true
                && aliaChoices["behavior_enabled"].IsChecked is true && aliaChoices["autonomous_provisioning"].IsChecked is false,
                "Fresh-install review did not show recommendations with downloads off.");
            LearningRequire(JsonNode.DeepEquals(initialPolicy, (await client.RequestAsync("intelligence.alia.runtime.status"))["policy"]), "Rendering recommendations silently granted runtime permission.");
            var upgrade = (JsonObject)actual.DeepClone(); upgrade["fresh_install"] = false; upgrade["onboarding_required"] = true;
            foreach (var (id, _) in AliaPrivacyChoices) if (upgrade["current_privacy_choices"]?[id] is not null) upgrade["current_privacy_choices"]![id] = false;
            ApplyAliaRuntime(upgrade, true);
            LearningRequire(new[] { "enabled", "auto_learn", "auto_promote", "behavior_enabled", "behavior_personalization", "background_learning" }
                .All(id => aliaChoices[id].IsChecked is false), "Upgrade rendering replaced an existing false privacy choice.");
            evidence["fresh_recommendations_require_acceptance"] = true; evidence["upgrade_opt_outs_preserved"] = true;
            ApplyAliaRuntime(actual, true);
            foreach (var box in aliaChoices.Values) box.IsChecked = false;
            aliaChoices["enabled"].IsChecked = true;
            await ClickAliaProbeAsync("Accept and save choices");
            var saved = await client.RequestAsync("intelligence.alia.runtime.status");
            LearningRequire(!saved.Flag("onboarding_required") && saved["current_privacy_choices"].Flag("enabled")
                && !saved["current_privacy_choices"].Flag("auto_learn") && !saved["current_privacy_choices"].Flag("behavior_enabled")
                && !saved["policy"].Flag("persistent_runtime") && !saved["policy"].Flag("autonomous_provisioning"), "The onboarding button did not persist its actual unchecked choices.");
            aliaChoices["auto_learn"].IsChecked = true; await PollAliaAsync(true);
            LearningRequire(aliaChoices["auto_learn"].IsChecked is true && !saved["current_privacy_choices"].Flag("auto_learn"), "Refreshing status erased the unsaved review choices.");
            await ClickAliaProbeAsync("Reload saved ALIA choices");
            evidence["onboarding_click_round_trip"] = true; evidence["unsaved_choices_preserved"] = true;
            await ClickAliaProbeAsync("Bootstrap and provenance");
            LearningRequire(aliaLastResult?["general_priors"].Entries().Any(prior => prior.Text("kind") == "synthetic_general_prior" && !prior.Flag("real_world_semantic_pretraining")) is true
                && aliaResultStatus.Text?.Contains("synthetic", StringComparison.OrdinalIgnoreCase) is true, "The bootstrap view did not qualify its measured synthetic provenance.");
            await ClickAliaProbeAsync("Suggest a next step");
            LearningRequire(aliaInlineStatus.Text?.Contains("General workflow", StringComparison.Ordinal) is true, "The inline advice did not distinguish an authored workflow prior from learned preferences.");
            evidence["bootstrap_provenance_rendered"] = true; evidence["inline_advice_without_learning_page"] = true;
            evidence["model_catalogue_controls"] = await ExerciseModelCatalogueBindingsAsync(client, originalSettings);
            if (provisioningOnly) { evidence["scope"] = "onboarding_and_model_provisioning_controls"; return evidence; }
            aliaCompany.Text = "Cedar"; aliaBranch.Text = "North"; await ClickAliaProbeAsync("Inspect retained model scope");
            string northScope = aliaLastResult.Text("scope");
            aliaBranch.Text = "South";
            LearningRequire(string.IsNullOrEmpty(aliaDetails.Text), "A scope edit retained stale knowledge in the view.");
            await ClickAliaProbeAsync("Inspect retained model scope");
            LearningRequire(northScope.Length == 64 && aliaLastResult.Text("scope") != northScope, "The desktop branch field did not reach actual isolated engine scopes.");
            evidence["branch_scope_and_stale_view_isolation"] = true;
            var noProviders = (JsonObject)originalSettings.DeepClone(); noProviders["profiles"] = new JsonArray(); noProviders["roles"] = new JsonObject();
            noProviders["model_discovery"] = new JsonObject { ["auto_refresh"] = false, ["auto_capabilities"] = false, ["refresh_minutes"] = 60 };
            noProviders["planning_page_selection"] = "manual";
            await client.RequestAsync("settings.save", new JsonObject { ["settings"] = noProviders }); LoadSettings(noProviders);
            // Selected sources must be outside the private application store,
            // just like ordinary user folders; permission tests use a sibling.
            string fixture = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(dataDirectory))!, Path.GetFileName(dataDirectory) + "-alia-mode-fixture");
            CreateAliaProbeFixture(fixture);
            // Earlier full-workspace checks can leave another page displayed.
            // Exercise the same attached radio group that a user can select.
            await NavigateBehaviorPageAsync("Audit");
            var runs = new JsonArray();
            foreach (string mode in new[] { "deterministic", "hybrid" })
            {
                SetAliaProbeInputs(Path.Combine(fixture, "master.xlsx"), Path.Combine(fixture, "source"), Path.Combine(fixture, mode), mode);
                if (mode == "deterministic") await PrepareAuditPreferenceProbeAsync(client);
                LearningRequire(auditModeRecommendation.Text?.Contains("ALIA suggests: " + AuditModes.Single(entry => entry.Id == "deterministic").Label, StringComparison.Ordinal) is true && SelectedAuditMode == mode,
                    "Mode advice did not explain current provider readiness or changed the explicit selection.");
                string before = activeRun.Text("run_id"); await ClickAliaProbeAsync("Start audit");
                LearningRequire(activeRun.Text("run_id") != before && aliaLastStartedMode == mode, "The audit start click did not send the selected mode. " + AliaProbeNotice);
                var run = await WaitAliaProbeRunAsync(client, activeRun.Text("run_id")); SetAliaProbeRun(run);
                var captured = await client.RequestAsync("audit.configuration", new JsonObject { ["run_id"] = run.Text("run_id") });
                LearningRequire(run.Text("status") == "verified" && run.Text("execution_mode") == mode && run.Number("execution_mode_contract") == 1
                    && captured["settings"].Text("execution_mode") == mode && captured["settings"].Number("execution_mode_contract") == 1,
                    "A local planless UI audit did not retain and verify its selected mode: " + mode + " / " + run.Text("status"));
                LearningRequire(captured["settings"]?["profiles"].Entries().Any() is false, "A provider was required for local deterministic or hybrid work.");
                VerifyAuditPreferenceProbe(mode, run, captured, evidence);
                await AssertAliaProbeHistoryAsync(run.Text("run_id"), mode);
                LearningRequire(aliaAuditProgress.Text?.Contains("Machine learning", StringComparison.Ordinal) is true,
                    "The actual local audit did not render its real machine-learning decision event.");
                if (mode == "deterministic")
                {
                    aliaCompany.Text = "Cedar"; aliaBranch.Text = "North";
                    await ClickAliaProbeAsync("Refresh source permissions and jobs");
                    await ClickAliaProbeAsync("Use current audit source");
                    LearningRequire(aliaSourceReview.Text?.Contains(Path.Combine(fixture, "source"), StringComparison.Ordinal) is true,
                        "Retained source authorization did not show the actual private folder for review.");
                    aliaSourceConsent.IsChecked = true;
                    await ClickAliaProbeAsync("Authorize reviewed source preparation");
                    var source = aliaSourceFolders.ItemsSource!.Cast<AliaSourceRow>().SingleOrDefault(row => row.Value.Text("state") == "authorized");
                    LearningRequire(source is not null, "The reviewed source authorization click failed: " + AliaProbeNotice);
                    aliaSourceFolders.SelectedItem = source;
                    await ClickAliaProbeAsync("Revoke selected source permission");
                    LearningRequire(aliaSourceFolders.ItemsSource!.Cast<AliaSourceRow>().Single(row => row.Id == source!.Id).Value.Text("state") == "revoked",
                        "The actual source permission revoke click did not persist.");
                    evidence["reviewed_source_authorize_revoke_round_trip"] = true;
                }
                runs.Add(new JsonObject { ["mode"] = mode, ["run_id"] = run.Text("run_id"), ["status"] = run.Text("status"), ["provider_profiles"] = 0 });
            }
            SetAliaProbeInputs(Path.Combine(fixture, "master.xlsx"), Path.Combine(fixture, "source"), Path.Combine(fixture, "agentic"), "agentic");
            LearningRequire(SelectedAuditMode == "agentic" && !ModeHasProviders(),
                "The displayed agentic controls did not retain the explicit no-provider fixture.");
            string previousRun = activeRun.Text("run_id"); await ClickAliaProbeAsync("Start audit");
            LearningRequire(activeRun.Text("run_id") == previousRun && AliaProbeNotice.Contains("needs saved", StringComparison.Ordinal), "Agentic audit controls did not explain required provider setup.");
            evidence["agentic_provider_requirement"] = true;
            await using (var unavailable = new UnavailableModelProbe())
            {
                var configured = (JsonObject)noProviders.DeepClone(); const string id = "alia-ui-unavailable";
                configured["profiles"] = new JsonArray(new JsonObject { ["id"] = id, ["label"] = "Synthetic transport failure", ["protocol"] = "openai_chat",
                    ["base_url"] = unavailable.Endpoint, ["model"] = "synthetic-unavailable", ["timeout_seconds"] = 5, ["max_output_tokens"] = 512,
                    ["token_limit_parameter"] = "max_tokens", ["extra_body"] = new JsonObject() });
                configured["roles"] = new JsonObject { ["planner"] = id, ["verifier"] = id, ["repair"] = id };
                configured["network_mode"] = "offline"; configured["allow_remote_ai"] = false;
                await VerifyScopedRoleAdviceAsync(client, configured);
                evidence["scoped_role_advice"] = true;
                await client.RequestAsync("settings.save", new JsonObject { ["settings"] = configured }); LoadSettings(configured);
                LearningRequire(auditModeRecommendation.Text?.Contains("ALIA suggests: " + AuditModes.Single(entry => entry.Id == "hybrid").Label, StringComparison.Ordinal) is true && SelectedAuditMode == "agentic",
                    "The provider-ready mode advice silently switched or ignored the selected agentic mode.");
                await ClickAliaProbeAsync("Start audit");
                LearningRequire(activeRun.Text("run_id") != previousRun && aliaLastStartedMode == "agentic", "The agentic start click did not reach the engine after provider setup.");
                var run = await WaitAliaProbeRunAsync(client, activeRun.Text("run_id")); SetAliaProbeRun(run);
                LearningRequire(run.Text("execution_mode") == "agentic" && run.Text("status") == "waiting" && unavailable.Calls > 0,
                    "The actual unavailable provider was not shown as a retained waiting agentic run.");
                var captured = await client.RequestAsync("audit.configuration", new JsonObject { ["run_id"] = run.Text("run_id") });
                var routing = AuditModelRouting.ForRetainedRun(captured, configured);
                LearningRequire(routing.Text("execution_mode") == "agentic" && routing.Number("execution_mode_contract") == 1, "Model reconfiguration discarded immutable mode fields.");
                await ChangeRunAsync("audit.resume", run.Text("run_id"));
                run = await WaitAliaProbeRunAsync(client, run.Text("run_id")); SetAliaProbeRun(run);
                LearningRequire(run.Text("execution_mode") == "agentic" && run.Text("status") == "waiting", "Resume switched the selected execution mode.");
                await AssertAliaProbeHistoryAsync(run.Text("run_id"), "agentic");
                runs.Add(new JsonObject { ["mode"] = "agentic", ["run_id"] = run.Text("run_id"), ["status"] = run.Text("status"), ["controlled_503_requests"] = unavailable.Calls });
            }
            evidence["mode_runs"] = runs; evidence["retained_mode_on_resume_and_model_routing"] = true; evidence["mode_in_history_and_status"] = true;
            evidence["configuration_based_mode_advice_without_switching"] = true; evidence["real_ml_progress_rendered"] = true;
            string selected = SelectedAuditMode; await ClickAliaProbeAsync("Suggest a next step");
            LearningRequire(SelectedAuditMode == selected, "Workflow guidance changed the user's selected mode.");
            await ClickAliaProbeAsync("Pause ALIA");
            LearningRequire(!(await client.RequestAsync("intelligence.alia.runtime.status"))["current_privacy_choices"].Flag("enabled"), "The quick pause click failed to revoke intelligence permission.");
            evidence["quick_pause_round_trip"] = true; evidence["suggestions_never_switch_modes"] = true;
            return evidence;
        }
        finally
        {
            client.EventReceived -= observe;
            if (RunIsBusy(activeRun))
            {
                string id = activeRun.Text("run_id"); await client.RequestAsync("audit.cancel", new JsonObject { ["run_id"] = id });
                SetAliaProbeRun(await WaitAliaProbeRunAsync(client, id));
            }
            await client.RequestAsync("intelligence.configure", new JsonObject { ["config"] = originalIntelligence });
            await client.RequestAsync("settings.save", new JsonObject { ["settings"] = originalSettings }); LoadSettings(originalSettings);
            engine = oldClient; ready = oldReady; SetAliaProbeRun(oldRun ?? new JsonObject());
        }
    }
    private async Task<JsonObject> ExerciseModelCatalogueBindingsAsync(EngineClient client, JsonObject settings)
    {
        var originalSources = (await client.RequestAsync("intelligence.provisioning.status"))["sources"]?.DeepClone() ?? new JsonArray();
        var offline = (JsonObject)settings.DeepClone(); offline["network_mode"] = "offline";
        try
        {
            await client.RequestAsync("settings.save", new JsonObject { ["settings"] = offline }); LoadSettings(offline);
            await RefreshMlProvisioningAsync();
            var source = new JsonObject { ["kind"] = "model_asset", ["id"] = "alia-synthetic-model-metadata",
                ["title"] = "Synthetic metadata only; never downloaded", ["platform"] = "any", ["algorithms"] = new JsonArray("sentence_transformer"),
                ["url"] = "https://example.invalid/synthetic-never-fetched.zip", ["sha256"] = new string('a', 64), ["bytes"] = 2048,
                ["extracted_bytes"] = 1024, ["file_count"] = 2, ["content_sha256"] = new string('b', 64),
                ["provenance"] = new JsonObject { ["source"] = "https://example.invalid/synthetic-model", ["licence"] = "Synthetic UI metadata" } };
            var catalogue = new JsonObject { ["schema"] = 1, ["kind"] = "get-it-taxed-optional-ml-catalogue",
                ["application_version"] = (await client.RequestAsync("hello")).Text("version"), ["packs"] = new JsonArray(source) };
            var choices = SelectMlCatalogueSources(catalogue, (JsonObject)mlProvisioningSnapshot["runtime"]!, catalogue.Text("application_version"));
            LearningRequire(choices.Count == 1 && choices[0].Text("kind") == "model_asset"
                && choices[0]?["provenance"].Text("licence") == "Synthetic UI metadata", "Catalogue import lost the portable model-data contract or declared provenance.");
            mlPackConsent.IsChecked = true;
            await RunMlProvisioningAsync("intelligence.provisioning.configure", new JsonObject { ["sources"] = choices });
            mlPackGroups.SelectedItem = mlPackGroups.ItemsSource!.Cast<MlPackGroup>().Single(group => group.Value["algorithms"].Entries().Any(item => item.Text("id") == "sentence_transformer"));
            ShowMlPackGroup();
            LearningRequire(mlPackSources.SelectedItem is MlPackSource selected && selected.Value.Text("kind") == "model_asset"
                && mlPackSourceDetails.Text?.Contains("Synthetic UI metadata", StringComparison.Ordinal) is true
                && (mlPackSourceDetails.Text ?? "").Contains(new string('a', 64), StringComparison.Ordinal), "The selected model did not display its exact archive hash and licence for review.");
            var before = (await client.RequestAsync("intelligence.provisioning.status"))["job"]?.DeepClone();
            mlPackConsent.IsChecked = false; ShowNotice("");
            await ClickAliaProbeAsync("Install selected library or model");
            LearningRequire(AliaProbeNotice.Contains("authorize", StringComparison.OrdinalIgnoreCase), "The model install click bypassed its explicit consent control.");
            LearningRequire(JsonNode.DeepEquals(before, (await client.RequestAsync("intelligence.provisioning.status"))["job"])
                && mlPackConsent.IsChecked is false && !mlProvisioningRunning,
                "The unchecked model-install click changed the provisioning job or its permission.");
            mlPackConsent.IsChecked = true; ShowNotice("");
            await ClickAliaProbeAsync("Install selected library or model");
            LearningRequire(AliaProbeNotice.Contains("Online mode", StringComparison.OrdinalIgnoreCase)
                && JsonNode.DeepEquals(before, (await client.RequestAsync("intelligence.provisioning.status"))["job"]),
                "The actual model-install RPC bypassed saved offline permission or started a download.");
            await PollAliaAsync(true);
            aliaChoices["autonomous_provisioning"].IsChecked = true;
            await ClickAliaProbeAsync("Accept and save choices");
            var authorized = await client.RequestAsync("intelligence.alia.runtime.status");
            LearningRequire(authorized["policy"].Flag("autonomous_provisioning")
                && authorized["policy"].Text("catalogue_sha256") == mlProvisioningSnapshot.Text("catalogue_sha256")
                && !authorized["policy"].Flag("persistent_runtime"), "The reviewed model catalogue did not acquire its exact explicit permission commitment.");
            aliaChoices["autonomous_provisioning"].IsChecked = false;
            await ClickAliaProbeAsync("Accept and save choices");
            return new JsonObject { ["portable_model_metadata_retained"] = true, ["source_hash_and_licence_rendered"] = true,
                ["actual_install_button_requires_consent"] = true, ["actual_install_rpc_obeys_offline_permission"] = true,
                ["unchecked_install_preserves_job_and_permission"] = true,
                ["explicit_catalogue_permission_round_trip"] = true, ["weights_downloaded"] = false, ["model_quality_tested"] = false };
        }
        finally
        {
            await client.RequestAsync("intelligence.alia.configure", new JsonObject { ["choices"] = new JsonObject { ["autonomous_provisioning"] = false } });
            await client.RequestAsync("intelligence.provisioning.configure", new JsonObject { ["sources"] = originalSources });
            await client.RequestAsync("settings.save", new JsonObject { ["settings"] = settings.DeepClone() }); LoadSettings(settings);
            await RefreshMlProvisioningAsync(); ApplyAliaRuntime(await client.RequestAsync("intelligence.alia.runtime.status"), true);
        }
    }
    private static async Task<JsonObject> WaitAliaProbeRunAsync(EngineClient client, string id)
    {
        var elapsed = Stopwatch.StartNew();
        while (true)
        {
            if (elapsed.Elapsed > TimeSpan.FromMinutes(2)) throw new TimeoutException("The synthetic UI audit exceeded its bounded acceptance deadline.");
            var run = await client.RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
            if (!RunIsBusy(run)) return run;
            await Task.Delay(150);
        }
    }
    private static void CreateAliaProbeFixture(string directory)
    {
        Directory.CreateDirectory(Path.Combine(directory, "source"));
        File.WriteAllText(Path.Combine(directory, "source", "current.json"), """
            [{"Company":"Cedar","Branch":"North","Date":"2026-04-15","Amount":"8.25"},{"Company":"Cedar","Branch":"North","Date":"2026-04-20","Amount":"1.75"}]
            """);
        WriteProbeWorkbook(Path.Combine(directory, "master.xlsx"),
            """<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><dimension ref="A1:C7"/><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Company: Cedar</t></is></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>Period: 2026-04-01 to 2026-04-30</t></is></c></row><row r="3"><c r="A3" t="inlineStr"><is><t>Branches: North</t></is></c></row><row r="5"><c r="A5" t="inlineStr"><is><t>Sum of Amount in C7</t></is></c></row></sheetData></worksheet>""");
    }
    private static void WriteProbeWorkbook(string destination, string worksheet)
    {
        using var archive = ZipFile.Open(destination, ZipArchiveMode.Create);
        var entries = new Dictionary<string, string>
        {
            ["[Content_Types].xml"] = """<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>""",
            ["_rels/.rels"] = """<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>""",
            ["xl/workbook.xml"] = """<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Current report" sheetId="1" r:id="rId1"/></sheets></workbook>""",
            ["xl/_rels/workbook.xml.rels"] = """<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>""",
            ["xl/worksheets/sheet1.xml"] = worksheet
        };
        foreach (var (path, xml) in entries) { using var writer = new StreamWriter(archive.CreateEntry(path).Open()); writer.Write(xml); }
    }
}
