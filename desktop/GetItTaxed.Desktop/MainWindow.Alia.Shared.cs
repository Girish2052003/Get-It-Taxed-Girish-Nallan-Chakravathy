using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

// Shared by WPF and Avalonia. The controls only propose actions; the private
// engine owns permission, scope, model admission and immutable execution mode.
public partial class MainWindow
{
    private static readonly (string Id, string Label, string Description)[] AuditModes =
    [
        ("deterministic", "GO Full Deterministic", "Local rules, exact calculations and shared machine learning. No AI agents or provider calls. Unclear requirements stay visible for review."),
        ("hybrid", "GO Partial Agentic AI Assisted", "Local rules first. Configured AI agents help with requirements that need them. Local work continues when AI is unavailable."),
        ("agentic", "GO Full Agentic AI Assisted", "AI agents investigate and plan, supported by shared machine learning, exact calculations and independent checks.")
    ];
    private static readonly (string Id, string Label)[] AliaPrivacyChoices =
    [
        ("enabled", "Enable local intelligence"),
        ("auto_learn", "Learn from admitted audit evidence and checked outcomes"),
        ("auto_promote", "Use models that pass independent evaluation and safety checks"),
        ("behavior_enabled", "Remember categories of my activity inside this app"),
        ("behavior_personalization", "Use permitted activity to personalize suggestions"),
        ("background_learning", "Learn while this workspace is idle"),
        ("proactive", "Prepare approved work and run bounded experiments while idle"),
        ("prepare_selected_sources", "Prepare source folders I select in new audits after this permission; each folder can be revoked"),
        ("persistent_runtime", "Keep approved intelligence work available after closing the window"),
        ("login_startup", "Start the approved intelligence runtime when I sign in"),
        ("autonomous_provisioning", "Allow suitable library and model-data downloads from my reviewed catalogue")
    ];
    private static readonly string[] AliaCapabilities = ["document_classification", "spreadsheet_structure", "semantic_similarity",
        "retrieval_ranking", "memory_ranking", "entity_resolution", "anomaly_detection", "pattern_discovery", "temporal_change",
        "online_prediction", "reliability", "personalization", "workload_prediction", "repair_ranking", "provider_ranking",
        "task_ordering", "workflow_prediction", "strategy_selection"];
    private bool aliaBusy, aliaReading, aliaLoaded, aliaDraftLoaded, aliaDirty, aliaApplying;
    private long aliaScopeRevision;
    private DateTime aliaLastRead = DateTime.MinValue;
    private JsonObject aliaRuntime = new();
    private JsonObject? aliaLastResult;
    private string aliaInputIdentity = "";
    private string? aliaLastStartedMode;
    private Task? aliaProbeAction;
    private JsonObject? aliaModeWorkflow;
    private bool aliaOperationsReading;
    private string aliaOperationsScope = "", aliaReviewedSourceRun = "";
    private sealed record AliaSourceRow(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => JsonFields.Label(Value.Text("state")) + " · " + Value.Text("display_path") + " · " + JsonFields.Label(Value.Text("last_state", "not prepared"));
    }
    private sealed record AliaOperationRow(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => JsonFields.Label(Value.Text("kind")) + " · " + JsonFields.Label(Value.Text("state"))
            + " · " + Value.NumberText("passes", "0") + " passes · " + Value.NumberText("failures", "0") + " failures";
    }
    private string SelectedAuditMode => auditModeButtons.FirstOrDefault(item => item.Value.IsChecked is true).Key ?? "deterministic";
    // The sample RPCs take no parameters. Show their fixed modes until the first status arrives.
    private static string SetQueuedAuditMode(JsonObject run, string method, JsonObject? input)
    {
        string mode = method switch
        {
            "demo.start" => "deterministic",
            "models.acceptance.start" => "agentic",
            "audit.start" => input.Text("execution_mode"),
            _ => throw new ArgumentOutOfRangeException(nameof(method))
        };
        run["execution_mode"] = mode;
        run["execution_mode_contract"] = 1;
        return mode;
    }
    private static string AuditModeLabel(JsonNode? run)
    {
        if (run is null || run.Text("run_id").Length == 0) return "No audit selected";
        string id = run.Text("execution_mode", "agentic");
        string label = AuditModes.FirstOrDefault(mode => mode.Id == id).Label ?? "Unknown retained mode";
        return label + (run["execution_mode_contract"] is null ? " · legacy run" : "");
    }
    private bool ModeHasProviders()
    {
        var profiles = settings["profiles"].Entries().Select(profile => profile.Text("id")).ToHashSet(StringComparer.Ordinal);
        var routes = AuditAdviceRoles;
        return new[] { "planner", "verifier", "repair" }.All(role => routes.Text(role).Length > 0 && profiles.Contains(routes.Text(role)));
    }
    private async Task ValidateAuditModeAsync(string mode, bool reviewedPlan)
    {
        if (!AuditModes.Any(item => item.Id == mode)) throw new UserInputException("Choose one of the three audit modes.");
        if (mode == "agentic" && !reviewedPlan && !ModeHasProviders())
        {
            var profile = await RequestAsync("workspace.settings", new() { ["mode"] = mode });
            var profiles = settings["profiles"].Entries().Select(item => item.Text("id")).ToHashSet(StringComparer.Ordinal);
            foreach (string role in new[] { "planner", "verifier", "repair" })
            {
                string route = profile["effective"].Text(role + "_profile", "(inherit)");
                if (route == "(inherit)") route = settings["roles"].Text(role);
                if (route.Length == 0 || !profiles.Contains(route))
                    throw new UserInputException("Full agentic execution needs saved planner, verifier and repair profiles. Configure them in Providers, or explicitly select deterministic or hybrid execution.");
            }
        }
    }
    private void AuditModeChanged()
    {
        string mode = SelectedAuditMode;
        auditModeHint.Text = mode switch
        {
            "deterministic" => "No provider setup is needed. This selection prohibits AI agents and generative provider calls for this audit.",
            "hybrid" => ModeHasProviders() ? "Your saved AI profiles may help with individual escalated requirements. The audit keeps its hybrid mode throughout."
                : "No provider is configured. You can start: supported local work continues, and requirements needing AI remain visible for review.",
            _ => ModeHasProviders() ? "Your saved planner, verifier and repair profiles will be used. The selected mode is retained on resume."
                : "Set up and save planner, verifier and repair profiles in Providers before a model-planned audit. An explicitly reviewed plan can run directly."
        };
        UpdateAuditModeAdvice();
        RefreshAliaAvailability();
    }
    private void UpdateAuditModeAdvice()
    {
        bool configured = ModeHasProviders();
        var profiles = settings["profiles"].Entries().ToDictionary(profile => profile.Text("id"), StringComparer.Ordinal);
        bool endpointsUsable = configured && new[] { "planner", "verifier", "repair" }.All(role =>
            Uri.TryCreate(profiles[AuditAdviceRoles.Text(role)].Text("base_url"), UriKind.Absolute, out var address)
            && (address.IsLoopback || settings.Text("network_mode") == "online" && settings.Flag("allow_remote_ai")));
        string suggested = endpointsUsable ? "hybrid" : "deterministic";
        string reason = endpointsUsable ? "Your saved model roles and network policy allow optional AI assistance. Local-first execution can escalate requirements while preserving completed local work."
            : configured ? "Your current network permission does not make every saved model role usable. Supported local work can still proceed without a provider."
            : "Saved planner, verifier and repair roles are not ready. Supported local work can proceed without provider setup.";
        string workflow = aliaModeWorkflow is null ? "Refresh guidance to include current ALIA workflow evidence."
            : aliaModeWorkflow.Flag("learned") ? "Evaluated workflow transitions suggest: " + string.Join(", ", aliaModeWorkflow["ranking"].Entries().Take(2).Select(item => JsonFields.Label(item.TextValue().Replace("navigate_", "")))) + "."
            : "Workflow guidance uses authored general priors; personal mode-performance evidence is not established.";
        auditModeRecommendation.Text = "ALIA suggests: " + AuditModes.Single(mode => mode.Id == suggested).Label + "\n" + reason + "\n" + workflow
            + " This advice does not establish template coverage or change your selection. Choose full agentic when you want the configured agents to lead investigation.";
    }
    private void AliaDraftChanged()
    {
        if (aliaApplying) return;
        aliaDirty = true;
        aliaChoiceStatus.Text = "Unsaved choices. Use Accept and save choices to grant the permissions shown here.";
        RefreshAliaAvailability();
    }
    private void AliaScopeChanged()
    {
        string identity = string.Join("\0", aliaCompany.Text ?? "", aliaBranch.Text ?? "", aliaQuery.Text ?? "");
        if (identity == aliaInputIdentity) return;
        aliaInputIdentity = identity;
        aliaScopeRevision++; aliaLastResult = null; aliaDetails.Text = "";
        aliaOperationsScope = ""; aliaReviewedSourceRun = ""; aliaSourceConsent.IsChecked = false;
        aliaSourceFolders.ItemsSource = Array.Empty<AliaSourceRow>(); aliaOperationJobs.ItemsSource = Array.Empty<AliaOperationRow>();
        aliaSourceReview.Text = "";
        aliaResultStatus.Text = "Scope changed. Refresh the selected view to read this company and branch.";
    }
    private JsonObject AliaScopeParameters() => new()
    {
        ["company"] = (aliaCompany.Text ?? "").Trim(), ["branch"] = (aliaBranch.Text ?? "").Trim(),
        ["execution_mode"] = SelectedAuditMode
    };
    private async Task PollAliaAsync(bool force = false)
    {
        if (!ready || closing || aliaReading || (!force && DateTime.UtcNow - aliaLastRead < TimeSpan.FromSeconds(15))) return;
        aliaReading = true; var connected = engine;
        try
        {
            var status = await RequestAsync("intelligence.alia.runtime.status");
            if (closing || !ReferenceEquals(connected, engine)) return;
            ApplyAliaRuntime(status);
            UpdateAuditModeAdvice();
            aliaLastRead = DateTime.UtcNow;
        }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        {
            if (ReferenceEquals(connected, engine)) aliaQuickStatus.Text = "ALIA status unavailable: " + exception.Message;
            aliaLastRead = DateTime.UtcNow;
        }
        finally { aliaReading = false; RefreshAliaAvailability(); }
    }
    private void ApplyAliaRuntime(JsonObject status, bool reloadChoices = false)
    {
        aliaRuntime = (JsonObject)status.DeepClone(); aliaLoaded = true;
        var policy = status["policy"];
        bool onboarding = status.Flag("onboarding_required");
        bool enabled = status["current_privacy_choices"].Flag("enabled");
        string state = status["runtime"].Text("state", "desktop_only");
        aliaQuickStatus.Text = $"ALIA · {(enabled ? "enabled" : "paused")} · {JsonFields.Label(state)}" + (onboarding ? " · review first-use choices" : "");
        aliaDisclosure.Text = status.Text("disclosure") + " Model downloads use only the exact reviewed catalogue, size budgets and declared provenance. Local folder import remains available offline.";
        aliaOnboarding.Header = onboarding ? "Set up optional ALIA intelligence — review and accept" : "ALIA privacy, startup and background choices";
        if (onboarding && !aliaDraftLoaded) aliaOnboarding.IsExpanded = true;
        aliaPolicyStatus.Text = onboarding ? "No first-use consent has been saved. Your audit can run with your current choices."
            : "Saved choices are active. Changing the audit mode never grants an ALIA permission.";
        if (!aliaDraftLoaded || reloadChoices)
        {
            aliaApplying = true;
            try
            {
                bool fresh = onboarding && status.Flag("fresh_install");
                foreach (var (id, _) in AliaPrivacyChoices)
                {
                    JsonNode? saved = status["current_privacy_choices"]?[id] ?? policy?[id];
                    JsonNode? recommendation = status["recommended_choices"]?[id];
                    bool value = fresh && recommendation is not null ? recommendation.GetValue<bool>() : saved?.GetValue<bool>() ?? false;
                    // Downloads are never preselected, even for a fresh installation.
                    if (fresh && id == "autonomous_provisioning") value = false;
                    aliaChoices[id].IsChecked = value;
                }
                aliaCatalogue.Text = "Reviewed catalogue SHA-256: " + status["catalogue"].Text("sha256", "none")
                    + " · " + status["catalogue"].NumberText("sources", "0") + " authorized sources. Import and review a catalogue in optional learning libraries first.";
                aliaDraftLoaded = true; aliaDirty = false;
                aliaChoiceStatus.Text = fresh ? "Recommended local choices are selected for review. Nothing is authorized until you accept."
                    : "Existing privacy choices are preserved, including choices that are off.";
            }
            finally { aliaApplying = false; }
        }
        else if (aliaDirty) aliaChoiceStatus.Text = "You have unsaved choices. Status refresh kept your edits.";
        RefreshAliaAvailability();
    }
    private async Task SaveAliaChoicesAsync()
    {
        if (!aliaLoaded || aliaBusy) throw new UserInputException("Wait for the current intelligence operation and load its current choices first.");
        if (!AliaIdle) throw new UserInputException("Finish the active audit before changing startup or background permissions. Pause intelligence remains available during an audit.");
        var choices = new JsonObject();
        foreach (var (id, control) in aliaChoices) choices[id] = control.IsChecked is true;
        if (choices.Flag("login_startup") && !choices.Flag("persistent_runtime"))
            throw new UserInputException("Login startup needs permission for persistent intelligence. Select both or turn login startup off.");
        var parameters = new JsonObject { ["consent"] = true, ["choices"] = choices };
        if (choices.Flag("autonomous_provisioning"))
        {
            string hash = aliaRuntime["catalogue"].Text("sha256");
            if (hash.Length != 64 || aliaRuntime["catalogue"].Number("sources") < 1)
                throw new UserInputException("Import and review a trusted library and model-data catalogue before authorizing automatic downloads.");
            parameters["catalogue_sha256"] = hash;
        }
        aliaBusy = true; RefreshAliaAvailability(); var connected = engine;
        try
        {
            await RequestAsync(aliaRuntime.Flag("onboarding_required") ? "intelligence.alia.onboard" : "intelligence.alia.configure", parameters, TimeSpan.FromMinutes(2));
            var latest = await RequestAsync("intelligence.alia.runtime.status");
            if (closing || !ReferenceEquals(engine, connected)) return;
            ApplyAliaRuntime(latest, reloadChoices: true);
            aliaChoiceStatus.Text = "Your explicit choices were saved. " + (latest["current_privacy_choices"].Flag("enabled") ? "Local intelligence is enabled." : "Local intelligence is paused.");
            behaviorLoaded = false; behaviorRevision++; behaviorPending.Clear(); behaviorScope = "";
            await PollBehaviorAsync();
        }
        finally { aliaBusy = false; RefreshAliaAvailability(); }
    }
    private async Task PauseAliaAsync()
    {
        var connected = engine;
        await RequestAsync("intelligence.alia.configure", new JsonObject
        { ["consent"] = false, ["choices"] = new JsonObject { ["enabled"] = false } });
        var status = await RequestAsync("intelligence.alia.runtime.status");
        if (closing || !ReferenceEquals(engine, connected)) return;
        ApplyAliaRuntime(status, reloadChoices: !aliaDirty);
        aliaChoices["enabled"].IsChecked = false;
        aliaQuickStatus.Text += " · audit calculations continue";
    }
    private async Task ReadAliaInlineAsync()
    {
        string page = behaviorPage; long revision = behaviorRevision; var connected = engine;
        string[] allowed = BehaviorAvailablePages().Select(name => "navigate_" + BehaviorPages[name]).Where(action => action != "navigate_" + page).ToArray();
        var result = await RequestAsync("intelligence.alia.recommendations", new JsonObject
        {
            ["company"] = "", ["page"] = page, ["execution_mode"] = SelectedAuditMode,
            ["actions"] = new JsonArray(allowed.Select(action => (JsonNode)JsonValue.Create(action)!).ToArray())
        });
        if (closing || !ReferenceEquals(engine, connected) || revision != behaviorRevision || page != behaviorPage) return;
        var ranked = result.Text("status") is "disabled" or "cancelled" ? [] : result["ranking"].Entries().Select(item => item.TextValue()).Where(allowed.Contains).Distinct().Take(3).ToArray();
        RenderAliaInlineSuggestions(ranked);
        aliaModeWorkflow = (JsonObject)result.DeepClone(); UpdateAuditModeAdvice();
        aliaInlineStatus.Text = ranked.Length == 0 ? "Workflow suggestions are paused or unavailable. Your audit controls remain available."
            : result.Flag("learned") ? "Suggested next pages from evaluated workflow transitions. Click to navigate; the audit mode stays unchanged."
            : "General workflow suggestions; personal evidence is not established yet. Click to navigate; the audit mode stays unchanged.";
    }
    private async Task ChangeAliaRuntimeAsync(string action)
    {
        if (!AliaIdle || aliaBusy) throw new UserInputException("Wait for the audit or current background operation to finish first.");
        aliaBusy = true; RefreshAliaAvailability();
        try
        {
            await RequestAsync("intelligence.alia.runtime." + action);
            ApplyAliaRuntime(await RequestAsync("intelligence.alia.runtime.status"), reloadChoices: true);
        }
        finally { aliaBusy = false; RefreshAliaAvailability(); }
    }
    private async Task ReadAliaViewAsync(string suffix)
    {
        if (aliaBusy) throw new UserInputException("Wait for the current ALIA operation.");
        // TextChanged can be queued by a native framework. Capture current
        // inputs before the RPC so that a delayed notification for those same
        // values does not discard its own response.
        AliaScopeChanged();
        bool experiment = suffix is "optimize" or "transfer";
        if (experiment && !AliaIdle) throw new UserInputException("Experiments run only when the audit workspace is idle.");
        var parameters = AliaScopeParameters();
        string query = (aliaQuery.Text ?? "").Trim(); if (query.Length > 0) parameters["query"] = query;
        if (suffix == "recommendations")
        {
            parameters["page"] = behaviorPage;
            parameters["actions"] = new JsonArray(BehaviorPages.Values.Distinct().Select(page => (JsonNode)JsonValue.Create("navigate_" + page)!).ToArray());
        }
        if (experiment)
        {
            parameters["capability"] = aliaCapability.SelectedItem?.ToString() ?? "document_classification";
            parameters["method"] = aliaSearchMethod.SelectedItem?.ToString() ?? "successive_halving";
            parameters["trial_limit"] = 6;
        }
        long revision = aliaScopeRevision; var connected = engine;
        aliaBusy = true; aliaResultStatus.Text = experiment ? "Running a bounded evaluated search. Promotion requires unused independent evidence and all safety checks." : "Reading current scoped evidence…";
        RefreshAliaAvailability();
        try
        {
            var result = await RequestAsync("intelligence.alia." + suffix, parameters, TimeSpan.FromMinutes(5));
            if (closing || !ReferenceEquals(connected, engine) || revision != aliaScopeRevision) return;
            aliaLastResult = result;
            aliaDetails.Text = result.ToJsonString(JsonFields.Indented);
            aliaResultStatus.Text = JsonFields.Label(suffix.Replace('_', ' ')) + " · " + JsonFields.Label(result.Text("status", "available"))
                + (result.Text("reason").Length > 0 ? " · " + result.Text("reason") : "")
                + (result.Text("summary").Length > 0 ? "\n" + result.Text("summary") : "");
            if (suffix is "status" or "bootstrap") aliaResultStatus.Text += "\nThe bundled structural prior was evaluated on synthetic layouts. This is not a real-world pretrained audit model. Optional encoders need their own declared source, licence and local evaluation.";
            if (suffix == "knowledge") aliaResultStatus.Text += $"\n{result["nodes"].Entries().Count()} matching nodes; {result["edges"].Entries().Count()} evidence relationships. Open details for provenance.";
            if (suffix == "active_learning") aliaResultStatus.Text += "\n" + string.Join("\n", result["questions"].Entries().Select(row => row.Text("sheet") + " row " + row.NumberText("row") + ": " + row.Text("question")));
            if (suffix is "resources" or "cache" or "source_plan") aliaResultStatus.Text += "\nReview the measured plan and eligibility in the details. This inspection does not apply the proposed changes.";
            if (suffix == "recommendations") aliaResultStatus.Text += "\nBasis: " + JsonFields.Label(result.Text("basis")) + ". Suggested navigation: " + string.Join(", ", result["ranking"].Entries().Take(5).Select(item => JsonFields.Label(item.TextValue().Replace("navigate_", "")))) + ". Your selected audit mode stays unchanged.";
        }
        finally { aliaBusy = false; RefreshAliaAvailability(); }
    }
    private static string AliaProgressMessage(EngineEvent signal)
    {
        if (signal.Data["escalation"] is JsonNode escalation)
            return "Hybrid requirement escalation · " + JsonFields.Label(escalation.Text("phase")) + " · "
                + string.Join(", ", escalation["requirement_ids"].Entries().Take(5).Select(id => id.TextValue())) + " · "
                + signal.Data.Text("message", escalation.Text("reason"));
        if (signal.Name.StartsWith("intelligence.", StringComparison.Ordinal))
            return "Machine learning · " + JsonFields.Label(signal.Data.Text("capability", signal.Name[13..])) + " · " + signal.Data.Text("summary", signal.Data.Text("reason", signal.Data.Text("status", "observed")))
                + (signal.Data["algorithms"].Entries().Any() ? "\nAlgorithms used: " + string.Join(", ", signal.Data["algorithms"].Entries().Select(item => item.TextValue())) : "");
        return "";
    }
    private JsonObject AliaOperationParameters()
    {
        var value = new JsonObject { ["company"] = (aliaCompany.Text ?? "").Trim(), ["branch"] = (aliaBranch.Text ?? "").Trim() };
        if (aliaOperationsScope.Length > 0) value["expected_scope"] = aliaOperationsScope;
        return value;
    }
    private async Task RefreshAliaOperationsAsync()
    {
        if (aliaOperationsReading) return;
        AliaScopeChanged(); long revision = aliaScopeRevision; var connected = engine;
        aliaOperationsReading = true; RefreshAliaAvailability();
        try
        {
            var parameters = AliaOperationParameters();
            var sourcesTask = RequestAsync("intelligence.alia.source.status", (JsonObject)parameters.DeepClone());
            var jobsTask = RequestAsync("intelligence.alia.operations.status", (JsonObject)parameters.DeepClone());
            await Task.WhenAll(sourcesTask, jobsTask);
            if (closing || !ReferenceEquals(connected, engine) || revision != aliaScopeRevision) return;
            var sources = await sourcesTask; var jobs = await jobsTask;
            aliaOperationsScope = sources.Text("scope", jobs.Text("scope"));
            aliaSourceFolders.ItemsSource = sources["sources"].Entries().OfType<JsonObject>().Select(row => new AliaSourceRow(row)).ToArray();
            aliaOperationJobs.ItemsSource = jobs["jobs"].Entries().OfType<JsonObject>().Select(row => new AliaOperationRow(row)).ToArray();
            aliaOperationsStatus.Text = $"{sources["sources"].Entries().Count()} retained source permissions · {jobs["jobs"].Entries().Count()} preparation jobs. Select a row to inspect its current state.";
            aliaOperationsDetails.Text = jobs.ToJsonString(JsonFields.Indented);
        }
        finally { aliaOperationsReading = false; RefreshAliaAvailability(); }
    }
    private async Task ReviewAliaSourceAsync(bool currentAudit = false)
    {
        if (currentAudit) aliaSourceRun.Text = activeRun.Text("run_id");
        string id = (aliaSourceRun.Text ?? "").Trim(); if (id.Length == 0) throw new UserInputException("Select a retained audit in History or enter its run ID first.");
        aliaReviewedSourceRun = ""; aliaSourceConsent.IsChecked = false;
        long revision = aliaScopeRevision; var connected = engine;
        var run = await RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
        if (closing || !ReferenceEquals(connected, engine) || revision != aliaScopeRevision || id != (aliaSourceRun.Text ?? "").Trim()) return;
        aliaSourceReview.Text = "Retained source folder: " + run.Text("source_path") + "\nRun: " + id
            + "\nAuthorization applies only to the company and branch entered above. It permits bounded local indexing while idle; it does not change retained audit evidence.";
        aliaReviewedSourceRun = id; RefreshAliaAvailability();
    }
    private void AliaSourceRunChanged()
    {
        if (aliaReviewedSourceRun == (aliaSourceRun.Text ?? "").Trim()) return;
        aliaReviewedSourceRun = ""; aliaSourceConsent.IsChecked = false; aliaSourceReview.Text = "Review the retained folder before authorizing preparation.";
        RefreshAliaAvailability();
    }
    private async Task AuthorizeAliaSourceAsync()
    {
        if (!AliaIdle || aliaBusy || aliaSourceConsent.IsChecked is not true || aliaReviewedSourceRun.Length == 0
            || aliaReviewedSourceRun != (aliaSourceRun.Text ?? "").Trim())
            throw new UserInputException("While the workspace is idle, review the retained folder and explicitly confirm its preparation permission.");
        var parameters = AliaOperationParameters(); parameters["run_id"] = aliaReviewedSourceRun; parameters["consent"] = true;
        aliaBusy = true; RefreshAliaAvailability();
        try { await RequestAsync("intelligence.alia.source.authorize", parameters); aliaSourceConsent.IsChecked = false; await RefreshAliaOperationsAsync(); }
        finally { aliaBusy = false; RefreshAliaAvailability(); }
    }
    private async Task RevokeAliaSourceAsync()
    {
        if (aliaSourceFolders.SelectedItem is not AliaSourceRow source) throw new UserInputException("Select the retained source folder to revoke.");
        var parameters = AliaOperationParameters(); parameters["source_id"] = source.Id;
        await RequestAsync("intelligence.alia.source.revoke", parameters); await RefreshAliaOperationsAsync();
    }
    private async Task CancelAliaOperationAsync()
    {
        if (aliaOperationJobs.SelectedItem is not AliaOperationRow job) throw new UserInputException("Select the preparation job to cancel.");
        var parameters = AliaOperationParameters(); parameters["job_id"] = job.Id;
        await RequestAsync("intelligence.alia.operations.cancel", parameters); await RefreshAliaOperationsAsync();
    }
}
