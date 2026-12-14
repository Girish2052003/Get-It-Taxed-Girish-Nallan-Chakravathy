using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task<JsonObject> ExerciseHistoryReviewAsync(JsonObject demo, Func<Button,Task> click)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration")) throw new InvalidOperationException("Synthetic test only.");
        string id = demo.Text("run_id");
        await NavigateBehaviorPageAsync("History");
        await RefreshHistoryAsync();
#if WINDOWS
        HistoryGrid.SelectedItem = HistoryGrid.ItemsSource.Cast<HistoryRow>().Single(r => r.RunId == id);
        await LoadHistoryDetailsAsync(id);
        LearningRequire(HistoryReviewTools.IsVisible && !HistoryEmpty.IsVisible,
            "The selected Windows audit must expose its review tools.");
        var reports = ReportsList;
        var provider = ProfileName;
        var open = OpenReportButton;
        var submit = correctionButtons.Single(p => p.Button.Content?.ToString() == "Save correction for review").Button;
#else
        historyList.SelectedItem = historyList.ItemsSource!.Cast<HistoryItem>().Single(r => r.Id == id);
        await LoadHistoryAsync(id);
        LearningRequire(selectedAuditPanel.IsVisible && !historyEmpty.IsVisible && historyList.IsVisible,
            "The selected Linux audit must expose its review tools.");
        var reports = reportList;
        var provider = profileName;
        var open = actions.Single(p => p.Button.Content?.ToString() == "Open selected report").Button;
        var submit = actions.Single(p => p.Button.Content?.ToString() == "Save correction for review").Button;
#endif
        LearningRequire(ReviewedRunId == id && reports.Items.Count == 2, "History did not select the two-report demonstration.");
        reports.SelectedIndex = 0;
        await click(historyScopeReview);
        string summary = historyReviewText.Text ?? "";
        foreach (string expected in new[] { "Example Trading", "East", "West", "2026-04-01", "2026-06-30", "Quantity > 25" })
            LearningRequire(summary.Contains(expected, StringComparison.Ordinal), "The resolved scope review omitted " + expected);
        for (int i = 0; i < 2; i++)
        {
            reports.SelectedIndex = i;
            if (i > 0) LearningRequire(WsText(historyReviewText).Length == 0, "Evidence persisted after switching reports.");
            var saved = demo["completed_branches"].Entries().Single(b => b.Text("report") == CorrectionReportPath);
            var expected = saved["scope"].Text("branch");
            LearningRequire(expected.Length > 0 && File.Exists(CorrectionReportPath) && open.IsEnabled && submit.IsEnabled
                && correctionReason.IsEnabled, "Ordinary report or correction actions were inaccessible.");
            await click(historyCellReview);
            string text = historyReviewText.Text ?? "";
            LearningRequire(text.Contains("Branch  " + expected, StringComparison.Ordinal) &&
                !text.Contains("Branch  " + (expected == "East" ? "West" : "East"), StringComparison.Ordinal)
                && text.Contains("Selected transactions!A3", StringComparison.Ordinal) &&
                text.Contains("transactions.csv", StringComparison.Ordinal),
                "Report evidence did not match the selected workbook.");
        }
        await ExerciseComparisonHistoryAsync(demo, click);
        string path = CorrectionReportPath;
        var original = (provider.Text, correctionReason.Text, wsPrompt.Text);
        int category = reviewCorrectionCategory.SelectedIndex;
        try
        {
            provider.Text = "Unsaved synthetic provider";
            correctionReason.Text = "Review this source selection.";
            wsPrompt.Text = "Unsent synthetic follow-up";
            reviewCorrectionCategory.SelectedIndex = 2;
            await RefreshBehaviorConfigurationAsync();
#if WINDOWS
            await LoadHistoryDetailsAsync(id);
#else
            await LoadHistoryAsync(id);
#endif
            LearningRequire(await RequestAppRefreshAsync() && GuidePage == "History" && ReviewedRunId == id,
                "Refreshing all pages changed the selected audit or left Audit history.");
            LearningRequire(CorrectionReportPath == path && provider.Text == "Unsaved synthetic provider" &&
                correctionReason.Text == "Review this source selection." && wsPrompt.Text == "Unsent synthetic follow-up"
                && reviewCorrectionCategory.SelectedIndex == 2, "A real status response changed the selection or a form draft.");
        }
        finally
        {
            (provider.Text, correctionReason.Text, wsPrompt.Text) = original;
            reviewCorrectionCategory.SelectedIndex = category;
        }
        return new JsonObject
        {
            ["unconfirmed_comparison_reopened"] = true, ["comparison_showed_observation_and_source"] = true,
            ["scope_and_period"] = true, ["plan_instructions"] = true, ["report_count"] = 2,
            ["report_open_enabled"] = true, ["correction_form_enabled"] = true,
            ["evidence_clicks"] = 2, ["branch_evidence_isolated"] = true, ["selection_and_drafts_preserved"] = true
        };
    }

    private async Task ExerciseRecommendationDraftAsync()
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
#if WINDOWS
        var provider = ProfileName;
        var auditInput = TemplatePath;
#else
        var provider = profileName;
        var auditInput = templatePath;
#endif
        var original = (provider.Text, auditInput.Text);
        bool applied = false;
        try
        {
            beforeBehaviorApplyProbeSnapshot = () =>
            {
                provider.Text = "Pending synthetic provider";
                auditInput.Text = "Draft master.xlsx";
                applied = true;
                return Task.CompletedTask;
            };
            var prior = behaviorSuggestion;
            await ReadBehaviorSuggestionsAsync();
            LearningRequire(applied && !ReferenceEquals(prior, behaviorSuggestion) &&
                provider.Text == "Pending synthetic provider" && auditInput.Text == "Draft master.xlsx",
                "A recommendation overwrote a pending audit or provider edit.");
        }
        finally
        {
            beforeBehaviorApplyProbeSnapshot = null;
            (provider.Text, auditInput.Text) = original;
        }
    }
}
