using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private void DrillThrough(Panel host, JsonObject item)
    {
        string dimension = item.Text("dimension"), value = item.Text("group");
        if (!DynamicEnabled || dimension.Length == 0 || item.Flag("missing_group")
            || value.Length == 0 || value.Trim() != value || dimension.Trim() != dimension) return;
        WsButton(WsRow(host), "Use this group as a filter", async () =>
        {
            if ((WsText(wsFilter) != "" && WsText(wsFilter) != value
                || WsText(wsDimension) != "" && WsText(wsDimension) != dimension)
                && !await WsConfirm("Replace the current grouping and filter in the draft?")) return;
            wsDimension.Text = dimension;
            wsFilter.Text = value;
            wsStatus.Text = $"Draft filter   ·   {dimension} = {value}. Select Analyze or Forecast to recalculate.";
            wsStatus.BringIntoView();
        });
    }

    private void FollowupPanel(StackPanel host, JsonObject result, JsonObject? analysis, JsonObject? forecast)
    {
        string action = result.Text("action");
        bool audit = action == "audit";
        var fields = new[] { analysis.Text("metric"), result["resolved"].Text("dimension"),
            analysis.Text("frequency"), forecast.Text("model"), WsText(wsFilter) };
        WsLabel(host, audit ? "Audit   ·   " + wsAuditId : "Last result   ·   " + string.Join("   ·   ", fields.Where(x => x.Length > 0)));
        if (analysis is not null) WsDetail(host, "Last result filters", analysis["policy"]?["filters"]);
        WsLabel(host, audit ? "Questions remain bound to the selected audit."
            : "The next question uses your current inputs, filters and mode. Review any edits before sending.");
        var draft = DraftFor(result);
        var prompt = new TextBox { Text = draft.Followup?.Text ?? "", AcceptsReturn = true, MinHeight = 48, MaxHeight = 125, TextWrapping = TextWrapping.Wrap };
        draft.Followup = prompt;
        WsField(host, "Follow-up question", prompt);
        WsButton(WsRow(host), "Send follow-up", async () =>
        {
            if (WsText(prompt).Length == 0) throw new UserInputException("Enter a follow-up question.");
            if (!ReferenceEquals(result, wsLast) || !wsSend.IsEnabled) throw new UserInputException("Review the current selection first.");
            string old = WsText(wsPrompt);
            if (old.Length > 0 && old != WsText(prompt) && old != lastSubmittedQuestion
                && !await WsConfirm("Replace the question being edited above?")) return;
            wsPrompt.Text = WsText(prompt);
            await SubmitWorkspaceAsync("ask");
        }, true);

        var frequency = WsEffective.Text("recommendation_frequency", "off");
        if (frequency == "off" || WsEffective.Text("adaptation_level") == "static") return;
        int cadence = frequency switch { "occasional" => 4, "normal" => 2, _ => 1 };
        if ((draft.RecommendationIndex ??= suggestionCounter++) % cadence != 0) return;
        var style = WsEffective.Text("recommendation_style");
        var suggestions = new StackPanel();
        if (style == "compact") host.Children.Add(new Expander { Header = "Suggested next steps", Content = suggestions });
        else host.Children.Add(suggestions);
        int limit = WsEffective.Text("adaptation_level") switch { "minimal" or "balanced" => 1, "advanced" => 2, _ => 4 };
        var relevance = WsEffective.Text("recommendation_relevance", "strict");
        void Offer(string label, string reason, string question)
        {
            if (limit-- <= 0) return;
            var target = style == "cards" ? WsCard(suggestions) : suggestions;
            WsLabel(target, reason);
            WsButton(WsRow(target), label, async () =>
            {
                if (WsText(prompt).Length > 0 && !await WsConfirm("Replace the follow-up draft?")) return;
                prompt.Text = question;
                prompt.BringIntoView(); prompt.Focus();
            });
        }
        // These are literal local templates. Source values are never pasted
        // into a prompt, interpreted as instructions or forwarded to a provider.
        if (audit)
        {
            if (result["issues"] is JsonArray { Count: > 0 })
                Offer("Review unresolved cells", "Unresolved issues were returned for this audit.", "Show unresolved requirements");
            if (result["populations"] is JsonArray { Count: > 0 })
                Offer("Review row selections", "A branch recorded selections or exclusions.", "Show selected and excluded branch rows");
        }
        else if (analysis is not null)
        {
            bool count = analysis.Text("metric_type") == "physical_row_count";
            if (forecast is not null)
                Offer("Check observed data", "Compare estimates with the actual retained population.", count ? "Count rows" : "Analyze the current measure");
            if (forecast is null && analysis["series"] is JsonArray { Count: >= 4 })
                Offer("Explore a forecast", "Dated observations are available. The engine will check their suitability.", count ? "Forecast row count" : "Forecast the selected measure");
            if (!count && relevance != "strict" && forecast.Text("status") == "ok")
                Offer("Try a hypothetical decrease", "A projection is available. Preview a separate 10% decrease.", "What if the forecast decreases by 10%?");
            if (relevance == "broad" && !count && analysis["comparisons"] is JsonArray { Count: > 0 })
                Offer("Review growth", "The source contains periods for comparison.", "Compare the current period with the previous period");
        }
        if (draft.ResolvedSuggestion || !WsEffective.Flag("personalize_ui") || WsEffective.Flag("lock_components")
            || WsEffective.Text("preferred_component", "auto") != "auto"
            || result["suggestion"] is not JsonObject suggested || suggested.Text("action") != action
            || action is not ("forecast" or "analytics" or "audit")) return;
        string favorite = suggested["changes"].Text("preferred_component");
        if (favorite is not ("table" or "chart" or "cards") || (favorite == "chart" && !WsEffective.Flag("show_charts"))) return;
        var decision = new StackPanel();
        suggestions.Children.Add(decision);
        WsLabel(decision, suggested.Text("reason"));
        var actions = WsRow(decision);
        WsButton(actions, "Prefer " + favorite, () => SaveAdaptivePreferencesAsync(new() { ["preferred_component"] = favorite }));
        WsButton(actions, "Reject this recommendation", async () =>
        {
            int before = wsConfig.Number("revision");
            await SaveAdaptivePreferencesAsync(new() { ["action"] = action }, "reject");
            if (wsConfig.Number("revision") > before)
            {
                draft.ResolvedSuggestion = true;
                WsVisible(decision, false);
            }
        });
        WsButton(actions, "Undo preference", () => SaveAdaptivePreferencesAsync(new(), "undo"));
    }
    private string lastSubmittedQuestion = "";
}
