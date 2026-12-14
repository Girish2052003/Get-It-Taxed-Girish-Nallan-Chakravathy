using Avalonia.Controls;
using Avalonia.Threading;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly TextBox templatePath = Input(), sourcePath = Input(), outputPath = Input(), planPath = Input();
    private readonly TextBlock auditStatus = Hint("Choose the current master and SOURCE folder to begin.");
    private readonly TextBox auditActivity = Readout(), historyDetails = Readout();
    private readonly ListBox historyList = new() { MinHeight = 130, MaxHeight = 300 };
    private readonly ListBox reportList = new() { MinHeight = 65, MaxHeight = 180 };
    private readonly TextBlock historySummary = Hint("");
    private readonly TextBlock historyEmpty = Hint("No saved audits yet. Choose New audit to start one.");
    private readonly StackPanel selectedAuditPanel = new() { Spacing = 14, IsVisible = false };
    private readonly TextBox baselinePath = Input(), baselineCompany = Input(), baselineBranch = Input(), baselineStart = Input(), baselineEnd = Input();
    private readonly CheckBox baselineConfirmed = Check("This workbook is independently accepted for the company, branch and period entered here.");
    private readonly TextBlock baselineResult = Hint("");
    private JsonObject activeRun = new(), selectedRun = new();
    private string? baselineReceipt;
    private long historyRevision;
    private bool refreshingHistory;
    private bool changingRun;
    private long activeGeneration, activeRequestRevision;
    private Func<Task>? beforeApplyProbeSnapshot;
    private sealed record HistoryItem(string Id, string Description) { public override string ToString() => Description; }
    private sealed record ReportItem(string Path) { public override string ToString() => System.IO.Path.GetFileName(Path); }

    private void BuildAuditPage()
    {
        var page = Page("Audit", "Start an audit", "Choose your template, the files to check and where to save your report.");
        BuildAuditModePanel(page);
        var input = Section(page, "Audit files");
        FileField(input, "Master template", templatePath, false, "*.xlsx", "*.xlsm", "*.xltx");
        FileField(input, "Source folder (includes subfolders)", sourcePath, true);
        BuildAuditDiscovery(input, templatePath);
        FileField(input, "Output folder", outputPath, true);
        var advanced = new StackPanel { Spacing = 8 };
        FileField(advanced, "Reviewed plan file", planPath, false, "*.json");
        input.Children.Add(new Expander { Header = "Optional reviewed plan", Content = advanced });
        var buttons = Row(input);
        Action(buttons, "Start audit", () => StartRunAsync("audit.start"), () => Idle && !localJobRunning);
        var practice = OptionalSection(input, "Try a sample audit", "The demo runs offline. Testing uses your chosen models and sample files.");
        var practiceButtons = Row(practice);
        Action(practiceButtons, "Run offline demonstration", () => StartRunAsync("demo.start"), () => Idle);
        Action(practiceButtons, "Test configured models", () => StartRunAsync("models.acceptance.start"), () => Idle);
        var progress = Section(page, "Audit progress");
        progress.Children.Add(auditStatus);
        progress.Children.Add(aliaAuditProgress);
        var operations = Row(progress);
        Action(operations, "Cancel audit", () => ChangeRunAsync("audit.cancel", activeRun.Text("run_id")), () => ready && IsActiveRun(activeRun.Text("status")));
        Action(operations, "Resume or recheck audit", () => ChangeRunAsync("audit.resume", activeRun.Text("run_id")), () => Idle && CanResume(activeRun.Text("status")));
        Action(operations, "Refresh status", RefreshActiveAsync);
        Action(operations, "Choose models for this audit", () => NavigateAsync("Providers"),
            () => ready && (RunIsBusy(activeRun) || AuditModelRouting.IsPaused(activeRun)));
        Action(operations, "Open output folder", () => { OpenLocal(activeRun.Text("output_dir")); return Task.CompletedTask; }, () => ready && Directory.Exists(activeRun.Text("output_dir")));
        BuildScopedCancellation(progress, () => activeRun.Text("run_id"));
        OptionalSection(progress, "Activity log").Children.Add(auditActivity);
        progress.Children.Add(Hint("Rechecking uses your current verifier and the remaining audit limits."));
        refreshers["Audit"] = RefreshActiveAsync;
    }

    private async Task StartRunAsync(string method)
    {
        if (changingRun) throw new InvalidOperationException("An audit start or state change is already in progress.");
        changingRun = true; long generation = ++activeGeneration; activeRequestRevision++; var client = engine;
        auditPreferences.IsEnabled = false;
        RefreshActions();
        try
        {
        var input = new JsonObject();
        if (method == "audit.start")
        {
            string mode = SelectedAuditMode;
            var preference = await SelectedAuditPreferencesAsync(mode, Text(planPath).Length > 0);
            if (preference is not null) input["preference_scope"] = preference;
            input["execution_mode"] = mode;
            input["template_path"] = RequireFile(templatePath, "master template");
            if (!Directory.Exists(Text(sourcePath))) throw new InvalidOperationException("Choose an existing SOURCE folder.");
            if (Text(outputPath).Length == 0) throw new InvalidOperationException("Choose an output folder.");
            input["source_path"] = Path.GetFullPath(Text(sourcePath)); input["output_dir"] = Path.GetFullPath(Text(outputPath));
            AddAuditSources(input, WsText(extraSourceFolders));
            if (Text(planPath).Length > 0) input["plan_path"] = RequireFile(planPath, "reviewed plan");
        }
        var result = await RequestAsync(method, input);
        if (generation != activeGeneration || !ReferenceEquals(engine, client)) return;
        string id = result.Text("run_id");
        if (id.Length == 0) throw new InvalidOperationException("The engine did not return an audit identifier.");
        if (method == "audit.start") ClearAuditPreferences();
        activeRequestRevision++; activeRun = new JsonObject { ["run_id"] = id, ["status"] = "queued" };
        aliaLastStartedMode = SetQueuedAuditMode(activeRun, method, input);
        aliaAuditProgress.Text = "";
        auditActivity.Text = ""; RenderAudit(); await RefreshActiveAsync(); await RefreshHistoryAsync();
        }
        finally { changingRun = false; auditPreferences.IsEnabled = true; RefreshActions(); }
    }

    private async Task ChangeRunAsync(string method, string id)
    {
        if (id.Length == 0) throw new InvalidOperationException("Choose an audit first.");
        if (method == "audit.resume" && !Idle) throw new InvalidOperationException("Wait for the current audit or background operation to finish before resuming or rechecking.");
        if (changingRun) throw new InvalidOperationException("An audit start or state change is already in progress.");
        changingRun = true; long generation = ++activeGeneration; activeRequestRevision++; var client = engine;
        RefreshActions();
        try
        {
        await RequestAsync(method, new JsonObject { ["run_id"] = id });
        if (generation != activeGeneration || !ReferenceEquals(engine, client)) return;
        activeRequestRevision++;
        activeRun = activeRun.Text("run_id") == id ? (JsonObject)activeRun.DeepClone() : selectedRun.Text("run_id") == id ? (JsonObject)selectedRun.DeepClone() : new JsonObject { ["run_id"] = id };
        activeRun["status"] = method == "audit.resume" ? "queued" : "cancelling";
        await RefreshActiveAsync(); await RefreshHistoryAsync();
        }
        catch (Exception) when (method == "audit.resume")
        {
            // Current report acceptance can change before a retained-input
            // rejection. Do not leave an earlier verified snapshot displayed.
            if (generation == activeGeneration && ReferenceEquals(engine, client))
            {
                try
                {
                    if (activeRun.Text("run_id") == id) await RefreshActiveAsync();
                    await RefreshHistoryAsync();
                    if ((historyList.SelectedItem as HistoryItem)?.Id == id) await LoadHistoryAsync(id);
                }
                catch (Exception) { }
            }
            throw;
        }
        finally { changingRun = false; RefreshActions(); }
    }
    private async Task RefreshActiveAsync()
    {
        string id = activeRun.Text("run_id"); if (id.Length == 0) return;
        long generation = activeGeneration, revision = ++activeRequestRevision; var client = engine;
        var snapshot = await RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
        if (probe && beforeApplyProbeSnapshot is { } observer) await observer();
        if (generation != activeGeneration || revision != activeRequestRevision || activeRun.Text("run_id") != id || !ReferenceEquals(client, engine)) return;
        activeRun = snapshot;
        activeRun["run_id"] ??= id; RenderAudit();
    }
    private void ApplyEvent(EngineEvent signal)
    {
        ObserveBehaviorAuditOutcome(signal);
        if (signal.RunId is not null && signal.RunId == activeRun.Text("run_id"))
        {
            string learned = AliaProgressMessage(signal);
            if (learned.Length > 0) aliaAuditProgress.Text = learned;
            string message = learned.Length > 0 ? learned : signal.Data.Text("message", signal.Data.Text("reason"));
            if (message.Length > 0)
            {
                var lines = ((auditActivity.Text ?? "") + Environment.NewLine + message).Split(Environment.NewLine);
                auditActivity.Text = string.Join(Environment.NewLine, lines.TakeLast(150));
            }
            if (signal.Name is "run.completed" or "run.failed" or "run.cancelled" or "run.waiting")
                Dispatcher.UIThread.Post(async () => await RunUiAsync(async () => { await RefreshActiveAsync(); await RefreshHistoryAsync(); }));
            else if (signal.Name == "progress") auditStatus.Text = message;
        }
    }
    private static string Summary(JsonObject record)
    {
        var summary = record["summary"];
        return AuditModeLabel(record) + Environment.NewLine + $"{JsonFields.Label(record.Text("status", "unknown"))} · {summary.NumberText("verified_cells", "—")} verified cells · " +
            $"{summary.NumberText("unresolved_cells", "—")} unresolved · {summary.NumberText("branches", "—")} branches · {summary.NumberText("repairs", "—")} repairs" +
            PlanningSelectionMessage(record);
    }
    private static string PlanningSelectionMessage(JsonNode? record) => record?["planning_selection"].Text("status") switch
    {
        "measured" => "\nEvidence layout was measured against the selected models. Starting inventory requests fit their reported context limits.",
        "unknown" => "\nAutomatic context measurement was unavailable. The audit retains the saved evidence-page setting.",
        _ => ""
    };
    private void RenderAudit()
    {
        checkLiveReview?.Invoke();
        auditStatus.Text = Summary(activeRun) + Environment.NewLine + activeRun["progress"].Text("message", activeRun.Text("message"));
        RefreshActions();
    }

    private void BuildHistoryPage()
    {
        var page = Page("History", "Audit history", "Select an audit to see reports, review results or continue your work.");
        foreach (var listBox in new[] { historyList, reportList })
        {
            listBox.SetValue(ScrollViewer.HorizontalScrollBarVisibilityProperty, Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled);
            listBox.ItemTemplate = new Avalonia.Controls.Templates.FuncDataTemplate<object>((row, _) =>
                new TextBlock { Text = row?.ToString(), TextWrapping = Avalonia.Media.TextWrapping.Wrap });
        }
        var list = Section(page, "Saved audits"); Action(Row(list), "Refresh history", RefreshHistoryAsync); list.Children.Add(historyList);
        historyEmpty.IsVisible = false;
        list.Children.Add(historyEmpty);
        page.Children.Add(selectedAuditPanel);
        historyList.SelectionChanged += async (_, _) =>
        {
            if (!refreshingHistory) selectedAuditPanel.IsVisible = false;
            if (!refreshingHistory && ready && historyList.SelectedItem is HistoryItem row)
                await RunUiAsync(async () => { clearHistoryReview?.Invoke(); await LoadHistoryAsync(row.Id); QueueBehavior("action", "history", "history_review"); });
        };
        var details = Section(selectedAuditPanel, "Selected audit"); details.Children.Add(historySummary); details.Children.Add(reportList);
        BuildResultExport(details);
        var buttons = Row(details);
        Action(buttons, "Open selected report", () => { OpenLocal(SelectedReport()); QueueBehavior("action", "reports", "report_open"); return Task.CompletedTask; }, () => ready && reportList.SelectedItem is ReportItem);
        Action(buttons, "Open audit folder", () => { OpenLocal(selectedRun.Text("output_dir")); return Task.CompletedTask; }, () => ready && Directory.Exists(selectedRun.Text("output_dir")));
        Action(buttons, "Resume or recheck selected audit", () => ChangeRunAsync("audit.resume", selectedRun.Text("run_id")), () => Idle && CanResume(selectedRun.Text("status")));
        Action(buttons, "Choose models for selected audit", () => SelectRetainedModelsAsync(selectedRun.Text("run_id")),
            () => Idle && !savingSettings && AuditModelRouting.IsPaused(selectedRun));
        Action(buttons, "Cancel this audit", () => ChangeRunAsync("audit.cancel", selectedRun.Text("run_id")), () => ready && IsActiveRun(selectedRun.Text("status")));
        Action(buttons, "Export diagnostics…", ExportDiagnosticsAsync);
        details.Children.Add(new Expander { Header = "Issues, saved evidence and run details", Content = historyDetails });
        reportList.SelectionChanged += (_, _) => { clearHistoryReview?.Invoke(); ResetComparisonSelection(); RefreshActions(); };
        var baseline = OptionalSection(selectedAuditPanel, "Compare with an approved report", "Choose reports for the same company, branch and period. Comparing reports leaves the audit status unchanged.");
        FileField(baseline, "Accepted workbook", baselinePath, false, "*.xlsx", "*.xlsm", "*.xltx");
        Field(baseline, "Company", baselineCompany); Field(baseline, "Branch (blank for all)", baselineBranch);
        Field(baseline, "Period start (YYYY-MM-DD)", baselineStart); Field(baseline, "Period end (YYYY-MM-DD)", baselineEnd);
        baseline.Children.Add(baselineConfirmed);
        var compare = Row(baseline);
        Action(compare, "Compare every cell", CompareBaselineAsync, () => Idle && reportList.SelectedItem is ReportItem);
        Action(compare, "Open comparison receipt", () => { OpenLocal(baselineReceipt!); return Task.CompletedTask; }, () => baselineReceipt is not null && File.Exists(baselineReceipt));
        baseline.Children.Add(baselineResult); BuildComparisonHistory(baseline); refreshers["History"] = RefreshHistoryAsync;
        BuildCorrectionPanel(selectedAuditPanel);
    }
    private async Task SelectRetainedModelsAsync(string id)
    {
        if (!Idle) throw new InvalidOperationException("Finish the active audit before selecting another retained audit.");
        changingRun = true; long generation = ++activeGeneration; activeRequestRevision++; var client = engine;
        RefreshActions();
        try
        {
            var snapshot = await RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
            if (snapshot.Text("run_id") != id || !AuditModelRouting.IsPaused(snapshot)) throw new InvalidOperationException("This selected audit is no longer paused and resumable.");
            if (generation != activeGeneration || !ReferenceEquals(client, engine)) return;
            activeRun = snapshot; RenderAudit(); await NavigateAsync("Providers");
            ShowNotice("Selected retained audit " + id + " (" + snapshot.Text("status") + "). Apply models and resume when ready; its execution limits remain retained.");
        }
        finally { changingRun = false; RefreshActions(); }
    }
    private string SelectedReport() => (reportList.SelectedItem as ReportItem)?.Path ?? throw new InvalidOperationException("Select a generated report first.");
    // Navigation and an immediate report action can request the same list.
    // Both must wait for the rows before reading the current selection.
    private Task? historyRefresh;
    private Task RefreshHistoryAsync() =>
        historyRefresh is { IsCompleted: false } pending ? pending : historyRefresh = ReadHistoryRowsAsync();

    private async Task ReadHistoryRowsAsync()
    {
        refreshingHistory = true;
        try
        {
            string? selected = (historyList.SelectedItem as HistoryItem)?.Id;
            var response = await RequestAsync("history.list");
            var runs = response["runs"].Entries().OfType<JsonObject>().ToArray();
            string LocalTime(string stamp) => DateTimeOffset.TryParse(stamp, out var time)
                ? time.LocalDateTime.ToString("g", VisualCulture) : stamp;
            var rows = runs.Select(run => new HistoryItem(run.Text("run_id"),
                $"{LocalTime(run.Text("created_at"))} · {JsonFields.Label(run.Text("status"))} · {AuditModeLabel(run)} · " +
                (run.Flag("model_acceptance") ? "Configured-model sample" : run.Flag("demonstration") ? "Offline demonstration" : Path.GetFileName(run.Text("template_path"))))).ToArray();
            historyList.ItemsSource = rows; historyList.SelectedItem = rows.FirstOrDefault(row => row.Id == selected);
            historyEmpty.IsVisible = rows.Length == 0;
            historyList.IsVisible = rows.Length > 0;
            if (historyList.SelectedItem is null) selectedAuditPanel.IsVisible = false;
            if (activeRun.Text("run_id").Length == 0 && runs.FirstOrDefault(run => IsActiveRun(run.Text("status"))) is JsonObject active)
            { activeRun = (JsonObject)active.DeepClone(); RenderAudit(); }
        }
        finally { refreshingHistory = false; }
    }
    private async Task LoadHistoryAsync(string id)
    {
        long revision = ++historyRevision;
        var record = await RequestAsync("run.details", new JsonObject { ["run_id"] = id });
        if (revision != historyRevision || (historyList.SelectedItem as HistoryItem)?.Id != id) return;
        bool sameRun = CorrectionRunId == id;
        string previousReport = sameRun ? CorrectionReportPath : "";
        selectedRun = record; selectedRun["run_id"] ??= id;
        historySummary.Text = Summary(record) + Environment.NewLine + record.Text("message");
        historyDetails.Text = record.ToJsonString(JsonFields.Indented);
        reportList.ItemsSource = record["reports"].Entries().Select(report => new ReportItem(report.TextValue(report.Text("path")))).Where(r => r.Path.Length > 0).ToArray();
        var reports = reportList.ItemsSource!.Cast<ReportItem>();
        reportList.SelectedItem = sameRun ? reports.FirstOrDefault(r => r.Path == previousReport) : reports.FirstOrDefault();
        selectedAuditPanel.IsVisible = true;
        RefreshActions();
        await RefreshCorrectionsAsync();
    }
    private async Task CompareBaselineAsync()
    {
        if (baselineConfirmed.IsChecked is not true) throw new InvalidOperationException("Confirm the independently accepted scope before comparing.");
        string run = ReviewedRunId, report = SelectedReport(), owner = behaviorScope;
        if (run.Length == 0) throw new UserInputException("Refresh the selected audit.");
        var result = await RequestAsync("acceptance.compare", new JsonObject
        {
            ["run_id"] = selectedRun.Text("run_id"), ["report_path"] = SelectedReport(), ["baseline_path"] = RequireFile(baselinePath, "accepted workbook"),
            ["baseline_confirmed"] = true, ["expected_scope"] = new JsonObject { ["company"] = Text(baselineCompany),
                ["branch"] = Text(baselineBranch).Length == 0 ? null : Text(baselineBranch), ["period_start"] = Text(baselineStart), ["period_end"] = Text(baselineEnd) }
        }, TimeSpan.FromMinutes(10));
        if (owner != behaviorScope || run != ReviewedRunId || report != CorrectionReportPath) return;
        await LoadComparisonHistoryAsync(result.Text("receipt_sha256"));
        if (owner != behaviorScope || run != ReviewedRunId || report != CorrectionReportPath) return;
        baselineResult.Text = $"{JsonFields.Label(result.Text("status"))} · {result.NumberText("compared_cells")} cells checked · {result.NumberText("mismatch_count")} differences\n" +
            string.Join(Environment.NewLine, result["issues"].Entries().Select(issue => issue.Text("reason")));
    }
    private async Task ExportDiagnosticsAsync()
    {
        string? path = await SavePathAsync("Export local diagnostics", "Get-It-Taxed-Diagnostics.zip", "zip"); if (path is null) return;
        var result = await RequestAsync("diagnostics.export", new JsonObject { ["output_path"] = path }, TimeSpan.FromMinutes(5));
        ShowNotice("Diagnostics exported locally: " + result.Text("path", path));
    }
}
