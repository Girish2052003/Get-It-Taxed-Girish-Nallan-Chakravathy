using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record ChartView(string Name, string LabelKey, JsonObject[] Records, bool Time,
        (string Key, string Name)[] Series, JsonArray? Evidence = null);
    private sealed record ChartMark(int Row, int Series, AxisNumber Number);

    private static List<ChartView> ChartViews(JsonObject analysis, JsonObject? forecast)
    {
        var views = new List<ChartView>();
        void Add(string name, string label, JsonNode? values, bool timeline, (string Key, string Name)[] series, JsonArray? evidence = null)
        {
            if (values is not JsonArray { Count: > 0 } rows) return;
            var records = rows.OfType<JsonObject>().ToArray();
            if (records.Length != rows.Count || records.Any(r => r[label] is not JsonValue ||
                series.Any(s => r[s.Key] is not null && r[s.Key] is not JsonValue)))
                throw new FormatException("Unexpected chart data schema.");
            views.Add(new(name, label, records, timeline, series, evidence));
        }
        if (forecast is not null)
        {
            Add("Forecast · estimates", "date", forecast["predictions"], true,
                [("value", "Estimate"), ("lower", "Lower bound"), ("upper", "Upper bound")]);
            Add("Hypothetical scenario", "date", forecast["scenario"], true,
                [("value", "Scenario"), ("lower", "Scenario low"), ("upper", "Scenario high")]);
            foreach (var entry in forecast["measure_forecasts"]?["results"].Entries() ?? [])
                if (entry["report"] is JsonObject child && child.Text("status")=="ok"
                    && child["verification"].Flag("passed") && !child["verification"].Flag("forecast_is_audit_evidence"))
                    Add("Forecast · "+entry.Text("metric")+" · estimates", "date", child["predictions"], true,
                        [("value","Estimate"),("lower","Lower bound"),("upper","Upper bound")]);
        }
        foreach (var group in analysis["rows"].Entries().OfType<JsonObject>().GroupBy(r => r.Text("dimension")))
        {
            if (group.Key.Length == 0 || group.Any(r => r["group"] is not JsonValue || r["value"] is not JsonValue))
                throw new FormatException("Missing breakdown coordinates.");
            views.Add(new("Verified · " + group.Key, "group", group.ToArray(), false, [("value", "Calculated total")]));
        }
        Add("Observed history", "date", analysis["series"], true, [("value", "Observed")], analysis["series_lineage"] as JsonArray);
        foreach (var metric in analysis["additional_measures"]?["series"].Entries().OfType<JsonObject>().GroupBy(row=>row.Text("metric")) ?? [])
            if (metric.Key.Length>0) views.Add(new("Observed · "+metric.Key,"date",metric.ToArray(),true,[("value","Observed "+metric.Key)]));
        Add("Period comparison", "period", analysis["comparisons"], false, [("current", "Current"), ("previous", "Previous")]);
        if (views.Count == 0) throw new FormatException("No chartable data.");
        return views;
    }

    private void BuildAdaptiveChart(StackPanel host, JsonObject analysis, JsonObject? forecast, ResultDraft draft)
    {
        var views = ChartViews(analysis, forecast);
        int start = draft.Offset;
        var tools = WsRow(host);
        var select = new ComboBox { ItemsSource = views.Select(v => v.Name).ToArray(), SelectedIndex = 0 };
        if (draft.Filter is not null) select.SelectedIndex = Math.Clamp(draft.View, 0, views.Count - 1);
        else if (Contextual && forecast is null && WsLastIntent() is string target)
        {
            int chosen = views.FindIndex(v => v.Name == target);
            if (chosen >= 0) select.SelectedIndex = chosen;
        }
        WsField(tools, "Explore series", select, 240);
        var filter = new TextBox { Text = draft.Filter?.Text ?? "" };
        draft.Filter = filter; WsField(tools, "Filter labels", filter, 155);
        var zoom = new Slider { Minimum = 2, Maximum = 32, Value = draft.Zoom, SmallChange = 1, LargeChange = 4,
            IsSnapToTickEnabled = true, TickFrequency = 1 };
        WsField(tools, "Points in view", zoom, 190);
        var nav = WsRow(host);
        var window = WsLabel(nav, "");
        Button Slide(string name, Func<int> move) => WsButton(nav, name, () =>
        {
            start = move(); Paint(); return Task.CompletedTask;
        });
        int WindowSize() => (int)Math.Round(zoom.Value);
        var appearance = new StackPanel();
        var expander = new Expander { Header = "Chart style and saved views", Content = appearance };
        host.Children.Add(expander);
        var graph = new StackPanel();
        var pointList = new WrapPanel();
        var details = new StackPanel();
        host.Children.Add(graph); host.Children.Add(pointList); host.Children.Add(details);
        ChartView Current() => views[Math.Clamp(select.SelectedIndex, 0, views.Count - 1)];
        JsonObject[] Match(ChartView view)
        {
            string query = WsText(filter);
            return query.Length == 0 ? view.Records : view.Records.Where(x =>
                WsValue(x[view.LabelKey]).Contains(query, StringComparison.OrdinalIgnoreCase)).ToArray();
        }
        var showing = Match(Current());
        string lastFilter = WsText(filter);
        var style = chartDraft ?? ChartOptions.Read(WsEffective);
        bool changing = false;
        string lastColors = "";
        string Colors() => $"{Palette}|{VisualCulture.Name}|{SeriesColor(0, style.Colors)}|{SeriesColor(1, style.Colors)}";

        Slide("First", () => 0);
        Slide("Back", () => start - WindowSize());
        var next = Slide("Forward", () => start + WindowSize());
        Slide("Last", () => int.MaxValue);
        var editor = WsRow(appearance);
        ComboBox Pick(string label, string[] items, string selected)
        {
            var choice = new ComboBox { ItemsSource = items, SelectedItem = selected };
            WsField(editor, label, choice, 150);
            return choice;
        }
        var kind = Pick("Chart type", ChartOptions.Kinds, style.Kind);
        var axis = Pick("Value axis", ChartOptions.Axes, style.Axis);
        var series = Pick("Forecast series", ChartOptions.SeriesChoices, style.Series);
        var unit = Pick("Display units", ChartOptions.Units, style.Unit);
        var colors = Pick("Color palette", ChartOptions.Palettes, style.Colors);
        var digits = Pick("Decimal places", ["original", .. Enumerable.Range(0, 13).Select(i => i.ToString(CultureInfo.InvariantCulture))],
            style.Precision < 0 ? "original" : style.Precision.ToString(CultureInfo.InvariantCulture));
        var currency = new TextBox { Text = style.Currency, MaxLength = 16 };
        WsField(editor, "Unit caption", currency, 152);
        string[] toggle = ["show", "hide"];
        var labels = Pick("Point labels", toggle, style.Labels ? "show" : "hide");
        var legend = Pick("Legend", toggle, style.Legend ? "show" : "hide");
        WsLabel(appearance, "Display only. Precision rounds half to even. A currency caption never converts amounts. Set exchange rates and recalculate to change currencies.");
        var edits = WsRow(appearance);
        const string captionRule = "Use up to eight ASCII letters or currency symbols for the chart caption.";
        ChartOptions CheckedStyle()
        {
            string caption = currency.Text ?? "";
            if (!ValidChartCaption(caption)) throw new UserInputException(captionRule);
            return style with { Currency = caption };
        }
        WsButton(edits, "Save chart preferences", () => SaveAdaptivePreferencesAsync(CheckedStyle().Export()));
        WsButton(edits, "Restore saved style", () => { ApplyStyle(ChartOptions.Read(WsEffective)); return Task.CompletedTask; });
        WsButton(edits, "Export chart style", async () =>
        {
            var selected = CheckedStyle();
            string? path = await WsPath("Chart-style.json", "json");
            if (path is null) return;
            await using var target = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            await selected.WriteAsync(target);
            wsStatus.Text = "Chart style saved without source values or filters.";
        });
        WsButton(edits, "Import chart style", async () =>
        {
            var path = new TextBox();
            await WsBrowse(path);
            if (WsText(path).Length == 0) return;
            using var input = File.OpenRead(WsText(path));
            var selected = ChartOptions.Import(input);
            if (await WsConfirm("Preview this chart style? Save chart preferences to keep it."))
                ApplyStyle(selected);
        });
        void ApplyStyle(ChartOptions value)
        {
            changing = true;
            try
            {
                kind.SelectedItem = value.Kind; axis.SelectedItem = value.Axis; series.SelectedItem = value.Series;
                unit.SelectedItem = value.Unit; colors.SelectedItem = value.Colors; currency.Text = value.Currency;
                digits.SelectedIndex = value.Precision + 1; labels.SelectedIndex = value.Labels ? 0 : 1;
                legend.SelectedIndex = value.Legend ? 0 : 1;
            }
            finally { changing = false; }
            Changed();
        }
        void Changed()
        {
            var controls = new[] { kind, axis, series, unit, colors, digits, legend, labels };
            if (changing || controls.Any(p => p.SelectedIndex < 0)) return;
            string currencyText = currency.Text ?? "";
            if (!ValidChartCaption(currencyText))
            {
                wsStatus.Text = captionRule + " The last valid style remains active.";
                return;
            }
            style = new(kind.SelectedItem!.ToString()!, axis.SelectedItem!.ToString()!, legend.SelectedIndex == 0,
                labels.SelectedIndex == 0, series.SelectedItem!.ToString()!, digits.SelectedIndex - 1,
                unit.SelectedItem!.ToString()!, currencyText, colors.SelectedItem!.ToString()!);
            chartDraft = style;
            Paint();
        }
        void Filter()
        {
            var view = Current();
            lastFilter = WsText(filter);
            showing = Match(view);
            start = 0; Paint();
        }
        void Paint(bool themeChange = false)
        {
            if (themeChange && lastColors == Colors()) return;
            lastColors = Colors();
            graph.Children.Clear(); pointList.Children.Clear();
            if (!themeChange) details.Children.Clear();
            try
            {
                int count = WindowSize();
                start = Math.Clamp(start, 0, Math.Max(0, showing.Length - count));
                draft.Zoom = count; draft.Offset = start; draft.View = select.SelectedIndex;
                var page = showing.Skip(start).Take(count).ToArray();
                var view = Current();
                window.Text = page.Length == 0 ? "No matching labels" : $"{start + 1:N0}–{start + page.Length:N0} of {showing.Length:N0}";
                if (page.Length == 0) return;
                int[] keys = Enumerable.Range(0, view.Series.Length).Where(i => view.Series.Length != 3 ||
                    style.Series == "all" || (style.Series == "values") == (i == 0)).ToArray();
                string chartType = style.Kind == "auto" ? view.Time ? "line" : "bars" : style.Kind;
                var marks = new List<ChartMark>();
                for (int i = 0; i < page.Length; i++)
                    foreach (int k in keys)
                        if (page[i][view.Series[k].Key] is JsonValue scalar)
                        {
                            var number = AxisNumber.Parse(scalar.ToString()) ?? throw new FormatException("Unsupported numeric value.");
                            marks.Add(new(i, k, number));
                        }
                string title = $"{analysis.Text("metric")}   ·   {view.Name}   ·   {style.Unit}";
                if (analysis.Text("currency_to") is { Length: > 0 } money) title += "   ·   Converted to " + money;
                if (style.Currency.Length > 0) title += "   ·   User caption " + style.Currency + " (no conversion)";
                WsLabel(graph, title, 17);
                if (style.Kind == "auto") WsLabel(graph, view.Time
                    ? "Line selected for ordered observations. Equally spaced labels represent returned periods only."
                    : "Bars selected for discrete groups and comparisons.");
                if (view.Time && chartType == "line" && filter.Text?.Length > 0)
                    WsLabel(graph, "Only matching periods shown. Distances do not indicate elapsed time.");
                if (marks.Count > 0) DrawSeries(graph, view, page.Length, keys, marks, chartType, style);
                else WsLabel(graph, "No observed values for these coordinates.");
                for (int i = 0; i < page.Length; i++)
                {
                    var item = page[i];
                    string label = item.Flag("missing_group") ? "(missing)" : WsValue(item[view.LabelKey]);
                    string exact = string.Join("   ·   ", keys.Select(k => $"{view.Series[k].Name} {WsValue(item[view.Series[k].Key])}"));
                    string formatted = string.Join("   ·   ", keys.Select(k => $"{view.Series[k].Name} " +
                        (marks.FirstOrDefault(m => m.Row == i && m.Series == k)?.Number.Format(style.Precision, style.Unit, VisualCulture) ?? "—")));
                    var inspect = WsButton(pointList, "Inspect point", () =>
                    {
                        details.Children.Clear();
                        WsLabel(details, $"{view.Name}   ·   {label}   ·   exact values", 16);
                        var readout = WsReadout(WsDetails(item));
                        AdaptiveName(readout, "Displayed point and source evidence");
                        details.Children.Add(readout);
                        DrillThrough(details, item);
                        if (view.Evidence is not null)
                            WsDetail(details, "Period row evidence", view.Evidence.Entries().FirstOrDefault(e => e.Text("date") == item.Text("date")));
                        if (view.Series.Length == 3)
                        {
                            WsDetail(details, "Estimate uncertainty", forecast?["interval"]);
                            WsDetail(details, "Model inputs and assumptions", forecast?["settings"]);
                            WsDetail(details, "Scenario assumptions", forecast?["decisions"]);
                        }
                        ApplyWorkspaceAppearance(); details.BringIntoView();
                        return Task.CompletedTask;
                    });
                    string name = (i + 1).ToString(VisualCulture);
                    inspect.Content = new TextBlock { Text = style.Labels ? $"{name}   {label}\n{formatted}" : name,
                        TextWrapping = TextWrapping.Wrap, MaxWidth = 265 };
                    AdaptiveName(inspect, $"Inspect {view.Name} point {name} · {label} · {exact}");
                }
            }
            catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
            {
                graph.Children.Clear(); pointList.Children.Clear();
                WsLabel(graph, "This view cannot be plotted safely. Inspect exact values and evidence in the tables.");
            }
            finally { if (!themeChange) ApplyWorkspaceAppearance(); }
        }
        foreach (var c in new[] { kind, axis, series, unit, colors, digits, labels, legend }) c.SelectionChanged += (_, _) => Changed();
        currency.TextChanged += (_, _) => Changed();
        select.SelectionChanged += (_, _) => { filter.Text = ""; Filter(); };
        filter.TextChanged += (_, _) => { if (lastFilter != WsText(filter)) Filter(); };
        zoom.ValueChanged += (_, _) => Paint();
        redrawChart = () => Paint(true);
        Paint();
        if (IntelligenceProbe) probeChart = new(select, kind, axis, colors, digits, zoom, filter, graph, pointList, details, next, window);
    }

    private string? WsLastIntent()
    {
        if (lastSubmittedQuestion.Contains("compar", StringComparison.OrdinalIgnoreCase)) return "Period comparison";
        if (lastSubmittedQuestion.Contains("trend", StringComparison.OrdinalIgnoreCase)) return "Observed history";
        return null;
    }
}
