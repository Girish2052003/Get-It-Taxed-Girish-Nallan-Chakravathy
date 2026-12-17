using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

// App activity stays inside this private engine connection. This collector only
// accepts built-in action identifiers; it never receives form values or keys.
public partial class MainWindow
{
    private static readonly IReadOnlyDictionary<string, string> BehaviorPages = new Dictionary<string, string>
    {
        ["Workspace"] = "workspace", ["Audit"] = "audit", ["History"] = "history", ["Providers"] = "providers",
        ["Local models"] = "local_models", ["Runtime"] = "runtime", ["Audit memory"] = "audit_memory",
        ["Learning"] = "learning", ["Updates"] = "updates", ["Diagnostics"] = "diagnostics"
    };
    private static readonly IReadOnlyDictionary<string, string> BehaviorMethods = new Dictionary<string, string>
    {
        ["workspace.run"] = "workspace_run", ["workspace.save"] = "workspace_save", ["workspace.reset"] = "workspace_reset",
        ["audit.start"] = "audit_start", ["audit.resume"] = "audit_resume", ["audit.cancel"] = "audit_cancel",
        ["demo.start"] = "demo_start", ["models.acceptance.start"] = "models_acceptance_start",
        ["settings.save"] = "settings_save", ["models.test"] = "models_test",
        ["models.catalog"] = "models_catalog", ["models.capabilities"] = "models_capabilities",
        ["models.local.use"] = "models_local_use", ["models.local.pull"] = "models_local_pull",
        ["models.local.import"] = "models_local_import", ["models.local.start"] = "models_local_start",
        ["models.local.stop"] = "models_local_stop", ["models.local.delete"] = "models_local_delete",
        ["models.local.runtime.install"] = "models_local_runtime_install",
        ["models.local.runtime.import"] = "models_local_runtime_import",
        ["models.local.runtime.download"] = "models_local_runtime_download",
        ["memory.import_history"] = "memory_import_history", ["memory.approve"] = "memory_approve",
        ["memory.invalidate"] = "memory_revoke", ["memory.delete"] = "memory_forget",
        ["memory.export"] = "memory_export", ["memory.import"] = "memory_import",
        ["diagnostics.export"] = "diagnostics_export", ["updates.check"] = "updates_check",
        ["updates.download"] = "updates_download", ["updates.install"] = "updates_install",
        ["updates.rollback"] = "updates_rollback", ["acceptance.compare"] = "acceptance_compare",
        ["corrections.submit"] = "correction_submit", ["corrections.investigate"] = "correction_investigate",
        ["corrections.approve"] = "correction_approve", ["corrections.reject"] = "correction_reject",
        ["intelligence.runtime.import"] = "library_import"
    };
    private readonly Queue<JsonObject> behaviorPending = new();
    private readonly SemaphoreSlim behaviorFlushGate = new(1, 1);
    private readonly string behaviorSession = Guid.NewGuid().ToString("N");
    private string behaviorPage = "workspace", behaviorPreviousPage = "workspace", behaviorScope = "";
    private long behaviorEnteredAt = Environment.TickCount64, behaviorLastInput = Environment.TickCount64;
    private long behaviorRevision;
    private bool behaviorLoaded, behaviorEnabled, behaviorPersonalization, behaviorReading, behaviorDirty, behaviorApplying;
    private bool behaviorNeedsSuggestions;
    private DateTime behaviorLastConfiguration = DateTime.MinValue, behaviorLastHeartbeat = DateTime.MinValue;
    private JsonObject behaviorSuggestion = new();
    private string[] behaviorVisibleActions = [];
    private Func<Task>? beforeBehaviorApplyProbeSnapshot;
    private sealed record BehaviorTrainingJob(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => JsonFields.Label(Value.Text("state")) + " · "
            + JsonFields.Label(Value.Text("capability")) + " · " + Value.Text("reason", Value.Text("summary"));
    }

    private void NoteApplicationInput() => behaviorLastInput = Environment.TickCount64;

    private void ObserveBehaviorAuditOutcome(EngineEvent signal)
    {
        if (signal.RunId is null || signal.RunId != activeRun.Text("run_id")) return;
        string? outcome = signal.Name switch
        {
            "run.completed" => signal.Data.Text("status") == "verified" ? "success" : "failure",
            "run.failed" => "failure",
            "run.cancelled" => "cancelled",
            _ => null
        };
        // Workflow completion is separate from the start request succeeding.
        // Only a fixed status category enters behavioral learning, never the
        // report, financial results, run identifier or failure explanation.
        if (outcome is not null) QueueBehavior("outcome", "active_audit", "audit_start", outcome);
    }

    private async Task<JsonObject> ObserveBehaviorRequestAsync(EngineClient connected, string method,
        JsonObject? parameters, TimeSpan? timeout)
    {
        long started = Environment.TickCount64;
        string page = behaviorPage, scope = behaviorScope;
        try
        {
            var result = await connected.RequestAsync(method, parameters, timeout);
            if (ReferenceEquals(engine, connected) && scope == behaviorScope && BehaviorMethods.TryGetValue(method, out string? action))
            {
                QueueBehavior("outcome", page, action, "success", Environment.TickCount64 - started);
                if (method == "settings.save" && parameters?["settings"] is JsonObject choices)
                    foreach (string field in new[] { "network_mode", "worker_selection", "planning_page_selection" })
                        if (choices[field] is JsonValue choice && choice.TryGetValue<string>(out string? value))
                            QueueBehavior("setting", page, "settings_save", setting: field, settingValue: value);
                if (method == "models.local.use" && parameters?["model"] is JsonValue selected
                    && selected.TryGetValue<string>(out string? model) && !string.IsNullOrEmpty(model))
                    QueueBehavior("action", "local_models", "models_local_use", "selected",
                        targetToken: BehaviorModelToken(model), candidateTokens: BehaviorInstalledModels().Prepend(model)
                            .Distinct(StringComparer.Ordinal).Take(32).Select(BehaviorModelToken).ToArray());
            }
            return result;
        }
        catch
        {
            if (ReferenceEquals(engine, connected) && scope == behaviorScope && BehaviorMethods.TryGetValue(method, out string? action))
                QueueBehavior("outcome", page, action, "failure", Environment.TickCount64 - started);
            throw;
        }
    }

    private void QueueBehavior(string kind, string page, string? action = null, string? outcome = null,
        long? duration = null, string? previous = null, string? decision = null,
        string? setting = null, string? settingValue = null, string? targetToken = null, string[]? candidateTokens = null)
    {
        if (!behaviorLoaded || !behaviorEnabled || behaviorScope.Length == 0 || !ready || closing) return;
        var entry = new JsonObject
        {
            ["version"] = 1, ["event_id"] = Guid.NewGuid().ToString("N"), ["session_id"] = behaviorSession,
            ["kind"] = kind, ["page"] = page
        };
        if (action is not null) entry["action_id"] = action;
        if (outcome is not null) entry["outcome"] = outcome;
        if (duration is not null) entry["duration_ms"] = Math.Clamp(duration.Value, 0, 86400000);
        if (previous is not null) entry["previous_page"] = previous;
        if (!string.IsNullOrEmpty(decision)) entry["decision_id"] = decision;
        if (setting is not null && settingValue is not null)
        {
            entry["setting"] = setting;
            entry["setting_value"] = settingValue;
        }
        if (targetToken is not null) entry["target_token"] = targetToken;
        if (candidateTokens is not null) entry["candidate_tokens"] = new JsonArray(candidateTokens.Select(value => (JsonNode)JsonValue.Create(value)!).ToArray());
        // This is a bounded transient queue. The private engine persists each
        // accepted event under its id, so retrying an acknowledgement is safe.
        if (behaviorPending.Count >= 256) behaviorPending.Dequeue();
        behaviorPending.Enqueue(entry);
    }

    private void BehaviorNavigated(string name)
    {
        if (!BehaviorPages.TryGetValue(name, out string? page)) return;
        RenderAliaInlineSuggestions([]); aliaInlineStatus.Text = "";
        NoteApplicationInput();
        if (page != behaviorPage)
        {
            QueueBehavior("duration", behaviorPage, duration: Environment.TickCount64 - behaviorEnteredAt);
            string prior = behaviorPage;
            behaviorPreviousPage = prior; behaviorPage = page; behaviorEnteredAt = Environment.TickCount64;
            QueueBehavior("navigation", page, "navigate_" + page, previous: prior);
        }
        behaviorRevision++; behaviorSuggestion = new(); behaviorVisibleActions = [];
        RenderBehaviorSuggestions([]);
        behaviorNeedsSuggestions = true;
    }

    private void ApplyBehaviorConfiguration(JsonObject status, bool reloadControls = false)
    {
        var config = status["config"] as JsonObject;
        if (config is null) return;
        string nextScope = status["scope"].Text("key");
        if (nextScope != behaviorScope)
        {
            behaviorPending.Clear(); behaviorRevision++; behaviorSuggestion = new(); behaviorVisibleActions = [];
            RenderBehaviorSuggestions([]); behaviorScope = nextScope;
            clearLiveReview?.Invoke();
            clearHistoryReview?.Invoke();
            ResetComparisonSelection();
            correctionRevision++; correctionEntries = []; correctionReviews.ItemsSource = Array.Empty<CorrectionEntry>();
            correctionDetails.Text = ""; correctionLoadedRun = "";
        }
        bool wasEnabled = behaviorEnabled;
        bool wasPersonalized = behaviorPersonalization;
        behaviorEnabled = config.Flag("enabled") && config.Flag("behavior_enabled");
        behaviorPersonalization = config.Flag("behavior_personalization");
        if (wasEnabled != behaviorEnabled || wasPersonalized != behaviorPersonalization) behaviorRevision++;
        if (!behaviorEnabled)
        {
            behaviorPending.Clear(); behaviorSuggestion = new(); behaviorVisibleActions = [];
            RenderBehaviorSuggestions([]);
        }
        if (!behaviorLoaded || reloadControls || !behaviorDirty)
        {
            behaviorApplying = true;
            try
            {
                behaviorConsent.IsChecked = config.Flag("behavior_enabled");
                behaviorBackground.IsChecked = config.Flag("background_learning");
                behaviorDirty = false;
            }
            finally { behaviorApplying = false; }
        }
        behaviorLoaded = true; behaviorLastConfiguration = DateTime.UtcNow;
        if (status["background"] is JsonObject background) RenderBackgroundLearning(background);
        behaviorStatus.Text = behaviorEnabled
            ? "Local activity learning is on. Page choices and action outcomes stay in this user workspace."
            : "Local activity learning is off. You can allow it here; verified audit learning has its own setting.";
        if (behaviorEnabled && !wasEnabled)
            QueueBehavior("navigation", behaviorPage, "navigate_" + behaviorPage, previous: behaviorPreviousPage);
        behaviorNeedsSuggestions = behaviorEnabled && behaviorPersonalization;
        RefreshBehaviorAvailability();
    }

    private async Task RefreshBehaviorConfigurationAsync(bool reloadControls = false)
    {
        var connected = engine;
        if (!ready || closing || connected is null) return;
        long revision = behaviorRevision;
        var status = await connected.RequestAsync("intelligence.status", new JsonObject { ["company"] = "" });
        if (!ReferenceEquals(engine, connected) || closing || revision != behaviorRevision) return;
        ApplyBehaviorConfiguration(status, reloadControls);
    }

    private async Task SaveBehaviorPreferencesAsync()
    {
        if (!ready || closing || behaviorSaving) return;
        behaviorSaving = true; RefreshBehaviorAvailability();
        try
        {
            try { await FlushBehaviorAsync(); }
            catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
            { behaviorPending.Clear(); }
            var connected = engine!;
            await connected.RequestAsync("intelligence.configure", new JsonObject { ["config"] = new JsonObject
            {
                ["behavior_enabled"] = behaviorConsent.IsChecked is true,
                ["background_learning"] = behaviorBackground.IsChecked is true
            }});
            behaviorRevision++; behaviorPending.Clear();
            await RefreshBehaviorConfigurationAsync(reloadControls: true);
            // A separately open Learning draft must reload before replacing the
            // full config, rather than silently reverting this privacy choice.
            intelligenceLoaded = false;
            ShowNotice("Local activity and background learning choices saved.");
            await ReadBehaviorSuggestionsAsync();
        }
        finally { behaviorSaving = false; RefreshBehaviorAvailability(); }
    }
    private bool behaviorSaving;

    private async Task ForgetBehaviorAsync()
    {
        if (!ready || closing || !await ConfirmForgetBehaviorAsync()) return;
        behaviorSaving = true; behaviorRevision++; behaviorPending.Clear(); RefreshBehaviorAvailability();
        try
        {
            await engine!.RequestAsync("intelligence.behavior.forget", new JsonObject { ["company"] = "", ["expected_scope"] = behaviorScope });
            behaviorSuggestion = new(); behaviorVisibleActions = []; RenderBehaviorSuggestions([]);
            await RefreshBehaviorConfigurationAsync(reloadControls: true);
            ShowNotice("Activity learning for this user workspace was forgotten. Audit evidence stays available.");
        }
        finally { behaviorSaving = false; RefreshBehaviorAvailability(); }
    }

    private void RenderBackgroundLearning(JsonObject background)
    {
        string prior = (behaviorJobs.SelectedItem as BehaviorTrainingJob)?.Id ?? "";
        var jobs = background["jobs"].Entries().OfType<JsonObject>().Select(value => new BehaviorTrainingJob((JsonObject)value.DeepClone())).ToArray();
        behaviorJobs.ItemsSource = jobs;
        behaviorJobs.SelectedItem = jobs.FirstOrDefault(job => job.Id == prior) ?? jobs.FirstOrDefault();
        behaviorJobStatus.Text = background.Text("summary") + "\n" + JsonFields.Label(background["last"].Text("state"))
            + " · " + JsonFields.Label(background["last"].Text("reason"));
        RefreshBehaviorAvailability();
    }

    private async Task RefreshBackgroundLearningAsync()
    {
        var connected = engine; string scope = behaviorScope;
        var result = await RequestAsync("intelligence.background.status", new JsonObject { ["company"] = "" });
        if (!ReferenceEquals(engine, connected) || scope != behaviorScope || closing) return;
        RenderBackgroundLearning(result);
    }

    private async Task CancelBackgroundLearningAsync()
    {
        if (behaviorJobs.SelectedItem is not BehaviorTrainingJob job) return;
        await RequestAsync("intelligence.background.cancel", new JsonObject { ["company"] = "", ["job_id"] = job.Id });
        await RefreshBackgroundLearningAsync();
    }

    private async Task FlushBehaviorAsync(bool shutdown = false)
    {
        if (engine is not { } connected || (!ready && !shutdown)) return;
        if (!await behaviorFlushGate.WaitAsync(0)) return;
        try
        {
            string scope = behaviorScope;
            int count = Math.Min(behaviorPending.Count, shutdown ? 256 : 64);
            var deadline = Stopwatch.StartNew();
            for (int index = 0; index < count && behaviorPending.Count > 0; index += 64)
            {
                if (!ReferenceEquals(engine, connected) || scope != behaviorScope || deadline.Elapsed > TimeSpan.FromSeconds(3)) break;
                JsonObject[] batch = behaviorPending.Take(Math.Min(64, count - index)).ToArray();
                JsonObject result;
                try
                {
                    result = await connected.RequestAsync("intelligence.behavior.record_batch", new JsonObject
                    { ["company"] = "", ["expected_scope"] = scope, ["events"] = new JsonArray(batch.Select(entry => entry.DeepClone()).ToArray()) }, TimeSpan.FromSeconds(3));
                }
                catch (EngineException exception) when (exception.Code is "ValueError" or "KeyError")
                {
                    // A pruned suggestion or changed namespace is not retryable
                    // under the old identity. Drop that rejected local batch;
                    // never reinterpret it in another user's workspace.
                    if (scope == behaviorScope)
                        foreach (var entry in batch)
                            if (behaviorPending.Count > 0 && ReferenceEquals(behaviorPending.Peek(), entry)) behaviorPending.Dequeue();
                    behaviorLastConfiguration = DateTime.MinValue;
                    behaviorStatus.Text = "Some optional activity could not be retained. The next check will reload the workspace; normal actions remain available.";
                    break;
                }
                if (scope != behaviorScope) break;
                foreach (var entry in batch)
                    if (behaviorPending.Count > 0 && ReferenceEquals(behaviorPending.Peek(), entry)) behaviorPending.Dequeue();
                if (result.Text("status") == "disabled") { behaviorPending.Clear(); break; }
            }
        }
        finally { behaviorFlushGate.Release(); }
    }

    private async Task PollBehaviorAsync()
    {
        if (!ready || closing || engine is not { } connected) return;
        try
        {
            if (!behaviorLoaded || (DateTime.UtcNow - behaviorLastConfiguration).TotalSeconds >= 60)
                await RefreshBehaviorConfigurationAsync();
            await FlushBehaviorAsync();
            if ((DateTime.UtcNow - behaviorLastHeartbeat).TotalSeconds >= 5)
            {
                await connected.RequestAsync("intelligence.behavior.activity", new JsonObject
                { ["idle_ms"] = Math.Clamp(Environment.TickCount64 - behaviorLastInput, 0, 86400000) });
                behaviorLastHeartbeat = DateTime.UtcNow;
            }
            if (behaviorNeedsSuggestions && !behaviorReading) await ReadBehaviorSuggestionsAsync();
        }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        {
            // Optional personalization must not turn a successful audit action
            // into a reported failure or hide a financial error notice.
            behaviorStatus.Text = "Local activity learning is temporarily unavailable. Your audit controls remain available; the next check will retry.";
        }
    }

    private async Task ReadBehaviorSuggestionsAsync()
    {
        if (!ready || closing || !behaviorEnabled || !behaviorPersonalization || behaviorReading || engine is not { } connected) return;
        behaviorReading = true; behaviorNeedsSuggestions = false;
        string page = behaviorPage, scope = behaviorScope; long revision = behaviorRevision;
        try
        {
            var offered = BehaviorAvailablePages().Where(name => BehaviorPages[name] != page).ToArray();
            var actions = new JsonArray(offered.Select(name => (JsonNode)new JsonObject
            { ["id"] = "navigate_" + BehaviorPages[name], ["label"] = name }).ToArray());
            var result = await connected.RequestAsync("intelligence.behavior.recommendations", new JsonObject
            {
                ["company"] = "", ["expected_scope"] = scope, ["page"] = page, ["actions"] = actions,
                ["context"] = new JsonObject { ["previous_page"] = behaviorPreviousPage }
            }, TimeSpan.FromSeconds(15));
            if (page is "providers" or "local_models")
            {
                string[] modelTokens = BehaviorInstalledModels().Distinct(StringComparer.Ordinal).Take(32).Select(BehaviorModelToken).ToArray();
                if (modelTokens.Length >= 2)
                {
                    var hint = await connected.RequestAsync("intelligence.behavior.preferences", new JsonObject
                    {
                        ["company"] = "", ["expected_scope"] = scope, ["page"] = "local_models",
                        ["candidate_tokens"] = new JsonArray(modelTokens.Select(token => (JsonNode)JsonValue.Create(token)!).ToArray())
                    }, TimeSpan.FromSeconds(15));
                    if (hint.Flag("learned"))
                    {
                        result["preference_hints"] ??= new JsonArray();
                        ((JsonArray)result["preference_hints"]!).Add(hint.DeepClone());
                    }
                }
            }
            if (IntelligenceProbe && beforeBehaviorApplyProbeSnapshot is not null) await beforeBehaviorApplyProbeSnapshot();
            if (!ReferenceEquals(engine, connected) || closing || !behaviorEnabled || !behaviorPersonalization
                || scope != behaviorScope || revision != behaviorRevision || page != behaviorPage) return;
            if (result.Text("status") == "disabled" || result.Text("decision_id").Length != 64)
            {
                behaviorSuggestion = new(); behaviorVisibleActions = []; RenderBehaviorSuggestions([]);
                behaviorSuggestionStatus.Text = "Personalized suggestions are unavailable. All normal navigation remains available.";
                return;
            }
            behaviorSuggestion = (JsonObject)result.DeepClone();
            var allowed = offered.Select(name => "navigate_" + BehaviorPages[name]).ToHashSet(StringComparer.Ordinal);
            behaviorVisibleActions = result["ranking"].Entries().Select(item => item.TextValue()).Where(allowed.Contains).Distinct().Take(3).ToArray();
            RenderBehaviorSuggestions(behaviorVisibleActions);
            behaviorSuggestionStatus.Text = result.Flag("learned")
                ? "Suggested next pages, ranked by evaluated learning from your earlier activity."
                : "Quick links while learning gathers reliable examples. A learned order is not ready yet.";
            var hints = result["preference_hints"].Entries().Where(hint => hint.Flag("learned")).Select(BehaviorPreferenceHint)
                .Where(hint => hint.Length > 0).Distinct().ToArray();
            if (hints.Length > 0) behaviorSuggestionStatus.Text += "\n" + string.Join("\n", hints);
        }
        finally { behaviorReading = false; }
    }

    private async Task ChooseBehaviorSuggestionAsync(string action)
    {
        if (!behaviorVisibleActions.Contains(action, StringComparer.Ordinal) || !behaviorEnabled) return;
        string? name = BehaviorAvailablePages().FirstOrDefault(name => action == "navigate_" + BehaviorPages[name]);
        if (name is null) return;
        QueueBehavior("suggestion", behaviorPage, action, "selected", decision: behaviorSuggestion.Text("decision_id"));
        // Navigation is immediate. Its optional feedback is flushed on the
        // normal activity tick; an unavailable learner must not block a click.
        await NavigateBehaviorPageAsync(name);
    }

    private async Task DismissBehaviorSuggestionsAsync()
    {
        foreach (string action in behaviorVisibleActions)
            QueueBehavior("suggestion", behaviorPage, action, "dismissed", decision: behaviorSuggestion.Text("decision_id"));
        behaviorVisibleActions = []; behaviorSuggestion = new(); RenderBehaviorSuggestions([]);
        behaviorSuggestionStatus.Text = "Suggestions dismissed for this page visit.";
        await Task.CompletedTask;
    }

    private async Task CloseBehaviorAsync()
    {
        try
        {
            if (!closing) QueueBehavior("duration", behaviorPage, duration: Environment.TickCount64 - behaviorEnteredAt);
            await FlushBehaviorAsync(shutdown: true);
        }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException) { }
    }

    private static string BehaviorModelToken(string value) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value))).ToLowerInvariant();

    private string BehaviorPreferenceHint(JsonNode hint)
    {
        if (hint.Text("kind") == "model")
        {
            string? model = BehaviorInstalledModels().FirstOrDefault(name => BehaviorModelToken(name) == hint.Text("target_token"));
            return model is null ? "" : "A learned local-model preference suggests " + model + ". Choose it in Local models if it suits this work.";
        }
        var labels = new Dictionary<string, string>
        {
            ["worker_selection"] = "worker selection", ["planning_page_selection"] = "evidence-page sizing",
            ["network_mode"] = "network mode", ["selection_mode"] = "algorithm selection"
        };
        return labels.TryGetValue(hint.Text("setting"), out string? label)
            ? "A learned preference suggests " + label + ": " + JsonFields.Label(hint.Text("value")) + ". Keep or change the current choice yourself."
            : "";
    }

    internal async Task<JsonObject> ExerciseAdaptiveWorkspaceBindingsAsync(EngineClient client, JsonObject demonstration)
    {
        if (!IntelligenceProbe || !demonstration.Flag("demonstration") || demonstration.Text("status") != "verified" || RunIsBusy(demonstration))
            throw new InvalidOperationException("Adaptive workspace checks require the completed synthetic audit and a probe window.");
        var oldClient = engine; bool oldReady = ready; var oldRun = activeRun;
        engine = client; ready = true; activeRun = (JsonObject)demonstration.DeepClone();
        var original = (JsonObject)((await client.RequestAsync("intelligence.status"))["config"]?.DeepClone()
            ?? throw new InvalidOperationException("The adaptive probe could not read learning settings."));
        Action restoreCorrectionView = () => { };
        var evidence = new JsonObject { ["real_private_engine"] = true, ["synthetic_only"] = true, ["native_window_acceptance"] = false };
        try
        {
            LoadSettings((JsonObject)((await RequestAsync("settings.get"))["settings"]?.DeepClone()
                ?? throw new InvalidOperationException("The probe could not read settings.")));
            await RefreshBehaviorConfigurationAsync(reloadControls: true);
            behaviorConsent.IsChecked = false; behaviorBackground.IsChecked = false;
            await SaveBehaviorPreferencesAsync();
            BehaviorNavigated("History"); BehaviorNavigated("Audit");
            LearningRequire(behaviorPending.Count == 0, "Activity entered the collection queue while its separate consent was off.");
            evidence["opt_out_collects_no_activity"] = true;

            behaviorConsent.IsChecked = true;
            await SaveBehaviorPreferencesAsync();
            LearningRequire(behaviorEnabled && !((await RequestAsync("intelligence.status"))["config"].Flag("background_learning")),
                "Ordinary-page privacy controls did not persist independently from audit learning.");
            foreach (string page in new[] { "Providers", "Runtime", "History", "Audit" })
                await NavigateBehaviorPageAsync(page);
            await FlushBehaviorAsync();
            var events = await RequestAsync("intelligence.events", new JsonObject { ["company"] = "", ["limit"] = 200 });
            var behaviorEvents = events["events"].Entries().Where(entry => entry.Flag("behavioral")).ToArray();
            LearningRequire(behaviorEvents.Any(entry => entry.Text("page") == "history")
                && behaviorEvents.Any(entry => entry.Text("page") == "providers"), "Ordinary navigation did not persist its activity outside the Learning page.");
            evidence["ordinary_pages_record_navigation"] = true;

            const string privateMarker = "SYNTHETIC-PRIVATE-KEY-NEVER-LOG";
            try { await RequestAsync("models.test", new JsonObject { ["profile"] = new JsonObject { ["api_key"] = privateMarker } }); }
            catch (EngineException) { }
            await FlushBehaviorAsync();
            events = await RequestAsync("intelligence.events", new JsonObject { ["company"] = "", ["limit"] = 200 });
            LearningRequire(!events.ToJsonString().Contains(privateMarker, StringComparison.Ordinal), "The activity collector retained input data from an ordinary request.");
            LearningRequire(events["events"].Entries().Any(entry => entry.Text("action_id") == "models_test" && entry.Text("outcome") == "failure"),
                "A failed ordinary action did not produce its typed, value-free operational outcome.");
            evidence["request_payload_and_error_text_excluded"] = true;

            await ExerciseRecommendationDraftAsync();
            evidence["recommendation_preserved_drafts"] = true;
            LearningRequire(behaviorVisibleActions.Length > 0,
                $"No existing-page suggestions were shown. Enabled={behaviorEnabled}, personalization={behaviorPersonalization}, " +
                $"pending={behaviorNeedsSuggestions}, reading={behaviorReading}, decision={behaviorSuggestion.Text("decision_id").Length == 64}.");
            LearningRequire(behaviorSuggestion.Number("actions_performed", -1) == 0,
                "The suggestion receipt did not confirm zero actions before a click.");
            LearningRequire(!behaviorSuggestion.Flag("learned"), "A fresh user session claimed evaluated personalization without independent training groups.");
            evidence["cold_start_suggestions_are_honest_and_advisory"] = true;
            string suggestion = behaviorVisibleActions[0];
            await ChooseBehaviorSuggestionAsync(suggestion); await FlushBehaviorAsync();
            evidence["ordinary_page_suggestion_opens_existing_action"] = true;

            var captured = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            beforeBehaviorApplyProbeSnapshot = async () => { captured.TrySetResult(); await release.Task; };
            Task stale = ReadBehaviorSuggestionsAsync();
            await captured.Task.WaitAsync(TimeSpan.FromSeconds(30));
            try
            {
                BehaviorNavigated("Runtime"); release.TrySetResult(); await stale;
                LearningRequire(behaviorVisibleActions.Length == 0, "A late suggestion response replaced another page's content.");
                evidence["stale_page_suggestions_discarded"] = true;
            }
            finally { beforeBehaviorApplyProbeSnapshot = null; release.TrySetResult(); await stale; }
            await FlushBehaviorAsync();
            var activity = await client.RequestAsync("intelligence.behavior.activity", new JsonObject { ["idle_ms"] = 1 });
            LearningRequire(!activity.Flag("stored"), "The scheduler's input-activity heartbeat was persisted as user telemetry.");
            evidence["idle_heartbeat_stores_no_keys_or_input"] = true;
            await RefreshBackgroundLearningAsync();
            LearningRequire(behaviorJobs.ItemsSource?.Cast<object>().Any() is true,
                "Ordinary navigation did not persist eligible work in the background learning queue.");
            var cancellable = behaviorJobs.ItemsSource!.Cast<BehaviorTrainingJob>().FirstOrDefault(job => job.Value.Text("state") is "queued" or "deferred");
            LearningRequire(cancellable is not null, "The paused background scheduler did not retain pending preference training.");
            behaviorJobs.SelectedItem = cancellable;
            await CancelBackgroundLearningAsync();
            LearningRequire(behaviorJobs.ItemsSource!.Cast<BehaviorTrainingJob>().Any(job => job.Id == cancellable!.Id && job.Value.Text("state") == "cancelled"),
                "Cancelling a background learning job did not retain its cancelled state.");
            evidence["background_queue_visible_and_cancellation_durable"] = true;

            restoreCorrectionView = PrepareCorrectionProbe(demonstration);
            reviewCorrectionCategory.SelectedItem = ReportCorrectionCategories.Single(category => category.Id == "population");
            correctionReason.Text = "Review the source population and check the included rows against the current instructions.";
            correctionEditedPath.Text = "";
            await RunCorrectionActionAsync(SubmitCorrectionAsync);
            LearningRequire(SelectedCorrection?.Value.Text("status") == "pending", "A report explanation did not create a pending correction review.");
            bool uncheckedBlocked = false;
            try { await RunCorrectionActionAsync(ApproveCorrectionAsync); }
            catch (InvalidOperationException) { uncheckedBlocked = true; }
            LearningRequire(uncheckedBlocked, "Correction approval accepted a missing review confirmation.");
            correctionConfirmed.IsChecked = true;
            bool noFollowupBlocked = false;
            try { await RunCorrectionActionAsync(ApproveCorrectionAsync); }
            catch (EngineException) { noFollowupBlocked = true; }
            LearningRequire(noFollowupBlocked, "The original audit was accepted as an independently checked correction investigation.");
            await RunCorrectionActionAsync(RejectCorrectionAsync);
            LearningRequire(SelectedCorrection?.Value.Text("status") == "rejected", "A rejected report correction remained active.");
            evidence["inline_correction_pending_confirmation_and_followup_guards"] = true;

            await RefreshMlProvisioningAsync();
            LearningRequire(mlPackGroups.ItemsSource?.Cast<object>().Any() is true && !mlProvisioningRunning,
                "Optional capabilities were not presented without starting installation.");
            mlPackConsent.IsChecked = false;
            bool consentBlocked = false;
            try { await RunMlProvisioningAsync("intelligence.provisioning.import", new JsonObject { ["path"] = "synthetic-unused" }); }
            catch (InvalidOperationException) { consentBlocked = true; }
            LearningRequire(consentBlocked && !mlProvisioningRunning, "Optional library provisioning bypassed its explicit consent control.");
            consentBlocked = false;
            try { await FindPublishedMlPacksAsync(); }
            catch (InvalidOperationException) { consentBlocked = true; }
            LearningRequire(consentBlocked && !mlProvisioningRunning, "Published pack discovery bypassed its explicit consent control.");
            evidence["published_pack_discovery_requires_consent"] = true;
            evidence["registry_guidance_and_no_silent_library_install"] = true;

            var originalSources = (await client.RequestAsync("intelligence.provisioning.status"))["sources"]?.DeepClone() ?? new JsonArray();
            try
            {
                var runtime = (JsonObject)mlProvisioningSnapshot["runtime"]!.DeepClone();
                string version = (await client.RequestAsync("hello")).Text("version");
                string algorithm = mlProvisioningSnapshot["groups"].Entries().First()["algorithms"].Entries().First().Text("id");
                var publishedPack = new JsonObject
                {
                    ["id"] = "synthetic-catalogue-import", ["title"] = "Synthetic metadata only",
                    ["url"] = "https://example.invalid/synthetic-never-fetched.gitml", ["sha256"] = new string('a', 64),
                    ["platform"] = runtime["platform"]!.DeepClone(), ["python"] = runtime["python"]!.DeepClone(),
                    ["algorithms"] = new JsonArray(algorithm), ["bytes"] = 1234, ["distributions"] = new JsonArray(),
                    ["filename"] = "synthetic-never-fetched.gitml", ["expanded_bytes"] = 4321,
                    ["verification"] = new JsonObject { ["fixture"] = true }, ["provenance"] = new JsonObject { ["fixture"] = true }
                };
                var foreignPlatform = (JsonObject)publishedPack.DeepClone(); foreignPlatform["id"] = "foreign-platform";
                foreignPlatform["platform"] = runtime.Text("platform") == "win-x86" ? "linux-x64" : "win-x86";
                var foreignPython = (JsonObject)publishedPack.DeepClone(); foreignPython["id"] = "foreign-python";
                foreignPython["python"]!["abi"] = "cp999";
                var catalogue = new JsonObject { ["schema"] = 1, ["kind"] = "get-it-taxed-optional-ml-catalogue",
                    ["application_version"] = version, ["packs"] = new JsonArray(publishedPack, foreignPlatform, foreignPython) };
                var compatible = SelectMlCatalogueSources(catalogue, runtime, version);
                LearningRequire(compatible.Count == 1 && compatible[0]?["verification"] is null && compatible[0]?["filename"] is null,
                    "Local published-catalogue import retained incompatible runtimes or non-configurable receipt metadata.");
                mlPackConsent.IsChecked = true;
                await RunMlProvisioningAsync("intelligence.provisioning.configure", new JsonObject { ["sources"] = compatible });
                LearningRequire(mlProvisioningSnapshot["groups"].Entries().Any(group => group["matching_sources"].Entries()
                    .Any(source => source.Text("id") == "synthetic-catalogue-import")) && !mlProvisioningRunning,
                    "A local published catalogue did not expose its compatible source without downloading a package.");
                catalogue["application_version"] = "0.0.0";
                bool wrongVersionRejected = false;
                try { SelectMlCatalogueSources(catalogue, runtime, version); }
                catch (InvalidOperationException) { wrongVersionRejected = true; }
                LearningRequire(wrongVersionRejected, "Local published catalogue import accepted a different application version.");
                evidence["local_catalogue_metadata_runtime_and_version_validation"] = true;
            }
            finally
            {
                await client.RequestAsync("intelligence.provisioning.configure", new JsonObject { ["sources"] = originalSources });
                await RefreshMlProvisioningAsync();
            }

            await FlushBehaviorAsync();
            await client.RequestAsync("intelligence.behavior.forget", new JsonObject { ["company"] = "", ["expected_scope"] = behaviorScope });
            var afterForget = await client.RequestAsync("intelligence.events", new JsonObject { ["company"] = "", ["limit"] = 200 });
            LearningRequire(!afterForget["events"].Entries().Any(entry => entry.Flag("behavioral")), "Forgetting activity left retained behavioral records visible.");
            evidence["activity_forget_works_in_general_workspace"] = true;
            evidence["passed"] = true;
            return evidence;
        }
        finally
        {
            beforeBehaviorApplyProbeSnapshot = null; behaviorPending.Clear(); behaviorEnabled = false;
            await client.RequestAsync("intelligence.configure", new JsonObject { ["config"] = original });
            restoreCorrectionView(); engine = oldClient; ready = oldReady; activeRun = oldRun;
            behaviorLoaded = false; behaviorScope = ""; behaviorVisibleActions = []; RenderBehaviorSuggestions([]);
            RefreshBehaviorAvailability();
        }
    }
}
