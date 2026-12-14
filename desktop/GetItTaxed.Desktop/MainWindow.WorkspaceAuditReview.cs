using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private Button historyScopeReview = null!, historyCellReview = null!;
    private TextBox historyReviewText = null!;
    private Action? checkLiveReview, clearHistoryReview, clearLiveReview;

    private static string AuditReviewText(JsonObject result)
    {
        static string Scope(JsonNode scope)
        {
            string value = $"Company  {scope.Text("company", "not specified")}   ·   Branch  {scope.Text("branch", "not specified")}\n" +
                $"Reporting period  {scope.Text("period_start", "not specified")} to {scope.Text("period_end", "not specified")}";
            foreach (var key in new[] { "aliases", "branch_aliases" })
                if (scope[key] is JsonArray { Count: > 0 } aliases)
                    value += "\n" + JsonFields.Label(key) + "  " + WsDetails(aliases);
            return value;
        }
        var lines = new List<string>();
        if (result["scope"] is { } selected)
        {
            lines.Add(Scope(selected));
            lines.Add("Recorded cell checks for this workbook. Source rows describe initial selection before task filters. Up to ten row references per source are shown.");
        }
        else
        {
            lines.Add(result.Text("basis") == "running" ? "Scope at execution" : "Recorded branches only. Unfinished branches may be absent.");
            lines.Add($"Branches  {result.Number("scope_count")}   ·   Hidden sources  {WsValue(result["include_hidden"])}");
            lines.Add("Review the original plan and its material assumptions. Later repairs may differ. Check the selected report for actual cell outcomes.");
        }
        foreach (var item in result["items"].Entries())
        {
            if (item["scope"] is { } scope) lines.Add(Scope(scope));
            else if (item["cell"] is not null)
            {
                string detail = $"{item.Text("sheet")}!{item.Text("cell")}   ·   {JsonFields.Label(item.Text("status"))}\n" +
                    $"{item.Text("task_id")}  {item.Text("reason")}";
                foreach (var row in item["sources"].Entries())
                    detail += $"\n{row.Text("name")} {row.Text("sheet")}  ·  {row.Number("count")} selected  ·  rows {WsDetails(row["first_rows"])}";
                lines.Add(detail);
            }
            else if (item["target"] is not null)
                lines.Add($"{item.Text("sheet")}!{item.Text("target")}   ·   {JsonFields.Label(item.Text("kind"))}\n" +
                    WsDetails(item["instructions"]) + "\n" + WsDetails(item["rules"]));
            else lines.Add($"Review needed  {item.Text("reason", item.Text("issue"))}");
        }
        return string.Join("\n\n", lines);
    }

    private void BuildAuditReview(Panel host, Func<string> runId, bool history)
    {
        var buttons = WsRow(host);
        var body = new StackPanel();
        var caption = WsLabel(body, "");
        var text = WsReadout("");
        WsField(body, "Review details", text);
        var pages = WsRow(body);
        host.Children.Add(body);
        WsVisible(body, false);
        string previousRun = "";
        int page = 0;
        bool cells = false;
        long revision = 0;
        void Clear()
        {
            ++revision;
            WsVisible(body, false);
            text.Text = caption.Text = "";
        }
        async Task Read(bool evidence, int number)
        {
            Clear();
            long pending = revision;
            var client = engine;
            string scope = behaviorScope;
            string id = previousRun = runId();
            if (id.Length == 0) throw new UserInputException("Choose an audit first.");
            string report = evidence ? CorrectionReportPath : "";
            if (evidence && report.Length == 0) throw new UserInputException("Choose one generated workbook first.");
            var request = new JsonObject { ["run_id"] = id, ["page"] = number };
            if (evidence) request["report_path"] = report;
            var result = await RequestAsync("audit.review", request, TimeSpan.FromMinutes(2));
            if (closing || !ReferenceEquals(client, engine) || id != runId() || pending != revision ||
                scope != behaviorScope || (evidence && report != CorrectionReportPath)) return;
            if (result.Text("run_id") != id) throw new UserInputException("The selected audit changed. Refresh its review.");
            caption.Text = $"Snapshot of {JsonFields.Label(result.Text("status"))} audit  ·  page {number + 1}  ·  {result.Number("total")} entries";
            text.Text = AuditReviewText(result);
            page = number;
            cells = evidence;
            pages.Children.Clear();
            if (page > 0) WsButton(pages, "Previous page", () => Read(cells, page - 1));
            if (result.Flag("more")) WsButton(pages, "Next page", () => Read(cells, page + 1));
            WsButton(pages, "Close review", () => { Clear(); return Task.CompletedTask; });
            WsVisible(body, true);
        }
        var review = WsButton(buttons, "Review scope and assumptions", () => Read(false, 0));
        if (history)
        {
            clearHistoryReview = Clear;
            historyReviewText = text;
            historyScopeReview = review;
            historyCellReview = WsButton(buttons, "Inspect selected workbook evidence", () => Read(true, 0));
        }
        else
        {
            clearLiveReview = Clear;
            checkLiveReview = () => { if (previousRun != runId()) Clear(); };
        }
    }
}
