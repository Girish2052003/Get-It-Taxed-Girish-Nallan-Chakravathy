using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Queue<string> activityLines = new();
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
            && run.Text("result_workbook").Length > 0;
        button.Visibility = available ? Visibility.Visible : Visibility.Collapsed;
        button.Content = run.Text("status") == "partial" ? "Open partial results" : "Open Excel results";
    }

    private async void OpenExcelResults_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() =>
        {
            var run = sender == HistoryResult ? historyRun : activeRun;
            string file = run.Text("result_workbook");
            if (RunIsBusy(run) || run.Text("status") is not ("verified" or "partial")
                || !Path.IsPathFullyQualified(file) || Path.GetExtension(file).ToLowerInvariant() is not (".xlsx" or ".xlsm")
                || !string.Equals(Path.GetDirectoryName(file), run.Text("result_dir"), StringComparison.OrdinalIgnoreCase))
                throw new UserInputException("Choose a finished audit with Excel results.");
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

    private void RenderRunActivity(string status, string message, int done, int total)
    {
        if (activeRun is null) return;
        int elapsed = activeRun.Number("elapsed");
        string id = activeRun.Text("run_id");
        if (activityRun != id)
        {
            activityRun = id;
            activityLines.Clear();
            lastPhase = lastActivity = "";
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
            AddActivity(NextPhase(status));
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
            string outcome = receipt.Text("outcome") switch
            {
                "complete" => "Reply received. The app checks it before use.",
                "capacity" => "The reply reached the model limit.",
                "incomplete" => "Reply incomplete.", _ => "Reply received without a finish reason."
            };
            AddActivity($"{role}  ·  {outcome}");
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
        RunNext.Text = NextPhase(status);
        string time = active ? "Estimating time as work progresses" : "";
        if (active && done > firstCount && total > done && elapsed - firstElapsed >= 3)
        {
            double remaining = (double)(elapsed - firstElapsed) * (total - done) / (done - firstCount);
            if (remaining is > 0 and < 31536000)
                time = $"This step may finish around {DateTime.Now.AddSeconds(remaining):t} (about {ClockTime((int)Math.Ceiling(remaining))} left)";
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
        RequestDetails.Text = (usage?["requests"] is null ? "" :
            $"{Metric(usage, "reserved")} of {Metric(usage, "token_limit")} tokens reserved  ·  Request limit {Metric(usage, "request_limit")}.\n" +
            "Reservations protect your budget. A dash means usage was not reported. Reasoning may be included in output.") +
            PlanningSelectionMessage(activeRun);
        if (!RunIsBusy(activeRun) && announceFinish)
        {
            announceFinish = false;
            if (!installationProbe && !closing)
            {
                ShowNotice(RunNext.Text + "   " + FormatCounts(activeRun["summary"]), error: status != "verified", applicationWide: true);
                if (!IsActive) System.Media.SystemSounds.Asterisk.Play();
            }
        }
    }
}
