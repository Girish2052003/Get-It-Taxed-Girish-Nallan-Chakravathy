using Microsoft.Win32;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly ComboBox reviewCorrectionCategory = new() { ItemsSource = ReportCorrectionCategories, SelectedIndex = 0 };
    private readonly TextBox correctionReason = LearningTextBox(65), correctionEditedPath = new();
    private readonly TextBox correctionDetails = LearningTextBox(150, true);
    private readonly TextBlock correctionState = new() { Text = "Select a saved audit and report to review a correction.", TextWrapping = TextWrapping.Wrap };
    private readonly ListBox correctionReviews = new() { MinHeight = 75, MaxHeight = 180 };
    private readonly CheckBox correctionConfirmed = new() { Content = "I reviewed this verified follow-up report and approve learning its method." };
    private readonly List<(Button Button, Func<bool> Enabled)> correctionButtons = [];
    private string CorrectionRunId => historyRun.Text("run_id");
    private string CorrectionReportPath => (ReportsList.SelectedItem as ReportRow)?.Path ?? "";
    private bool CorrectionIdle => CanRunIdleOperation && !memoryBusy && !intelligenceBusy;

    private void InitializeCorrections()
    {
        var panel = new StackPanel();
        panel.Children.Add(new TextBlock { Text = "Review a report correction", Style = (Style)FindResource("CardTitle") });
        panel.Children.Add(new TextBlock { Text = "Explain what went wrong while reviewing your report. Optionally select your edited copy to compare changed cells. A fresh audit must check the method against the source before it becomes learning; typing a replacement amount never makes it true.", TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint") });
        LearningField(panel, "What needs attention?", reviewCorrectionCategory);
        LearningField(panel, "Why do you think the result is wrong?", correctionReason);
        LearningField(panel, "Your edited report (optional)", correctionEditedPath);
        var add = new WrapPanel(); panel.Children.Add(add);
        CorrectionButton(add, "Choose edited report", () =>
        {
            var dialog = new OpenFileDialog { Title = "Choose your edited report", Filter = "Excel workbooks|*.xlsx;*.xlsm;*.xltx" };
            if (dialog.ShowDialog(this) is true) correctionEditedPath.Text = dialog.FileName;
            return Task.CompletedTask;
        }, () => ready && !closing && !correctionBusy);
        CorrectionButton(add, "Save correction for review", () => RunCorrectionActionAsync(SubmitCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && CorrectionReportPath.Length > 0);
        CorrectionButton(add, "Refresh correction reviews", RefreshCorrectionsAsync,
            () => ready && !closing && !correctionBusy && CorrectionRunId.Length > 0);
        panel.Children.Add(correctionState); panel.Children.Add(correctionReviews);
        correctionReviews.SelectionChanged += (_, _) => ShowCorrectionDetails();
        var review = new WrapPanel(); panel.Children.Add(review);
        CorrectionButton(review, "Investigate selected correction", () => RunCorrectionActionAsync(InvestigateCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null);
        CorrectionButton(review, "Reject selected correction", () => RunCorrectionActionAsync(RejectCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null);
        panel.Children.Add(correctionConfirmed);
        CorrectionButton(panel, "Approve checked method for learning", () => RunCorrectionActionAsync(ApproveCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null && historyRun.Text("status") == "verified" && CorrectionReportPath.Length > 0);
        panel.Children.Add(new TextBlock { Text = "To finish: wait for the investigation, choose its verified audit and report above, review the differences, confirm the method, then approve. If evidence is missing or the investigation is unresolved, the proposal stays pending.", TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint") });
        panel.Children.Add(new Expander { Header = "Original request, cell differences and review evidence", Content = correctionDetails });
        HistoryPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = panel });
    }

    private void CorrectionButton(Panel panel, string label, Func<Task> action, Func<bool> enabled)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 5, 8, 5) };
        button.Click += async (_, _) => await ExecuteUiAsync(action, button);
        correctionButtons.Add((button, enabled)); panel.Children.Add(button);
    }
    private void RefreshCorrectionAvailability()
    {
        bool editable = CorrectionIdle && !correctionBusy && !correctionReading;
        correctionReason.IsEnabled = correctionEditedPath.IsEnabled = reviewCorrectionCategory.IsEnabled = editable;
        correctionReviews.IsEnabled = ready && !closing && !correctionBusy && !correctionReading;
        correctionConfirmed.IsEnabled = editable && SelectedCorrection is not null;
        foreach (var (button, enabled) in correctionButtons) button.IsEnabled = enabled();
    }

    private async Task ShowCorrectionInvestigationAsync(string id)
    {
        activeRequestRevision++; activeRunId = id;
        activeRun = new JsonObject { ["run_id"] = id, ["status"] = "queued" };
        await RefreshRunAsync(id); await RefreshHistoryAsync(); await NavigateBehaviorPageAsync("Audit");
    }

    private Action PrepareCorrectionProbe(JsonObject demonstration)
    {
        var old = historyRun; var items = ReportsList.ItemsSource; var selected = ReportsList.SelectedItem;
        historyRun = (JsonObject)demonstration.DeepClone();
        ReportsList.ItemsSource = demonstration["reports"].Entries().Select(report => new ReportRow(report.TextValue(report.Text("path")), "Synthetic report")).ToArray();
        ReportsList.SelectedIndex = 0;
        return () => { historyRun = old; ReportsList.ItemsSource = items; ReportsList.SelectedItem = selected; };
    }
}
