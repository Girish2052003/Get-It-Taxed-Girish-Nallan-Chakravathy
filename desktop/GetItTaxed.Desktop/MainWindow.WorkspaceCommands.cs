using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task ShowCapabilitiesAsync()
    {
        var client = engine;
        string mode = WorkspaceMode;
        var reply = await RequestAsync("workspace.capabilities", new() { ["mode"] = mode });
        if (closing || !ReferenceEquals(client, engine) || mode != WorkspaceMode) return;
        ClearWorkspaceResults();
        var panel = WsCard(wsResults);
        WsLabel(panel, "Available tools   ·   " + mode, 20);
        WsLabel(panel, "Search by format, function, operation or model. The selected data still needs to pass each tool’s checks.");
        WsTable(panel, "Registered operations", reply["operations"], "name", "status", ["family", "detail"]);
        ApplyWorkspaceAppearance();
        wsStatus.Text = "Showing available tools for the selected mode.";
    }

    // Only local, explicitly named changes are eligible. A classifier or a
    // provider response can never grant permission or change a preference.
    private async Task<bool> TryWorkspacePreferenceAsync(string text)
    {
        string request = text.Trim().ToLowerInvariant().TrimEnd('.', '!', '?');
        if (request is "restore my original performance settings" or "reset performance settings")
        {
            await ResetWorkspaceAsync(new() { ["category"] = "Performance" }, "Remove performance overrides for this scope?");
            return true;
        }
        var mode = Regex.Match(request, @"^(?:remember that i prefer|use|set default mode to) (?:full )?(deterministic|partial agentic|hybrid|agentic)(?: mode)?(?: for routine audits)?$");
        var theme = Regex.Match(request, @"^(?:set theme to|use|switch to) (dark|light|system)(?: theme)?$");
        if (!mode.Success && !theme.Success)
        {
            if (!Regex.IsMatch(request, @"^(?:make (?:my |the )?(?:interface|theme)|set (?:my |the )?(?:appearance|accent|density|theme|text)|use (?:a |an )?\w+ accent)\b"))
                return false;
            await ReviewWorkspaceAsync("workspace.save", new() { ["instruction"] = text }, "Review the proposed preference changes");
            return true;
        }
        string key = mode.Success ? "default_mode" : "theme";
        string value = mode.Success ? mode.Groups[1].Value : theme.Groups[1].Value;
        if (value == "partial agentic") value = "hybrid";
        if (await WsConfirm($"Save {value} as the {JsonFields.Label(key)}? " +
            (mode.Success ? "This applies to future sessions. " : "") + (wsDirty ? "Discard other unsaved profile edits?" : "")))
            await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject { [key] = value } });
        return true;
    }
}
