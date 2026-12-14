using System.Runtime.CompilerServices;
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
    // Only the built-in registry below can create a component or bind its handlers.
    // Saved profiles contain presentation flags and known names, never callbacks.
    private sealed record AdaptiveBlock(string Id, string Title, Action<StackPanel> Build);
    private sealed class PanelChoice(string id)
    {
        public readonly string Id = id;
        public bool Pinned, Collapsed, Dismissed;
        public int Width;
        public string Encode() => $"{Id}:{(Pinned ? 1 : 0) + (Collapsed ? 2 : 0) + (Dismissed ? 4 : 0)}{Width},";
    }
    private static readonly string[] ComponentIds = ["cards", "chart", "comparison", "projection", "scenario", "table", "evidence", "audit", "followup"];
    private List<PanelChoice> panelChoices = [];
    private Action? redrawChart;
    private ChartOptions? chartDraft;
    private string? savedPresentation;
    private string? savedLayout;
    private int suggestionCounter;
    // Rerendering the same result after a profile change must not submit or
    // destroy an edited question, filter, viewport or selected series. A new
    // result object gets a fresh scope. No drafts are written to disk.
    private sealed class ResultDraft
    {
        public string? Question;
        public TextBox? Followup;
        public TextBox? Filter;
        public int Offset, View;
        public double Zoom = 10;
        public int? RecommendationIndex;
        public bool ResolvedSuggestion;
        public string? ComparisonPeriod, ComparisonDimension, ComparisonView, ScenarioReceipt;
        public readonly Dictionary<string,ScenarioDraft> Scenarios=new();
    }
    private readonly ConditionalWeakTable<JsonObject, ResultDraft> resultDrafts = new();
    private ResultDraft DraftFor(JsonObject response) => resultDrafts.GetValue(response, static _ => new ResultDraft());

    private bool DynamicEnabled => WsEffective.Flag("dynamic_components") && WsEffective.Text("adaptation_level") != "static";
    private bool Contextual => DynamicEnabled && WsEffective.Flag("adaptive_layout")
        && !WsEffective.Flag("lock_layout") && !WsEffective.Flag("lock_components")
        && WsEffective.Text("adaptation_level") is "balanced" or "advanced" or "maximum";
    private bool AdaptiveResultsChanged(JsonObject previous)
    {
        string[] fields = ["adaptation_level", "adaptive_layout", "dynamic_components", "show_charts", "lock_layout",
            "lock_components", "auto_evidence", "dashboard_layout", "personalize_ui", "preferred_component",
            "recommendation_frequency", "recommendation_relevance", "recommendation_style",
            "show_comparison_component", "show_scenario_component", "guided_actions", "adaptive_result_focus"];
        return fields.Concat(ChartOptions.Read(previous).Export().Select(k => k.Key))
            .Any(key => !JsonNode.DeepEquals(previous[key], WsEffective[key]));
    }

    private void ClearAdaptiveComponents()
    {
        lastSubmittedQuestion = "";
        redrawChart = null;
        probeChart = null;
        probeDeck = null;
        probeComparison = null; probeScenario = null;
    }
    private void ResetAdaptiveDrafts()
    {
        panelChoices.Clear();
        chartDraft = null;
        savedPresentation = savedLayout = null;
        suggestionCounter = 0;
    }
    private void RefreshAdaptiveCharts() => redrawChart?.Invoke();

    private static List<PanelChoice> ReadPanelChoices(string encoded)
    {
        var result = new List<PanelChoice>();
        foreach (string value in encoded.Split(',', StringSplitOptions.RemoveEmptyEntries))
        {
            var bits = value.Split(':');
            if (bits.Length != 2 || !ComponentIds.Contains(bits[0]) || result.Any(x => x.Id == bits[0])
                || bits[1].Length != 2 || bits[1][0] is < '0' or > '7' || bits[1][1] is < '0' or > '2')
                throw new FormatException("Invalid dashboard profile.");
            int flags = bits[1][0] - '0';
            result.Add(new(bits[0]) { Pinned = (flags & 1) != 0, Collapsed = (flags & 2) != 0,
                Dismissed = (flags & 4) != 0, Width = bits[1][1] - '0' });
        }
        return result;
    }

    // The engine proposes only an order for existing registered renderers. A
    // stale plan, unknown component, changed preference or older engine keeps
    // the local fallback. Saved panel pins and manual choices remain authoritative.
    private bool PresentationMatches(JsonObject result, string[] ids)
    {
        if (result["presentation"] is not JsonObject plan || plan["version"]?.ToJsonString() != "1"
            || plan.Text("mode") != result.Text("mode") || plan.Text("action") != result.Text("action")
            || plan["preferences"] is not JsonObject preferences || plan["components"] is not JsonArray components)
            return false;
        string[] fields = ["adaptation_level", "dynamic_components", "adaptive_layout",
            "show_charts", "lock_layout", "lock_components", "preferred_component",
            "show_comparison_component", "show_scenario_component", "guided_actions", "adaptive_result_focus",
            "recommendation_frequency", "recommendation_relevance"];
        if (preferences.Count != fields.Length || fields.Any(key => !preferences.ContainsKey(key)
            || !JsonNode.DeepEquals(preferences[key], WsEffective[key])))
            return false;
        var proposed = components.Select(item => item.Text("id")).ToArray();
        if (proposed.Length != ids.Length || proposed.Distinct().Count() != ids.Length
            || proposed.Except(ids).Any() || proposed.Except(ComponentIds).Any())
            return false;
        return true;
    }

    private string? EnginePresentationPrimary(JsonObject result, string[] ids)
    {
        if (!PresentationMatches(result, ids)) return null;
        string first = result["presentation"].Text("primary");
        return ids.Contains(first) ? first : null;
    }

    private void ComposeAdaptiveResults(StackPanel summary, JsonObject result, JsonObject? analysis, JsonObject? forecast)
    {
        bool projection = forecast.Text("status") == "ok" && forecast?["verification"].Flag("passed") == true
            && forecast?["verification"].Flag("forecast_is_audit_evidence") == false;
        bool audit = result.Text("action") == "audit";
        var blocks = new List<AdaptiveBlock>();
        var context = new JsonArray(WorkspaceMode, wsProfileScope, wsSelectedCompany, wsSelectedWorkspace).ToJsonString();
        string layout = context + WsEffective.Text("dashboard_layout");
        if (savedLayout != layout)
        {
            try { panelChoices = ReadPanelChoices(WsEffective.Text("dashboard_layout")); }
            catch (FormatException) { panelChoices = []; WsLabel(summary, "Unsupported dashboard layout. Using the standard order."); }
            savedLayout = layout;
        }
        var style = ChartOptions.Read(WsEffective);
        var signature = context + style.Export().ToJsonString();
        if (savedPresentation != signature)
        {
            chartDraft = style;
            savedPresentation = signature;
        }
        if (analysis is not null)
        {
            if (DynamicEnabled)
            {
                blocks.Add(new("cards", "Verified calculations", host => ResultCards(host, analysis)));
                if (WsEffective.Flag("show_charts") && (analysis["rows"] is JsonArray { Count: > 0 }
                    || analysis["series"] is JsonArray { Count: > 0 } || projection))
                    blocks.Add(new("chart", "Explore values", host => BuildAdaptiveChart(host, analysis, projection ? forecast : null, DraftFor(result))));
            }
            if (DynamicEnabled && WsEffective.Flag("show_comparison_component") && analysis["comparisons"] is JsonArray { Count: > 0 })
                blocks.Add(new("comparison", "Compare periods", host => BuildComparisonBoard(host, result, analysis, DraftFor(result))));
            if (projection)
            {
                blocks.Add(new("projection", "Forecast estimates and tests", host =>
                {
                    ForecastTable(host, forecast!);
                    BuildMeasureForecasts(host, forecast!);
                }));
                if (DynamicEnabled && WsEffective.Flag("show_scenario_component") && result["scenario_preview"].Flag("available"))
                    blocks.Add(new("scenario", "Explore a what-if", host => BuildScenarioBoard(host, result, forecast!, DraftFor(result))));
            }
            blocks.Add(new("table", "Observed data", host =>
            {
                ObservedTable(host, analysis);
                if (!projection && forecast is not null) BuildMeasureForecasts(host, forecast);
            }));
            blocks.Add(new("evidence", "Evidence and exclusions", host =>
            {
                if (DynamicEnabled && WsEffective.Flag("auto_evidence"))
                {
                    WsLabel(host, $"{analysis["sources"].Entries().Count()} sources   ·   {analysis["verification"]?["checks"].Entries().Count()} checks   ·   {analysis["excluded"].Entries().Count()} listed exclusions");
                    WsLabel(host, "Input SHA-256   " + analysis.Text("input_sha256"));
                    WsLabel(host, WsDetails(analysis["verification"]?["checks"]));
                }
                ResultEvidence(host, analysis);
            }));
        }
        if (audit || analysis is null) blocks.Add(new("audit", audit ? "Audit evidence" : "Response", host => AuditEvidence(host, result)));
        if (DynamicEnabled && (analysis is not null || audit)) blocks.Add(new("followup", "Continue this task",
            host => FollowupPanel(host, result, analysis, forecast)));
        // A locked order only changes through a deliberate toolbar action. A pin
        // survives a task for which the corresponding component has no data.
        var ids = blocks.Select(b => b.Id).ToArray();
        if (ids.Distinct().Count() != ids.Length || ids.Except(ComponentIds).Any())
            throw new InvalidOperationException("The selected interface is not registered.");
        string first = WsEffective.Text("preferred_component", "auto");
        if (first == "table" && projection) first = "projection";
        if (first == "auto" && Contextual && (analysis is not null || audit))
        {
            first = EnginePresentationPrimary(result, ids) ?? (audit ? "audit" : projection ? ids.Contains("chart") ? "chart" : "projection"
                : analysis?["pivot_cells"] is JsonArray { Count: > 0 }
                || analysis?["ranking"] is JsonObject { Count: > 0 } ? "table" : "cards");
            if (panelChoices.Count == 0) WsLabel(summary, first == "chart" ? projection ? "Forecast timeline selected because the engine returned dated estimates." : "Showing the checked values over time."
                : first == "projection" ? "Showing forecast estimates and uncertainty by period."
                : first == "comparison" ? "Showing the requested period comparison first."
                : first == "table" ? "Showing exact results and group comparisons."
                : audit ? "Showing evidence for the selected audit." : "Showing the checked total and its contributing rows.");
        }
        if (!DynamicEnabled)
        {
            foreach (var block in blocks)
            {
                var panel = WsCard(wsResults);
                WsLabel(panel, block.Title, 19);
                RenderOrFallback(block, panel, result);
            }
            return;
        }
        var order = blocks.OrderByDescending(b => b.Id == first).ToArray();
        if (panelChoices.Count > 0) WsLabel(summary, "Your saved or manually arranged panels take priority over automatic ordering.");
        var controls = WsRow(summary);
        var board = new StackPanel();
        wsResults.Children.Add(board);
        var panels = order.ToDictionary(x => x.Id, x => new StackPanel());
        var initialExpanded = InitialExpanded(result, ids, first);
        var built = new HashSet<string>();
        void EnsureBuilt(string id)
        {
            if (built.Add(id)) RenderOrFallback(blocks.Single(b => b.Id == id), panels[id], result);
        }
        PanelChoice DefaultChoice(string id) => new(id) { Collapsed = !initialExpanded.Contains(id) };
        var active = order.Select(b => panelChoices.FirstOrDefault(c => c.Id == b.Id) ?? DefaultChoice(b.Id))
            .OrderByDescending(c => c.Pinned)
            .ThenBy(c => panelChoices.Contains(c) ? panelChoices.IndexOf(c) : int.MaxValue).ToList();
        void CaptureOrder()
        {
            panelChoices = [.. active, .. panelChoices.Where(c => !ids.Contains(c.Id))];
        }
        Button Command(Panel panel, string title, Action run) => WsButton(panel, title, () =>
        {
            run(); CaptureOrder(); Arrange(); ApplyWorkspaceAppearance(); return Task.CompletedTask;
        });
        void Reveal(string id)
        {
            var choice = active.SingleOrDefault(p => p.Id == id);
            if (choice is null) return;
            choice.Dismissed = choice.Collapsed = false;
            Arrange(); ApplyWorkspaceAppearance(); panels[id].BringIntoView();
        }
        void Arrange()
        {
            // Detach the inner controls before reparenting to preserve the
            // filter, selected series, zoom and keyboard-edited drafts.
            foreach (var group in panels.Values)
                if (group.Parent is Panel old) old.Children.Remove(group);
            controls.Children.Clear(); board.Children.Clear();
            Command(controls, "Restore dismissed panels", () => { foreach (var c in active) c.Dismissed = false; });
            WsButton(controls, "Save dashboard layout", () =>
            {
                CaptureOrder();
                return SaveAdaptivePreferencesAsync(new() { ["dashboard_layout"] = string.Concat(panelChoices.Select(c => c.Encode())) });
            });
            Command(controls, "Reset panel order and sizes", () =>
            {
                panelChoices.Clear();
                active = order.Select(b => DefaultChoice(b.Id)).ToList();
            });
            Command(controls, "Show all sections", () => { foreach (var c in active) c.Dismissed = c.Collapsed = false; });
            BuildGuidedActions(controls, result, ids, Reveal);
            BuildLearnedViewControls(controls, result, ids, Reveal);
            foreach (var c in active)
            {
                var spec = blocks.Single(b => b.Id == c.Id);
                if (c.Dismissed)
                {
                    Command(controls, "Show " + spec.Title, () => c.Dismissed = false);
                    continue;
                }
                var header = WsCard(board);
                var toolbar = WsRow(header);
                WsLabel(toolbar, (c.Pinned ? "Pinned   ·   " : "") + spec.Title, 18);
                if (c.Collapsed)
                    AdaptiveName(Command(toolbar, "Show", () => c.Collapsed = false), "Show " + spec.Title);
                var settings = new Expander { Header = "Arrange" };
                AdaptiveName(settings, "Arrange " + spec.Title);
                toolbar.Children.Add(settings);
                var tools = new WrapPanel(); settings.Content = tools;
                void Adjust(string caption, Action handler)
                {
                    var button = Command(tools, caption, handler);
                    AdaptiveName(button, caption + " " + spec.Title);
                }
                Adjust(c.Pinned ? "Unpin" : "Pin", () =>
                {
                    c.Pinned = !c.Pinned;
                    active = active.OrderByDescending(p => p.Pinned).ToList();
                });
                int position = active.IndexOf(c);
                void Move(int direction)
                {
                    int other = position + direction;
                    while (other >= 0 && other < active.Count && active[other].Dismissed) other += direction;
                    if (other < 0 || other >= active.Count || active[other].Pinned != c.Pinned) return;
                    Adjust(direction < 0 ? "Move up" : "Move down", () =>
                        (active[position], active[other]) = (active[other], active[position]));
                }
                Move(-1); Move(1);
                Adjust(c.Width switch { 0 => "Narrow", 1 => "Medium width", _ => "Full width" }, () => c.Width = (c.Width + 1) % 3);
                Adjust(c.Collapsed ? "Expand" : "Collapse", () => c.Collapsed = !c.Collapsed);
                Adjust("Dismiss", () => c.Dismissed = true);
                var body = panels[c.Id];
                body.MaxWidth = c.Width switch { 1 => 480, 2 => 740, _ => double.PositiveInfinity };
                WsVisible(body, !c.Collapsed);
                header.Children.Add(body);
                if (!c.Collapsed) EnsureBuilt(c.Id);
            }
        }
        Arrange();
        if (IntelligenceProbe) probeDeck = (board, controls, panels);
    }

    private void RenderOrFallback(AdaptiveBlock block, StackPanel panel, JsonObject response)
    {
        try { block.Build(panel); }
        catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
        {
            if (block.Id == "chart") redrawChart = null;
            panel.Children.Clear();
            WsLabel(panel, $"{block.Title} could not be displayed. Inspect the returned engine fields below.");
            WsDetail(panel, "Original engine response", response);
        }
    }

    private static void ResultCards(Panel host, JsonObject analysis)
    {
        var row = WsRow(host);
        void Card(string label, JsonNode? value)
        {
            if (value is not JsonValue) return;
            var panel = WsCard(row); panel.MaxWidth = 255;
            WsLabel(panel, label); WsLabel(panel, WsValue(value), 21);
        }
        Card(analysis.Text("metric") + "   ·   total", analysis["total"]);
        Card("Retained rows", analysis["lines"]);
        Card("Minimum", analysis["statistics"]?["minimum"]);
        Card("Median", analysis["statistics"]?["median"]);
        Card("Maximum", analysis["statistics"]?["maximum"]);
    }
}
