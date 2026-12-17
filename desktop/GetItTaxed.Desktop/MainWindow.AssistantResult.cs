using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Expander assistantResult = new()
    {
        Header = "Latest assistant calculation",
        Visibility = Visibility.Collapsed,
        HorizontalContentAlignment = HorizontalAlignment.Stretch
    };

    private long assistantResultRevision;

    private void ClearAssistantResult()
    {
        assistantResultRevision++;
        assistantResult.IsExpanded = false;
        assistantResult.Content = null;
        assistantResult.Visibility = Visibility.Collapsed;
    }

    // Display the engine's bounded, read-only projection separately. The user's
    // current draft cannot be used to rerun or export a different calculation.
    private void ShowAssistantResult(JsonObject result)
    {
        var content = new StackPanel();
        var card = WsCard(content);
        WsLabel(card, $"Assistant result   ·   {DateTime.Now:g}", 17);
        WsLabel(card, "Preview only. Check the original request and full results in the connected client.");
        if (result.Flag("truncated")) WsLabel(card, "Some details were omitted from this preview.");
        void Summary(JsonNode? value)
        {
            if (value is not JsonObject record) return;
            string message = record.Text("message", record.Text("summary"));
            if (message.Length > 0) WsLabel(card, message);
            foreach (var warning in record["warnings"].Entries()) WsLabel(card, WsValue(warning));
        }
        Summary(result);
        var analytics = result["analytics"] as JsonObject;
        bool verified = analytics is null || (analytics.Flag("verified") && analytics["verification"].Flag("passed"));
        if (analytics is not null)
        {
            WsLabel(card, verified ? "Analysis" : "Analysis   ·   independent verification incomplete", 16);
            Summary(analytics);
            if (verified && analytics["total"] is JsonValue total)
                WsLabel(card, "Total   " + WsValue(total), 16);
            WsDetail(card, "Calculation checks", analytics["verification"]);
            if (verified) WsDetail(card, "Analysis preview", analytics["rows"]);
        }
        if (result["forecast"] is JsonObject forecast)
        {
            WsLabel(card, "Forecast   ·   estimates only", 16);
            Summary(forecast);
            if (verified && forecast.Text("status") == "ok")
                WsDetail(card, "Projected values and intervals", forecast["predictions"]);
        }
        if (result.Text("export_path") is { Length: > 0 } saved)
            WsLabel(card, "Saved workbook   " + saved).FlowDirection = FlowDirection.LeftToRight;
        var dismiss = new Button { Content = "Dismiss preview" };
        dismiss.Click += (_, _) => ClearAssistantResult();
        WsRow(card).Children.Add(dismiss);
        assistantResult.Content = content;
        assistantResult.Visibility = Visibility.Visible;
        ApplyVisualTree(assistantResult);
    }
}
