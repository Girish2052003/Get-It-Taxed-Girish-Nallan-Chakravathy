using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Win32;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private string? activeRunId;
    private JsonObject? activeRun;
    private JsonObject? historyRun;
    private long activeEventRevision;
    private long activeRequestRevision;
    private long historyDetailsRevision;
    private bool startingRun;
    private bool loadingHistory;
    private bool replacingHistoryRows;
    private readonly HashSet<string> changingRuns = new(StringComparer.Ordinal);

    private sealed record HistoryRow(string RunId, string TemplateName, string CreatedAt, string StatusLabel,
                                     string Verified, string Unresolved, string ModeLabel)
    {
        public string Summary => $"{TemplateName} · {StatusLabel}\n{CreatedAt} · {ModeLabel}\nVerified: {Verified} · Unresolved: {Unresolved}";
    }
    private sealed record ReportRow(string Path, string Display);
    private sealed record IssueRow(string Category, string Location, string Reason);

    private static bool IsActiveStatus(string status) =>
        status is "queued" or "indexing" or "planning" or "running" or "reporting" or "started";

    internal static bool RunIsBusy(JsonObject? run) => IsActiveStatus(run.Text("status")) || run.Flag("invocation_active");

    private static bool CanResumeStatus(string status) =>
        status is "cancelled" or "interrupted" or "failed" or "partial" or "waiting" or "verified";

    private bool TrackedAuditActive => RunIsBusy(activeRun) || RunIsBusy(historyRun);
    private bool AuditOwnsWorkspace => deletingHistory || startingRun || changingRuns.Count > 0 || TrackedAuditActive
        || activeRun.Flag("configuration_update_pending") || historyRun.Flag("configuration_update_pending");
    // Keep availability, user guidance and the installed-test diagnostics on the same guard.
    private string? IdleBlocker => !ready || closing ? "the app to be ready"
        : workspaceBusy ? "the workspace task to finish"
        : deletingHistory ? "history removal to finish"
        : startingRun || changingRuns.Count > 0 ? "the audit change to finish"
        : RunIsBusy(activeRun) ? "the current audit to release its files"
        : RunIsBusy(historyRun) ? "the selected history run to finish"
        : AuditOwnsWorkspace ? "the audit configuration change to finish"
        : savingSettings ? "settings to finish saving"
        : memoryBusy ? "the audit memory task to finish"
        : intelligenceBusy ? "the learning task to finish"
        : localModelsBusy ? "the local model task to finish"
        : maintenanceBusy ? "app maintenance to finish"
        : runningModelProbe ? "the connection test to finish"
        : mlProvisioningBusy || mlProvisioningRunning ? "the learning tool installation to finish"
        : correctionBusy ? "the report correction to finish"
        : aliaBusy ? "the ALIA task to finish" : null;
    private bool CanRunIdleOperation => IdleBlocker is null;

    private void RequireIdleOperation([System.Runtime.CompilerServices.CallerMemberName] string caller = "")
    {
        if (IdleBlocker is string reason)
            throw new UserInputException((installationProbe ? caller + " · " : "") + "Wait for " + reason + "." +
                (TrackedAuditActive ? " You can still change model roles in Connect AI without resetting progress or budgets." : ""));
    }

    private static JsonObject RunParams(string runId) => new() { ["run_id"] = runId };

    private static string PathName(string path) => string.IsNullOrWhiteSpace(path) ? "—" : Path.GetFileName(path);

    private void RefreshAuditAvailability()
    {
        bool enabled = ready && !closing && !memoryBusy;
        StartAuditButton.IsEnabled = CanRunIdleOperation;
        // Revocation and emergency stop remain available during active work.
        LocalAssistantButton.IsEnabled = ready && !closing;
        StartDemoButton.IsEnabled = CanRunIdleOperation;
        bool modelSampleReady = HasSavedAuditRoles();
        StartModelSampleButton.IsEnabled = CanRunIdleOperation && modelSampleReady;
        ModelSampleHint.Text = modelSampleReady
            ? "Use the saved model roles and request budget to interpret synthetic data. The saved branch reports are checked against known results."
            : "Connect AI or set up AI on this PC to try both AI modes.";
        RefreshHistoryButton.IsEnabled = enabled && !loadingHistory;
        RefreshAuditButton.IsEnabled = enabled && activeRunId is not null;
        OpenActiveOutputButton.IsEnabled = activeRun.Text("output_dir").Length > 0 &&
            (!activeRun.Flag("guided_output") || activeRun.Text("guided_root").Length > 0);
        HistoryOpenOutputButton.IsEnabled = historyRun.Text("output_dir").Length > 0 &&
            (!historyRun.Flag("guided_output") || historyRun.Text("guided_root").Length > 0);

        bool activeMutable = enabled && activeRunId is not null && !changingRuns.Contains(activeRunId);
        string activeStatus = activeRun.Text("status");
        CancelAuditButton.IsEnabled = activeMutable && RunIsBusy(activeRun);
        ResumeAuditButton.IsEnabled = activeMutable && CanRunIdleOperation && CanResumeStatus(activeStatus);
        ResumeAuditButton.Content = activeStatus == "verified" ? "Recheck audit" : "Resume audit";
        ResumeAuditButton.ToolTip = "Recheck saved results with the current verifier. Earlier reports remain historical until the checks finish; original attempts and spent budgets are retained.";
        RetainedModelsButton.IsEnabled = activeMutable && CanRunIdleOperation && AuditModelRouting.IsPaused(activeRun);
        bool switchToLocal = CanStopForLocalCopy(activeRun);
        LocalCopyButton.Visibility = CanOfferLocalCopy(activeRun) || switchToLocal ? Visibility.Visible : Visibility.Collapsed;
        LocalCopyButton.Content = switchToLocal ? "Stop AI and run locally…" : "Run a separate local audit";
        LocalCopyButton.ToolTip = "Check your files again using local rules. Earlier requests may still be billed. The first audit stays in history.";
        LocalCopyButton.IsEnabled = activeMutable && (switchToLocal || CanRunIdleOperation && CanOfferLocalCopy(activeRun));
        CancelAuditButton.Visibility = IsActiveStatus(activeStatus) ? Visibility.Visible : Visibility.Collapsed;
        ResumeAuditButton.Visibility = CanResumeStatus(activeStatus) ? Visibility.Visible : Visibility.Collapsed;
        RetainedModelsButton.Visibility = AuditModelRouting.IsPaused(activeRun) ? Visibility.Visible : Visibility.Collapsed;
        OpenActiveOutputButton.Visibility = OpenActiveOutputButton.IsEnabled ? Visibility.Visible : Visibility.Collapsed;
        RunLimitsButton.Visibility = ShowLimitAdvice(activeRun) ? Visibility.Visible : Visibility.Collapsed;

        string historyId = historyRun.Text("run_id");
        bool previewChild = historyRun.Text("preview_of").Length > 0;
        bool historyMutable = enabled && historyId.Length > 0 && !previewChild && !changingRuns.Contains(historyId);
        string historyStatus = historyRun.Text("status");
        HistoryCancelButton.IsEnabled = historyMutable && RunIsBusy(historyRun);
        HistoryResumeButton.IsEnabled = historyMutable && CanRunIdleOperation && CanResumeStatus(historyStatus);
        HistoryResumeButton.Content = historyStatus == "verified" ? "Recheck audit" : "Resume audit";
        HistoryResumeButton.ToolTip = ResumeAuditButton.ToolTip;
        HistoryModelsButton.IsEnabled = historyMutable && CanRunIdleOperation && AuditModelRouting.IsPaused(historyRun);
        HistoryCancelButton.Visibility = !previewChild && IsActiveStatus(historyStatus) ? Visibility.Visible : Visibility.Collapsed;
        HistoryResumeButton.Visibility = !previewChild && CanResumeStatus(historyStatus) ? Visibility.Visible : Visibility.Collapsed;
        HistoryModelsButton.Visibility = !previewChild && AuditModelRouting.IsPaused(historyRun) ? Visibility.Visible : Visibility.Collapsed;
        HistoryLocalCopyButton.Visibility = CanOfferLocalCopy(historyRun) ? Visibility.Visible : Visibility.Collapsed;
        HistoryLocalCopyButton.IsEnabled = historyMutable && CanRunIdleOperation && HistorySelectionReady;
        HistoryLimitsButton.Visibility = ShowLimitAdvice(historyRun) ? Visibility.Visible : Visibility.Collapsed;
        RefreshHistoryActions();
        SetResultAction(ActiveResult, activeRun);
        SetResultAction(HistoryResult, historyRun);
        SetPreviewAction(PreviewResult, activeRun);
        SetPreviewAction(HistoryPreviewResult, historyRun);
    }

    private async void BrowseTemplate_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => PickFileAsync(TemplatePath, "Select a template workbook",
            "Excel workbooks|*.xlsx;*.xlsm;*.xltx|All files|*.*"));

    private async void BrowsePlan_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => PickFileAsync(PlanPath, "Select an audit plan", "JSON files|*.json|All files|*.*"));

    private async void BrowseSource_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => PickFolderAsync(SourcePath, "Select the source folder"));

    private async void BrowseOutput_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => PickFolderAsync(OutputPath, "Select the output folder"));

    private Task PickFileAsync(TextBox destination, string title, string filter)
    {
        var dialog = new OpenFileDialog { Title = title, Filter = filter, CheckFileExists = true };
        if (File.Exists(destination.Text.Trim()))
        {
            dialog.InitialDirectory = Path.GetDirectoryName(Path.GetFullPath(destination.Text.Trim()))!;
        }
        if (dialog.ShowDialog(this) is true)
        {
            destination.Text = dialog.FileName;
        }
        return Task.CompletedTask;
    }

    private Task PickFolderAsync(TextBox destination, string title)
    {
        var dialog = new OpenFolderDialog { Title = title };
        if (Directory.Exists(destination.Text.Trim()))
        {
            dialog.InitialDirectory = Path.GetFullPath(destination.Text.Trim());
        }
        if (dialog.ShowDialog(this) is true)
        {
            destination.Text = dialog.FolderName;
        }
        return Task.CompletedTask;
    }

    private static string RequireFile(string path, string error)
    {
        path = path.Trim();
        if (!File.Exists(path))
        {
            throw new UserInputException(error);
        }
        return Path.GetFullPath(path);
    }

    private async void StartAudit_Click(object sender, RoutedEventArgs args)
    {
        Task operation = ExecuteUiAsync(StartAuditAsync, StartAuditButton);
        if (installationProbe) aliaProbeAction = operation;
        await operation;
    }

    private async void StartDemo_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => StartRunAsync("demo.start"), StartDemoButton);

    private async void StartModelSample_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => StartRunAsync("models.acceptance.start"), StartModelSampleButton);

    private void UpdateHeadingChoice()
    {
        bool ordinary = string.IsNullOrWhiteSpace(PlanPath.Text);
        bool preview = SelectedAuditMode == "agentic" && ordinary;
        PreviewChoice.Visibility = preview ? Visibility.Visible : Visibility.Collapsed;
        bool available = ordinary && (SelectedAuditMode is "deterministic" or "hybrid" ||
            preview && LocalPreviewChoice.IsChecked == true);
        if (!available) FirstRowHeadings.IsChecked = false;
        FirstRowHeadings.Content = preview ? "For the local copy, row 1 has column names in every plain source sheet"
            : "Row 1 has column names in every plain source sheet for this audit";
        FirstRowHeadings.Visibility = available ? Visibility.Visible : Visibility.Collapsed;
    }

    private static void AddLocalOptions(JsonObject request, bool preview, bool headings)
    {
        if (request.ContainsKey("plan_path")) return;
        if (request.Text("execution_mode") == "agentic")
        {
            if (!preview) return;
            request["local_preview"] = true;
            if (headings) request["preview_first_row_headings"] = true;
        }
        else if (headings) request["first_row_headings"] = true;
    }

    private Task StartAuditAsync()
    {
        string template = TemplatePath.Text;
        string source = SourcePath.Text;
        string output = OutputPath.Text;
        string plan = PlanPath.Text;
        string roots = WsText(extraSourceFolders);
        string mode = SelectedAuditMode;
        bool headings = FirstRowHeadings.IsChecked is true;
        bool preview = LocalPreviewChoice.IsChecked is true;
        return StartRunAsync("audit.start", async () =>
        {
            var preference = await SelectedAuditPreferencesAsync(mode, !string.IsNullOrWhiteSpace(plan));
            var request = await Task.Run(() => BuildAuditParameters(template, source, output, plan, mode, roots));
            if (preference is not null) request["preference_scope"] = preference;
            AddLocalOptions(request, preview, headings);
            return request;
        });
    }

    private static JsonObject BuildAuditParameters(string templatePath, string sourcePath, string outputPath, string planPath, string mode, string roots)
    {
        string template = RequireFile(templatePath, "Choose an existing template workbook.");
        string source = sourcePath.Trim();
        string output = outputPath.Trim();
        if (!Directory.Exists(source))
        {
            throw new UserInputException("Choose an existing source folder.");
        }
        if (output.Length == 0)
        {
            throw new UserInputException("Choose an output folder.");
        }
        var parameters = new JsonObject
        {
            ["execution_mode"] = mode,
            ["template_path"] = template,
            ["source_path"] = Path.GetFullPath(source),
            ["output_dir"] = Path.GetFullPath(output),
            ["guided_output"] = true,
        };
        if (!string.IsNullOrWhiteSpace(planPath))
        {
            parameters["plan_path"] = RequireFile(planPath, "Choose an existing audit plan or clear the plan path.");
        }
        AddAuditSources(parameters, roots);
        return parameters;
    }

    private static bool IsLocalCopyCandidate(JsonObject? run) =>
        run.Text("execution_mode") is "agentic" or "hybrid" && run.Flag("guided_output") &&
        !run.Flag("model_acceptance") && !run.Flag("demonstration") && !run.Flag("configuration_update_pending") &&
        !HasLocalWorkbook(run);

    private static bool CanOfferLocalCopy(JsonObject? run) => IsLocalCopyCandidate(run)
        && !RunIsBusy(run) && run.Text("status") is "waiting" or "failed" or "cancelled" or "interrupted";

    private static bool CanStopForLocalCopy(JsonObject? run) => IsLocalCopyCandidate(run)
        && run.Text("status") == "planning" && run.Text("local_preview_status") != "running"
        && (!run.Flag("local_preview") || run.Text("local_preview_status").Length > 0);

    private static JsonObject LocalCopyRequest(JsonObject run)
    {
        string destination = run.Text("guided_root");
        if (destination.Length == 0) destination = run.Text("output_dir");
        string? output = Path.GetDirectoryName(destination);
        if (!(CanOfferLocalCopy(run) || CanStopForLocalCopy(run)) || string.IsNullOrWhiteSpace(output) ||
            string.IsNullOrWhiteSpace(run.Text("template_path")) || string.IsNullOrWhiteSpace(run.Text("source_path")))
            throw new UserInputException("Choose the template and folders again to start a new local audit.");
        var request = new JsonObject
        {
            ["execution_mode"] = "deterministic", ["guided_output"] = true,
            ["template_path"] = run.Text("template_path"), ["source_path"] = run.Text("source_path"),
            ["output_dir"] = output, ["extra_source_paths"] = run["extra_source_paths"]?.DeepClone() ?? new JsonArray()
        };
        if (run.Flag("first_row_headings") || run.Flag("preview_first_row_headings")) request["first_row_headings"] = true;
        return request;
    }

    private async void LocalCopy_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => StartLocalCopyAsync(sender == HistoryLocalCopyButton), (Button)sender);

    private async Task StartLocalCopyAsync(bool history)
    {
        string? id = history ? SelectedHistoryId : activeRunId;
        var client = engine;
        bool stop = !history && CanStopForLocalCopy(activeRun);
        if (!stop) RequireIdleOperation();
        if (id is null || !changingRuns.Add(id)) return;
        bool IsCurrent() => !closing && ReferenceEquals(client, engine) && (history ? SelectedHistoryId : activeRunId) == id;
        RefreshAvailability();
        JsonObject request;
        try
        {
            var snapshot = await RequestAsync("audit.status", RunParams(id));
            if (!IsCurrent() || snapshot.Text("run_id") != id ||
                !(stop ? CanStopForLocalCopy(snapshot) : CanOfferLocalCopy(snapshot))) return;
            request = LocalCopyRequest(snapshot);
            string heading = request.Flag("first_row_headings") ? " Proceed only if row 1 still contains headings on every plain sheet." : "";
            if (MessageBox.Show(this, (stop ? "Stop AI planning and start a separate local audit? " : "Start a separate local audit? ") +
                $"The app will read {PathName(request.Text("template_path"))} and the source folders again with today's local settings, without AI or an imported plan." +
                heading + "\n\nThe first audit stays in history. Requests already sent may still be billed.\n\nSave results in " + request.Text("output_dir"),
                "Run a separate local audit", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No)
                != MessageBoxResult.Yes || !IsCurrent()) return;
            if (stop)
            {
                // A reply or local result can arrive while the user is deciding.
                snapshot = await RequestAsync("audit.status", RunParams(id));
                if (!IsCurrent() || snapshot.Text("run_id") != id || !CanStopForLocalCopy(snapshot) ||
                    !JsonNode.DeepEquals(request, LocalCopyRequest(snapshot)))
                    throw new UserInputException("The audit advanced. Check the current results before stopping it.");
                await RequestAsync("audit.cancel", RunParams(id));
                ShowNotice("Stopping AI. Local checks will start when the first audit has saved its progress.");
                long deadline = Environment.TickCount64 + 30000;
                do
                {
                    await Task.Delay(350);
                    if (!IsCurrent()) return;
                    snapshot = await RequestAsync("audit.status", RunParams(id));
                    if (!IsCurrent() || snapshot.Text("run_id") != id) return;
                } while (RunIsBusy(snapshot) && Environment.TickCount64 < deadline);
                activeRequestRevision++;
                activeRun = snapshot;
                RenderActiveRun();
                if (historyRun.Text("run_id") == id) await LoadHistoryDetailsAsync(id);
                if (!IsCurrent() || snapshot.Text("status") != "cancelled" || !CanOfferLocalCopy(snapshot) ||
                    !JsonNode.DeepEquals(request, LocalCopyRequest(snapshot)))
                    throw new UserInputException("The app did not confirm a clean stop. Check the audit status before starting another run.");
            }
        }
        finally { changingRuns.Remove(id); RefreshAvailability(); }
        if (!IsCurrent()) return;
        if (history) await NavigateBehaviorPageAsync("Audit");
        await StartRunAsync("audit.start", () => Task.FromResult(request), localCopy: true);
    }

    private async Task StartRunAsync(string method, Func<Task<JsonObject>>? getParameters = null, bool localCopy = false)
    {
        if (method == "audit.start" && !localCopy) await FlushProviderEditsAsync();
        RequireIdleOperation();
        startingRun = true;
        auditPreferences.IsEnabled = false;
        activeRequestRevision++;
        RefreshAvailability();
        try
        {
            JsonObject? parameters = getParameters is null ? null : await getParameters();
            JsonObject response = await RequestAsync(method, parameters);
            string runId = response.Text("run_id");
            if (string.IsNullOrWhiteSpace(runId))
            {
                throw new EngineException("audit_response", "The engine did not provide a run ID. Refresh run history.");
            }
            activeRunId = runId;
            if (method == "audit.start" && !localCopy)
            {
                FirstRowHeadings.IsChecked = false;
                ClearAuditPreferences();
            }
            activeRun = new JsonObject
            {
                ["run_id"] = runId,
                ["status"] = "queued",
                ["invocation_active"] = true,
                ["output_dir"] = response.Text("output_dir", parameters.Text("output_dir")),
                ["demonstration"] = method == "demo.start",
                ["model_acceptance"] = method == "models.acceptance.start",
            };
            aliaLastStartedMode = SetQueuedAuditMode(activeRun, method, parameters);
            aliaAuditProgress.Text = "";
            RenderActiveRun();
            ActiveRunCard.BringIntoView();
            ShowNotice(method switch
            {
                "models.acceptance.start" => "Configured-model sample started.",
                "demo.start" => "Offline sample audit started.",
                _ => "Audit started.",
            });
            await RefreshRunAsync(runId);
        }
        finally
        {
            startingRun = false;
            auditPreferences.IsEnabled = true;
            RefreshAvailability();
        }
    }

    private async void CancelAudit_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => ChangeRunAsync("audit.cancel", activeRunId), CancelAuditButton);

    private async void ResumeAudit_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => ChangeRunAsync("audit.resume", activeRunId), ResumeAuditButton);

    private async void HistoryCancel_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => ChangeRunAsync("audit.cancel", SelectedHistoryId), HistoryCancelButton);

    private async void HistoryResume_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => ChangeRunAsync("audit.resume", SelectedHistoryId), HistoryResumeButton);

    private async void RetainedModels_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => SelectRetainedModelsAsync(activeRunId), RetainedModelsButton);

    private async void HistoryModels_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => SelectRetainedModelsAsync(SelectedHistoryId), HistoryModelsButton);

    private async Task SelectRetainedModelsAsync(string? runId)
    {
        RequireIdleOperation();
        if (runId is null || !changingRuns.Add(runId)) return;
        RefreshAvailability();
        try
        {
            var snapshot = await RequestAsync("audit.status", RunParams(runId));
            if (snapshot.Text("run_id") != runId || !AuditModelRouting.IsPaused(snapshot)) throw new UserInputException("This selected audit is no longer paused and resumable.");
            activeRunId = runId; activeRun = snapshot; activeEventRevision++; activeRequestRevision++;
            RenderActiveRun(); ProvidersNavigation.IsChecked = true;
            ShowNotice("Selected retained audit " + runId + " (" + snapshot.Text("status") + "). Apply models and resume when ready; its execution limits remain retained.");
        }
        finally { changingRuns.Remove(runId); RefreshAvailability(); }
    }

    private async void RefreshAudit_Click(object sender, RoutedEventArgs args) =>
        await RefreshCurrentCardAsync();

    private async void RefreshHistory_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RefreshHistoryAsync(), RefreshHistoryButton);

    private async Task ChangeRunAsync(string action, string? runId)
    {
        if (action == "audit.resume" && runId is not null)
        {
            // A completion event is queued through the dispatcher. It may arrive after an
            // idle status response and briefly mark the same run as still finishing.
            // Join any in-flight autosave and re-read that run before enforcing the guard.
            var owner = engine;
            bool selected = activeRunId == runId;
            await providerWrite;
            if (RunIsBusy(activeRun) && activeRunId == runId && !IsActiveStatus(activeRun.Text("status")) ||
                RunIsBusy(historyRun) && SelectedHistoryId == runId && !IsActiveStatus(historyRun.Text("status")))
                await RefreshRunAsync(runId);
            if (closing || !ReferenceEquals(owner, engine) || (selected ? activeRunId : SelectedHistoryId) != runId)
                throw new UserInputException("The selected audit changed. Choose it again.");
            RequireIdleOperation();
        }
        if (runId is null || !changingRuns.Add(runId))
        {
            return;
        }
        RefreshAvailability();
        var client = engine;
        try
        {
            await RequestAsync(action, RunParams(runId));
            if (action == "audit.resume")
            {
                if (activeRunId != runId)
                {
                    activeRun = historyRun.Text("run_id") == runId ? (JsonObject)historyRun!.DeepClone() : RunParams(runId);
                }
                activeRunId = runId;
                activeRequestRevision++;
                activeRun ??= RunParams(runId);
                activeRun.Remove("result_workbook");
                activeRun.Remove("result_dir");
                activeRun.Remove("result_kind");
                activeRun.Remove("filled_cells");
                activeRun.Remove("pause");
                activeRun.Remove("issues");
                activeRun.Remove("message");
                activeRun.Remove("summary");
                activeRun["status"] = "queued";
                activeRun["invocation_active"] = true;
                activeRun.Remove("progress");
                RenderActiveRun();
            }
            ShowNotice(action == "audit.resume" ? "Resume requested." : "Cancellation requested.");
            await RefreshRunAsync(runId);
            if (currentPage == "History")
            {
                await RefreshHistoryAsync();
            }
        }
        catch (Exception) when (action == "audit.resume")
        {
            // A rejected recheck may have durably withdrawn earlier reports.
            // Refresh the displayed record even though the RPC returned an
            // error; retain the original error if the refresh also fails.
            if (ReferenceEquals(client, engine))
            {
                try { await RefreshRunAsync(runId); await RefreshHistoryAsync(); }
                catch (Exception exception) when (IsUiException(exception)) { }
            }
            throw;
        }
        finally
        {
            changingRuns.Remove(runId);
            RefreshAvailability();
        }
    }

    private async Task RefreshRunAsync(string? runId, bool refreshHistoryDetails = true, bool compact = false)
    {
        if (string.IsNullOrEmpty(runId))
        {
            return;
        }
        long revision = activeEventRevision;
        long request = ++activeRequestRevision;
        var client = engine;
        var query = RunParams(runId);
        query["compact"] = compact;
        query["activity"] = true;
        long sent = Environment.TickCount64;
        JsonObject snapshot = await RequestAsync("audit.status", query);
        if (!ReferenceEquals(client, engine) || request != activeRequestRevision) return;
        if (activeRunId == runId && revision == activeEventRevision && ready && !closing &&
            !installationProbe && !changingRuns.Contains(runId))
            auditIdle.Observe(runId, snapshot, sent, Environment.TickCount64);
        snapshot["run_id"] ??= runId;
        if (activeRunId == runId && revision != activeEventRevision && snapshot["usage"] is JsonNode usage && activeRun != null)
        {
            activeRun["usage"] = usage.DeepClone();
            activeRun["elapsed"] = snapshot.Number("elapsed");
        }
        if (activeRunId == runId && revision == activeEventRevision)
        {
            bool ownershipChanged = RunIsBusy(activeRun) != RunIsBusy(snapshot);
            activeRun = snapshot;
            RenderActiveRun();
            if (ownershipChanged) RefreshAvailability();
        }
        if (refreshHistoryDetails && SelectedHistoryId == runId)
        {
            await LoadHistoryDetailsAsync(runId);
        }
    }

    private void ApplyEngineEvent(EngineEvent signal)
    {
        if (signal.Name == "updates.progress")
        {
            ApplyUpdateProgress(signal.Data);
            return;
        }
        if (signal.Name == "assistant.changed")
        {
            QueueAssistantChange(signal);
            return;
        }
        ObserveBehaviorAuditOutcome(signal);
        string? runId = signal.RunId;
        if (string.IsNullOrEmpty(runId))
        {
            return;
        }
        bool terminal = signal.Name is "run.completed" or "run.failed" or "run.cancelled";
        if (activeRunId == runId && activeRun is not null)
        {
            activeEventRevision++;
            string learned = AliaProgressMessage(signal);
            if (learned.Length > 0) aliaAuditProgress.Text = learned;
            if (signal.Name == "progress")
            {
                activeRun["progress"] = signal.Data.DeepClone();
                string status = signal.Data.Text("status", signal.Data.Text("phase"));
                if (IsActiveStatus(status))
                {
                    activeRun["status"] = status;
                }
                else if (activeRun.Text("status") == "queued")
                {
                    activeRun["status"] = "running";
                }
            }
            else if (terminal)
            {
                foreach (var (key, value) in signal.Data)
                {
                    if (key != "settings")
                    {
                        activeRun[key] = value?.DeepClone();
                    }
                }
                if (signal.Name == "run.failed")
                {
                    activeRun["status"] = signal.Data.Text("status", "failed");
                    if (ready)
                    {
                        _ = ExecuteUiAsync(() => RefreshRunAsync(runId));
                    }
                }
                else if (signal.Name == "run.cancelled")
                {
                    activeRun["status"] = "cancelled";
                }
                if (!signal.Data.ContainsKey("progress")) activeRun.Remove("progress");
                // A report-completed event can precede optional learning and
                // process cleanup. Only audit.status releases invocation ownership.
                activeRun["invocation_active"] = true;
                if (ready) _ = ExecuteUiAsync(() => RefreshRunAsync(runId));
            }
            RenderActiveRun();
        }
        if (terminal && currentPage == "History" && ready)
        {
            _ = ExecuteUiAsync(() => RefreshHistoryAsync());
        }
    }

    private void RenderActiveRun()
    {
        checkLiveReview?.Invoke();
        ActiveRunCard.Visibility = Visibility.Visible;
        string status = activeRun.Text("status");
        JsonNode? progress = activeRun?["progress"];
        JsonNode? summary = activeRun?["summary"];
        ActiveRunTitle.Text = activeRun.Flag("model_acceptance") ? "Configured-model sample" :
            activeRun.Flag("demonstration") ? "Offline sample audit" : "Current run";
        ActiveRunStatus.Text = AuditModeLabel(activeRun) + " · " + StatusLabel(activeRun);
        if (activeRun.Flag("invocation_active") && !IsActiveStatus(status)) ActiveRunStatus.Text += " · finishing background work";
        string message = progress.Text("message", activeRun.Text("message"));
        if (string.IsNullOrWhiteSpace(message))
        {
            message = status switch
            {
                "verified" => "The audit passed the final verification checks.",
                "partial" => "The audit recorded unresolved items. Open run history for details.",
                "cancelled" => "The audit was cancelled. Use Resume audit to continue from its saved checkpoints.",
                "interrupted" => "The audit was interrupted. Use Resume audit to continue from its saved checkpoints.",
                "waiting" => "The audit saved its progress while a model or connection was unavailable. Check its issue details, then use Resume audit.",
                "failed" => "The audit could not finish. Open run history for details.",
                _ => "Waiting for progress from the audit engine.",
            };
        }
        if (activeRun.Flag("model_acceptance") && status == "verified")
        {
            message = "Both saved branch reports match the independently expected synthetic results.";
        }
        var guidance = StopGuidance(activeRun);
        if (guidance.Detail.Length > 0) message = guidance.Detail;
        if (ReviewOnly(activeRun))
            message = "No filled template was produced. Check the source files and instructions listed in the review workbook.";
        ActiveRunMessage.Text = message;
        PreviewInfo.Text = PreviewMessage(activeRun);
        PreviewBanner.Visibility = PreviewInfo.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        bool active = IsActiveStatus(status);
        int total = progress.Number("tasks_total", progress.Number("total"));
        int completed = Math.Clamp(progress.Number("tasks_done", progress.Number("completed")), 0, Math.Max(total, 0));
        int pages = status == "planning" ? progress.Number("pages") : 0;
        int page = progress.Number("page");
        bool pageKnown = page > 0 && page <= pages;
        // A page is a position in the checklist, never a count of approved cells.
        int maximum = !active ? summary.Number("required_cells") : pageKnown ? pages : total;
        int value = !active ? ReviewOnly(activeRun) ? 0 : summary.Number("verified_cells") : pageKnown ? page - 1 : completed;
        ActiveRunProgress.Visibility = active || maximum > 0 ? Visibility.Visible : Visibility.Collapsed;
        ActiveRunProgress.IsIndeterminate = active && maximum <= 0;
        ActiveRunProgress.Maximum = Math.Max(maximum, 1);
        ActiveRunProgress.Value = Math.Clamp(value, 0, Math.Max(0, maximum));
        string scope = string.Join(" · ", new[] { progress.Text("company"), progress.Text("branch") }
            .Where(value => value.Length > 0));
        string counts = !active ? ResultCounts(activeRun) :
            pageKnown ? $"Template page {page:N0} of {pages:N0}  ·  AI figures pending verification" :
            total > 0 ? $"{completed:N0} of {total:N0}  ·  {100.0 * completed / total:0}% of this step" : "";
        if (!active) scope = "";
        string deadline = active && progress.Number("timeout_seconds") > 0
            ? $"Request timeout {progress.Number("timeout_seconds"):N0} s" : "";
        ActiveRunCount.Text = string.Join("  ·  ", new[] { scope, counts, deadline }.Where(value => value.Length > 0));
        RenderRunActivity(status, message, completed, total);
        RefreshAuditAvailability();
    }

    private string? SelectedHistoryId => (HistoryGrid.SelectedItem as HistoryRow)?.RunId;

    private static string PlanningSelectionMessage(JsonNode? record) => record?["planning_selection"].Text("status") switch
    {
        "measured" => "\nEvidence layout was measured against the selected models. Starting inventory requests fit their reported context limits.",
        "unknown" => "\nAutomatic context measurement was unavailable. The audit retains the saved evidence-page setting.",
        _ => ""
    };

    // Navigation and an immediate report action can request the same list.
    // Both must wait for the rows before reading the current selection.
    private Task? historyRefresh;
    private Task RefreshHistoryAsync() =>
        historyRefresh is { IsCompleted: false } pending ? pending : historyRefresh = ReadHistoryRowsAsync();

    private async Task ReadHistoryRowsAsync()
    {
        loadingHistory = true;
        RefreshAuditAvailability();
        var client = engine;
        try
        {
            JsonObject reply = await RequestAsync("history.list");
            if (closing || !ReferenceEquals(client, engine)) return;
            var rows = reply["runs"].Entries().Select(RunRow).Where(row => row.RunId.Length > 0).ToArray();
            string? selected = SelectedHistoryId;
            // Replacing WPF rows raises SelectionChanged twice. Those
            // programmatic events must not start an unawaited details read or
            // clear a freshly withheld report after a rejected recheck.
            replacingHistoryRows = true;
            try
            {
                HistoryGrid.ItemsSource = rows;
                HistoryGrid.Visibility = rows.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
                HistoryEmpty.Visibility = rows.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
                HistoryGrid.SelectedItem = rows.FirstOrDefault(row => row.RunId == selected);
            }
            finally { replacingHistoryRows = false; }
            if (SelectedHistoryId is string current) await LoadHistoryDetailsAsync(current);
            else ClearHistoryDetails();
        }
        finally
        {
            loadingHistory = false;
            RefreshAuditAvailability();
        }
    }

    private static HistoryRow RunRow(JsonNode run)
    {
        string created = run.Text("created_at");
        if (DateTimeOffset.TryParse(created, CultureInfo.InvariantCulture, DateTimeStyles.None, out var time))
        {
            created = time.LocalDateTime.ToString("g", CultureInfo.CurrentCulture);
        }
        var summary = run["summary"];
        string templateName = PathName(run.Text("template_path"));
        if (run.Flag("model_acceptance"))
        {
            templateName = "Configured-model sample";
        }
        else if (run.Flag("demonstration"))
        {
            templateName = "Sample · " + templateName;
        }
        else if (run.Text("preview_of").Length > 0)
        {
            templateName = "Local copy · " + templateName;
        }
        return new HistoryRow(run.Text("run_id"), templateName, created,
            StatusLabel(run),
            summary.NumberText("verified_cells", "—"), summary.NumberText("unresolved_cells", "—"), AuditModeLabel(run));
    }

    private async void HistorySelection_Changed(object sender, SelectionChangedEventArgs args)
    {
        if (replacingHistoryRows) return;
        string? runId = SelectedHistoryId;
        ClearHistoryDetails();
        if (runId is not null && ready)
        {
            await ExecuteUiAsync(() => LoadHistoryDetailsAsync(runId));
            QueueBehavior("action", "history", "history_review");
        }
    }

    private void ClearHistoryDetails()
    {
        historyDetailsRevision++;
        clearHistoryReview?.Invoke();
        historyRun = null;
        RunDetailsCard.Visibility = Visibility.Collapsed;
        ReportsList.ItemsSource = Array.Empty<ReportRow>();
        correctionRevision++; correctionLoadedRun = ""; correctionEntries = [];
        correctionReviews.ItemsSource = Array.Empty<CorrectionEntry>();
        correctionDetails.Text = ""; correctionConfirmed.IsChecked = false;
        RefreshAvailability();
    }

    private async Task LoadHistoryDetailsAsync(string runId)
    {
        long revision = ++historyDetailsRevision;
        var client = engine;
        JsonObject record = await RequestAsync("run.details", RunParams(runId));
        if (closing || !ReferenceEquals(client, engine) || SelectedHistoryId != runId || revision != historyDetailsRevision)
        {
            return;
        }
        record["run_id"] ??= runId;
        // Replacing report rows fires SelectionChanged and discards the worksheet
        // filter, current comparison and report review. Keep them only for the
        // exact same audit snapshot. A recheck can reuse a previous report path.
        bool unchanged = JsonNode.DeepEquals(historyRun, record);
        string previousReport = CorrectionRunId == runId ? CorrectionReportPath : "";
        historyRun = record;
        RunDetailsCard.Visibility = Visibility.Visible;
        HistoryDetailsTitle.Text = $"{PathName(record.Text("template_path"))} · {StatusLabel(record)}";
        var guidance = StopGuidance(record);
        HistoryDetailsSummary.Text = string.Join(Environment.NewLine, new[]
        {
            record.Flag("model_acceptance") ? "Configured-model acceptance sample using synthetic data." :
                record.Flag("demonstration") ? "Offline sample audit using synthetic data." : "",
            AuditModeLabel(record),
            record.Text("preview_of").Length > 0 ? "Local copy prepared before AI checks. Manage the AI audit separately in History." : "",
            ResultCounts(record),
            PreviewMessage(record),
            guidance.Title,
            guidance.Detail.Length > 0 ? guidance.Detail : record["progress"].Text("message", record.Text("message")),
            PlanningSelectionMessage(record).Trim(),
            record.Text("result_workbook").Length == 0 ? "" : ResultKind(record) switch
            {
                "review" => "No filled template was produced. Open the review list to check missing evidence.",
                "summary" => "Open the branch summary to find each branch’s results and unresolved items.",
                _ => "Open the workbook and check the Audit status tab."
            },
        }.Where(line => !string.IsNullOrWhiteSpace(line)));

        var reports = record["reports"].Entries().Select(item => item.TextValue(item.Text("path")))
            .Where(path => path.Length > 0).Select(path => new ReportRow(path, PathName(path))).ToArray();
        if (!unchanged || !ReportsList.Items.OfType<ReportRow>().SequenceEqual(reports))
        {
            string filter = comparisonSheet.Text;
            ReportsList.ItemsSource = reports;
            ReportsList.SelectedItem = reports.FirstOrDefault(r => r.Path == previousReport);
            if (previousReport.Length > 0 && previousReport == CorrectionReportPath) comparisonSheet.Text = filter;
        }
        ReportsList.Visibility = reports.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        ReportsEmpty.Visibility = reports.Length == 0 ? Visibility.Visible : Visibility.Collapsed;

        var issues = record["issues"].Entries().Select(item => new IssueRow(
            JsonFields.Label(item.Text("category")),
            string.Join("!", new[] { item.Text("sheet"), item.Text("cell") }.Where(value => value.Length > 0)),
            item.Text("reason", item.Text("message")))).ToArray();
        if (!unchanged || IssuesGrid.ItemsSource is null) IssuesGrid.ItemsSource = issues;
        IssuesGrid.Visibility = issues.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        IssuesEmpty.Visibility = issues.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        RunDetailsJson.Text = record.ToJsonString(JsonFields.Indented);
        RefreshAvailability();
        // A refresh must never grant approval. Keep the existing check only
        // while both the report and the reviewed correction are unchanged.
        if (unchanged && correctionConfirmed.IsChecked == true && SelectedCorrection is { } reviewed)
        {
            long prior = correctionRevision;
            var result = await RequestAsync("corrections.list", RunParams(runId));
            if (closing || !ReferenceEquals(client, engine) || revision != historyDetailsRevision ||
                prior != correctionRevision || SelectedHistoryId != runId || reviewed != SelectedCorrection) return;
            var reviews = result["reviews"].Entries().ToArray();
            if (reviews.Length == correctionEntries.Length &&
                reviews.Zip(correctionEntries).All(pair => JsonNode.DeepEquals(pair.First, pair.Second.Value))) return;
            correctionConfirmed.IsChecked = false;
        }
        await RefreshCorrectionsAsync();
    }

    private static string ResultCounts(JsonObject? run)
    {
        string counts = FormatCounts(run?["summary"]);
        if (run?["filled_cells"] is null || run.Text("status") is not ("partial" or "verified")) return counts;
        return $"{Metric(run, "filled_cells")} filled" + (counts.Length > 0 ? "  ·  " + counts : "");
    }

    private static string FormatCounts(JsonNode? summary)
    {
        if (summary is null)
        {
            return "";
        }
        string verified = summary.NumberText("verified_cells");
        string unresolved = summary.NumberText("unresolved_cells");
        string required = summary.NumberText("required_cells");
        return string.Join("  ·  ", new[]
        {
            verified.Length > 0 ? $"{verified} verified" : "",
            unresolved.Length > 0 ? $"{unresolved} unresolved" : "",
            required.Length > 0 ? $"{required} required" : "",
            summary.Number("no_matching_cells") > 0 ? $"{summary.Number("no_matching_cells"):N0} with no matches" : "",
        }.Where(value => value.Length > 0));
    }

    private void ReportSelection_Changed(object sender, SelectionChangedEventArgs args)
    {
        clearHistoryReview?.Invoke();
        correctionConfirmed.IsChecked = false;
        OpenReportButton.IsEnabled = ReportsList.SelectedItem is ReportRow;
        RefreshCorrectionAvailability();
    }

    private async void OpenReport_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() =>
        {
            if (ReportsList.SelectedItem is ReportRow report)
            {
                OpenLocalItem(report.Path, directory: false);
                QueueBehavior("action", "reports", "report_open");
            }
            return Task.CompletedTask;
        });

    private async void OpenActiveOutput_Click(object sender, RoutedEventArgs args) =>
        await OpenOutputAsync(activeRun);

    private async void HistoryOpenOutput_Click(object sender, RoutedEventArgs args) =>
        await OpenOutputAsync(historyRun);

    private Task OpenOutputAsync(JsonObject? run) => ExecuteUiAsync(() =>
    {
        OpenLocalItem(run.Text("result_dir", run.Text("output_dir")), directory: true);
        return Task.CompletedTask;
    });
}
