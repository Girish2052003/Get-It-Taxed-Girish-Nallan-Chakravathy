using System.Globalization;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record CompareDimension(string? Field, string Label)
    {
        public override string ToString() => Label;
    }

    private sealed record ComparisonProbe(ComboBox Period, ComboBox Dimension, ComboBox View, TextBlock Summary);
    private sealed record ScenarioProbe(TextBox Percent, Slider Quick, Button Preview, TextBlock Summary,
        Func<JsonObject?> Last);
    private ComparisonProbe? probeComparison;
    private ScenarioProbe? probeScenario;

    // Data-bound selectors use the actual checked comparison records. There
    // are no generated handlers or arbitrary markup in the engine response.
    private void BuildComparisonBoard(StackPanel host, JsonObject result, JsonObject analysis, ResultDraft draft)
    {
        var periods = analysis["comparisons"].Entries().OfType<JsonObject>().ToArray();
        var groups = analysis["group_comparisons"].Entries().OfType<JsonObject>().ToArray();
        var kpis = analysis["period_kpis"].Entries().OfType<JsonObject>().ToArray();
        var changes = analysis["change_drivers"].Entries().OfType<JsonObject>().ToArray();
        var attribution = analysis["change_attribution"].Entries().OfType<JsonObject>().ToArray();
        var names = periods.Select(row => row.Text("period")).Distinct().ToArray();
        if (names.Length == 0) return;
        var dimensions = groups.Concat(changes).Select(row => row.Text("dimension"))
            .Where(name => name.Length > 0).Distinct().Select(name => new CompareDimension(name, name))
            .Prepend(new CompareDimension(null, "Overall")).ToArray();
        string[] views = ["Amounts", "Business measures", "Change drivers"];
        var controls = WsRow(host);
        var period = new ComboBox { ItemsSource = names, SelectedItem = names.Contains(draft.ComparisonPeriod)
            ? draft.ComparisonPeriod : names.Contains("MoM") ? "MoM" : names[0] };
        var dimension = new ComboBox { ItemsSource = dimensions, SelectedItem =
            dimensions.FirstOrDefault(x => x.Field == draft.ComparisonDimension) ?? dimensions[0] };
        var view = new ComboBox { ItemsSource = views, SelectedItem = views.Contains(draft.ComparisonView)
            ? draft.ComparisonView : views[0] };
        WsField(controls, "Compare period", period, 180);
        WsField(controls, "Breakdown", dimension, 200);
        WsField(controls, "Show", view, 175);
        var summary = WsLabel(host, "", 17);
        var body = new StackPanel(); host.Children.Add(body);
        void Draw()
        {
            if (period.SelectedItem is not string chosen || dimension.SelectedItem is not CompareDimension selected
                || view.SelectedItem is not string shown) return;
            draft.ComparisonPeriod = chosen; draft.ComparisonDimension = selected.Field; draft.ComparisonView = shown;
            var whole = periods.Single(row => row.Text("period") == chosen);
            summary.Text = $"{chosen} · {whole.Text("current_start")} – {whole.Text("current_end")} versus "
                + $"{whole.Text("previous_start")} – {whole.Text("previous_end")}";
            body.Children.Clear();
            WsLabel(body, $"Observed {WsValue(whole["current"])} · Earlier {WsValue(whole["previous"])}"
                + $" · Change {WsValue(whole["difference"])} · {WsValue(whole["change_pct"])}%");
            WsLabel(body, "A dash means unavailable. All values refer to recorded observations in the selected source.");
            bool Match(JsonObject row) => row.Text("period") == chosen &&
                (selected.Field is null ? row["dimension"] is null : row.Text("dimension") == selected.Field);
            if (shown == "Business measures")
            {
                var rows = kpis.Where(Match).ToArray();
                if (rows.Length == 0) WsLabel(body, "No supported secondary measures for this selection.");
                WsTable(body, "Business measures", null, "kpi", "current",
                    ["group", "previous", "difference", "change_pct", "unit"], rows);
            }
            else if (shown == "Change drivers")
            {
                if (selected.Field is null)
                    WsLabel(body, "Choose a breakdown to see the groups that contributed to this change.");
                else
                {
                    WsLabel(body, "Arithmetic contributions are not causes. Missing records are not proven zero activity.");
                    var rows = changes.Where(Match).ToArray();
                    if (rows.Length == 0) WsLabel(body, "No complete comparative total is available for this breakdown.");
                    WsTable(body, "Change attribution", null, "period", "net_change",
                        ["positive_contributions", "negative_contributions", "omitted_groups_with_observations"],
                        attribution.Where(Match).ToArray());
                    WsTable(body, "Change drivers", null, "group", "observed_change",
                        ["current", "previous", "observed_in", "absolute_movement_share_pct"], rows);
                }
            }
            else if (selected.Field is null)
                WsTable(body, "Overall comparison", null, "period", "current",
                    ["previous", "difference", "change_pct", "current_lines", "previous_lines"], [whole]);
            else
            {
                var rows = groups.Where(Match).ToArray();
                if (rows.Length == 0) WsLabel(body, "No observed groups in these two periods.");
                WsTable(body, "Group comparison", null, "group", "current",
                    ["previous", "difference", "change_pct", "current_lines", "previous_lines"], rows);
            }
            ApplyWorkspaceAppearance();
        }
        period.SelectionChanged += (_, _) => Draw();
        dimension.SelectionChanged += (_, _) => Draw();
        view.SelectionChanged += (_, _) => Draw();
        Draw();
        if (IntelligenceProbe) probeComparison = new(period, dimension, view, summary);
    }

    private void BuildScenarioBoard(StackPanel host, JsonObject result, JsonObject forecast, ResultDraft draft)
    {
        string commitment = result["scenario_preview"].Text("receipt_sha256");
        string source = WsText(wsSource), mode = WorkspaceMode, company = wsSelectedCompany, workspace = wsSelectedWorkspace;
        if (commitment.Length != 64) return;
        WsLabel(host, "Change the checked forecast without fitting another model. The resulting amounts are hypothetical, not observed values.");
        var percent = new TextBox { Text = draft.ScenarioPercent ?? forecast["decisions"].Text("scenario_pct", "0") };
        var quick = new Slider { Minimum = -100, Maximum = 100, TickFrequency = 1, IsSnapToTickEnabled = true, Value = 0 };
        if (decimal.TryParse(WsText(percent), NumberStyles.Number, CultureInfo.InvariantCulture, out decimal initial))
            quick.Value = (double)Math.Clamp(initial, -100m, 100m);
        var controls = WsRow(host);
        WsField(controls, "Quick change (%)", quick, 210);
        WsField(controls, "Exact change (%)", percent, 145);
        quick.ValueChanged += (_, _) => percent.Text = quick.Value.ToString("0", CultureInfo.InvariantCulture);
        var summary = WsLabel(host, "Choose Preview to calculate a new scenario.");
        var results = new StackPanel(); host.Children.Add(results);
        JsonObject? last = null;
        bool loading = false;
        int offset = draft.ScenarioOffset;
        bool Current() => ReferenceEquals(wsLast, result) && !closing && ready && WorkspaceMode == mode
            && WsText(wsSource) == source && wsSelectedCompany == company && wsSelectedWorkspace == workspace;
        string Read()
        {
            if (!decimal.TryParse(WsText(percent), NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint,
                    CultureInfo.InvariantCulture, out decimal value) || value < -100m || value > 1000000m)
                throw new UserInputException("Enter a percentage between -100 and 1000000.");
            return value.ToString(CultureInfo.InvariantCulture);
        }
        async Task Preview(int page)
        {
            if (loading) return;
            if (!Current()) throw new UserInputException("Run a fresh forecast for the current data.");
            string chosen = Read();
            var request = new JsonObject { ["mode"] = mode, ["receipt_sha256"] = commitment,
                ["scenario_pct"] = chosen, ["offset"] = page, ["limit"] = 24 };
            if (company.Length > 0) request["company"] = company;
            if (workspace.Length > 0) request["workspace_id"] = workspace;
            var client = engine;
            loading = true;
            try
            {
                var answer = await RequestAsync("workspace.scenario.preview", request);
                if (!Current() || !ReferenceEquals(client, engine) || Read() != chosen) return;
                if (answer.Text("kind") != "hypothetical_preview" || answer.Text("source_receipt_sha256") != commitment
                    || !answer.Flag("verified_arithmetic") || answer.Flag("forecast_is_audit_evidence"))
                    throw new UserInputException("The private engine did not validate this scenario.");
                draft.ScenarioPercent = chosen; draft.ScenarioOffset = offset = page;
                last = answer;
                results.Children.Clear();
                summary.Text = $"Hypothetical {chosen}% · first {WsValue(answer["first"]?["value"])}"
                    + $" · last {WsValue(answer["last"]?["value"])}";
                WsLabel(results, answer.Text("assumptions"));
                WsTable(results, "Scenario estimates", answer["rows"], "date", "value", ["baseline", "lower", "upper"]);
                var navigation = WsRow(results);
                if (offset > 0) WsButton(navigation, "Previous scenario periods", () => Preview(Math.Max(0, offset - 24)));
                if (offset + 24 < answer.Number("total")) WsButton(navigation, "Next scenario periods", () => Preview(offset + 24));
                WsLabel(navigation, $"Periods {offset + 1}–{Math.Min(offset + 24, answer.Number("total"))} of {answer.Number("total")}");
                ApplyWorkspaceAppearance();
            }
            finally { loading = false; }
        }
        percent.TextChanged += (_, _) => { draft.ScenarioPercent = WsText(percent); draft.ScenarioOffset = 0;
            offset = 0; last = null; results.Children.Clear(); summary.Text = "Choose Preview to calculate this change."; };
        var actions = WsRow(host);
        var calculate = WsButton(actions, "Preview what-if", () => Preview(0), true);
        WsButton(actions, "Use change in next forecast", () =>
        {
            if (!Current()) throw new UserInputException("Run a fresh forecast for the current data.");
            wsScenario.Text = Read();
            wsStatus.Text = "Scenario draft updated. Select Forecast to run or save a new forecast.";
            return Task.CompletedTask;
        });
        if (IntelligenceProbe) probeScenario = new(percent, quick, calculate, summary, () => last);
    }
}
