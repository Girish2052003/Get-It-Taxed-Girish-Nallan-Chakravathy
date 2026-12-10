using Avalonia.Controls;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly ComboBox reviewCorrectionCategory = new() { ItemsSource = ReportCorrectionCategories, SelectedIndex = 0 };
    private readonly TextBox correctionReason = Input(multiline: true), correctionEditedPath = Input();
    private readonly TextBox correctionDetails = Readout(150);
    private readonly TextBlock correctionState = Hint("Select a saved audit and report to review a correction.");
    private readonly ListBox correctionReviews = new() { MinHeight = 75, MaxHeight = 180 };
    private readonly CheckBox correctionConfirmed = Check("I reviewed this verified follow-up report and approve learning its method.");
    private string CorrectionRunId => selectedRun.Text("run_id");
    private string CorrectionReportPath => (reportList.SelectedItem as ReportItem)?.Path ?? "";
    private bool CorrectionIdle => Idle && !localJobRunning && !savingSettings && !maintenanceBusy && !memoryBusy;

    private void BuildCorrectionPanel(Panel page)
    {
        var panel = Section(page, "Review a report correction", "Explain what went wrong while reviewing your report. Optionally select your edited copy to compare changed cells. A fresh audit must check the method against the source before it becomes learning; typing a replacement amount never makes it true.");
        Field(panel, "What needs attention?", reviewCorrectionCategory);
        Field(panel, "Why do you think the result is wrong?", correctionReason);
        FileField(panel, "Your edited report (optional)", correctionEditedPath, false, "*.xlsx", "*.xlsm", "*.xltx");
        var add = Row(panel);
        Action(add, "Save correction for review", () => RunCorrectionActionAsync(SubmitCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && CorrectionReportPath.Length > 0);
        Action(add, "Refresh correction reviews", RefreshCorrectionsAsync, () => ready && !closing && !correctionBusy && CorrectionRunId.Length > 0);
        panel.Children.Add(correctionState); panel.Children.Add(correctionReviews);
        correctionReviews.SelectionChanged += (_, _) => ShowCorrectionDetails();
        var review = Row(panel);
        Action(review, "Investigate selected correction", () => RunCorrectionActionAsync(InvestigateCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null);
        Action(review, "Reject selected correction", () => RunCorrectionActionAsync(RejectCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null);
        panel.Children.Add(correctionConfirmed);
        Action(Row(panel), "Approve checked method for learning", () => RunCorrectionActionAsync(ApproveCorrectionAsync),
            () => CorrectionIdle && !correctionBusy && SelectedCorrection is not null && selectedRun.Text("status") == "verified" && CorrectionReportPath.Length > 0);
        panel.Children.Add(Hint("To finish: wait for the investigation, choose its verified audit and report above, review the differences, confirm the method, then approve. If evidence is missing or the investigation is unresolved, the proposal stays pending."));
        panel.Children.Add(new Expander { Header = "Original request, cell differences and review evidence", Content = correctionDetails });
    }

    private void RefreshCorrectionAvailability()
    {
        bool editable = CorrectionIdle && !correctionBusy && !correctionReading;
        correctionReason.IsEnabled = correctionEditedPath.IsEnabled = reviewCorrectionCategory.IsEnabled = editable;
        correctionReviews.IsEnabled = ready && !closing && !correctionBusy && !correctionReading;
        correctionConfirmed.IsEnabled = editable && SelectedCorrection is not null;
        foreach (var (button, enabled) in actions) button.IsEnabled = !inFlightActions.Contains(button) && enabled();
    }

    private async Task ShowCorrectionInvestigationAsync(string id)
    {
        activeGeneration++; activeRequestRevision++;
        activeRun = new JsonObject { ["run_id"] = id, ["status"] = "queued" };
        await RefreshActiveAsync(); await RefreshHistoryAsync(); await NavigateAsync("Audit");
    }

    private Action PrepareCorrectionProbe(JsonObject demonstration)
    {
        var old = selectedRun; var items = reportList.ItemsSource; var selected = reportList.SelectedItem;
        selectedRun = (JsonObject)demonstration.DeepClone();
        reportList.ItemsSource = demonstration["reports"].Entries().Select(report => new ReportItem(report.TextValue(report.Text("path")))).ToArray();
        reportList.SelectedIndex = 0;
        return () => { selectedRun = old; reportList.ItemsSource = items; reportList.SelectedItem = selected; };
    }
}
