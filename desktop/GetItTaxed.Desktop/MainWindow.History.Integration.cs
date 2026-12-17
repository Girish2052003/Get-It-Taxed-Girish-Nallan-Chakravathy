using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Keep the installed demo available for the independent verification and
    // restart probes. Destructive transactions run in isolated engine tests.
    private async Task<JsonObject> ExerciseHistoryControlsAsync(JsonObject demo)
    {
        if (!installationProbe || !demo.Flag("demonstration"))
            throw new InvalidOperationException("The history control check requires the synthetic installation probe.");
        string id = demo.Text("run_id");
        await NavigateBehaviorPageAsync("History");
        await RefreshHistoryAsync();
        BindingRequire(HistoryGrid.IsVisible && !HistoryGrid.AutoGenerateColumns && !IssuesGrid.AutoGenerateColumns
            && HistoryGrid.Columns.Count == 7 && IssuesGrid.Columns.Count == 3 && HistoryGrid.IsReadOnly,
            "The audit list or findings included duplicate technical columns.");
        void Click(Button button)
        {
            BindingRequire(button.IsEnabled && button.IsVisible, "History action unavailable: " + button.Content);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        }

        HistoryFilter.Text = id;
        BindingRequire(HistoryGrid.Items.Count == 1 && !HistoryClearButton.IsEnabled,
            "Search failed to isolate one audit or allowed clearing hidden audits.");
        Click(ResetHistoryFilter);
        await SelectFromAssistantAsync(new() { ["run_id"] = id });
        BindingRequire(SelectedHistoryId == id && HistorySelectionReady, "The assistant could not select the completed demonstration.");
        Click(HistoryViewButton);
        Click(HistoryDeleteButton);
        BindingRequire(HistoryRemovalPanel.IsVisible && HistoryRemovalTitle.Text.Contains(id) &&
            plannedRemoval is { All: false } plan && plan.Ids.SequenceEqual(new[] { id }),
            "The removal prompt did not identify the selected audit.");
        Click(HistoryKeepButton);
        Click(HistoryClearButton);
        BindingRequire(HistoryRemovalPanel.IsVisible && plannedRemoval is { All: true } all &&
            all.Ids.Length == HistoryRows.Length && HistoryConfirmButton.IsEnabled,
            "The clear prompt did not cover the current history list.");
        Click(HistoryKeepButton);
        var previous = activeRun;
        try
        {
            activeRun = (JsonObject)demo.DeepClone();
            activeRun["invocation_active"] = true;
            RefreshAvailability();
            BindingRequire(!HistoryDeleteButton.IsEnabled && !HistoryClearButton.IsEnabled &&
                !HistoryConfirmButton.IsEnabled && !HistoryRemovalPanel.IsVisible,
                "An active audit permitted history deletion.");
        }
        finally { activeRun = previous; RefreshAvailability(); }
        await RefreshHistoryAsync();
        BindingRequire(SelectedHistoryId == id && HistorySelectionReady && HistoryDeleteButton.IsEnabled,
            "Cancelling history removal did not preserve the selected audit.");
        return new JsonObject { ["explicit_columns"] = true, ["search_and_navigation"] = true,
            ["cancelled_single_and_all"] = true, ["idle_guard"] = true };
    }
}
