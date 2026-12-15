using System.IO;
using System.Text;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static string WsDetails(JsonNode? data)
    {
        if (data is JsonObject row)
            return string.Join(Environment.NewLine, row.Select(pair => $"{JsonFields.Label(pair.Key)}   {WsDetails(pair.Value)}"));
        if (data is JsonArray array) return string.Join("  ·  ", array.Select(WsDetails));
        return WsValue(data);
    }
    private static TextBox WsReadout(string text) => new()
    {
        Text = text, IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MaxHeight = 265,
        Margin = new Thickness(0, 4, 0, 6)
    };
    private static void WsDetail(Panel panel, string title, JsonNode? data)
    {
        if (data is not JsonObject { Count: > 0 } && data is not JsonArray { Count: > 0 }) return;
        var expander = new Expander { Header = title };
        expander.Expanded += (_, _) =>
        {
            if (expander.Content is not null) return;
            var details = WsReadout(WsDetails(data));
            AdaptiveName(details, title + " details");
            expander.Content = details;
        };
        panel.Children.Add(expander);
    }

    private void ShowSourceBoundaries(Panel card, JsonObject analytics)
    {
        if (analytics.Text("metric_type") == "physical_row_count")
            WsLabel(card, $"Counted detail rows   {WsValue(analytics["total"])}   ·   One per retained record, including repeats. This counts neither unique entities nor stock units.", 16);
        var grids = analytics["sources"].Entries().Where(s => s["layout"].Text("kind") == "sum_bounded").ToArray();
        if (grids.Length == 0) return;
        WsLabel(card, "Source rows and exclusions", 18);
        foreach (var source in grids)
        {
            var layout = source["layout"]!;
            WsLabel(card, $"{source.Text("id")}   ·   {source.Text("sheet")}   ·   Header row {WsValue(layout["header_row"])}   ·   Detail rows {WsValue(layout["first_row"])}–{WsValue(layout["last_row"])}   ·   Total row {WsValue(layout["footer_row"])}");
            WsLabel(card, $"Excluded from detail   ·   {WsValue(layout["preamble_rows"])} opening rows, header and total. SUM columns   ·   {WsDetails(layout["sum_columns"])}");
            if (layout["unbound_columns"] is JsonArray { Count: > 0 } unbound)
                WsLabel(card, "Columns without a usable header   ·   " + WsDetails(unbound));
        }
        WsTable(card, "Structural evidence", analytics["structural_evidence"], "cell", "role", ["source","sheet","value","formula","merge"]);
    }

    private void RenderWorkspaceResults(JsonObject response, string action)
    {
        var analytics = response["analytics"] as JsonObject ?? (response["rows"] is JsonArray ? response : null);
        var forecast = response["forecast"] as JsonObject ?? (response["predictions"] is JsonArray ? response : null);
        lastSubmittedQuestion = DraftFor(response).Question ??= action == "ask" ? WsText(wsPrompt) : "";
        var request = new StackPanel { HorizontalAlignment = HorizontalAlignment.Right, MaxWidth = 640 };
        wsResults.Children.Add(request);
        var bubble = WsCard(request);
        WsLabel(bubble, "You", 16);
        WsLabel(bubble, lastSubmittedQuestion.Length > 0 ? lastSubmittedQuestion :
            action == "forecast" ? "Make a forecast" : "Analyze my data");

        var card = WsCard(wsResults);
        wsReplyHeading = WsLabel(card, "Get It Taxed", 19);
        var summary = response.Text("message", response.Text("summary"));
        if (summary.Length > 0 && summary != analytics.Text("summary") && summary != forecast.Text("summary"))
            WsLabel(card, summary);
        var exported = response.Text("export_path", analytics.Text("export_path", forecast.Text("export_path")));
        if (exported.Length > 0) WsLabel(card, "Saved workbook   " + exported);
        foreach (var warning in response["warnings"].Entries()) WsLabel(card, warning.ToString());
        if (response["routing"] is JsonObject ai) WsDetail(card, "Assistance and routing", ai);
        if (analytics is not null)
        {
            WsLabel(card, analytics.Text("summary"), 17);
            ShowEventDateBasis(card, analytics);
            if (analytics["selected_dimensions"] is JsonArray { Count: > 1 } groups)
                WsLabel(card, "Separate breakdowns by " + string.Join(", ", groups.Entries().Select(x => x.TextValue())) + ". Follow-up questions keep these fields until you change the grouping or source.");
            WsLabel(card, analytics["verification"].Text("scope"));
            foreach (var warning in analytics["warnings"].Entries()) WsLabel(card, warning.ToString());
            ShowSourceBoundaries(card, analytics);
        }
        if (forecast is not null)
        {
            WsLabel(card, "Forecast   ·   estimates only", 17);
            WsLabel(card, forecast.Text("summary"));
            foreach (var warning in forecast["warnings"].Entries()) WsLabel(card, warning.ToString());
        }
        // Scope, uncertainty and material warnings always precede the customizable dashboard.
        if (analytics is not null && (!analytics.Flag("verified") || !analytics["verification"].Flag("passed")))
        {
            WsLabel(card, "The independent check did not pass. Charts are unavailable.");
            WsDetail(card, "Calculation checks", analytics["verification"]);
            return;
        }
        var replies = WsRow(card);
        WsButton(replies, "Ask another question", () =>
        {
            wsPrompt.Focus();
            wsPrompt.BringIntoView();
            return Task.CompletedTask;
        });
        if (wsAuditId is not null)
            WsButton(replies, "Leave this audit", () => { ClearWorkspaceResults(); wsStatus.Text = "Audit selection cleared."; return Task.CompletedTask; });
        if (analytics is not null || forecast?.Text("status") == "ok")
        {
            var downloads = new StackPanel();
            card.Children.Add(new Expander { Header = "Save a workbook", Content = downloads });
            WsLabel(downloads, "Saving runs the calculation again with your current choices.");
            var buttons = WsRow(downloads);
            if (analytics is not null) WsButton(buttons, "Save analysis", () => SubmitWorkspaceAsync("analytics", true));
            if (forecast?.Text("status") == "ok") WsButton(buttons, "Save forecast", () => SubmitWorkspaceAsync("forecast", true));
        }
        if (analytics is not null && DynamicEnabled) RenderDiscoveredFields(analytics);
        ComposeAdaptiveResults(card, response, analytics, forecast);
    }

    private void ForecastTable(StackPanel section, JsonObject forecast)
    {
        BuildResolutionResults(section, forecast);
        WsLabel(section, $"Average error on past data   {WsValue(forecast["evaluation"]?["mae"])}     Baseline error   {WsValue(forecast["evaluation"]?["naive_mae"])}     RMSE   {WsValue(forecast["evaluation"]?["rmse"])}");
        WsTable(section, "Projected values and intervals", forecast["predictions"], "date", "value", ["lower","upper"]);
        WsTable(section, "Hypothetical scenario", forecast["scenario"], "date", "value", ["lower","upper"]);
        WsTable(section, "Observed history", forecast["observed"], "date", "value", []);
        WsTable(section, "Group forecasts", forecast["groups"], "group", "status", ["dimension", "model", "summary"]);
        WsDetail(section, "Combined group projections", forecast["bottom_up"]);
        WsDetail(section, "Scenario assumptions and decisions", forecast["decisions"]);
        WsDetail(section, "Prediction interval and calibration", forecast["interval"]);
        WsDetail(section, "Forecast quality and relative errors", forecast["quality"]);
        if (forecast["evaluation"]?["selection_leads"] is JsonValue leads)
            WsLabel(section, $"Model selection checked {WsValue(leads)} lead(s) and {WsValue(forecast["evaluation"]?["selection_pairs"])} forecast/actual pairs before the independent holdout.");
        WsDetail(section, "Model selection trials by lead", forecast["trials"]);
        WsDetail(section, "Backtesting and error metrics", forecast["backtest"]);
        WsDetail(section, "Methods skipped", forecast["skipped"]);
        WsDetail(section, "Diagnostics and evidence checks", forecast["diagnostics"]);
        WsDetail(section, "Outcomes since the previous forecast", forecast["outcome"]);
        WsDetail(section, "Sources", forecast["sources"]);
    }

    private void ObservedTable(StackPanel section, JsonObject analytics)
    {
        WsDetail(section, "Totals and distributions", analytics["overview"]);
        WsDetail(section, "Statistics", analytics["statistics"]);
        WsDetail(section, "Distribution and unusual observations", analytics["distribution"]);
        WsDetail(section, "Interpreted columns", analytics["roles"]);
        BuildAdditionalMeasures(section, analytics);

        bool hasComparisonBoard = WsEffective.Flag("dynamic_components") && WsEffective.Flag("show_comparison_component")
            && analytics["comparisons"].Entries().Any();
        var allRows = analytics["rows"].Entries().OfType<JsonObject>().ToArray();
        string[] dimensions = allRows.Select(row => row.Text("dimension")).Distinct().ToArray();
        if (dimensions.Length > 0)
        {
            var choose = new ComboBox { ItemsSource = dimensions, SelectedIndex = 0 };
            WsField(section, "Change breakdown", choose);
            var view = new StackPanel(); section.Children.Add(view);
            void Draw()
            {
                view.Children.Clear();
                string group = choose.SelectedItem?.ToString() ?? "";
                WsTable(view, group + "   ·   " + analytics.Text("metric"), null, "group", "value",
                    ["lines", "quantity", "invoices", "customers", "contribution_pct", "achievement_pct"],
                    allRows.Where(item => item.Text("dimension") == group).ToArray());
                var details = hasComparisonBoard ? OptionalSection(view, "All group comparison records") : view;
                WsTable(details, "Comparative business KPIs", null, "kpi", "current",
                    ["group", "period", "previous", "difference", "change_pct", "unit"],
                    analytics["period_kpis"].Entries().OfType<JsonObject>().Where(item => item.Text("dimension") == group).ToArray());
                var changes = OptionalSection(details, "What drove the recorded change?");
                WsLabel(changes, "These are arithmetic contributions, not causes. A blank side means there were no observed records for that group, not proven zero activity.");
                WsTable(changes, "Change attribution", null, "period", "net_change",
                    ["positive_contributions", "negative_contributions", "omitted_groups_with_observations"],
                    analytics["change_attribution"].Entries().OfType<JsonObject>().Where(item => item.Text("dimension") == group).ToArray());
                WsTable(changes, "Change drivers", null, "group", "observed_change",
                    ["period", "current", "previous", "observed_in", "absolute_movement_share_pct"],
                    analytics["change_drivers"].Entries().OfType<JsonObject>().Where(item => item.Text("dimension") == group).ToArray());
                ApplyWorkspaceAppearance();
            }
            choose.SelectionChanged += (_, _) => Draw(); Draw();
        }
        var comparisons = hasComparisonBoard ? OptionalSection(section, "All period comparison records") : section;
        WsTable(comparisons, "Period comparisons", analytics["comparisons"], "period", "current", ["previous","difference","change_pct"]);
        WsTable(comparisons, "Overall comparative business KPIs", null, "kpi", "current",
            ["period", "previous", "difference", "change_pct", "unit"],
            analytics["period_kpis"].Entries().OfType<JsonObject>().Where(item => item["dimension"] is null).ToArray());
        WsTable(section, "Historical series", analytics["series"], "date", "value", []);
        WsTable(section, "Pivot cells", analytics["pivot_cells"], "row", "value", ["column", "lines"]);
        WsDetail(section, "Pivot totals", analytics["pivot_totals"]);
    }

    private void ResultEvidence(StackPanel section, JsonObject analytics)
    {
        WsDetail(section, "Applied scope and assumptions", analytics["policy"]);
        WsDetail(section, "Duplicate decisions", analytics["duplicates"]);
        WsDetail(section, "Excluded records", analytics["excluded"]);
        WsDetail(section, "Period evidence", analytics["series_lineage"]);
        WsDetail(section, "Customer retention", analytics["retention"]);
        WsDetail(section, "Advisory anomaly checks", analytics["diagnostics"]);
        WsDetail(section, "Calculation checks", analytics["verification"]);
        WsDetail(section, "Source IDs, paths, sheets and hashes", analytics["sources"]);
    }

    private void AuditEvidence(StackPanel card, JsonObject response)
    {
        if (response["populations"] is JsonArray { Count: > 0 } inputs)
        {
            WsLabel(card, "Select a source to inspect included rows and exclusions by reason. These are branch inputs before joins or later task filters. A dash means unavailable. Truncated exclusions show examples only.");
            WsTable(card, "Branch populations", inputs, "source", "selected_count", ["excluded_count","branch","sheet","task_id","excluded_rows_truncated"]);
        }
        else if (response.Text("action") == "audit")
            WsLabel(card, "No source row selections were recorded for the matching cells.");
        WsTable(card, "Cell evidence", response["evidence"], "sheet", "cell", ["status","branch","reason"]);
        WsTable(card, "Unresolved issues", response["issues"], "category", "reason", ["sheet","branch","cell"]);
        if (response["audit"] is JsonObject audit) WsDetail(card, "Audit evidence", audit);
        if (response["evidence"] is not JsonArray) WsDetail(card, "Response details", response);
    }
    private void RenderDiscoveredFields(JsonObject data)
    {
        wsSuggestions.Children.Clear();
        foreach (var (key, target, label) in new[] { ("metrics", wsMetric, "Use a measure"), ("dimensions", wsDimension, "Use a grouping column") })
        {
            var choices = data[key].Entries().Select(x => x.TextValue()).Where(x => x.Length > 0).ToArray();
            if (choices.Length == 0) continue;
            var select = new ComboBox { ItemsSource = choices };
            select.SelectionChanged += (_, _) =>
            {
                if (select.SelectedItem is string field)
                {
                    if (target == wsMetric) wsCountRows.IsChecked = field == RowCountMetric;
                    if (target != wsMetric || field != RowCountMetric) target.Text = field;
                    if (target == wsDimension) wsFilter.Text = "";
                }
            };
            WsField(wsSuggestions, label + " from the last analysis", select);
        }
    }

    // Only the visible page creates native controls. Exact values are retained
    // as strings, including during sorting and filtering.
    private void WsTable(Panel parent, string title, JsonNode? rows, string labelKey, string amountKey, string[] extra,
                         JsonObject[]? records = null, Func<JsonObject, Task>? select = null)
    {
        var source = records ?? rows.Entries().OfType<JsonObject>().ToArray();
        if (source.Length == 0) return;
        var block = new StackPanel();
        var expander = new Expander { Header = $"{title}   ·   {source.Length:N0}", Content = block, IsExpanded = true };
        parent.Children.Add(expander);
        var tools = WsRow(block);
        var find = new TextBox(); WsField(tools, "Find in " + title, find, 200);
        var metrics = new[] { amountKey }.Concat(extra).Where(key => source.Any(x => x[key] is not null)).ToArray();
        var metricBox = new ComboBox { ItemsSource = metrics.Select(JsonFields.Label).ToArray(), SelectedIndex = metrics.Length > 0 ? 0 : -1 };
        string SelectedMetric() => metricBox.SelectedIndex >= 0 ? metrics[metricBox.SelectedIndex] : amountKey;
        if (metrics.Length > 1) WsField(tools, "Display measure", metricBox, 178);
        var order = new ComboBox { ItemsSource = new[] { "Source order", "Label A–Z", "Label Z–A", "Measure ascending", "Measure descending" }, SelectedIndex = 0 };
        WsField(tools, "Sort " + title, order, 205);
        var body = new StackPanel(); var details = new StackPanel();
        block.Children.Add(body); block.Children.Add(details);
        int page = 0;
        const int pageSize = 12;
        var filtered = source;
        var pager = WsRow(block);
        var position = WsLabel(pager, "");
        Button previous = null!, next = null!;
        previous = WsButton(pager, "Previous", () => { page--; Draw(); return Task.CompletedTask; });
        next = WsButton(pager, "Next", () => { page++; Draw(); return Task.CompletedTask; });
        void Draw()
        {
            string key = SelectedMetric();
            body.Children.Clear(); details.Children.Clear();
            int first = Math.Max(0, page * pageSize);
            var visible = filtered.Skip(first).Take(pageSize).ToArray();
            position.Text = visible.Length == 0 ? "No matching rows" : $"{first + 1:N0}–{first + visible.Length:N0} of {filtered.Length:N0}";
            WsVisible(previous, first > 0); WsVisible(next, first + pageSize < filtered.Length);
            WsLabel(body, JsonFields.Label(labelKey) + "   /   " + JsonFields.Label(key));
            foreach (JsonObject item in visible)
            {
                var line = WsRow(body);
                string name = WsValue(item[labelKey]), value = WsValue(item[key]);
                if (labelKey == "template_path") name = Path.GetFileName(name);
                var inspect = WsButton(line, "Inspect", async () =>
                {
                    // A custom selection owns its summary and scroll target.
                    if (select is not null) { await select(item); return; }
                    details.Children.Clear();
                    WsLabel(details, title + "   ·   " + name, 16);
                    var exact = WsReadout(WsDetails(item));
                    AdaptiveName(exact, title + " details and evidence for " + name);
                    details.Children.Add(exact);
                    if (item.ContainsKey("evidence")) DrillThrough(details, item);
                    ApplyWorkspaceAppearance(); details.BringIntoView();
                });
                inspect.Content = new TextBlock { Text = name.Length == 0 ? "(empty)" : name, MaxWidth = 210, TextWrapping = TextWrapping.Wrap };
                AdaptiveName(inspect, $"Inspect {title} · {name} · {JsonFields.Label(key)} {value}");
                WsLabel(line, value, 15).MaxWidth = 280;
                WsLabel(line, string.Join("   ·   ", extra.Where(k => k != key && item[k] is not null)
                    .Select(k => JsonFields.Label(k) + " " + WsValue(item[k])))).MaxWidth = 495;
            }
            ApplyWorkspaceAppearance();
        }
        void UpdateRows()
        {
            string term = WsText(find);
            filtered = term.Length == 0 ? source : source.Where(item => item.Any(pair => pair.Value is JsonValue scalar
                && scalar.ToString().Contains(term, StringComparison.OrdinalIgnoreCase))).ToArray();
            if (order.SelectedIndex > 0)
            {
                bool reversed = order.SelectedIndex is 2 or 4;
                string key = order.SelectedIndex <= 2 ? labelKey : SelectedMetric();
                filtered = SortAdaptiveRows(filtered, key, reversed, order.SelectedIndex >= 3);
            }
            page = 0; Draw();
        }
#if WINDOWS
        if (select is not null && labelKey == "template_path")
            block.Tag = new HistoryPicker(ids =>
            {
                source = source.Where(row => !ids.Contains(row.Text("run_id"))).ToArray();
                expander.Header = $"{title}   ·   {source.Length:N0}";
                UpdateRows();
            });
#endif
        find.TextChanged += (_, _) => UpdateRows();
        order.SelectionChanged += (_, _) => UpdateRows();
        metricBox.SelectionChanged += (_, _) => UpdateRows();
        Draw();
    }

    private TextBlock? wsReplyHeading;
    private string? selectedWorkspaceAudit;
    private string selectedAuditCaption = "Selected audit";
    private long workspaceSelectionRevision;
    private string? wsAuditId
    {
        get => selectedWorkspaceAudit;
        set
        {
            ++workspaceSelectionRevision;
            if (value != selectedWorkspaceAudit) selectedAuditCaption = "Selected audit";
            selectedWorkspaceAudit = value;
            if (value is not null) wsTools.IsExpanded = false;
            RefreshComposerContext();
        }
    }
    private async Task ShowAuditsAsync(string prompt)
    {
        var client = engine;
        long pending = ++workspaceSelectionRevision;
        var runs = await RequestAsync("history.list");
        if (!ReferenceEquals(client, engine) || closing || pending != workspaceSelectionRevision) return;
        ClearWorkspaceResults();
        var panel = WsCard(wsResults);
        wsTools.IsExpanded = wsHistory.IsExpanded = wsPreferences.IsExpanded = false;
        wsStatus.Text = "";
        var heading = WsLabel(panel, "Choose an audit", 20);
        WsLabel(panel, "Search by file name, mode, date or status. Select an audit to see the details.");
        var selected = new StackPanel();
        WsTable(panel, "Past audits", runs["runs"], "template_path", "status", ["created_at","execution_mode"], select: async run =>
        {
            string id = run.Text("run_id");
            long selection = ++workspaceSelectionRevision;
            var record = await RequestAsync("run.details", new() { ["run_id"] = id });
            if (!ReferenceEquals(client, engine) || closing || selection != workspaceSelectionRevision) return;
            if (id.Length == 0 || record.Text("run_id") != id)
                throw new UserInputException("Choose the audit again. Its details could not be matched.");
            wsAuditId = id;
            string template = Path.GetFileName(record.Text("template_path"));
            selectedAuditCaption = template.Length > 0 ? "Audit · " + template : "Selected audit";
            if (DateTimeOffset.TryParse(record.Text("created_at"), out var started))
                selectedAuditCaption += " · " + started.LocalDateTime.ToString("g", VisualCulture);
            RefreshComposerContext();
            wsStatus.Text = $"Audit selected   ·   {record.Text("status")}";
            selected.Children.Clear();
            var title = WsLabel(selected, selectedAuditCaption, 17);
            WsLabel(selected, record["progress"].Text("message"));
            var actions = WsRow(selected);
            if (record["issues"] is JsonArray { Count: > 0 } issues)
                WsButton(actions, "Save issues as text", async () =>
                {
                    var path = await WsPath("Unresolved.txt", "txt"); if (path is null) return;
                    await using var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                    await using var writer = new StreamWriter(stream, Encoding.UTF8);
                    await writer.WriteLineAsync($"Audit {id}   ·   {record.Text("status")}");
                    foreach (var item in issues) await writer.WriteLineAsync(WsDetails(item) + Environment.NewLine);
                    wsStatus.Text = "Issue list saved to " + path;
                });
            WsButton(actions, "Check included and excluded rows", () =>
            {
                wsAuditId = id;
                wsPrompt.Text = "Show selected and excluded branch rows";
                return SubmitWorkspaceAsync("ask");
            });
            WsButton(actions, "Ask about this audit", () =>
            {
                wsPrompt.Text = prompt.Length > 0 ? prompt : "Show all unresolved audit requirements";
                wsPrompt.BringIntoView(); wsPrompt.Focus(); return Task.CompletedTask;
            });
            WsButton(actions, "Open audit history", () => NavigateBehaviorPageAsync("History"));
            WsTable(selected, "Issues", record["issues"], "category", "reason", ["sheet","cell","branch"]);
            WsDetail(selected, "What the audit checked", record["summary"]);
            WsDetail(selected, "Where to find the reports", record["reports"]);
            WsDetail(selected, "Technical details", record);
            ApplyWorkspaceAppearance(); title.BringIntoView();
        });
        panel.Children.Add(selected);
        if (!runs["runs"].Entries().Any()) WsLabel(panel, "No audits yet. Choose Template audit to start one.");
        ApplyWorkspaceAppearance();
        heading.BringIntoView();
    }
}
