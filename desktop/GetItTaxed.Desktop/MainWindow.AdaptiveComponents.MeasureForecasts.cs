using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Independent result sections; never overlay different units on one axis.
    private void BuildMeasureForecasts(StackPanel host, JsonObject forecast)
    {
        if (forecast["measure_forecasts"] is not JsonObject bundle) return;
        var entries = bundle["results"].Entries().OfType<JsonObject>().ToArray();
        if (entries.Length == 0) return;
        var section = OptionalSection(host, "Forecast other business measures");
        WsLabel(section, $"{bundle.Text("successful")} of {bundle["requested"].Entries().Count()} measures fitted. " +
            "Each uses its own original units and forecast checks. Shared decision assumptions apply to the primary measure; other choices are separate.");
        WsLabel(section, "Completion: " + bundle.Text("status") + " · Primary: " + bundle.Text("primary_status"));
        WsTable(section, "Additional forecast status", null, "metric", "status",
            ["coverage", "unit_basis", "summary"], entries);
        string[] names = entries.Select(x => x.Text("metric")).ToArray();
        var pick = new ComboBox { ItemsSource = names, SelectedIndex = 0 };
        WsField(section, "Choose forecast measure", pick, 245);
        var body = new StackPanel(); section.Children.Add(body);
        void Draw()
        {
            if (pick.SelectedItem is not string name) return;
            var selected = entries.Single(x => x.Text("metric") == name);
            body.Children.Clear();
            WsLabel(body, selected.Text("summary"));
            WsDetail(body, "Your separate forecast choices", selected["requested_options"]);
            if (selected["report"] is JsonObject report && report.Text("status") == "ok"
                && report["verification"].Flag("passed") && !report["verification"].Flag("forecast_is_audit_evidence"))
            {
                WsLabel(body, "These are estimates, not recorded amounts. " + selected.Text("unit_basis"));
                WsTable(body, "Estimates and uncertainty", report["predictions"], "date", "value", ["lower","upper"]);
                WsTable(body, "Hypothetical estimates", report["scenario"], "date", "value", ["lower","upper"]);
                WsDetail(body, "Measure-specific decision assumptions", report["decisions"]);
                WsDetail(body, "Chronological evaluation", report["evaluation"]);
                WsDetail(body, "Final holdout checks", report["backtest"]);
                WsDetail(body, "Model selection", report["trials"]);
                WsTable(body, "Group forecast coverage", report["groups"], "group", "status", ["dimension","model","summary"]);
                WsDetail(body, "Calendar resolutions", report["multiresolution"]);
                WsDetail(body, "Later observations", report["outcome"]);
                WsLabel(body, "Receipt: " + report.Text("receipt_sha256"));
            }
            ApplyWorkspaceAppearance();
        }
        pick.SelectionChanged += (_,_) => Draw();
        Draw();
    }
}
