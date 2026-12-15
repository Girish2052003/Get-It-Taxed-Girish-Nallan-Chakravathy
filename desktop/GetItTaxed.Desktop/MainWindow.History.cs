using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record HistoryPicker(Action<HashSet<string>> Remove);
    private sealed record HistoryRemoval(bool All, string[] Ids);
    private HistoryRemoval? plannedRemoval;
    private bool deletingHistory;
    private HistoryRow[] HistoryRows => HistoryGrid.ItemsSource as HistoryRow[] ?? [];
    private bool HistoryFiltered => !string.IsNullOrWhiteSpace(HistoryFilter.Text);
    private bool HistorySelectionReady => SelectedHistoryId is string id && historyRun.Text("run_id") == id;
    private bool CanEditHistory => CanRunIdleOperation && !loadingHistory && !comparingAcceptance;

    private void RefreshHistoryActions()
    {
        if (plannedRemoval is not null && (!CanEditHistory || !HistoryPage.IsVisible))
            CloseHistoryConfirmation();
        bool available = plannedRemoval is null && !deletingHistory;
        int total = HistoryRows.Length;
        HistoryCount.Text = deletingHistory ? "Removing saved audits…" : total == 0 ? "" :
            HistoryFiltered ? $"{HistoryGrid.Items.Count:N0} of {total:N0} audits" :
            total == 1 ? "1 saved audit" : $"{total:N0} saved audits";
        HistoryNoMatches.Visibility = HistoryGrid.Items.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        HistoryGrid.IsEnabled = HistoryFilter.IsEnabled = available;
        ResetHistoryFilter.IsEnabled = available && HistoryFilter.Text.Length > 0;
        HistoryViewButton.IsEnabled = available && HistorySelectionReady;
        HistoryDeleteButton.IsEnabled = available && CanEditHistory && HistorySelectionReady;
        HistoryClearButton.IsEnabled = available && CanEditHistory && total > 0 && !HistoryFiltered;
        HistoryConfirmButton.IsEnabled = CanEditHistory && plannedRemoval is not null;
        if (!available) RefreshHistoryButton.IsEnabled = false;
    }

    private void HistoryFilter_Changed(object sender, TextChangedEventArgs args)
    {
        if (!IsInitialized) return;
        CloseHistoryConfirmation();
        string query = HistoryFilter.Text.Trim();
        HistoryGrid.Items.Filter = query.Length == 0 ? null : item => item is HistoryRow row &&
            (row.Summary.Contains(query, StringComparison.CurrentCultureIgnoreCase)
                || row.RunId.Contains(query, StringComparison.OrdinalIgnoreCase));
        RefreshAuditAvailability();
    }

    private void ResetHistoryFilter_Click(object sender, RoutedEventArgs args)
    {
        HistoryFilter.Clear();
        HistoryFilter.Focus();
    }

    private void HistoryView_Click(object sender, RoutedEventArgs args) => HistoryDetailsTitle.BringIntoView();

    private void HistoryBack_Click(object sender, RoutedEventArgs args)
    {
        HistoryFilter.BringIntoView();
        HistoryGrid.Focus();
        if (HistoryGrid.SelectedItem is { } item) HistoryGrid.ScrollIntoView(item);
    }

    private void PreviewHistoryRemoval_Click(object sender, RoutedEventArgs args)
    {
        if (!CanEditHistory || plannedRemoval is not null || !HistoryPage.IsVisible) return;
        if (sender == HistoryClearButton && !HistoryFiltered && HistoryRows.Length > 0)
        {
            plannedRemoval = new(true, HistoryRows.Select(row => row.RunId).ToArray());
            int count = plannedRemoval.Ids.Length;
            HistoryRemovalTitle.Text = count == 1 ? "Clear the only saved audit?" : $"Clear all {count:N0} saved audits?";
            HistoryConfirmButton.Content = "Clear all history";
        }
        else if (sender == HistoryDeleteButton && HistorySelectionReady && HistoryGrid.SelectedItem is HistoryRow row)
        {
            plannedRemoval = new(false, [row.RunId]);
            HistoryRemovalTitle.Text = $"Remove {row.TemplateName} from history?\n{row.CreatedAt} · {row.StatusLabel} · {row.RunId}";
            HistoryConfirmButton.Content = "Remove this audit";
        }
        else return;
        HistoryRemovalPanel.Visibility = Visibility.Visible;
        RefreshHistoryActions();
        HistoryKeepButton.Focus();
        HistoryRemovalPanel.BringIntoView();
    }

    private void CloseHistoryConfirmation()
    {
        plannedRemoval = null;
        HistoryRemovalPanel.Visibility = Visibility.Collapsed;
        HistoryRemovalTitle.Text = "";
    }

    private void CancelHistoryRemoval_Click(object sender, RoutedEventArgs args)
    {
        bool all = plannedRemoval?.All == true;
        CloseHistoryConfirmation();
        RefreshAuditAvailability();
        (all ? HistoryClearButton : HistoryDeleteButton).Focus();
    }

    private void HistoryPage_VisibilityChanged(object sender, DependencyPropertyChangedEventArgs args)
    {
        if (plannedRemoval is not null && !HistoryPage.IsVisible)
        {
            CloseHistoryConfirmation();
            RefreshAuditAvailability();
        }
    }

    private async void ConfirmHistoryRemoval_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(RemoveHistoryAsync, HistoryConfirmButton);

    private async Task RemoveHistoryAsync()
    {
        if (plannedRemoval is not { } plan) return;
        CloseHistoryConfirmation();
        RequireIdleOperation();
        if (!CanEditHistory || !HistoryPage.IsVisible || (plan.All
                ? HistoryFiltered || !HistoryRows.Select(row => row.RunId).SequenceEqual(plan.Ids)
                : !HistorySelectionReady || SelectedHistoryId != plan.Ids.Single()))
            throw new UserInputException("The selected audits changed. Refresh history and choose again.");

        var client = engine;
        deletingHistory = true;
        RefreshAvailability();
        try
        {
            JsonObject request = new() { ["confirmed"] = true };
            if (plan.All)
            {
                var ids = new JsonArray();
                foreach (string id in plan.Ids) ids.Add(id);
                request["run_ids"] = ids;
            }
            else request["run_id"] = plan.Ids.Single();
            var result = await RequestAsync(plan.All ? "history.clear" : "history.delete", request, TimeSpan.FromMinutes(5));
            if (closing || !ReferenceEquals(client, engine)) return;
            if (result.Number("deleted") != plan.Ids.Length)
                throw new UserInputException("The removal count could not be verified. Refresh audit history.");
            ForgetRemovedAudits(plan.Ids.ToHashSet(StringComparer.Ordinal));
            await RefreshHistoryAsync();
            bool pending = result.Number("cleanup_pending") > 0;
            ShowNotice((plan.All ? "Audit history cleared." : "Audit removed from history.") +
                " Reports and exports are unchanged." +
                (pending ? " Close any open checkpoint files and restart to finish local cleanup." : ""), error: pending);
        }
        finally
        {
            deletingHistory = false;
            RefreshAvailability();
        }
    }

    private void ForgetRemovedAudits(HashSet<string> ids)
    {
        // Invalidate pending reads and remove the old rows before any new I/O.
        if (activeRunId is string active && ids.Contains(active))
        {
            activeRequestRevision++;
            activeEventRevision++;
            activeRunId = null;
            activeRun = null;
            clearLiveReview?.Invoke();
            ActiveRunCard.Visibility = Visibility.Collapsed;
            ActiveRunTitle.Text = ActiveRunStatus.Text = ActiveRunMessage.Text = ActiveRunCount.Text = "";
            aliaAuditProgress.Text = "";
        }
        if (ids.Contains(aliaSourceRun.Text.Trim())) aliaSourceRun.Clear();
        workspaceSelectionRevision++;
        if (wsAuditId is string selected && ids.Contains(selected))
        {
            ClearWorkspaceResults();
            wsStatus.Text = "The selected audit was removed from history.";
        }
        else
        {
            var pickers = LogicalDescendants(wsResults).OfType<StackPanel>()
                .Select(panel => panel.Tag).OfType<HistoryPicker>().ToArray();
            foreach (var picker in pickers) picker.Remove(ids);
        }
        HistoryGrid.SelectedItem = null;
        ClearHistoryDetails();
        ResetComparisonSelection();
        HistoryDetailsTitle.Text = HistoryDetailsSummary.Text = RunDetailsJson.Text = "";
        IssuesGrid.ItemsSource = Array.Empty<IssueRow>();
        var remaining = HistoryRows.Where(row => !ids.Contains(row.RunId)).ToArray();
        HistoryGrid.ItemsSource = remaining;
        HistoryGrid.Visibility = remaining.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        HistoryEmpty.Visibility = remaining.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        if (remaining.Length == 0) HistoryFilter.Clear();
    }
}
