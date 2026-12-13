using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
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
    internal async Task<JsonObject> ExerciseWorkspaceAsync(EngineClient client, JsonObject demo, string data)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration") || demo.Text("status") != "verified" || RunIsBusy(demo))
            throw new InvalidOperationException("The business workspace probe requires a completed synthetic demonstration.");
        var savedClient = engine; bool wasReady = ready;
        engine = client; ready = true;
        try
        {
            await NavigateBehaviorPageAsync("Workspace");
            await LoadWorkspaceAsync();
            LearningRequire(WorkspaceMode == "deterministic" && !wsEditors.ContainsKey("planner_profile"),
                "A new local workspace did not start with the deterministic profile.");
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
            LearningRequire(profile["effective"].Number("horizon") == 8 && alternative["effective"].Number("horizon") == 6,
                "The saved profile leaked across modes or did not reach the engine. " + wsStatus.Text);
            await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "horizon" });
            LearningRequire(WsText(wsHorizon) == "6", "Single-setting restore did not reach the displayed forecast horizon.");
            wsSearch.Text = ""; wsPreferences.IsExpanded = false;
            wsSource.Text = file; wsMetric.Text = "Amount"; wsDimension.Text = "Item";
            await Click(wsAnalyze);
            LearningRequire(wsLast["analytics"].Flag("verified") && wsLast["analytics"].Text("total") == "2676"
                && wsLast["analytics"]?["rows"].Entries().Count() == 3 && wsResults.Children.Count > 0,
                "Business analysis did not match the independent synthetic total and three item groups. " + wsStatus.Text);
            wsDimension.Text = "";
            wsPrompt.Text = "Forecast the next six months";
            await Click(wsSend);
            LearningRequire(wsLast["forecast"].Text("status") == "ok" && wsLast["forecast"]?["predictions"].Entries().Count() == 6
                && !wsLast["routing"].Flag("agent_attempted"), "The typed local forecast failed. " + wsStatus.Text);
            wsHorizon.Text = "1200"; wsScenario.Text = "-20";
            await Click(wsPredict);
            LearningRequire(wsLast["forecast"]?["predictions"].Entries().LastOrDefault().Text("date") == "2121-12-01"
                && wsLast["forecast"]?["scenario"].Entries().Count() == 1200, "The 100-year monthly calculation failed. " + wsStatus.Text);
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
            return new JsonObject { ["synthetic_only"] = true, ["actual_button_clicks"] = true, ["discover_templates"] = true, ["capabilities"] = true, ["forecast_periods"] = 1200,
                ["physical_row_count"] = 48, ["raw_sum"] = "96", ["raw_body"] = "4–51", ["count_forecast_periods"] = 3,
                ["mode_profile_isolation"] = true, ["deterministic_no_provider"] = true, ["analytical_total"] = "2676",
                ["group_count"] = 3, ["local_question_periods"] = 6, ["scenario_pct"] = "-20" };
        }
        finally { engine = savedClient; ready = wasReady; RefreshWorkspaceAvailability(); }
    }
}
