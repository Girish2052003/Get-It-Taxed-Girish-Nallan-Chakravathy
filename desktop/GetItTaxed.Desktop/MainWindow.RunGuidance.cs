using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static bool IsWorkbookInFolder(string file, string folder)
    {
        try
        {
            return Path.IsPathFullyQualified(file)
                && Path.GetExtension(file).ToLowerInvariant() is ".xlsx" or ".xlsm"
                && !file.AsSpan(Path.GetPathRoot(file)!.Length).Contains(':')
                && string.Equals(Path.GetFullPath(file), file, StringComparison.OrdinalIgnoreCase)
                && string.Equals(Path.GetDirectoryName(file), folder, StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException)
        {
            return false;
        }
    }

    private static bool HasLocalWorkbook(JsonObject? run)
    {
        string folder = run.Text("local_preview_dir");
        // The AI audit moves from its provisional output to <guided_root>\Details after planning.
        string output = run.Text("guided_root");
        if (output.Length == 0) output = run.Text("output_dir");
        return run.Text("local_preview_status") is "verified" or "partial"
            && run.Number("local_preview_cells") > 0 && run.Text("local_preview_kind") != "review"
            && IsWorkbookInFolder(run.Text("local_preview_workbook"), folder)
            && Path.GetFileName(folder) == "Results" && Path.IsPathFullyQualified(output)
            && string.Equals(Path.GetDirectoryName(Path.GetDirectoryName(folder)), Path.GetDirectoryName(output),
                StringComparison.OrdinalIgnoreCase);
    }

    private static void SetPreviewAction(Button button, JsonObject? run)
    {
        button.Visibility = HasLocalWorkbook(run) ? Visibility.Visible : Visibility.Collapsed;
        string label = run.Text("local_preview_kind") == "summary" ? "local branch summary" : "local results";
        button.Content = run.Text("local_preview_status") == "partial" ? $"Open partial {label}" : $"Open {label}";
    }

    private static string PreviewMessage(JsonObject? run)
    {
        if (HasLocalWorkbook(run))
        {
            string label = run.Text("local_preview_status") == "partial" ? "Partial local copy" : "Local copy";
            string next = IsActiveStatus(run.Text("status")) ? "AI checks are still in progress."
                : "This copy is separate from the AI audit.";
            return $"{label}  ·  {Metric(run, "local_preview_cells")} cells filled from verified data. {next}";
        }
        return run.Text("local_preview_status") switch
        {
            "running" when IsActiveStatus(run.Text("status")) => "Checking the sources locally before sending any AI requests.",
            "partial" or "verified" when run.Number("local_preview_cells") == 0 =>
                "Local checks found no verified values to fill. No local template is available.",
            "running" or "interrupted" or "cancelled" or "failed" or "partial" or "verified" =>
                "Local results are unavailable. Check the local audit in History.",
            _ => ""
        };
    }

    private static string ResultKind(JsonNode? run) => run.Text("result_kind",
        Path.GetFileName(run.Text("result_workbook")).Contains("No verified values", StringComparison.OrdinalIgnoreCase)
            ? "review" : "template");

    private static bool ReviewOnly(JsonNode? run) =>
        run.Text("status") is "verified" or "partial" && ResultKind(run) == "review";

    private static string StatusLabel(JsonNode? run) => ReviewOnly(run)
        ? "Needs review" : JsonFields.Label(run.Text("status"));

    private static long? Limit(JsonNode? item, string key) =>
        long.TryParse(item.NumberText(key), out long n) && n >= 0 ? n : null;

    // History and terminal events carry issues. The live view only carries the numeric stop details.
    private static (string Title, string Detail, string Focus) StopGuidance(JsonObject? run)
    {
        if (run is null || run.Text("status") is not ("waiting" or "failed")) return ("", "", "");
        var issue = run["pause"] ?? run["issues"].Entries().LastOrDefault();
        string category = issue.Text("category");
        string message = run["progress"].Text("message", run.Text("message"));
        if (category is "model_budget_exhausted" or "planning_budget_insufficient"
            || message.Contains("budget is exhausted", StringComparison.OrdinalIgnoreCase))
        {
            string title = "AI paused  ·  Usage limit reached";
            string detail = "";
            string focus = "tokens";
            if (Limit(issue, "minimum_inventory_requests") is long minimum &&
                Limit(issue, "remaining_model_requests") is long remaining && minimum > remaining)
            {
                detail = $"Checking the remaining pages needs at least {minimum:N0} AI requests. Only {remaining:N0} remain. ";
                focus = "calls";
            }
            else if (Limit(issue, "minimum_inventory_reserved_tokens") is long needed &&
                Limit(issue, "remaining_reserved_tokens") is long left && needed > left)
            {
                detail = $"Checking the remaining pages needs at least {needed:N0} reserved tokens. Only {left:N0} remain. ";
            }
            else if (Limit(issue, "max_calls") is long calls && Limit(issue, "used_calls") >= calls)
            {
                detail = $"This audit reached its limit of {calls:N0} AI requests. ";
                focus = "calls";
            }
            else if (Limit(issue, "max_reserved_tokens") is long maximum && Limit(issue, "reserved_tokens") is long used
                     && Limit(issue, "requested_reserved_tokens") is long cost && cost > maximum - used)
            {
                detail = $"The next request needs {cost:N0} reserved tokens. Only {Math.Max(0, maximum - used):N0} remain. ";
            }
            if (detail.Length > 0) title = focus == "calls" ? "AI paused  ·  Request limit" : "AI paused  ·  Token limit";
            return (title, detail + "Resuming keeps this budget. Review the limits before starting a new AI audit.", focus);
        }
        if (category == "timeout") return ("Run time limit reached", message, "time");
        if (category == "model_output_capacity" || message.Contains("capacity", StringComparison.OrdinalIgnoreCase))
            return ("AI paused  ·  Reply limit reached",
                "The AI ran out of room for its reply. Your progress is saved. Check the reply limit or choose another model before resuming.", "");
        if (message.Contains("did not reply in time", StringComparison.OrdinalIgnoreCase) ||
            message.Contains("timed out", StringComparison.OrdinalIgnoreCase))
            return ("AI request timed out  ·  Check the model and request timeout in Connect AI", message, "");
        return ("", "", "");
    }

    private static bool ShowLimitAdvice(JsonObject? run) => StopGuidance(run).Focus.Length > 0;

    private async void RunLimits_Click(object sender, RoutedEventArgs args)
    {
        string focus = StopGuidance(sender == HistoryLimitsButton ? historyRun : activeRun).Focus;
        if (focus.Length == 0) return;
        await NavigateBehaviorPageAsync("Runtime");
        RunLimitsPanel.IsExpanded = ExactLimitsPanel.IsExpanded = true;
        var field = focus switch { "time" => RunTimeout, "calls" => MaxToolCalls, _ => MaxRunTokens };
        field.BringIntoView();
        field.Focus();
    }

    private static string RunHeading(JsonObject run)
    {
        string status = run.Text("status");
        if (ReviewOnly(run))
            return "No verified values  ·  Open the review list to see what needs attention";
        if (status == "planning" && run.Text("local_preview_status") == "running")
            return "Checking the source files locally  ·  Next, review the template with AI";
        if (status == "planning" && run["progress"].Text("interrupted") == "timeout")
            return "AI request timed out  ·  Retrying within this audit’s limits";
        string title = StopGuidance(run).Title;
        return title.Length > 0 ? title : NextPhase(status);
    }
}
