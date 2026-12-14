using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Automation;
using System.Windows.Controls;
#else
using Avalonia.Automation;
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record ChartProbe(ComboBox View, ComboBox Kind, ComboBox Axis, ComboBox Palette, ComboBox Precision,
        Slider Zoom, TextBox Filter, StackPanel Graph, WrapPanel Points, StackPanel Details, Button Forward, TextBlock Window);
    private ChartProbe? probeChart;
    private (StackPanel Board, Panel Controls, Dictionary<string, StackPanel> Panels)? probeDeck;

    // Called only during the explicit private demonstration. All displayed
    // values below are taken from the ordinary production run and controls.
    private async Task<JsonObject> ExerciseAdaptiveComponentsAsync(Func<Button, Task> click, bool forecast)
    {
        if (!IntelligenceProbe || !wsLast["analytics"].Flag("verified") || wsLast["routing"].Flag("agent_attempted"))
            throw new InvalidOperationException("This probe needs a verified deterministic demonstration.");
        var chart = probeChart ?? throw new InvalidOperationException("The generated chart was absent.");
        var deck = probeDeck ?? throw new InvalidOperationException("The adaptive dashboard was absent.");
        var original = wsLast.ToJsonString();
        var values = (forecast ? wsLast["forecast"]!["predictions"] : wsLast["analytics"]!["rows"])!.AsArray();
        string key = forecast ? "date" : "group";
        string first = values[0].Text(key), exact = values[0].Text("value");
        LearningRequire(chart.Graph.Children.OfType<Viewbox>().Single().Child is Canvas { Children.Count: > 4 }
            && chart.Points.Children.Count == Math.Min(values.Count, 10), "The chart did not contain the actual series.");
        var button = chart.Points.Children.OfType<Button>().First();
        string name = AutomationProperties.GetName(button) ?? "";
        LearningRequire(name.Contains(first, StringComparison.Ordinal) && name.Contains(exact, StringComparison.Ordinal),
            "An accessible chart mark did not include both the coordinate and exact value.");
        await click(button);
        LearningRequire(chart.Details.Children.OfType<TextBox>().Any(b => WsText(b).Contains(exact, StringComparison.Ordinal)
            && (forecast || WsText(b).Contains("Evidence", StringComparison.Ordinal))), "The selected point did not expose its evidence.");
        chart.Zoom.Value = 2;
        LearningRequire(chart.Points.Children.Count == 2, "Zoom did not update the plot.");
        await click(chart.Forward);
        LearningRequire(!AutomationProperties.GetName(chart.Points.Children.OfType<Button>().First())!.Contains(first, StringComparison.Ordinal),
            "Panning did not change the first displayed coordinate.");
        chart.Filter.Text = first;
        for (int attempt = 0; attempt < 50 && chart.Points.Children.Count != 1; attempt++) await Task.Delay(20);
        LearningRequire(chart.Points.Children.Count == 1, "The chart filter did not select the expected coordinate.");
        chart.Filter.Text = "";
        for (int attempt = 0; attempt < 50 && chart.Points.Children.Count != 2; attempt++) await Task.Delay(20);
        chart.Kind.SelectedItem = "dots"; chart.Axis.SelectedItem = "fit";
        chart.Palette.SelectedItem = "accessible"; chart.Precision.SelectedIndex = 3;
        LearningRequire(chartDraft is { Kind: "dots", Axis: "fit", Colors: "accessible", Precision: 2 },
            "Chart customization was not applied.");
        using var buffer = new MemoryStream();
        await chartDraft!.WriteAsync(buffer); buffer.Position = 0;
        LearningRequire(ChartOptions.Import(buffer) == chartDraft, "Chart preferences did not round trip.");
        LearningRequire(AxisNumber.Parse("123456789012345678901234567890.125")?.Format(2, "raw", CultureInfo.InvariantCulture)
            == "123,456,789,012,345,678,901,234,567,890.12", "A large value lost precision.");
        if (forecast)
        {
            chart.View.SelectedIndex = 1;
            LearningRequire(AutomationProperties.GetName(chart.Points.Children.OfType<Button>().First())!.Contains("Hypothetical", StringComparison.Ordinal),
                "A scenario was not identified as hypothetical.");
            chart.View.SelectedIndex = 0;
        }
        chart.Kind.SelectedItem = "auto"; chart.Axis.SelectedItem = "zero";
        chart.Palette.SelectedItem = "auto"; chart.Precision.SelectedIndex = 0;
        var panel = deck.Panels["chart"];
        Button Arrange(string title)
        {
            var header = (StackPanel)panel.Parent!;
            var menu = header.Children.OfType<WrapPanel>().Single().Children.OfType<Expander>().Single();
            menu.IsExpanded = true;
            return ((WrapPanel)menu.Content!).Children.OfType<Button>().Single(b => b.Content?.ToString() == title);
        }
        await click(Arrange("Pin"));
        LearningRequire(panelChoices.First().Id == "chart" && panelChoices.First().Pinned, "The pinned chart did not move to the front.");
        await click(Arrange("Collapse"));
        LearningRequire(panelChoices.First().Collapsed, "Chart did not collapse.");
        var show = ((StackPanel)panel.Parent!).Children.OfType<WrapPanel>().Single().Children.OfType<Button>()
            .Single(button => button.Content?.ToString() == "Show");
        LearningRequire(AutomationProperties.GetName(show) == "Show Explore values", "The chart has no direct, named Show action.");
        await click(show);
        LearningRequire(!panelChoices.First().Collapsed && ReferenceEquals(probeChart, chart), "Show lost the chart or its state.");
        await click(Arrange("Collapse"));
        await click(Arrange("Expand"));
        await click(Arrange("Narrow"));
        LearningRequire(panel.MaxWidth == 480, "Chart did not resize.");
        await click(Arrange("Dismiss"));
        LearningRequire(panelChoices.First().Dismissed, "Chart remained visible.");
        await click(deck.Controls.Children.OfType<Button>().Single(b => b.Content?.ToString() == "Show Explore values"));
        string encoded = string.Concat(panelChoices.Select(c => c.Encode()));
        LearningRequire(ReadPanelChoices(encoded).First() is { Id: "chart", Pinned: true, Width: 1, Dismissed: false },
            "Dashboard preferences did not round trip.");
        await click(deck.Controls.Children.OfType<Button>().Single(b => b.Content?.ToString() == "Reset panel order and sizes"));
        panelChoices.Clear();
        LearningRequire(wsLast.ToJsonString() == original, "Changing the display altered the engine result.");
        var evidence = new JsonObject { ["result_count"] = values.Count, ["first_coordinate"] = first, ["exact_value"] = exact,
            ["visible_chart"] = true, ["accessible_point"] = true, ["point_evidence"] = true,
            ["zoom_pan_filter"] = true, ["style_round_trip"] = true, ["layout_controls"] = true,
            ["unchanged_engine_response"] = true };
        if (!forecast)
        {
            // Exercise a draft, two real profile writes and restoration over
            // the private engine. Changes must not mutate the checked result.
            LearningRequire(new[] { "", "USD", "EUR€", "₹", "ABCDEFGH" }.All(ValidChartCaption)
                && new[] { "USD20", " A", "US D", "USD_", "ABCDEFGHI", "£1" }.All(v => !ValidChartCaption(v)),
                "Chart caption validation disagrees with the engine contract.");
            var draft = DraftFor(wsLast);
            draft.Followup!.Text = "Analyze the current measure";
            chart.Zoom.Value = 3;
            chart.Filter.Text = first;
            await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject
                { ["dashboard_layout"] = encoded, ["chart_type"] = "dots", ["chart_palette"] = "accessible", ["chart_currency"] = "EUR€" } });
            var profile = await RequestAsync("workspace.settings", new() { ["mode"] = WorkspaceMode });
            LearningRequire(profile["effective"].Text("dashboard_layout") == encoded && chartDraft?.Currency == "EUR€"
                && profile["effective"].Text("chart_type") == "dots" && probeChart?.Kind.SelectedItem?.ToString() == "dots"
                && probeChart.Zoom.Value == 3 && WsText(probeChart.Filter) == first && probeDeck?.Panels["chart"].MaxWidth == 480,
                "The saved chart and dashboard did not bind to the result or preserve its viewport.");
            await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject { ["dynamic_components"] = false } });
            LearningRequire(probeChart is null && probeDeck is null && wsResults.Children.Count > 1
                && wsSuggestions.Children.Count == 0 && wsLast.ToJsonString() == original,
                "Disabling generated components must retain exact results without adaptive panels.");
            await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "dynamic_components" });
            LearningRequire(probeChart?.Kind.SelectedItem?.ToString() == "dots" && WsText(draft.Followup!) == "Analyze the current measure",
                "Restoring dynamic components lost the saved chart or the draft follow-up.");
            foreach (string field in new[] { "dashboard_layout", "chart_type", "chart_palette", "chart_currency" })
                await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = field });
            chart = probeChart ?? throw new InvalidOperationException("The saved chart was not restored.");
            LearningRequire(chart.Kind.SelectedItem?.ToString() == "auto" && wsLast.ToJsonString() == original,
                "A display-only restoration changed the result.");
            await click(chart.Points.Children.OfType<Button>().First());
            await click(chart.Details.Children.OfType<WrapPanel>().Single().Children.OfType<Button>().Single());
            LearningRequire(WsText(wsFilter) == first && WsText(wsDimension) == "Item", "Drill-through lost its dimension or group.");
            var followup = probeDeck!.Value.Panels["followup"];
            await click(followup.Children.OfType<WrapPanel>().SelectMany(r => r.Children.OfType<Button>())
                .Single(c => c.Content?.ToString() == "Send follow-up"));
            LearningRequire(!wsLast["routing"].Flag("agent_attempted") && wsLast["analytics"].Flag("verified")
                && wsLast["analytics"].Text("total") == exact && wsLast["analytics"]?["policy"]?["filters"].Text("Item") == first,
                "The follow-up did not use the exact selected group and verified measure. " + wsStatus.Text);
            wsFilter.Text = ""; wsPrompt.Text = "";
            evidence["validated_currency_caption"] = true;
            evidence["dynamic_disabled"] = true;
            evidence["saved_style_restored"] = true;
            evidence["filtered_followup_total"] = exact;
        }
        return evidence;
    }
}
