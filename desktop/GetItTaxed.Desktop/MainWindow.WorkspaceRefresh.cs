using System.Globalization;
using System.Text.Json.Nodes;
#if !WINDOWS
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // The normal profile loader selects a default mode and clears the current result.
    // Refresh only the saved data for the already selected mode, company and workspace.
    private async Task RefreshWorkspaceStateAsync()
    {
        bool Busy() => workspaceBusy || wsRunning || savingWorkspace || wsLoading;
        if (!wsBuilt || !ready || closing || engine is null) return;
        if (Busy()) throw new UserInputException("Finish the current workspace task before refreshing.");

        var client = engine;
        var profile = wsConfig;
        string account = behaviorScope, mode = WorkspaceMode;
        var scope = (wsProfileScope, wsSelectedCompany, wsSelectedWorkspace);
        long selection = workspaceSelectionRevision;
        var response = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = mode }));
        if (closing || !ready || !ReferenceEquals(client, engine) ||
            account != behaviorScope || !ReferenceEquals(profile, wsConfig) || selection != workspaceSelectionRevision ||
            mode != WorkspaceMode || scope != (wsProfileScope, wsSelectedCompany, wsSelectedWorkspace) || Busy()) return;
        if (response.Text("mode") != mode || response.Text("scope") != wsProfileScope ||
            response["effective"] is not JsonObject saved || response["schema"] is not JsonArray ||
            response["history"] is not JsonArray history || (profile.Flag("persistence") && !response.Flag("persistence")))
            throw new UserInputException("Your saved workspace could not be loaded. Please try again.");

        bool editing = wsDirty || visualPreview is not null || wsReviewApply is not null;
#if !WINDOWS
        // Avalonia can queue TextChanged. Compare against the same saved layer used to
        // initialize these fields, ignoring native line-ending normalization.
        var configured = WsConfigured;
        editing |= wsEditors.Any(pair => pair.Value is TextBox box &&
            (box.Text ?? "").ReplaceLineEndings() != (configured[pair.Key]?.ToString() ?? "").ReplaceLineEndings());
#endif
        if (!editing)
        {
            bool changed = response.Any(pair => pair.Key != "history" && !JsonNode.DeepEquals(profile[pair.Key], pair.Value));
            wsConfig = response;
            if (changed)
            {
                wsLoading = true;
                try
                {
                    if (profile["effective"] is JsonObject previous) RefreshUntouchedAssumptions(previous, saved);
                    else LoadWorkspaceOverrides();
                    RenderWorkspaceSettings();
                }
                finally { wsLoading = false; }
            }
        }
        RenderWorkspaceHistory(history);
        ApplyWorkspaceAppearance();
        RefreshWorkspaceAvailability();
    }

    // A calculation can have its own forecast choices even when the profile is clean.
    // Keep a customized calendar together because the intervals and their counts depend on each other.
    private void RefreshUntouchedAssumptions(JsonObject previous, JsonObject saved)
    {
        string Old(string key, string fallback = "") => previous[key]?.ToString() ?? fallback;
        bool Changed(string key) => !JsonNode.DeepEquals(previous[key], saved[key]);
        if (Changed("frequency") && wsFrequency.SelectedItem?.ToString() == Old("frequency", "auto"))
            wsFrequency.SelectedItem = saved.Text("frequency", "auto");
        if (Changed("horizon") && WsText(wsHorizon) == Old("horizon", "0"))
            wsHorizon.Text = saved.NumberText("horizon", "0");
        if (Changed("confidence_pct") && WsText(wsConfidence) == Old("confidence_pct", "90"))
            wsConfidence.Text = saved.NumberText("confidence_pct", "90");
        if (Changed("scenario_pct") && WsText(wsScenario) == Old("scenario_pct"))
            wsScenario.Text = saved["scenario_pct"]?.ToString() ?? "";
        if (!CalendarKeys.Any(Changed)) return;
        if (WsText(periodLength) != Old("interval_size", "1") || periodUnit.SelectedItem?.ToString() != Old("interval_unit", "day") ||
            WsText(periodOrigin) != Old("interval_anchor") || WsText(exclusions) != Old("holidays") ||
            WsText(boundaries) != Old("custom_boundaries")) return;
        foreach (string key in new[] { "fiscal_month", "rolling_days" })
            if (wsOptions.TryGetValue(key, out var input) && WsText(input).Length != 0) return;
        var days = ValuesIn(Old("working_days", "1,2,3,4,5,6,7"));
        for (int i = 0; i < workingWeek.Count; i++)
            if (workingWeek[i].IsChecked != days.Contains((i + 1).ToString(CultureInfo.InvariantCulture))) return;
        var selected = ValuesIn(Old("frequencies"));
        foreach (var (key, entry) in extraIntervals)
            if (entry.pick.IsChecked != selected.Contains(key) || WsText(entry.horizon).Length != 0) return;
        ResetCalendarControls();
    }
}
