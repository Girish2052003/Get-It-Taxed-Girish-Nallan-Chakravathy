using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record ComparisonRecord(string Hash, string Label)
    {
        public override string ToString() => Label;
    }

    private static readonly string[] ComparisonSections = ["differences", "sheets", "rows", "observations", "texts"];
    private readonly ComboBox comparisonReceipt = new(), comparisonView = new();
    private readonly TextBox comparisonSheet = new(), comparisonDetails = WsReadout("");
    private readonly StackPanel comparisonPanel = new(), comparisonPages = new();
    private Button comparisonRefresh = null!, comparisonShow = null!;
    private long comparisonRevision;
    private void BuildComparisonHistory(Panel parent)
    {
        comparisonRefresh = WsButton(WsRow(parent), "Load saved comparisons", () => LoadComparisonHistoryAsync());
        parent.Children.Add(comparisonPanel);
        WsLabel(comparisonPanel, "A match records the comparison only. Investigate differences against original evidence. Source rows are examples for the task, not necessarily for a single output.");
        WsField(comparisonPanel, "Comparison for selected report", comparisonReceipt);
        comparisonView.ItemsSource = new[] { "Differences only", "Worksheets", "Rows", "Recorded observations", "All text cells" };
        comparisonView.SelectedIndex = 0;
        var options = WsRow(comparisonPanel);
        WsField(options, "View", comparisonView, 225);
        WsField(options, "Exact worksheet name (optional)", comparisonSheet, 260);
        comparisonShow = WsButton(options, "Show details", () => ReadComparisonAsync(0));
        WsField(comparisonPanel, "Comparison details", comparisonDetails);
        comparisonPanel.Children.Add(comparisonPages);
        comparisonReceipt.SelectionChanged += (_, _) => ClearComparisonPage();
        comparisonView.SelectionChanged += (_, _) => ClearComparisonPage();
        comparisonSheet.TextChanged += (_, _) => ClearComparisonPage();
#if WINDOWS
        foreach (var field in new[] { acceptanceBaseline, acceptanceCompany, acceptanceBranch, acceptanceStart, acceptanceEnd })
            field.TextChanged += (_, _) => acceptanceConfirmed.IsChecked = false;
#else
        foreach (var field in new[] { baselinePath, baselineCompany, baselineBranch, baselineStart, baselineEnd })
            field.TextChanged += (_, _) => baselineConfirmed.IsChecked = false;
#endif
        WsVisible(comparisonPanel, false);
    }

    private void ClearComparisonPage()
    {
        comparisonRevision++;
        comparisonDetails.Text = "";
        comparisonPages.Children.Clear();
#if WINDOWS
        acceptanceReceipt = null;
        acceptanceOpen.IsEnabled = false;
#else
        baselineReceipt = null;
#endif
    }

    private void ResetComparisonSelection(bool clearFilter = true)
    {
        ClearComparisonPage();
        comparisonReceipt.ItemsSource = Array.Empty<ComparisonRecord>();
        if (clearFilter) comparisonSheet.Text = "";
        WsVisible(comparisonPanel, false);
#if WINDOWS
        acceptanceConfirmed.IsChecked = false;
        acceptanceResult.Text = "";
#else
        baselineConfirmed.IsChecked = false;
        baselineResult.Text = "";
#endif
    }

    private async Task LoadComparisonHistoryAsync(string? preferred = null)
    {
        string run = ReviewedRunId, report = CorrectionReportPath, owner = behaviorScope;
        if (run.Length == 0 || report.Length == 0) throw new UserInputException("Choose a generated report in History first.");
        var client = engine;
        ResetComparisonSelection(clearFilter: false);
        comparisonView.SelectedIndex = 0;
        long revision = comparisonRevision;
        var saved = await RequestAsync("acceptance.history", new() { ["run_id"] = run, ["report_path"] = report }, TimeSpan.FromMinutes(2));
        if (closing || !ReferenceEquals(client, engine) || owner != behaviorScope || revision != comparisonRevision ||
            run != ReviewedRunId || report != CorrectionReportPath) return;
        var rows = saved["receipts"].Entries().Select(item => new ComparisonRecord(item.Text("receipt_sha256"),
            $"{item.Text("created_at")}   ·   {JsonFields.Label(item.Text("status"))}   ·   {item.Number("mismatch_count")} differences")).ToArray();
        comparisonReceipt.ItemsSource = rows;
        comparisonReceipt.SelectedItem = rows.FirstOrDefault(r => r.Hash == preferred) ?? rows.FirstOrDefault();
        WsVisible(comparisonPanel, true);
        if (rows.Length == 0) comparisonDetails.Text = "No saved comparisons for this workbook.";
        else await ReadComparisonAsync(0);
    }

    private async Task ReadComparisonAsync(int page)
    {
        string run = ReviewedRunId, report = CorrectionReportPath, owner = behaviorScope;
        if (run.Length == 0 || report.Length == 0 || comparisonReceipt.SelectedItem is not ComparisonRecord choice ||
            comparisonView.SelectedIndex < 0)
            throw new UserInputException("Load a comparison for the selected workbook first.");
        string view = ComparisonSections[comparisonView.SelectedIndex];
        string sheet = comparisonSheet.Text ?? "";
        var client = engine;
        ClearComparisonPage();
        long revision = comparisonRevision;
        var result = await RequestAsync("acceptance.review", new()
        {
            ["run_id"] = run, ["report_path"] = report, ["receipt_sha256"] = choice.Hash,
            ["view"] = view, ["sheet"] = sheet, ["page"] = page
        }, TimeSpan.FromMinutes(2));
        if (closing || !ReferenceEquals(client, engine) || owner != behaviorScope || revision != comparisonRevision ||
            run != ReviewedRunId || report != CorrectionReportPath || choice.Hash != result.Text("receipt_sha256")) return;
        var lines = new List<string>
        {
            $"{result.Text("baseline_name")}   ·   {JsonFields.Label(result.Text("status"))}   ·   Page {page + 1}   ·   {result.Number("total")} entries",
            "Saved baseline SHA-256  " + result.Text("expected_sha256"),
            result.Flag("baseline_confirmed") ? "Scope confirmation was supplied by the user." : "No baseline confirmation."
        };
        lines.AddRange(result["issues"].Entries().Select(row => row.Text("reason")));
        if (!result.Flag("ledger_available")) lines.Add("No bound cell ledger. Observation classification and source links are unavailable.");
        if (view == "differences" && result.Number("total") > 0) lines.Add("Each entry shows expected baseline and actual report values. No disagreement has been resolved automatically.");
        if (view == "observations") lines.Add("Only text classified as an observation in the recorded audit is shown. Other narrative and labels are under All text cells.");
        foreach (var item in result["items"].Entries()) lines.Add(WsDetails(item));
        comparisonDetails.Text = string.Join("\n\n", lines);
        var row = WsRow(comparisonPages);
        if (page > 0) WsButton(row, "Previous page", () => ReadComparisonAsync(page - 1));
        if (result.Flag("more")) WsButton(row, "Next page", () => ReadComparisonAsync(page + 1));
#if WINDOWS
        acceptanceReceipt = result.Text("receipt_path");
        acceptanceOpen.IsEnabled = true;
#else
        baselineReceipt = result.Text("receipt_path");
        RefreshActions();
#endif
    }

    private async Task ExerciseComparisonHistoryAsync(JsonObject demo, Func<Button, Task> click)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration")) throw new InvalidOperationException("Synthetic test only.");
        // The unfilled demonstration template is deliberately different and unconfirmed.
        // Never represent this fixture as an independent accepted report.
        var result = await RequestAsync("acceptance.compare", new()
        {
            ["run_id"] = ReviewedRunId, ["report_path"] = CorrectionReportPath,
            ["baseline_path"] = demo.Text("template_path"), ["baseline_confirmed"] = false
        });
        LearningRequire(!result.Flag("accepted") && result.Number("mismatch_count") > 0, "The synthetic disagreement was accepted.");
        await click(comparisonRefresh);
        LearningRequire(comparisonReceipt.SelectedItem is ComparisonRecord record && record.Hash == result.Text("receipt_sha256")
            && WsText(comparisonDetails).Contains("transactions.csv", StringComparison.Ordinal), "Saved comparison lost task evidence.");
        comparisonView.SelectedIndex = 3;
        await click(comparisonShow);
        LearningRequire(WsText(comparisonDetails).Contains("Summary!B4", StringComparison.Ordinal),
            "The named observation was missing from the saved comparison.");
    }
}
