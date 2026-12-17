using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Queue<string> activityLines = new();
    private string latestReply = "";
    private string activityRun = "", lastPhase = "", lastActivity = "";
    private int lastReceipt, firstCount, firstElapsed;
    private bool announceFinish;
    private long nextActivityPaint;

    private async Task RefreshCurrentCardAsync()
    {
        if (activeRunId is null || !ready || closing) return;
        RefreshAuditButton.IsEnabled = false;
        try { await RefreshRunAsync(activeRunId, refreshHistoryDetails: false, compact: true); }
        catch (Exception ex) when (IsUiException(ex)) { if (!closing) ShowNotice(UserMessage(ex), error: true); }
        finally { RefreshAuditAvailability(); }
    }

    private static void SetResultAction(Button button, JsonObject? run)
    {
        bool available = !RunIsBusy(run) && run.Text("status") is "verified" or "partial"
            && IsWorkbookInFolder(run.Text("result_workbook"), run.Text("result_dir"));
        button.Visibility = available ? Visibility.Visible : Visibility.Collapsed;
        button.Content = ResultKind(run) switch
        {
            "review" => "Open review list",
            "summary" => "Open branch summary",
            _ => run.Text("status") == "partial" ? "Open partial results" : "Open Excel results"
        };
    }

    private async void OpenExcelResults_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() =>
        {
            bool history = sender == HistoryResult || sender == HistoryPreviewResult;
            bool preview = sender == PreviewResult || sender == HistoryPreviewResult;
            var run = history ? historyRun : activeRun;
            if (history && !HistorySelectionReady) throw new UserInputException("Wait for this audit to load.");
            string file = run.Text(preview ? "local_preview_workbook" : "result_workbook");
            if (preview ? !HasLocalWorkbook(run) : RunIsBusy(run) || run.Text("status") is not ("verified" or "partial")
                || !IsWorkbookInFolder(file, run.Text("result_dir")))
                throw new UserInputException("Choose a finished audit with Excel results.");
            if (File.Exists(file) && (File.GetAttributes(file).HasFlag(FileAttributes.ReparsePoint) ||
                File.GetAttributes(Path.GetDirectoryName(file)!).HasFlag(FileAttributes.ReparsePoint)))
                throw new UserInputException("The workbook location has changed. Check the original output folder.");
            OpenLocalItem(file, directory: false);
            return Task.CompletedTask;
        });

    private static string NextPhase(string status) => status switch
    {
        "queued" or "started" => "Getting ready  ·  Next, read your files",
        "indexing" => "Reading your files  ·  Next, check what the template asks for",
        "planning" => "Checking the instructions  ·  Next, calculate and verify the figures",
        "running" => "Checking the figures  ·  Next, prepare the workbooks",
        "reporting" => "Preparing results  ·  Next, open the workbook",
        "verified" => "Verified  ·  Your results are ready",
        "partial" => "Partial results  ·  Review the items below before using these figures",
        "waiting" => "Paused  ·  Check the message below before you resume",
        "cancelled" or "interrupted" => "Stopped  ·  Resume to continue from saved progress",
        _ => "Check the audit details before continuing"
    };

    private static string ClockTime(int seconds)
    {
        var t = TimeSpan.FromSeconds(Math.Max(0, seconds));
        return t.TotalHours >= 1 ? $"{(int)t.TotalHours}h {t.Minutes}m" : $"{t.Minutes}m {t.Seconds:00}s";
    }

    private static string Metric(JsonNode? usage, string key) =>
        long.TryParse(usage.NumberText(key), out long n) ? n.ToString("N0") : "—";

    private void AddActivity(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        text = text.Replace('\n', ' ').Replace('\r', ' ').Trim();
        if (text.Length > 700) text = text[..700] + "…";
        activityLines.Enqueue($"{DateTime.Now:T}   {text}");
        while (activityLines.Count > 120) activityLines.Dequeue();
    }

    private static string DescribeReply(JsonNode receipt)
    {
        if (receipt.Text("outcome") == "capacity") return "The reply reached the model limit.";
        if (receipt.Text("outcome") == "incomplete") return "Reply incomplete.";
        if (receipt.Text("outcome") == "unusable") return "The reply could not be used.";
        var parts = new List<string>();
        var detail = receipt["summary"] as JsonObject;
        if (detail is not null)
        {
            if (detail.ContainsKey("accepted")) parts.Add(detail.Flag("accepted") ? "AI reviewer agreed" : "AI reviewer requested changes");
            if (detail.Flag("requested_check")) parts.Add("requested a local calculation");
            foreach (string key in new[] { "requirements", "tasks", "cells", "issues" })
                if (detail.ContainsKey(key)) parts.Add($"{key} {detail.Number(key):N0}");
        }
        return parts.Count == 0 ? "Reply received. The app checks it before use."
            : "AI proposal  ·  " + string.Join("  ·  ", parts) + ". Subject to verification.";
    }

    private void RunHelp_Click(object sender, RoutedEventArgs args)
    {
        if (!guideOpen) GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        bool capacity = ShowLimitAdvice(activeRun) || ActiveRunMessage.Text.Contains("ran out of room", StringComparison.OrdinalIgnoreCase);
        ShowTopic(Topics.Single(t => t.Title == (capacity ? "Thinking and cost" : "Review reports")), 0);
        GuidePanel.BringIntoView();
    }

    private async void ReviewRun_Click(object sender, RoutedEventArgs args)
    {
        if (activeRunId is not string id) return;
        await ExecuteUiAsync(async () =>
        {
            await NavigateBehaviorPageAsync("History");
            await RefreshHistoryAsync();
            if (HistoryRows.FirstOrDefault(row => row.RunId == id) is not { } target)
                throw new UserInputException("This audit is no longer in history.");
            if (!HistoryGrid.Items.Contains(target)) HistoryFilter.Clear();
            HistoryGrid.SelectedItem = target;
            await LoadHistoryDetailsAsync(id);
            if (SelectedHistoryId == id) HistoryDetailsTitle.BringIntoView();
        });
    }

    private void RenderRunActivity(string status, string message, int done, int total)
    {
        if (activeRun is null) return;
        int elapsed = activeRun.Number("elapsed");
        string id = activeRun.Text("run_id");
        if (activityRun != id)
        {
            activityRun = id;
            activityLines.Clear();
            lastPhase = lastActivity = latestReply = "";
            lastReceipt = 0;
            announceFinish = false;
        }
        bool active = IsActiveStatus(status);
        bool changed = lastPhase != status;
        if (changed || firstCount > done)
        {
            firstCount = done;
            firstElapsed = elapsed;
            lastPhase = status;
            AddActivity(RunHeading(activeRun));
        }
        if (message != lastActivity) { AddActivity(message); lastActivity = message; }
        JsonNode? usage = activeRun["usage"];
        foreach (var receipt in usage?["events"].Entries() ?? [])
        {
            if (receipt.Number("sequence") <= lastReceipt) continue;
            lastReceipt = receipt.Number("sequence");
            string role = receipt.Text("role") switch
            {
                "planner" => "Planning", "verifier" => "Independent check", "repair" => "Repair", _ => "AI"
            };
            latestReply = $"{role}  ·  {DescribeReply(receipt)}";
            AddActivity(latestReply);
        }
        if (RunIsBusy(activeRun)) announceFinish = true;
        if (!changed && active && Environment.TickCount64 < nextActivityPaint) return;
        nextActivityPaint = Environment.TickCount64 + 250;
        string lines = string.Join(Environment.NewLine, activityLines);
        if (RunActivity.Text != lines)
        {
            var offset = RunActivity.VerticalOffset;
            RunActivity.Text = lines;
            if (FollowActivity.IsChecked == true) RunActivity.ScrollToEnd();
            else RunActivity.ScrollToVerticalOffset(offset);
        }
        RunNext.Text = RunHeading(activeRun);
        RunHelp.Visibility = status is "waiting" or "failed" or "partial" || ReviewOnly(activeRun) ? Visibility.Visible : Visibility.Collapsed;
        ReviewRun.Visibility = !RunIsBusy(activeRun) && status is "partial" or "waiting" or "failed" or "verified"
            ? Visibility.Visible : Visibility.Collapsed;
        int usual = activeRun.Number("typical_seconds");
        string time = active ? "Estimating time as work progresses" : "";
        if (active && usual > elapsed)
            time = $"Estimated finish {DateTime.Now.AddSeconds(usual - elapsed):g} from similar audits";

        if (active && done > firstCount && total > done && elapsed - firstElapsed >= 3)
        {
            double remaining = (double)(elapsed - firstElapsed) * (total - done) / (done - firstCount);
            if (remaining is > 0 and < 31536000)
            {
                string step = status == "running" ? "Checks" : "This step";
                string estimate = $"{step} may finish around {DateTime.Now.AddSeconds(remaining):t} (about {ClockTime((int)Math.Ceiling(remaining))} left)";
                time = usual > elapsed ? time + "  ·  " + estimate : estimate + (status == "running" ? ", then saving" : "");
            }
        }
        if (!active && DateTimeOffset.TryParse(activeRun.Text("updated_at"), out var end))
            time = $"{(status is "verified" or "partial" ? "Finished" : "Stopped")} {end.LocalDateTime:g}";
        int branches = activeRun.Number("branch_count");
        RunTiming.Text = $"Elapsed {ClockTime(elapsed)}" + (time.Length == 0 ? "" : $"  ·  {time}") +
            (branches > 0 ? $"  ·  {activeRun.Number("branches_done")} of {branches} branch reports" : "");
        RunUsage.Text = activeRun.Text("execution_mode") == "deterministic" ? "Local checks only  ·  No AI tokens used"
            : usage.Flag("temporarily_unavailable") ? "Checking AI usage…"
            : usage?["requests"] is null ? "No AI requests recorded yet"
            : $"{Metric(usage, "requests")} AI requests  ·  Reported tokens  ·  In {Metric(usage, "input_tokens")}  ·  Out {Metric(usage, "output_tokens")}  ·  Reasoning {Metric(usage, "reasoning_tokens")}";
        if (active) RunTiming.Text += $"  ·  Updated {DateTime.Now:T}";
        if (active && latestReply.Length > 0 && activeRun.Text("execution_mode") != "deterministic")
            RunUsage.Text += Environment.NewLine + latestReply;
        RunAllowance.Text = usage?["request_limit"] is null ? "" :
            $"AI budget  ·  {Metric(usage, "requests")} of {Metric(usage, "request_limit")} requests  ·  {Metric(usage, "reserved")} of {Metric(usage, "token_limit")} tokens reserved";
        RunAllowance.Visibility = RunAllowance.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        RequestDetails.Text = (usage?["requests"] is null ? "" :
            "Each request reserves space for the prompt and the maximum reply. Reported usage can be lower. A dash means usage was not reported. Reasoning may be included in output.") +
            PlanningSelectionMessage(activeRun);
        if (!RunIsBusy(activeRun) && announceFinish)
        {
            announceFinish = false;
            if (!installationProbe && !closing)
            {
                ShowNotice(RunNext.Text + "   " + ResultCounts(activeRun), error: status != "verified" || ReviewOnly(activeRun), applicationWide: true);
                if (!IsActive) System.Media.SystemSounds.Asterisk.Play();
            }
        }
    }
}
