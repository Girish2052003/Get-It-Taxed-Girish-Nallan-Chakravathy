using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record CompareDimension(string? Field, string Label)
    {
        public override string ToString() => Label;
    }

    private sealed record ComparisonProbe(ComboBox Period, ComboBox Dimension, ComboBox View, TextBlock Summary, Func<int> VisibleRows);
    private sealed record ScenarioProbe(ComboBox Choice, TextBox Percent, Slider Quick, Button Preview, TextBlock Summary,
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
        int visibleRows = 0;
        void Draw()
        {
            if (period.SelectedItem is not string chosen || dimension.SelectedItem is not CompareDimension selected
                || view.SelectedItem is not string shown) return;
            draft.ComparisonPeriod = chosen; draft.ComparisonDimension = selected.Field; draft.ComparisonView = shown;
            var whole = periods.Single(row => row.Text("period") == chosen);
            summary.Text = $"{chosen} · {whole.Text("current_start")} – {whole.Text("current_end")} versus "
                + $"{whole.Text("previous_start")} – {whole.Text("previous_end")}";
            body.Children.Clear(); visibleRows = 0;
            WsLabel(body, $"Observed {WsValue(whole["current"])} · Earlier {WsValue(whole["previous"])}"
                + $" · Change {WsValue(whole["difference"])} · {WsValue(whole["change_pct"])}%");
            WsLabel(body, "A dash means unavailable. All values refer to recorded observations in the selected source.");
            bool Match(JsonObject row) => row.Text("period") == chosen &&
                (selected.Field is null ? row["dimension"] is null : row.Text("dimension") == selected.Field);
            if (shown == "Business measures")
            {
                var rows = kpis.Where(Match).ToArray(); visibleRows = rows.Length;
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
                    var rows = changes.Where(Match).ToArray(); visibleRows = rows.Length;
                    if (rows.Length == 0) WsLabel(body, "No complete comparative total is available for this breakdown.");
                    WsTable(body, "Change attribution", null, "period", "net_change",
                        ["positive_contributions", "negative_contributions", "omitted_groups_with_observations"],
                        attribution.Where(Match).ToArray());
                    WsTable(body, "Change drivers", null, "group", "observed_change",
                        ["current", "previous", "observed_in", "absolute_movement_share_pct"], rows);
                }
            }
            else if (selected.Field is null)
            {
                visibleRows = 1;
                WsTable(body, "Overall comparison", null, "period", "current",
                    ["previous", "difference", "change_pct", "current_lines", "previous_lines"], [whole]);
            }
            else
            {
                var rows = groups.Where(Match).ToArray(); visibleRows = rows.Length;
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
        if (IntelligenceProbe) probeComparison = new(period, dimension, view, summary, () => visibleRows);
    }

    internal async Task<JsonObject> ExerciseRound2WorkspaceAsync(EngineClient client, JsonObject demo, string data)
    {
        if (!IntelligenceProbe || !demo.Flag("demonstration") || demo.Text("status") != "verified")
            throw new InvalidOperationException("Synthetic verified audit and probe window required.");
        var savedClient = engine; bool wasReady = ready;
        engine = client; ready = true;
        try
        {
            await NavigateBehaviorPageAsync("Workspace");
            await LoadWorkspaceAsync();
            var sharedInput = probeSharedInput ?? throw new InvalidOperationException("Shared tuning controls are missing.");
            string originalInput = WsText(sharedInput);
            LearningRequire(!HasSharedDrafts(), "Untouched shared controls were treated as edited.");
            sharedInput.Text = "";
            LearningRequire(HasSharedDrafts() && wsDirty, "An unfinished shared setting could be discarded without warning.");
            sharedInput.Text = originalInput + "1";
            LearningRequire(HasSharedDrafts(), "An edited shared setting was missed.");
            sharedInput.Text = originalInput;
            LearningRequire(!HasSharedDrafts(), "Restoring the shared value left a false warning.");
            string folder = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(data))!, "intelligence-round2-fixtures");
            Directory.CreateDirectory(folder);
            string file = Path.Combine(folder, "business.csv");
            await File.WriteAllLinesAsync(file, new[] { "Date,Product,Customer,Sales,Quantity" }.Concat(
                Enumerable.Range(0, 36).SelectMany(i => new[] { 0, 1 }.Select(j => string.Create(CultureInfo.InvariantCulture,
                    $"{new DateTime(2020, 1, 1).AddMonths(i):yyyy-MM-dd},P{j},C{(i+j)%3},{100+i+j},{2+i+j}")))));
            async Task Click(Button button)
            {
                wsProbeClick = null;
                if (!button.IsEnabled) throw new InvalidOperationException("Disabled control: " + button.Content);
                button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                await (wsProbeClick ?? throw new InvalidOperationException("No control action: " + button.Content));
            }
            ClearAnalysisOptions(); LoadWorkspaceOverrides();
            wsSource.Text = file; await Task.Yield();
            wsMetric.Text = ""; wsDimension.Text = ""; wsPrompt.Text = "Compare sales by product and customer";
            await Click(wsSend);
            LearningRequire(wsLast["analytics"].Flag("verified") && wsLast["analytics"].Text("total") == "8496",
                "Synthetic analysis failed: " + wsStatus.Text);
            LearningRequire(wsLast["resolved"]?["dimensions"].Entries().Select(x => x.TextValue()).SequenceEqual(new[] { "Product", "Customer" }) == true,
                "Conversational dimensions did not bind to the source.");
            var comparison = probeComparison ?? throw new InvalidOperationException("No registered comparison component was generated.");
            comparison.Period.SelectedItem = "MoM";
            comparison.Dimension.SelectedItem = comparison.Dimension.ItemsSource!.Cast<CompareDimension>().Single(x => x.Field == "Product");
            comparison.View.SelectedItem = "Change drivers";
            LearningRequire(comparison.Summary.Text?.StartsWith("MoM · ", StringComparison.Ordinal) == true && comparison.VisibleRows() == 2,
                "The period/group/view selectors did not expose the two verified product change rows.");
            int drivers = comparison.VisibleRows();
            comparison.View.SelectedItem = "Amounts";
            LearningRequire(comparison.VisibleRows() == 2, "Comparative amount selection did not bind.");
            wsDimension.Text = ""; wsPrompt.Text = "Forecast sales and quantity for the next six months";
            await Click(wsSend);
            LearningRequire(wsLast["forecast"].Text("status") == "ok" && wsLast["forecast"]?["predictions"].Entries().Count() == 6,
                "Forecast failed: " + wsStatus.Text);
            var quantityReport=wsLast["forecast"]?["measure_forecasts"]?["results"].Entries().Single()["report"];
            LearningRequire(quantityReport.Text("status")=="ok" && quantityReport?["predictions"].Entries().Count()==6,
                "The additional measure forecast did not verify.");
            var multiChart=probeChart ?? throw new InvalidOperationException("The forecast chart is missing.");
            multiChart.View.SelectedItem="Forecast · Quantity · estimates";
            LearningRequire(multiChart.Points.Children.Count==6,"The additional measure chart was not selected.");
            LearningRequire(probeScenario is null, "A secondary scenario panel was built before it was requested.");
            var guide = probeDeck!.Value.Controls.Children.OfType<Button>().Single(b => b.Content?.ToString() == "Explore a what-if");
            await Click(guide);
            var scenario = probeScenario ?? throw new InvalidOperationException("The guided action did not construct the scenario component.");
            var frozen = wsLast.DeepClone();
            scenario.Quick.Value = -20;
            LearningRequire(WsText(scenario.Percent) == "-20", "The scenario slider did not update its exact control.");
            await Click(scenario.Preview);
            var preview = scenario.Last() ?? throw new InvalidOperationException("Scenario control returned no checked preview.");
            LearningRequire(preview.Flag("verified_arithmetic") && !preview.Flag("forecast_is_audit_evidence")
                && preview.Text("source_receipt_sha256") == wsLast["forecast"].Text("receipt_sha256")
                && preview["rows"].Entries().Count() == 6 && JsonNode.DeepEquals(wsLast, frozen),
                "Scenario preview changed its forecast or failed receipt binding.");
            var rows = preview["rows"].Entries().ToArray();
            foreach (var row in rows)
            {
                decimal original = decimal.Parse(row.Text("baseline"), CultureInfo.InvariantCulture);
                decimal changed = decimal.Parse(row.Text("value"), CultureInfo.InvariantCulture);
                LearningRequire(changed == original * .8m, "Scenario arithmetic did not match the independent check.");
            }
            scenario.Choice.SelectedItem=scenario.Choice.ItemsSource!.Cast<ScenarioChoice>().Single(x=>x.Metric=="Quantity");
            LearningRequire(WsText(scenario.Percent)=="0","The secondary measure inherited a primary scenario assumption.");
            scenario.Quick.Value=25; await Click(scenario.Preview);
            var alternate=scenario.Last() ?? throw new InvalidOperationException("Additional forecast scenario was not returned.");
            LearningRequire(alternate.Text("metric")=="Quantity" && alternate.Text("source_receipt_sha256")==quantityReport.Text("receipt_sha256")
                && alternate["rows"].Entries().Count()==6 && JsonNode.DeepEquals(wsLast,frozen),
                "The scenario did not bind to the selected measure's immutable receipt.");
            foreach(var row in alternate["rows"].Entries())
                LearningRequire(decimal.Parse(row.Text("value"),CultureInfo.InvariantCulture)==
                    decimal.Parse(row.Text("baseline"),CultureInfo.InvariantCulture)*1.25m,"Additional measure scenario arithmetic disagreed.");
            scenario.Choice.SelectedItem=scenario.Choice.ItemsSource!.Cast<ScenarioChoice>().Single(x=>x.Primary);
            LearningRequire(WsText(scenario.Percent)=="-20","Switching forecast measures lost the previous scenario draft.");
            await Click(probeMeasureChoices ?? throw new InvalidOperationException("The per-measure options control was absent."));
            var quantityChoices=wsMeasureEditors["Quantity"];
            foreach (var (index, label, key) in new[] { (1, "Report only", "report"), (2, "Match or beat baseline", "not_worse_than_baseline") })
            {
                quantityChoices.Quality.SelectedIndex = index;
                var request = new JsonObject { ["additional_metrics"] = new JsonArray("Quantity") };
                ApplyMeasureForecastChoices(request);
                LearningRequire(quantityChoices.Quality.SelectedItem?.ToString() == label &&
                    request["measure_forecast_options"]?["Quantity"].Text("forecast_baseline_policy") == key,
                    "The visible quality choice did not match the engine's policy.");
            }
            quantityChoices.Quality.SelectedIndex = 0;
            quantityChoices.Model.SelectedItem="trend";
            quantityChoices.Horizon.Text="4";
            quantityChoices.Confidence.Text="80";
            await Click(wsPredict);
            var customMeasure=wsLast["forecast"]?["measure_forecasts"]?["results"].Entries().Single()["report"];
            LearningRequire(wsLast["forecast"]?["predictions"].Entries().Count()==6
                && customMeasure.Text("status")=="ok" && customMeasure?["predictions"].Entries().Count()==4
                && customMeasure?["settings"].Text("confidence")=="0.8" && customMeasure.Text("model")=="trend",
                "The per-measure forecast options did not reach the private engine.");
            string scopedFile = Path.Combine(folder,"scoped-business.csv");
            await File.WriteAllLinesAsync(scopedFile, ["Date,Product,Region,Sales,Quantity",
                "2024-12-31,A,East,1000,100","2025-01-01,A,East,12,2","2025-01-02,A,West,999,99",
                "2025-01-03,B,East,30,3","2025-01-04,C,East,30,4"]);
            ClearAnalysisOptions(); wsSource.Text=scopedFile; await Task.Yield();
            wsMetric.Text=""; wsDimension.Text="";
            wsPrompt.Text="Analyze sales and quantity by product where [Region] = \"East\" from 2025-01-01 to 2025-01-31 top 1";
            await Click(wsSend);
            LearningRequire(wsLast["analytics"].Text("total")=="72" && wsLast["analytics"]?["rows"].Entries().Count()==2
                && wsLast["analytics"]?["additional_measures"]?["totals"].Entries().Single().Text("value")=="9"
                && wsQuestionScope["filters"].Text("Region")=="East" && WsText(wsOptions["additional_metrics"])=="Quantity",
                "Question scope or additional measure controls did not bind. "+wsStatus.Text);
            await Click(wsAnalyze);
            LearningRequire(wsLast["analytics"].Text("total")=="72" && wsLast["analytics"]?["additional_measures"]?["totals"].Entries().Single().Text("value")=="9",
                "A follow-up lost the visible question scope or additional measure.");
            var clear=wsQuestionScopeHost.Children.OfType<WrapPanel>().SelectMany(row=>row.Children.OfType<Button>())
                .Single(button=>button.Content?.ToString()=="Clear question limits");
            await Click(clear); await Click(wsAnalyze);
            LearningRequire(wsLast["analytics"].Text("total")=="2071" && wsQuestionScope.Count==0,
                "Clearing question limits did not restore the full selected population.");
            return new JsonObject { ["actual_controls"] = true, ["synthetic_only"] = true, ["scope_retained_and_cleared"]=true, ["additional_measure_total"]="9",
                ["total"] = "8496", ["dimensions"] = 2, ["comparison_driver_rows"] = drivers,
                ["forecast_periods"] = 6, ["scenario_pct"] = "-20", ["scenario_rows"] = rows.Length,
                ["forecast_unchanged"] = true, ["receipt_bound"] = true, ["guided_action"] = true, ["deferred_panel"] = true,
                ["multiple_measure_forecasts"]=true, ["measure_chart_selection"]=true, ["measure_scenario_receipt"]=true, ["separate_scenario_drafts"]=true,
                ["independent_measure_options"]=true };
        }
        finally { engine = savedClient; ready = wasReady; RefreshWorkspaceAvailability(); }
    }

    private sealed record ScenarioChoice(string Receipt, string Metric, string Frequency, bool Primary)
    {
        public override string ToString() => Metric + " · " + JsonFields.Label(Frequency);
    }

    private sealed class ScenarioDraft(string percent)
    {
        public string Percent = percent;
        public int Offset;
    }

    private void BuildScenarioBoard(StackPanel host, JsonObject result, JsonObject forecast, ResultDraft draft)
    {
        string commitment = result["scenario_preview"].Text("receipt_sha256");
        string source = WsText(wsSource), mode = WorkspaceMode, company = wsSelectedCompany, workspace = wsSelectedWorkspace;
        if (commitment.Length != 64) return;
        var choices = result["scenario_preview"]?["options"].Entries()
            .Select(row => new ScenarioChoice(row.Text("receipt_sha256"), row.Text("metric"), row.Text("frequency"), row.Flag("primary")))
            .ToArray() ?? [];
        // Compatible with the previous single-forecast private engine.
        if (choices.Length == 0) choices = [new(commitment, forecast.Text("metric"), forecast.Text("frequency"), true)];
        if (choices.Any(c=>c.Receipt.Length!=64 || c.Metric.Length==0 || c.Frequency.Length==0)
            || choices.Select(c=>c.Receipt).Distinct().Count()!=choices.Length
            || choices.Count(c=>c.Primary && c.Receipt==commitment)!=1)
            throw new UserInputException("The forecast preview choices are incomplete. Run a fresh forecast.");
        WsLabel(host, "Choose a checked measure and time interval. Preview a proportional change without fitting another model. The resulting amounts are hypothetical.");
        if (result["scenario_preview"].Number("omitted_for_memory") > 0)
            WsLabel(host, "Some large forecast views cannot fit the temporary preview budget. Their saved estimates remain available.");
        var selected = choices.FirstOrDefault(c=>c.Receipt==draft.ScenarioReceipt) ?? choices.Single(c=>c.Primary);
        var selector = new ComboBox { ItemsSource=choices, SelectedItem=selected };
        WsField(host, "Forecast to explore", selector, 260);
        ScenarioDraft Get(ScenarioChoice c)
        {
            if (!draft.Scenarios.TryGetValue(c.Receipt,out var value))
                draft.Scenarios[c.Receipt]=value=new ScenarioDraft(c.Primary?forecast["decisions"].Text("scenario_pct","0"):"0");
            return value;
        }
        var state=Get(selected);
        draft.ScenarioReceipt=selected.Receipt;
        var percent = new TextBox { Text = state.Percent };
        var quick = new Slider { Minimum = -100, Maximum = 100, TickFrequency = 1, IsSnapToTickEnabled = true, Value = 0 };
        void SyncQuick()
        {
            if (decimal.TryParse(WsText(percent), NumberStyles.Number, CultureInfo.InvariantCulture, out decimal initial))
                quick.Value=(double)Math.Clamp(initial,-100m,100m);
        }
        SyncQuick();
        var controls = WsRow(host);
        WsField(controls, "Quick change (%)", quick, 210);
        WsField(controls, "Exact change (%)", percent, 145);
        bool changing=false;
        quick.ValueChanged += (_, _) => { if (!changing) percent.Text = quick.Value.ToString("0", CultureInfo.InvariantCulture); };
        var summary = WsLabel(host, "Choose Preview to calculate a new scenario.");
        var results = new StackPanel(); host.Children.Add(results);
        JsonObject? last = null;
        bool loading = false;
        int offset=state.Offset;
        bool Current() => ReferenceEquals(wsLast, result) && !closing && ready && WorkspaceMode == mode
            && WsText(wsSource) == source && wsSelectedCompany == company && wsSelectedWorkspace == workspace;
        string? ReadValue()
        {
            if (!decimal.TryParse(WsText(percent), NumberStyles.AllowLeadingSign | NumberStyles.AllowDecimalPoint,
                    CultureInfo.InvariantCulture, out decimal value) || value < -100m || value > 1000000m) return null;
            return value.ToString(CultureInfo.InvariantCulture);
        }
        string Read() => ReadValue() ?? throw new UserInputException("Enter a percentage between -100 and 1000000.");
        async Task Preview(int page)
        {
            if (loading) return;
            if (!Current()) throw new UserInputException("Run a fresh forecast for the current data.");
            string chosen = Read();
            var choice=selected;
            var request = new JsonObject { ["mode"] = mode, ["receipt_sha256"] = choice.Receipt,
                ["scenario_pct"] = chosen, ["offset"] = page, ["limit"] = 24 };
            if (company.Length > 0) request["company"] = company;
            if (workspace.Length > 0) request["workspace_id"] = workspace;
            var client = engine;
            loading = true;
            try
            {
                var answer = await RequestAsync("workspace.scenario.preview", request);
                if (!Current() || !ReferenceEquals(client, engine) || ReadValue() != chosen || selected!=choice) return;
                if (answer.Text("kind") != "hypothetical_preview" || answer.Text("source_receipt_sha256") != choice.Receipt
                    || answer.Text("metric") != choice.Metric
                    || answer.Text("frequency",choice.Frequency)!=choice.Frequency
                    || !answer.Flag("verified_arithmetic") || answer.Flag("forecast_is_audit_evidence"))
                    throw new UserInputException("The private engine did not validate this scenario.");
                state.Percent = chosen; state.Offset = offset = page;
                last = answer;
                results.Children.Clear();
                summary.Text = $"{choice.Metric} · {choice.Frequency} · Hypothetical {chosen}% · first {WsValue(answer["first"]?["value"])}"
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
        void ClearPreview()
        {
            last=null; results.Children.Clear();
            summary.Text="Choose Preview to calculate this change.";
        }
        percent.TextChanged += (_, _) =>
        {
            if (changing) return;
            state.Percent=WsText(percent); state.Offset=offset=0; ClearPreview();
        };
        var actions = WsRow(host);
        var calculate = WsButton(actions, "Preview what-if", () => Preview(0), true);
        var apply = WsButton(actions, "Use change in next primary forecast", () =>
        {
            if (!Current() || !selected.Primary) throw new UserInputException("Choose the primary forecast to update its scenario draft.");
            wsScenario.Text = Read();
            wsStatus.Text = "Scenario draft updated. Select Forecast to run or save a new forecast.";
            return Task.CompletedTask;
        });
        WsVisible(apply,selected.Primary);
        selector.SelectionChanged += (_,_) =>
        {
            if (selector.SelectedItem is not ScenarioChoice choice || choice==selected) return;
            selected=choice; state=Get(choice); draft.ScenarioReceipt=choice.Receipt;
            changing=true;
            try { percent.Text=state.Percent; SyncQuick(); offset=state.Offset; }
            finally { changing=false; }
            ClearPreview(); WsVisible(apply,choice.Primary); ApplyWorkspaceAppearance();
        };
        if (IntelligenceProbe) probeScenario = new(selector,percent,quick,calculate,summary,()=>last);
    }
}
