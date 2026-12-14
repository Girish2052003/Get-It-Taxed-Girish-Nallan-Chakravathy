using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly TextBox acceptanceBaseline = new();
    private readonly TextBox acceptanceCompany = new();
    private readonly TextBox acceptanceBranch = new();
    private readonly TextBox acceptanceStart = new();
    private readonly TextBox acceptanceEnd = new();
    private readonly CheckBox acceptanceConfirmed = new()
    {
        Content = "This is an independently accepted report for the company, branch and period entered below."
    };
    private readonly Button acceptanceCompare = new() { Content = "Compare every cell" };
    private readonly Button acceptanceOpen = new() { Content = "Open comparison receipt", IsEnabled = false };
    private readonly TextBlock acceptanceResult = new() { TextWrapping = TextWrapping.Wrap };
    private bool comparingAcceptance;
    private string? acceptanceReceipt;

    private void InitializeAcceptance()
    {
        var content = new StackPanel();
        content.Children.Add(new TextBlock { Text = "Compare an accepted report", Style = (Style)FindResource("CardTitle") });
        content.Children.Add(new TextBlock
        {
            Text = "Select a generated branch report above, then choose the accepted workbook for the same scope. The comparison checks all stored cells, original formulas, cached results and layout. Its receipt remains separate from the audit status.",
            Style = (Style)FindResource("Hint"), Margin = new Thickness(0, 5, 0, 10)
        });
        var path = new DockPanel();
        var browse = new Button { Content = "Choose accepted workbook…", Margin = new Thickness(8, 0, 0, 0) };
        DockPanel.SetDock(browse, Dock.Right);
        browse.Click += async (_, _) => await ExecuteUiAsync(() => PickFileAsync(acceptanceBaseline,
            "Choose an independently accepted report", "Excel reports|*.xlsx;*.xlsm;*.xltx"));
        path.Children.Add(browse);
        path.Children.Add(acceptanceBaseline);
        content.Children.Add(path);
        var grid = new Grid { Margin = new Thickness(0, 8, 0, 8) };
        for (int i = 0; i < 4; i++) grid.ColumnDefinitions.Add(new ColumnDefinition());
        var fields = new (string Label, TextBox Input)[]
        {
            ("Accepted company", acceptanceCompany), ("Accepted branch (blank for all)", acceptanceBranch),
            ("Period start (YYYY-MM-DD)", acceptanceStart), ("Period end (YYYY-MM-DD)", acceptanceEnd)
        };
        for (int i = 0; i < fields.Length; i++)
        {
            var group = new StackPanel { Margin = new Thickness(i == 0 ? 0 : 7, 0, 0, 0) };
            group.Children.Add(new TextBlock { Text = fields[i].Label, Style = (Style)FindResource("FieldLabel") });
            group.Children.Add(fields[i].Input);
            Grid.SetColumn(group, i);
            grid.Children.Add(group);
        }
        content.Children.Add(grid);
        content.Children.Add(acceptanceConfirmed);
        var buttons = new WrapPanel { Margin = new Thickness(0, 8, 0, 8) };
        acceptanceCompare.Style = (Style)FindResource("PrimaryButton");
        acceptanceCompare.Margin = new Thickness(0, 0, 8, 0);
        acceptanceCompare.Click += async (_, _) => await ExecuteUiAsync(CompareAcceptedReportAsync);
        acceptanceOpen.Click += (_, _) => { if (acceptanceReceipt is not null) OpenLocalItem(acceptanceReceipt, directory: false); };
        buttons.Children.Add(acceptanceCompare);
        buttons.Children.Add(acceptanceOpen);
        content.Children.Add(buttons);
        content.Children.Add(acceptanceResult);
        BuildComparisonHistory(content);
        HistoryPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = content });
        ReportsList.SelectionChanged += (_, _) => { ResetComparisonSelection(); RefreshAcceptanceAvailability(); };
    }

    private void RefreshAcceptanceAvailability()
    {
        acceptanceCompare.IsEnabled = CanRunIdleOperation && !comparingAcceptance
                                      && ReportsList.SelectedItem is ReportRow;
    }

    private async Task CompareAcceptedReportAsync()
    {
        if (ReportsList.SelectedItem is not ReportRow report || historyRun is null)
            throw new UserInputException("Select a generated branch report in Audit history first.");
        string baseline = RequireFile(acceptanceBaseline.Text, "Choose an independently accepted workbook.");
        if (acceptanceConfirmed.IsChecked is not true)
            throw new UserInputException("Confirm that this accepted report covers the company, branch and period entered here.");
        var scope = new JsonObject
        {
            ["company"] = acceptanceCompany.Text.Trim(),
            ["branch"] = string.IsNullOrWhiteSpace(acceptanceBranch.Text) ? null : acceptanceBranch.Text.Trim(),
            ["period_start"] = acceptanceStart.Text.Trim(), ["period_end"] = acceptanceEnd.Text.Trim()
        };
        var selected = ReviewedRunId;
        if (selected.Length == 0) throw new UserInputException("Refresh the selected audit.");
        var owner = behaviorScope;
        comparingAcceptance = true;
        acceptanceResult.Text = "Comparing the saved workbooks independently…";
        RefreshAcceptanceAvailability();
        try
        {
            var result = await RequestAsync("acceptance.compare", new JsonObject
            {
                ["run_id"] = historyRun.Text("run_id"), ["report_path"] = report.Path,
                ["baseline_path"] = baseline, ["expected_scope"] = scope, ["baseline_confirmed"] = true
            });
            if (owner != behaviorScope || selected != ReviewedRunId || report.Path != CorrectionReportPath) return;
            await LoadComparisonHistoryAsync(result.Text("receipt_sha256"));
            if (owner != behaviorScope || selected != ReviewedRunId || report.Path != CorrectionReportPath) return;
            string issues = string.Join(Environment.NewLine, result["issues"].Entries().Select(x => x.Text("reason")));
            acceptanceResult.Text = $"{result.Text("status").ToUpperInvariant()} · {result.NumberText("compared_cells")} cells checked · {result.NumberText("mismatch_count")} differences.\n{issues}\nThe complete comparison receipt is saved with this audit.";
        }
        finally
        {
            comparingAcceptance = false;
            RefreshAcceptanceAvailability();
        }
    }
}
