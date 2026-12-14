using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // The local registry defines the action, its visible label and destination.
    // Engine data cannot install handlers or execute commands.
    private static readonly IReadOnlyDictionary<string, (string Panel, string Label)> GuidedActions =
        new Dictionary<string, (string, string)>
        {
            ["review_evidence"] = ("evidence", "Review evidence"),
            ["review_audit"] = ("audit", "Review audit evidence"),
            ["compare_periods"] = ("comparison", "Open period comparison"),
            ["inspect_values"] = ("table", "Open observed values"),
            ["review_forecast"] = ("projection", "Review forecast checks"),
            ["explore_scenario"] = ("scenario", "Explore a what-if"),
            ["explore_chart"] = ("chart", "Open charts"),
            ["continue_task"] = ("followup", "Continue this task")
        };

    private void BuildGuidedActions(Panel host, JsonObject result, string[] ids, Action<string> reveal)
    {
        if (!DynamicEnabled || !WsEffective.Flag("guided_actions")
            || WsEffective.Text("recommendation_frequency") == "off"
            || !PresentationMatches(result, ids)) return;
        var draft = DraftFor(result);
        int cadence = WsEffective.Text("recommendation_frequency") switch { "occasional" => 4, "normal" => 2, _ => 1 };
        if ((draft.RecommendationIndex ??= suggestionCounter++) % cadence != 0) return;
        var seen = new HashSet<string>();
        foreach (var step in result["presentation"]?["next_steps"].Entries() ?? [])
        {
            string key = step.Text("id"), target = step.Text("component");
            if (!GuidedActions.TryGetValue(key, out var action) || target != action.Panel
                || !ids.Contains(target) || !seen.Add(key)) continue;
            WsButton(host, action.Label, () =>
            {
                if (!ReferenceEquals(result, wsLast)) throw new UserInputException("Choose the current result first.");
                reveal(target);
                return Task.CompletedTask;
            });
        }
    }

    private HashSet<string> InitialExpanded(JsonObject result, string[] ids, string primary)
    {
        if (!Contextual || !WsEffective.Flag("adaptive_result_focus") || !ids.Contains(primary))
            return ids.ToHashSet();
        if (PresentationMatches(result, ids) && result["presentation"]?["focus"] is JsonObject focus)
        {
            var expanded = focus["expanded"].Entries().Select(x => x.TextValue()).ToArray();
            var deferred = focus["deferred"].Entries().Select(x => x.TextValue()).ToArray();
            var all = expanded.Concat(deferred).ToArray();
            if (all.Length == ids.Length && all.Distinct().Count() == ids.Length
                && !all.Except(ids).Any() && expanded.Contains(primary))
                return expanded.ToHashSet();
        }
        // Older engines and changed live preferences retain a local fallback.
        return ids.Where(id => id == primary || id is "cards" or "followup").ToHashSet();
    }
}
