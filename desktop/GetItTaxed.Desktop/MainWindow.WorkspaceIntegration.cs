using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
#else
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.LogicalTree;
using Avalonia.VisualTree;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static void CreateWorkspaceReport(string path)
    {
        // Twenty-four months with one, two or three identical detail rows.
        // A count of 48, a sum of 96 and a footer outside the body distinguish the operations.
        var records = Enumerable.Range(0, 24).SelectMany(month => Enumerable.Repeat(
            new DateTime(2020, 1, 1).AddMonths(month).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), 1 + month % 3));
        string body = string.Concat(records.Select((date, index) =>
            $"""<row r="{index+4}"><c r="A{index+4}" t="inlineStr"><is><t>{date}</t></is></c><c r="B{index+4}" t="inlineStr"><is><t>Desk</t></is></c><c r="C{index+4}"><v>2</v></c></row>"""));
        WriteProbeWorkbook(path, $"""
            <?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
            <dimension ref="A1:C52"/><sheetData>
            <row r="1"><c r="A1" t="inlineStr"><is><t>Intake overview</t></is></c></row>
            <row r="2"><c r="A2" t="inlineStr"><is><t>All channels</t></is></c></row>
            <row r="3"><c r="A3" t="inlineStr"><is><t>Date</t></is></c><c r="B3" t="inlineStr"><is><t>Channel</t></is></c><c r="C3" t="inlineStr"><is><t>Amount</t></is></c></row>
            {body}
            <row r="52"><c r="A52" t="inlineStr"><is><t>Total</t></is></c><c r="C52"><f>SUM(C4:C51)</f></c></row>
            </sheetData><mergeCells count="2"><mergeCell ref="A1:C1"/><mergeCell ref="A2:C2"/></mergeCells></worksheet>
            """);
    }

    // Only the explicit synthetic probe can exercise these production controls.
    internal async Task<JsonObject> ExerciseWorkspaceAsync(EngineClient client, JsonObject demo, string data, JsonObject? cleanSettings = null)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration") || demo.Text("status") != "verified" || RunIsBusy(demo))
            throw new InvalidOperationException("The business workspace probe requires a completed synthetic demonstration.");
        var savedClient = engine; bool wasReady = ready;
        engine = client; ready = true;
        try
        {
            if (cleanSettings is null)
                LoadSettings((await RequestAsync("settings.get"))["settings"]!.AsObject());
            await NavigateBehaviorPageAsync("Workspace");
            await LoadWorkspaceAsync();
            LearningRequire(WorkspaceMode == "deterministic" && !wsEditors.ContainsKey("planner_profile"),
                "A new local workspace did not start with the deterministic profile.");
            var responsive = await ExerciseSmallScreenAsync();
            string folder = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(data))!, Path.GetFileName(data) + "-business-probe");
            Directory.CreateDirectory(folder);
            string file = Path.Combine(folder, "observations.csv");
            await File.WriteAllLinesAsync(file, new[] { "Date,Item,Invoice,Amount" }.Concat(
                Enumerable.Range(0, 24).Select(i => string.Create(CultureInfo.InvariantCulture,
                    $"{new DateTime(2020,1,1).AddMonths(i):yyyy-MM-dd},Item-{i % 3},I{i},{100+i}"))));
            async Task Click(Button button)
            {
                wsProbeClick = null;
                if (!button.IsEnabled) throw new InvalidOperationException("Workspace button disabled " + button.Content);
                button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                await (wsProbeClick ?? throw new InvalidOperationException("Workspace button did not dispatch " + button.Content));
            }
#if !WINDOWS
            async Task RequestTheme(string buttonLabel, string expectedTheme)
            {
                wsPrompt.Text = "Set theme to dark";
                var sending = Click(wsSend);
                if (Avalonia.Application.Current?.ApplicationLifetime is not Avalonia.Controls.ApplicationLifetimes.IClassicDesktopStyleApplicationLifetime app)
                    throw new InvalidOperationException("The dialog probe requires an active desktop lifetime.");
                Button? choice = null;
                for (int attempt = 0; attempt < 100 && !sending.IsCompleted && choice is null; attempt++)
                {
                    await Task.Delay(20);
                    choice = app.Windows.SingleOrDefault(w => w.Title == "Confirm changes")?
                        .GetVisualDescendants().OfType<Button>().SingleOrDefault(b => (string?)b.Content == buttonLabel);
                }
                if (choice is null) throw new InvalidOperationException("The preference command did not request confirmation.");
                choice.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                await sending;
                var stored = await RequestAsync("workspace.settings", new() { ["mode"] = "deterministic" });
                LearningRequire(stored["effective"].Text("theme") == expectedTheme, "The confirmed theme and the stored preference disagree.");
            }
            await RequestTheme("Cancel", "system");
            await RequestTheme("Continue", "dark");
            await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "theme" });
            wsPrompt.Text = "";
#endif
            templateFolder.Text = Path.GetDirectoryName(demo.Text("template_path"));
            await DiscoverTemplatesAsync();
            LearningRequire(discoveredMasters.ItemsSource!.Cast<string>().Any(path => Path.GetFullPath(path) == Path.GetFullPath(demo.Text("template_path"))),
                "Master discovery did not show the current synthetic template.");
            var multiSource = new JsonObject(); AddAuditSources(multiSource, folder);
            LearningRequire(multiSource["extra_source_paths"].Entries().Single().TextValue() == Path.GetFullPath(folder),
                "Additional source path did not reach the audit request.");
            await ShowCapabilitiesAsync();
            LearningRequire(wsResults.Children.Count > 0, "Capability search did not display the engine registry.");
            wsPreferences.IsExpanded = true;
            wsSearch.Text = "horizon";
            ((TextBox)wsEditors["horizon"]).Text = "8";
            await Click(wsSaveButton);
            var profile = await RequestAsync("workspace.settings", new() { ["mode"] = "deterministic" });
            var alternative = await RequestAsync("workspace.settings", new() { ["mode"] = "hybrid" });
            LearningRequire(profile["effective"].Number("horizon") == 8 && alternative["effective"].Number("horizon", -1) == 0 && alternative["effective"].Text("frequency") == "auto",
                "The saved profile leaked across modes or did not reach the engine. " + wsStatus.Text);
            await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "horizon" });
            LearningRequire(WsText(wsHorizon) == "0", "Single-setting restore did not reach the displayed forecast horizon.");
            wsSearch.Text = ""; wsPreferences.IsExpanded = false;
            wsSource.Text = file; wsMetric.Text = "Amount"; wsDimension.Text = "Item";
            await AwaitProbeLayoutAsync();
            LearningRequire(wsSourceName.IsVisible && wsSourceName.Text == Path.GetFileName(file) &&
                wsAnalyze.IsVisible && wsPredict.IsVisible,
                "Choosing a file must show its name and the available data actions.");
            var auditRetry = await ExerciseAuditQuestionRetryAsync(demo, file, Click);
            await Click(wsAnalyze);
            LearningRequire(wsLast["analytics"].Flag("verified") && wsLast["analytics"].Text("total") == "2676"
                && wsLast["analytics"]?["rows"].Entries().Count() == 3 && wsResults.Children.Count > 0,
                "Business analysis did not match the independent synthetic total and three item groups. " + wsStatus.Text);
            LearningRequire(wsDateBasis.Text("column") == "Date" && wsDateBasis.Text("selection") == "header"
                && wsDateEvidence?.Text?.Contains(" ·   Date   · ") == true,
                "The automatically selected date heading was absent from the analysis.");
            await ExerciseAppRefreshAsync();
            JsonObject adaptiveAnalysis = await ExerciseAdaptiveComponentsAsync(Click, false);
            wsDimension.Text = "";
            wsPrompt.Text = "Forecast the next six months";
            await Click(wsSend);
            LearningRequire(wsLast["forecast"].Text("status") == "ok" && wsLast["forecast"]?["predictions"].Entries().Count() == 6
                && !wsLast["routing"].Flag("agent_attempted"), "The typed local forecast failed. " + wsStatus.Text);
            LearningRequire(wsDateBasis.Text("column") == "Date" && wsDateEvidence?.Text?.Contains(" ·   Date   · ") == true,
                "The typed forecast omitted its observed event field.");
            wsHorizon.Text = "1200"; wsScenario.Text = "-20";
            await Click(wsPredict);
            LearningRequire(wsLast["forecast"]?["predictions"].Entries().LastOrDefault().Text("date") == "2121-12-01"
                && wsLast["forecast"]?["scenario"].Entries().Count() == 1200, "The 100-year monthly calculation failed. " + wsStatus.Text);
            JsonObject adaptiveForecast = await ExerciseAdaptiveComponentsAsync(Click, true);
            string raw = Path.Combine(folder, "intake.xlsx");
            CreateWorkspaceReport(raw);
            wsSource.Text = raw; wsHorizon.Text = "6"; wsScenario.Text = "0";
            await Click(wsAnalyze);
            LearningRequire(wsLast["analytics"].Text("total") == "96"
                && wsLast["analytics"]?["structural_evidence"].Entries().Any(row =>
                    row.Text("cell") == "C52" && row.Text("role") == "footer" && row.Text("formula") == "=SUM(C4:C51)") == true,
                "The raw report did not reconcile to its physical body and total. " + wsStatus.Text);
#if !WINDOWS
            LearningRequire(wsResults.GetLogicalDescendants().OfType<TextBlock>().Any(label =>
                label.Text?.Contains("Header row 3   ·   Detail rows 4–51   ·   Total row 52") == true),
                "The source boundary was absent from the workspace.");
#endif
            wsCountRows.IsChecked = true;
            await Click(wsAnalyze);
            LearningRequire(!wsMetric.IsEnabled && wsLast["analytics"].Text("metric_type") == "physical_row_count"
                && wsLast["analytics"].Text("total") == "48", "Physical row counting failed. " + wsStatus.Text);
            await Click(wsPredict);
            LearningRequire(wsLast["forecast"]?["settings"].Text("minimum") == "0"
                && wsLast["forecast"]?["predictions"].Entries().Count() == 6
                && BuildWorkspaceRequest("forecast", Path.Combine(folder, "review.xlsx")).Text("metric") == RowCountMetric,
                "The forecast did not retain the selected physical count. " + wsStatus.Text);
            wsCountRows.IsChecked = false; wsMetric.Text = ""; wsPrompt.Text = "Forecast row count for the next three months";
            await Click(wsSend);
            LearningRequire(wsCountRows.IsChecked == true && wsLast["forecast"]?["predictions"].Entries().Count() == 3
                && wsLast["forecast"]?["settings"].Text("metric_type") == "physical_row_count",
                "The row count question did not resolve to a three-month forecast. " + wsStatus.Text);
            JsonObject calendars = await ExerciseWorkspaceCalendarAsync(Click, folder);
            JsonObject avde = await ExerciseAdaptiveVisualsAsync();
            var bookkeeping = await ExerciseWorkspaceSignsAsync(Click, folder);
            var eventDates = await ExerciseEventDateAsync(Click, folder);
            JsonObject firstRun = await ExerciseMaximumProfilesAsync(Click);
            var runtimeReset = await ExerciseSharedRuntimeAsync(cleanSettings);
            var historyReview = await ExerciseHistoryReviewAsync(demo, Click);
            return new JsonObject {
#if WINDOWS
                ["windows_personalization"] = await ExerciseWindowsPersonalizationAsync(Click, folder),
#endif
                ["audit_question_retry"] = auditRetry, ["app_refresh_button_and_ctrl_r"] = true,
                ["responsive_layout"] = responsive, ["event_date"] = eventDates, ["history_review"] = historyReview, ["accounting_signs"] = bookkeeping, ["runtime_reset"] = runtimeReset, ["adaptive_visuals"] = avde, ["calendars"] = calendars, ["factory"] = firstRun,
                ["adaptive_analysis"] = adaptiveAnalysis, ["adaptive_forecast"] = adaptiveForecast, ["synthetic_only"] = true, ["actual_button_clicks"] = true, ["discover_templates"] = true, ["capabilities"] = true, ["forecast_periods"] = 1200,
                ["physical_row_count"] = 48, ["raw_sum"] = "96", ["raw_body"] = "4–51", ["count_forecast_periods"] = 3,
                ["mode_profile_isolation"] = true, ["deterministic_no_provider"] = true, ["analytical_total"] = "2676",
                ["group_count"] = 3, ["local_question_periods"] = 6, ["scenario_pct"] = "-20" };
        }
        finally { engine = savedClient; ready = wasReady; RefreshWorkspaceAvailability(); }
    }

    private async Task<JsonObject> ExerciseAuditQuestionRetryAsync(JsonObject demo, string file, Func<Button, Task> click)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration")) throw new InvalidOperationException("Synthetic test only.");
#if WINDOWS
        IEnumerable<T> Results<T>() => LogicalDescendants(wsResults).OfType<T>();
#else
        IEnumerable<T> Results<T>() => wsResults.GetLogicalDescendants().OfType<T>();
#endif
        string id = demo.Text("run_id"), name = Path.GetFileName(demo.Text("template_path"));
        var priorScope = wsQuestionScope.DeepClone();
        AdoptQuestionScope(new JsonObject { ["rank_limit"] = 3 });
        LearningRequire(wsQuestionScopeHost.IsVisible && wsQuestionScopeHost.Children.Count > 0,
            "The file limits are missing from the question box.");
        await ShowAuditsAsync("");
        Results<TextBox>().Single(box => AutomationProperties.GetName(box) == "Find in Past audits").Text = id;
        await AwaitProbeLayoutAsync();
        await click(Results<Button>().Single(b => b.Content is TextBlock title && title.Text == name));
        await AwaitProbeLayoutAsync();
        LearningRequire(wsAuditId == id && wsSourceName.Text?.Contains(name) == true &&
            !wsOpenTools.IsVisible && !wsAttach.IsVisible && !wsQuestionScopeHost.IsVisible && !wsAnalyze.IsVisible && !wsPredict.IsVisible,
            "The selected audit and the previously attached file shared controls.");
        var details = Results<Expander>().Single(group => group.Header as string == "Technical details");
        LearningRequire(!details.IsExpanded && details.Content is null &&
            !Results<TextBox>().Any(box => box.IsReadOnly && box.Text?.Contains(id) == true),
            "The audit selection exposed the full internal record before it was requested.");
        details.IsExpanded = true;
        await AwaitProbeLayoutAsync();
        LearningRequire(details.Content is TextBox record && record.Text?.Contains(id) == true,
            "The full audit record was unavailable on request.");
        details.IsExpanded = false;

        // The real engine rejects questions above its 4,096-character limit.
        string rejected = new string('x', 4097);
        wsPrompt.Text = rejected;
        await click(wsSend);
        await AwaitProbeLayoutAsync();
        LearningRequire(wsStatus.Text?.Contains("short question") == true && wsLast.Count == 0 &&
            wsPrompt.Text == rejected && wsAuditId == id && !wsOpenTools.IsVisible && !wsAnalyze.IsVisible,
            "A rejected audit question lost the draft or switched back to the file.");
        wsPrompt.Text = "Show audit evidence";
        var retry = BuildWorkspaceRequest("ask");
        LearningRequire(retry.Text("run_id") == id && !retry.ContainsKey("source") && !retry.ContainsKey("rank_limit"),
            "The retry included the previous file or a different audit.");
        await click(wsSend);
        LearningRequire(wsAuditId == id && wsLast.Text("action") == "audit" &&
            wsLast["evidence"].Entries().Any() && wsLast["analytics"] is null,
            "The corrected question did not produce the selected audit’s evidence. " + wsStatus.Text);
        await click(wsRemove);
        await AwaitProbeLayoutAsync();
        LearningRequire(wsAuditId is null && WsText(wsSource) == file && wsOpenTools.IsVisible &&
            wsAnalyze.IsVisible && wsSourceName.Text == Path.GetFileName(file),
            "Leaving the audit failed to restore the previous file.");
        LearningRequire(wsQuestionScopeHost.IsVisible && wsQuestionScope.Number("rank_limit") == 3,
            "Returning to the file lost its question limits.");
        ClearQuestionScope(); AdoptQuestionScope(priorScope);
        return new() { ["file_filters_separate"] = true, ["details_on_request"] = true, ["engine_rejection"] = true,
            ["retry_bound_to_audit"] = true, ["file_restored_on_exit"] = true };
    }
}

public partial class MainWindow
{
    private async Task<JsonObject> ExerciseWorkspaceSignsAsync(Func<Button,Task> click, string folder)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        var file = Path.Combine(folder, "Ledger.csv");
        File.WriteAllLines(file, ["Date,Amount", "2024-01-03,150.25 DR", "2024-01-04,25.50 CR"]);
        ClearAnalysisOptions(); LoadWorkspaceOverrides();
        wsSource.Text = file; wsPrompt.Text = "";
        wsMetric.Text = "Amount"; wsDimension.Text = ""; wsDateColumn.Text = "Date";
        var request = BuildWorkspaceRequest("analytics", "");
        LearningRequire(!request.ContainsKey("accounting_sign"), "A new input inherited a sign convention.");
        foreach (var (index, expected) in new[] { (1, 124.75m), (2, -124.75m) })
        {
            wsAccountingSign.SelectedIndex = index;
            await click(wsAnalyze);
            var report = wsLast["analytics"];
            LearningRequire(report.Flag("verified") && report?["accounting_evidence"].Entries().Count() == 2 &&
                decimal.TryParse(report.Text("total"), NumberStyles.Number, CultureInfo.InvariantCulture, out var actual) && actual == expected,
                "The saved sign choice did not reproduce the independent ledger total. " + wsStatus.Text);
        }
        wsSource.Text = ""; await Task.Yield();
        LearningRequire(wsAccountingSign.SelectedIndex == 0, "Sign convention leaked to the next source.");
        ClearAnalysisOptions(); LoadWorkspaceOverrides();
        return new JsonObject { ["debit_positive"] = "124.75", ["credit_positive"] = "-124.75", ["evidence_rows"] = 2 };
    }

    private async Task<JsonObject> ExerciseWorkspaceCalendarAsync(Func<Button,Task> click, string folder)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        var file = Path.Combine(folder, "Forecast-calendar.csv");
        var origin = new DateTime(2023,1,2);
        File.WriteAllLines(file, Enumerable.Range(0,364).Select(n => origin.AddDays(n)
            .ToString("yyyy-MM-dd",CultureInfo.InvariantCulture) + ",5").Prepend("Date,Amount"));
        ClearAnalysisOptions(); LoadWorkspaceOverrides();
        wsSource.Text = file; wsMetric.Text = "Amount"; wsDimension.Text = ""; wsDateColumn.Text = "Date";
        wsFrequency.SelectedItem = "daily"; wsHorizon.Text = "91";
        extraIntervals["weekly"].pick.IsChecked = true;
        extraIntervals["weekly"].horizon.Text = "13";
        await click(wsPredict);
        var forecasts = wsLast["forecast"]?["multiresolution"] as JsonObject;
        var days = forecasts?["results"].Entries().SingleOrDefault(x => x.Text("frequency") == "daily");
        var weeks = forecasts?["results"].Entries().SingleOrDefault(x => x.Text("frequency") == "weekly");
        LearningRequire(days?["predictions"].Entries().Count() == 91 && weeks?["predictions"].Entries().Count() == 13,
            "The simultaneous output horizons did not reach both fits. " + wsStatus.Text);
        var sums = forecasts!["reconciliation"].Entries().SelectMany(r => r["predictions"].Entries()).ToArray();
        LearningRequire(sums.Length == 13 && sums.All(r => decimal.Parse(WsValue(r["value"]), CultureInfo.InvariantCulture) == 35m),
            "Complete daily periods did not reproduce 13 weekly totals.");
        ResetCalendarControls();
        wsFrequency.SelectedItem = "hourly"; wsHorizon.Text = "24";
        await click(wsPredict);
        LearningRequire(wsLast["forecast"]?["predictions"].Entries().Any() != true && !wsLast.Flag("verified"),
            "A daily source was accepted as observed hours.");
        wsFrequency.SelectedItem = "custom"; periodLength.Text = "2"; periodUnit.SelectedItem = "day";
        await click(wsPredict);
        LearningRequire(wsLast["forecast"]?["predictions"].Entries().Count() == 24,
            "The custom two-day forecast failed. " + wsStatus.Text);
        LoadWorkspaceOverrides();
        return new JsonObject { ["daily"] = 91, ["weekly"] = 13, ["complete_weekly_totals"] = sums.Length,
            ["two_day_intervals"] = 24, ["finer_history_refused"] = true };
    }
}

public partial class MainWindow
{
    private async Task<JsonObject> ExerciseAppearanceControlsAsync(Func<Button,Task> click)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        var theme = (ComboBox)wsEditors["theme"];
        var originalTheme = theme.SelectedItem;
        bool dirty = wsProfileDirty;
        var originals = wsLookSliders.Keys.ToDictionary(key => key, key => ((TextBox)wsEditors[key]).Text);
        try
        {
            foreach (var (value, pick) in wsThemeChoices)
            {
                pick.IsChecked = true;
                LearningRequire(wsReaders["theme"]()?.ToString() == value && wsThemeChoices.Values.Count(p => p.IsChecked == true) == 1,
                    "The visible theme choice did not update its profile draft.");
            }
            theme.SelectedItem = "light";
            LearningRequire(wsThemeChoices["light"].IsChecked == true, "The theme selector lost an edited value.");
            foreach (var (key, slider) in wsLookSliders)
            {
                var field = (TextBox)wsEditors[key];
                var spec = wsConfig["schema"].Entries().Single(item => item.Text("key") == key);
                int min = spec.Number("min_nonzero", spec.Number("min")), max = spec.Number("max");
                LearningRequire(slider.Minimum == min && slider.Maximum == max, "Slider limits differ from the profile.");
                field.Text = min.ToString(CultureInfo.InvariantCulture);
                LearningRequire(slider.Value == min && slider.IsEnabled, "An exact value did not move its slider.");
                slider.Value = max;
                LearningRequire(wsReaders[key]()!.ToString() == max.ToString(CultureInfo.InvariantCulture),
                    "A slider did not reach the saved-setting reader.");
                field.Text = "";
                LearningRequire(WsText(field).Length == 0, "A slider replaced an unfinished edit.");
                field.Text = originals[key];
            }
            var scale = (TextBox)wsEditors["text_scale_pct"];
            scale.Text = "0";
            LearningRequire(!wsLookSliders["text_scale_pct"].IsEnabled, "Automatic text scale did not disable manual adjustment.");
            scale.Text = originals["text_scale_pct"];
            wsLookSliders["blur_pct"].Value = 41;
            wsLookSliders["font_size"].Value = 16;
            await click(wsPreview);
            LearningRequire(visualPreview.NumberText("blur_pct") == "41" && visualPreview.NumberText("font_size") == "16"
                && visualPreview.Text("theme") == "light", "Preview did not use the appearance controls.");
            await click(wsRevertPreview);
            LearningRequire(visualPreview is null && WsText((TextBox)wsEditors["blur_pct"]) == "41",
                "Ending preview discarded a slider value.");
            return new JsonObject { ["theme_choices"] = wsThemeChoices.Count, ["sliders"] = wsLookSliders.Count,
                ["precise_edits"] = true, ["automatic_scale"] = true, ["preview_preserved"] = true };
        }
        finally
        {
            if (visualPreview is not null) PreviewAdaptiveVisuals(null);
            theme.SelectedItem = originalTheme;
            foreach (var (key, text) in originals) ((TextBox)wsEditors[key]).Text = text;
            wsProfileDirty = dirty;
        }
    }

    private async Task<JsonObject> ExerciseMaximumProfilesAsync(Func<Button,Task> click)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        var checks = new JsonObject();
        int originalMode = wsModeIndex;
        try
        {
            for (int i = 0; i < AuditModes.Length; i++)
            {
                string mode = AuditModes[i].Id;
                var args = new JsonObject { ["mode"] = mode };
                var factory = await RequestAsync("workspace.settings", args);
                var defaults = factory["defaults"]!;
                LearningRequire(defaults.Text("adaptation_level") == "maximum" && defaults.Flag("dynamic_components")
                    && defaults.Flag("adaptive_layout") && defaults.Flag("adaptive_contrast")
                    && defaults.Flag("show_charts") && defaults.Text("forecast_model") == "auto"
                    && defaults.Text("frequency") == "auto" && defaults.Number("horizon", -1) == 0
                    && defaults.Text("theme") == "system" && !defaults.Flag("remember_history"),
                    "Factory policy failed for " + mode);
                AdoptWorkspaceProfile(i, factory);
                var registered = factory["schema"].Entries().Select(s => s.Text("key")).ToArray();
                LearningRequire(registered.Distinct().Count() == registered.Length && registered.All(key =>
                    key == "dashboard_layout" || wsEditors.ContainsKey(key) && wsReaders.ContainsKey(key))
                    && wsSearchCatalog.Count >= 50, "A setting or category has no control.");
                var before = factory.Number("revision", -1);
                var appearanceCheck = await ExerciseAppearanceControlsAsync(click);
                var draft = (ComboBox)wsEditors["theme"];
                draft.SelectedItem = "dark";
                await click(wsPreview);
                LearningRequire(visualPreview.Text("theme") == "dark", "Appearance preview did not use the draft.");
                var stillSaved = await RequestAsync("workspace.settings", new() { ["mode"] = mode });
                LearningRequire(stillSaved.Number("revision", -2) == before, "Preview committed a profile.");
                await click(wsRevertPreview);
                LearningRequire(visualPreview is null && draft.SelectedItem?.ToString() == "dark",
                    "Ending a preview erased the edit.");
                var proposed = await RequestAsync("workspace.save", new()
                {
                    ["mode"] = mode, ["preview"] = true,
                    ["instruction"] = "Make the interface dark, use a blue accent, reduce visual animations, increase the text size, make tables more compact and remember these settings for future audits."
                });
                var changes = proposed["preview"]?["changes"].Entries().Select(c => c.Text("key")).ToHashSet();
                LearningRequire(changes is not null && changes.IsSupersetOf(["theme", "accent", "motion", "font_size", "density"]),
                    "The settings sentence did not reach all five controls.");
                var checkReset = await RequestAsync("workspace.reset",
                    new() { ["mode"] = mode, ["preview"] = true, ["all_modes"] = true });
                LearningRequire(checkReset["preview"].Text("token").Length == 64 && checkReset.Number("revision", -2) == before,
                    "Factory review changed saved settings or lacked a change token.");
                // Drive the displayed controls for each profile. The returned receipt identifies
                // simulated OS signals separately from the native desktop and process checks.
                LearningRequire(WorkspaceMode == mode, "The selected workspace mode changed during preview.");
                var visualChecks = await ExerciseAdaptiveVisualsAsync();
                var after = await RequestAsync("workspace.settings", new() { ["mode"] = mode });
                LearningRequire(WorkspaceMode == mode && after.Number("revision", -2) == before
                    && JsonNode.DeepEquals(after["effective"], factory["effective"]),
                    "A display event changed the active profile or saved settings.");
                checks[mode] = new JsonObject { ["appearance_controls"] = appearanceCheck, ["visual_interactions"] = visualChecks, ["categories"] = wsSearchCatalog.Count, ["registered"] = registered.Length,
                    ["editor_coverage"] = true, ["preview_preserved_draft"] = true, ["local_preferences"] = changes!.Count,
                    ["maximum"] = true, ["reset_preview"] = true };
            }
        }
        finally
        {
            var restored = await RequestAsync("workspace.settings", new() { ["mode"] = AuditModes[originalMode].Id });
            AdoptWorkspaceProfile(originalMode, restored);
        }
        return checks;
    }
}

public partial class MainWindow
{
    private async Task<JsonObject> ExerciseEventDateAsync(Func<Button,Task> click, string folder)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        const string first = "Invoice Dt", second = "Posting Date";
        var file = Path.Combine(folder, "Event-days.csv");
        await File.WriteAllLinesAsync(file, [$"{first},{second},Amount", "16/05/2026,2026-03-03,12", "21/06/2026,2026-03-04,8"]);
        ClearAnalysisOptions(); LoadWorkspaceOverrides();
        wsSource.Text = file; await Task.Yield();
        wsMetric.Text = "Amount"; wsDimension.Text = ""; wsFrequency.SelectedItem = "daily";
        wsTools.IsExpanded = false;
        wsEventDateOptions.IsExpanded = false;
        await click(wsAnalyze);
        LearningRequire(wsLast.Count == 0 && wsResults.Children.Count == 0 && wsTools.IsExpanded && wsEventDateOptions.IsExpanded
            && wsDateWarning.Text?.Contains(first) == true && wsDateWarning.Text.Contains(second)
            && WsText(wsDateColumn).Length == 0 && wsDateFormat.SelectedIndex == 0,
            "The workspace failed to request an explicit event before calculating. " + wsStatus.Text);

        async Task<JsonArray> Run(string field, int format, string day1, string day2)
        {
            wsDateColumn.Text = field; wsDateFormat.SelectedIndex = format;
            wsEventDateOptions.IsExpanded = false;
            await click(wsAnalyze);
            var report = wsLast["analytics"];
            string[] dates = (report?["series"]).Entries().Select(row => row.Text("date")).ToArray();
            LearningRequire(report.Flag("verified") && dates.SequenceEqual([day1, day2])
                && report?["date_basis"].Text("selection") == "date_column" && report["date_basis"].Text("column") == field
                && report["date_basis"].Text("format") == EventDateFormats[format]
                && wsDateEvidence?.Text?.Contains(field) == true && wsDateEvidence.Text.Contains(EventDateLabels[format])
                && string.IsNullOrEmpty(wsDateWarning.Text),
                "Chosen date did not reach the verified periods and visible result. " + wsStatus.Text);
            return new JsonArray(dates.Select(day => (JsonNode)JsonValue.Create(day)!).ToArray());
        }
        var invoice = await Run(first, 1, "2026-05-16", "2026-06-21");
        await click(wsDateReview ?? throw new InvalidOperationException("The date review control is unavailable."));
        LearningRequire(wsEventDateOptions.IsExpanded, "Review did not reveal the date controls.");
        wsDateColumn.Text = second; wsDateFormat.SelectedIndex = 0;
        ApplyWorkspaceAppearance();
        LearningRequire(wsDateEvidence?.Text?.Contains(first) == true && wsDateEvidence.Text.Contains("DD/MM/YYYY"),
            "A draft edit changed the last accepted date basis.");
        var posting = await Run(second, 0, "2026-03-03", "2026-03-04");
        wsDateFormat.SelectedIndex = 1;
        wsSource.Text = ""; await Task.Yield();
        LearningRequire(WsText(wsDateColumn).Length == 0 && wsDateFormat.SelectedIndex == 0 && wsDateEvidence is null,
            "The previous event selection leaked across sources.");
        ClearAnalysisOptions(); LoadWorkspaceOverrides();
        return new JsonObject { ["ambiguity_blocked"] = true, ["invoice_dates"] = invoice, ["posting_dates"] = posting,
            ["review_opened"] = true, ["draft_isolated"] = true, ["cleared_on_source_change"] = true };
    }
}
