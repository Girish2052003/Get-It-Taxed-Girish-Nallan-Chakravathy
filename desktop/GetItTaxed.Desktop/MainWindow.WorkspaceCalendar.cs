using System.Globalization;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
using System.Windows.Automation;
#else
using Avalonia.Controls;
using Avalonia.Automation;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static readonly string[] ForecastIntervals = ["daily", "weekly", "monthly", "quarterly", "yearly",
        "minutely", "hourly", "fortnightly", "half_yearly", "financial_year", "rolling", "custom", "auto"];
    private static readonly string[] CalendarKeys = ["fiscal_month", "interval_size", "interval_unit", "rolling_days",
        "working_days", "holidays", "interval_anchor", "custom_boundaries", "frequencies"];
    private readonly Dictionary<string, (CheckBox pick, TextBox horizon)> extraIntervals = new();
    private readonly List<CheckBox> workingWeek = new();
    private readonly TextBox periodLength = new(), periodOrigin = new(), exclusions = new(), boundaries = new();
    private readonly ComboBox periodUnit = new();
    private readonly TextBlock calendarSummary = new();
    private void BuildCalendarControls(Panel parent)
    {
        var panel = new StackPanel();
        parent.Children.Add(new Expander { Header = "Calendar, custom intervals and simultaneous forecasts", Content = panel });
        calendarSummary.TextWrapping =
#if WINDOWS
            System.Windows.TextWrapping.Wrap;
#else
            Avalonia.Media.TextWrapping.Wrap;
#endif
        panel.Children.Add(calendarSummary);
        wsFrequency.SelectionChanged += (_, _) => DescribeCalendar();
        wsHorizon.TextChanged += (_, _) => DescribeCalendar();
        WsLabel(panel, "Choose additional forecasts. Leave a period count blank to use the main horizon. Each frequency needs its own observed history.");
        var choices = WsRow(panel);
        foreach (string value in ForecastIntervals.Where(x => x != "auto"))
        {
            var box = new StackPanel { Width = 145 };
            var check = new CheckBox { Content = JsonFields.Label(value) };
            AutomationProperties.SetName(check, "Also forecast " + value);
            box.Children.Add(check);
            var count = new TextBox();
            WsField(box, "Periods · " + JsonFields.Label(value), count, 132);
            extraIntervals[value] = (check, count);
            choices.Children.Add(box);
        }
        WsLabel(panel, "Business days and closures", 16);
        var days = WsRow(panel);
        foreach (var name in new[] { "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday" })
        {
            var day = new CheckBox { Content = name, IsChecked = true };
            AutomationProperties.SetName(day, "Include " + name);
            workingWeek.Add(day); days.Children.Add(day);
        }
        WsField(panel, "Holidays · YYYY-MM-DD values separated by commas", exclusions);
        WsLabel(panel, "Custom schedule", 16);
        var units = WsRow(panel);
        periodUnit.ItemsSource = new[] { "minute", "hour", "day", "week", "month", "quarter", "year" };
        periodUnit.SelectedItem = "day";
        WsField(units, "Interval length", periodLength, 125);
        WsField(units, "Unit", periodUnit, 146);
        WsField(units, "Optional anchor · date or ISO timestamp", periodOrigin, 285);
        WsField(panel, "Or specify ordered boundaries · include the first edge and the end of the last future period", boundaries);
        WsLabel(panel, "Separate dates or timestamps with commas. A boundary starts a new period. Use the same offset throughout. The fiscal start month and rolling window are under Measures.");
        DescribeCalendar();
    }

    private void DescribeCalendar()
    {
        string span = WsText(wsHorizon);
        calendarSummary.Text = $"Output   ·   {wsFrequency.SelectedItem ?? "auto"}    Horizon   ·   " +
            (span is "" or "0" ? "Recommend from available history" : span + " future periods");
    }
    private static string[] ValuesIn(string input) =>
        input.Split([',', ';', '\r', '\n'], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);

    private void ResetCalendarControls()
    {
        string Read(string key, string fallback = "") => WsEffective[key]?.ToString() ?? fallback;
        periodLength.Text = Read("interval_size", "1"); periodUnit.SelectedItem = Read("interval_unit", "day");
        exclusions.Text = Read("holidays"); periodOrigin.Text = Read("interval_anchor"); boundaries.Text = Read("custom_boundaries");
        var selected = ValuesIn(Read("frequencies"));
        var days = ValuesIn(Read("working_days", "1,2,3,4,5,6,7"));
        for (int i = 0; i < workingWeek.Count; i++)
            workingWeek[i].IsChecked = days.Contains((i + 1).ToString(CultureInfo.InvariantCulture));
        foreach (var (key, entry) in extraIntervals)
        {
            entry.pick.IsChecked = selected.Contains(key);
            entry.horizon.Text = "";
        }
        foreach (string key in new[] { "fiscal_month", "rolling_days" })
            if (wsOptions.TryGetValue(key, out var editor)) editor.Text = "";
        DescribeCalendar();
    }

    private static long ReadFuturePeriods(TextBox field, bool allowAuto)
    {
        var text = WsText(field);
        if (allowAuto && text is "" or "0") return 0L;
        if (!long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out long value) || value <= 0)
            throw new UserInputException("Enter a whole number of future periods.");
        return value;
    }

    private void ApplyCalendarControls(JsonObject request)
    {
        var active = extraIntervals.Where(p => p.Value.pick.IsChecked == true).Select(p => p.Key).ToList();
        string primary = request.Text("frequency", "auto");
        if (active.Count > 0 && primary != "auto" && !active.Contains(primary)) active.Insert(0, primary);
        request["frequencies"] = new JsonArray(active.Select(x => (JsonNode)JsonValue.Create(x)!).ToArray());
        request["multiresolution"] = active.Count > 0;
        var counts = new JsonObject();
        foreach (var (key, entry) in extraIntervals)
        {
            if (WsText(entry.horizon).Length == 0) continue;
            if (entry.pick.IsChecked != true) throw new UserInputException($"Select {key} or clear its additional horizon.");
            long count = ReadFuturePeriods(entry.horizon, allowAuto: false);
            if (key == primary && request["horizon"] is JsonValue h && long.TryParse(h.ToString(), out long n) && n > 0 && n != count)
                throw new UserInputException("The selected primary frequency has two different period counts.");
            counts[key] = count;
        }
        if (counts.Count > 0) request["resolution_horizons"] = counts;
        var days = new JsonArray();
        for (int i = 0; i < workingWeek.Count; i++) if (workingWeek[i].IsChecked == true) days.Add(i + 1);
        if (days.Count == 0) throw new UserInputException("Select at least one working day.");
        request["working_days"] = days;
        request["holidays"] = new JsonArray(ValuesIn(WsText(exclusions)).Select(v => (JsonNode)JsonValue.Create(v)!).ToArray());
        if (primary == "custom" || active.Contains("custom"))
        {
            var dates = ValuesIn(WsText(boundaries));
            request["custom_boundaries"] = new JsonArray(dates.Select(v => (JsonNode)JsonValue.Create(v)!).ToArray());
            if (dates.Length == 0)
            {
                request["interval_size"] = WsPositive(periodLength, "Custom interval length");
                request["interval_unit"] = periodUnit.SelectedItem?.ToString();
            }
        }
        if (WsText(periodOrigin).Length > 0) request["interval_anchor"] = WsText(periodOrigin);
    }

    private void AdoptRequestedCalendar(JsonObject settings)
    {
        if (settings.Text("frequency") == "custom")
        {
            periodLength.Text = settings.NumberText("interval_size", "1");
            periodUnit.SelectedItem = settings.Text("interval_unit", "day");
            periodOrigin.Text = settings.Text("interval_anchor");
            boundaries.Text = string.Join(", ", settings["custom_boundaries"].Entries().Select(WsValue));
        }
        if (settings.Text("frequency") == "rolling" && wsOptions.TryGetValue("rolling_days", out var window))
            window.Text = settings.NumberText("rolling_days", "7");
    }

    private void ShowPeriodEvidence(JsonObject response)
    {
        if (response["analytics"] is not JsonObject report) return;
        if (report["accounting_evidence"].Entries().Any())
        {
            var amounts = WsCard(wsResults);
            WsLabel(amounts, "Debit and credit signs   ·   " + report["accounting_evidence"].Entries().First().Text("accounting_sign"), 17);
            WsTable(amounts, "Signed amounts", report["accounting_evidence"], "original", "signed_value", ["direction", "indicator_original", "ref"]);
        }
        if (report["temporal_profile"] is not JsonObject profile) return;
        var card = WsCard(wsResults);
        WsLabel(card, "Timing and source coverage", 17);
        WsLabel(card, $"Detected   {profile.Text("detected_frequency", "unresolved")}    Recommended   {profile.Text("recommended_frequency","review required")}");
        WsDetail(card, "How the schedule was identified", profile);
        WsDetail(card, "Effective calendar", report["calendar"]);
        WsTable(card, "Closed dates and exclusions", report["calendar_exclusions"], "ref", "reason", ["date", "instant"]);
    }

    private void BuildResolutionResults(StackPanel body, JsonObject forecast)
    {
        if (forecast["multiresolution"] is not JsonObject multi) return;
        WsLabel(body, "Forecasts by frequency", 18);
        WsLabel(body, "Each direct forecast has its own backtest and uncertainty. Reconciled values sum only complete intervals. Uncertainty limits cannot be added.");
        foreach (var result in multi["results"].Entries())
        {
            string label = result.Text("frequency");
            WsLabel(body, $"{label}   ·   {result.Text("status")}   {result.Text("summary")}", 16);
            WsTable(body, label + " projections", result["predictions"], "date", "value", ["lower", "upper"]);
            WsDetail(body, label + " backtest", result["backtest"] ?? result["evaluation"]);
            WsDetail(body, label + " interval evidence", result["interval"]);
        }
        foreach (var item in multi["skipped"].Entries())
            WsLabel(body, item.Text("frequency") + " unavailable   ·   " + item.Text("reason", item.Text("summary")));
        foreach (var item in multi["nested"].Entries())
        {
            WsLabel(body, item.Text("frequency") + "   ·   " + item.Text("summary"));
            WsTable(body, "Nested totals", item["predictions"], "date", "value", ["direct", "from_frequency", "first", "last", "parts"]);
        }
        foreach (var item in multi["reconciliation"].Entries())
        {
            WsLabel(body, $"{item.Text("from_frequency")} → {item.Text("to_frequency")}   ·   {item.Text("status")}   {item.Text("summary")}");
            WsTable(body, "Reconciliation", item["predictions"], "date", "value", ["direct", "difference_from_direct", "parts"]);
        }
    }
}
