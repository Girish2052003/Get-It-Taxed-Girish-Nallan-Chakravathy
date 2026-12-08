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
    private long historyDetailsRevision;
    private bool startingRun;
    private bool loadingHistory;
    private readonly HashSet<string> changingRuns = new(StringComparer.Ordinal);

    private sealed record HistoryRow(string RunId, string TemplateName, string CreatedAt, string StatusLabel,
                                     string Verified, string Unresolved);
    private sealed record ReportRow(string Path, string Display);
    private sealed record IssueRow(string Category, string Location, string Reason);

    private static bool IsActiveStatus(string status) =>
        status is "queued" or "indexing" or "planning" or "running";

    private static bool CanResumeStatus(string status) =>
        status is "cancelled" or "interrupted" or "failed" or "partial" or "waiting";

    private bool TrackedAuditActive => IsActiveStatus(activeRun.Text("status")) || IsActiveStatus(historyRun.Text("status"));

    private static JsonObject RunParams(string runId) => new() { ["run_id"] = runId };

    private static string PathName(string path) => string.IsNullOrWhiteSpace(path) ? "—" : Path.GetFileName(path);

    private void RefreshAuditAvailability()
    {
        bool enabled = ready && !closing && !memoryBusy;
        StartAuditButton.IsEnabled = enabled && !startingRun && !TrackedAuditActive;
        StartDemoButton.IsEnabled = enabled && !startingRun && !TrackedAuditActive;
        bool modelSampleReady = HasSavedAuditRoles();
        StartModelSampleButton.IsEnabled = enabled && !startingRun && !TrackedAuditActive && !savingSettings && !runningModelProbe && modelSampleReady;
        ModelSampleHint.Text = modelSampleReady
            ? "Use the saved model roles and request budget to interpret synthetic data. The saved branch reports are checked against known results."
            : "Add profiles in AI providers and save the planner, verifier and repair selections in Runtime settings.";
        RefreshHistoryButton.IsEnabled = enabled && !loadingHistory;
        RefreshAuditButton.IsEnabled = enabled && activeRunId is not null;
        OpenActiveOutputButton.IsEnabled = activeRun.Text("output_dir").Length > 0;
        HistoryOpenOutputButton.IsEnabled = historyRun.Text("output_dir").Length > 0;

        bool activeMutable = enabled && activeRunId is not null && !changingRuns.Contains(activeRunId);
        string activeStatus = activeRun.Text("status");
        CancelAuditButton.IsEnabled = activeMutable && IsActiveStatus(activeStatus);
        ResumeAuditButton.IsEnabled = activeMutable && CanResumeStatus(activeStatus);

        string historyId = historyRun.Text("run_id");
        bool historyMutable = enabled && historyId.Length > 0 && !changingRuns.Contains(historyId);
        string historyStatus = historyRun.Text("status");
        HistoryCancelButton.IsEnabled = historyMutable && IsActiveStatus(historyStatus);
        HistoryResumeButton.IsEnabled = historyMutable && CanResumeStatus(historyStatus);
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

    private async void StartAudit_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(StartAuditAsync, StartAuditButton);

    private async void StartDemo_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => StartRunAsync("demo.start"), StartDemoButton);

    private async void StartModelSample_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => StartRunAsync("models.acceptance.start"), StartModelSampleButton);

    private Task StartAuditAsync()
    {
        string template = TemplatePath.Text;
        string source = SourcePath.Text;
        string output = OutputPath.Text;
        string plan = PlanPath.Text;
        return StartRunAsync("audit.start", () => Task.Run(() => BuildAuditParameters(template, source, output, plan)));
    }

    private static JsonObject BuildAuditParameters(string templatePath, string sourcePath, string outputPath, string planPath)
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
            ["template_path"] = template,
            ["source_path"] = Path.GetFullPath(source),
            ["output_dir"] = Path.GetFullPath(output),
        };
        if (!string.IsNullOrWhiteSpace(planPath))
        {
            parameters["plan_path"] = RequireFile(planPath, "Choose an existing audit plan or clear the plan path.");
        }
        return parameters;
    }

    private async Task StartRunAsync(string method, Func<Task<JsonObject>>? getParameters = null)
    {
        if (startingRun || TrackedAuditActive)
        {
            return;
        }
        startingRun = true;
        RefreshAuditAvailability();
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
            activeRun = new JsonObject
            {
                ["run_id"] = runId,
                ["status"] = "queued",
                ["output_dir"] = response.Text("output_dir", parameters.Text("output_dir")),
                ["demonstration"] = method == "demo.start",
                ["model_acceptance"] = method == "models.acceptance.start",
            };
            RenderActiveRun();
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

    private async void RefreshAudit_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RefreshRunAsync(activeRunId), RefreshAuditButton);

    private async void RefreshHistory_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RefreshHistoryAsync(), RefreshHistoryButton);

    private async Task ChangeRunAsync(string action, string? runId)
    {
        if (runId is null || !changingRuns.Add(runId))
        {
            return;
        }
        RefreshAuditAvailability();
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
                activeRun ??= RunParams(runId);
                activeRun["status"] = "queued";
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
        finally
        {
            changingRuns.Remove(runId);
        }
    }

    private async Task RefreshRunAsync(string? runId)
    {
        if (string.IsNullOrEmpty(runId))
        {
            return;
        }
        long revision = activeEventRevision;
        JsonObject snapshot = await RequestAsync("audit.status", RunParams(runId));
        snapshot["run_id"] ??= runId;
        if (activeRunId == runId && (revision == activeEventRevision || !IsActiveStatus(snapshot.Text("status"))))
        {
            activeRun = snapshot;
            RenderActiveRun();
        }
        if (SelectedHistoryId == runId)
        {
            await LoadHistoryDetailsAsync(runId);
        }
    }

    private void ApplyEngineEvent(EngineEvent signal)
    {
        string? runId = signal.RunId;
        if (string.IsNullOrEmpty(runId))
        {
            return;
        }
        bool terminal = signal.Name is "run.completed" or "run.failed" or "run.cancelled";
        if (activeRunId == runId && activeRun is not null)
        {
            activeEventRevision++;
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
                activeRun.Remove("progress");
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
        ActiveRunCard.Visibility = Visibility.Visible;
        string status = activeRun.Text("status");
        JsonNode? progress = activeRun?["progress"];
        JsonNode? summary = activeRun?["summary"];
        ActiveRunTitle.Text = activeRun.Flag("model_acceptance") ? "Configured-model sample" :
            activeRun.Flag("demonstration") ? "Offline sample audit" : "Current run";
        ActiveRunStatus.Text = JsonFields.Label(status);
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
        ActiveRunMessage.Text = message;
        int total = progress.Number("total");
        int completed = Math.Clamp(progress.Number("completed"), 0, Math.Max(total, 0));
        ActiveRunProgress.IsIndeterminate = IsActiveStatus(status) && total <= 0;
        ActiveRunProgress.Maximum = Math.Max(total, 1);
        ActiveRunProgress.Value = total > 0 ? completed : status is "verified" or "partial" ? 1 : 0;
        string scope = string.Join(" · ", new[] { progress.Text("company"), progress.Text("branch") }
            .Where(value => value.Length > 0));
        string counts = total > 0 ? $"{completed:N0} of {total:N0}" : FormatCounts(summary);
        ActiveRunCount.Text = string.Join("  ·  ", new[] { scope, counts }.Where(value => value.Length > 0));
        RefreshAvailability();
    }

    private string? SelectedHistoryId => (HistoryGrid.SelectedItem as HistoryRow)?.RunId;

    private async Task RefreshHistoryAsync()
    {
        if (loadingHistory)
        {
            return;
        }
        loadingHistory = true;
        RefreshAuditAvailability();
        try
        {
            JsonObject reply = await RequestAsync("history.list");
            var rows = reply["runs"].Entries().Select(RunRow).Where(row => row.RunId.Length > 0).ToArray();
            string? selected = SelectedHistoryId;
            HistoryGrid.ItemsSource = rows;
            HistoryGrid.Visibility = rows.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
            HistoryEmpty.Visibility = rows.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
            HistoryGrid.SelectedItem = rows.FirstOrDefault(row => row.RunId == selected);
        }
        finally
        {
            loadingHistory = false;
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
        return new HistoryRow(run.Text("run_id"), templateName, created,
            JsonFields.Label(run.Text("status")),
            summary.NumberText("verified_cells", "—"), summary.NumberText("unresolved_cells", "—"));
    }

    private async void HistorySelection_Changed(object sender, SelectionChangedEventArgs args)
    {
        string? runId = SelectedHistoryId;
        historyRun = null;
        RunDetailsCard.Visibility = Visibility.Collapsed;
        RefreshAuditAvailability();
        if (runId is not null && ready)
        {
            await ExecuteUiAsync(() => LoadHistoryDetailsAsync(runId));
        }
    }

    private async Task LoadHistoryDetailsAsync(string runId)
    {
        long revision = ++historyDetailsRevision;
        JsonObject record = await RequestAsync("run.details", RunParams(runId));
        if (SelectedHistoryId != runId || revision != historyDetailsRevision)
        {
            return;
        }
        record["run_id"] ??= runId;
        historyRun = record;
        RunDetailsCard.Visibility = Visibility.Visible;
        HistoryDetailsTitle.Text = $"{PathName(record.Text("template_path"))} · {JsonFields.Label(record.Text("status"))}";
        HistoryDetailsSummary.Text = string.Join(Environment.NewLine, new[]
        {
            record.Flag("model_acceptance") ? "Configured-model acceptance sample using synthetic data." :
                record.Flag("demonstration") ? "Offline sample audit using synthetic data." : "",
            FormatCounts(record["summary"]),
            record["progress"].Text("message", record.Text("message")),
            record.Text("run_id"),
        }.Where(line => !string.IsNullOrWhiteSpace(line)));

        var reports = record["reports"].Entries().Select(item => item.TextValue(item.Text("path")))
            .Where(path => path.Length > 0).Select(path => new ReportRow(path, PathName(path))).ToArray();
        ReportsList.ItemsSource = reports;
        ReportsList.Visibility = reports.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        ReportsEmpty.Visibility = reports.Length == 0 ? Visibility.Visible : Visibility.Collapsed;

        var issues = record["issues"].Entries().Select(item => new IssueRow(
            JsonFields.Label(item.Text("category")),
            string.Join("!", new[] { item.Text("sheet"), item.Text("cell") }.Where(value => value.Length > 0)),
            item.Text("reason", item.Text("message")))).ToArray();
        IssuesGrid.ItemsSource = issues;
        IssuesGrid.Visibility = issues.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        IssuesEmpty.Visibility = issues.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        RunDetailsJson.Text = record.ToJsonString(JsonFields.Indented);
        RefreshAvailability();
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
        }.Where(value => value.Length > 0));
    }

    private void ReportSelection_Changed(object sender, SelectionChangedEventArgs args) =>
        OpenReportButton.IsEnabled = ReportsList.SelectedItem is ReportRow;

    private async void OpenReport_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() =>
        {
            if (ReportsList.SelectedItem is ReportRow report)
            {
                OpenLocalItem(report.Path, directory: false);
            }
            return Task.CompletedTask;
        });

    private async void OpenActiveOutput_Click(object sender, RoutedEventArgs args) =>
        await OpenOutputAsync(activeRun);

    private async void HistoryOpenOutput_Click(object sender, RoutedEventArgs args) =>
        await OpenOutputAsync(historyRun);

    private Task OpenOutputAsync(JsonObject? run) => ExecuteUiAsync(() =>
    {
        OpenLocalItem(run.Text("output_dir"), directory: true);
        return Task.CompletedTask;
    });
}
