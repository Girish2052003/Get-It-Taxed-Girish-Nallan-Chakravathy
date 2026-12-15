using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // A quick choice only authorizes the displayed limit. Do not copy drafts
    // for credentials, sharing, routing or other controls into this write.
    private async Task SaveLimitChoiceAsync(string key, int value, string label)
    {
        var field = key switch
        {
            "run_timeout_seconds" => RunTimeout,
            "max_tokens_per_run" => MaxRunTokens,
            "planning_page_bytes" => PlanningPageBytes,
            _ => throw new ArgumentOutOfRangeException(nameof(key))
        };
        RequireIdleOperation();
        if (refreshingApp) throw new UserInputException("Wait for the refresh to finish and choose again.");
        RunChoiceStatus.Text = "Saving your choice…";
        try
        {
            await WithSettingsWriteAsync(async () =>
            {
                var latest = (await RequestAsync("settings.get"))["settings"]!.DeepClone().AsObject();
                if (!JsonNode.DeepEquals(latest[key], settings[key]))
                    throw new UserInputException("This limit has changed. Refresh Settings and choose again.");
                latest[key] = value;
                await SaveIndependentSettingsAsync(latest);
                field.Text = settings.NumberText(key);
                RunChoiceStatus.Text = $"Saved for future audits  ·  {label}. Use Save settings for exact values.";
            }, queueDiscovery: false);
        }
        catch
        {
            RunChoiceStatus.Text = "Could not confirm the change. Check the limit before starting an audit.";
            throw;
        }
    }
}
