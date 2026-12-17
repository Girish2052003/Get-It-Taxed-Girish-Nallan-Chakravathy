using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Use real displayed WPF controls, with a recorded transport and shell. A
    // release probe must never modify the signed-in user's plugins or clipboard.
    private async Task ExerciseAssistantPairingAsync()
    {
        if (!installationProbe) throw new InvalidOperationException("This probe requires an isolated installation test.");
        const string home = @"C:\Users\Synthetic & Test";
        const string file = home + @"\.agents\plugins\marketplace.json";
        const string link = "codex://plugins/get-it-taxed?marketplacePath=C%3A%5CUsers%5CSynthetic%20%26%20Test%5C.agents%5Cplugins%5Cmarketplace.json";
        JsonObject Prepared() => new()
        {
            ["connected"] = true, ["full_control"] = true, ["share_results"] = true,
            ["state"] = "prepared", ["marketplace"] = true, ["marketplace_path"] = file, ["install_url"] = link
        };
        var proposed = Prepared();
        BindingRequire(AssistantInstallLink(proposed, home) == link, "The setup link lost its escaped user path.");
        foreach (var invalid in new[] { link + "&other=1", link.Replace("codex:", "https:"), link.Replace("get-it-taxed", "other") })
        {
            proposed["install_url"] = invalid;
            BindingRequire(AssistantInstallLink(proposed, home) is null, "Accepted an unrelated plugin link.");
        }
        BindingRequire(AssistantInstallLink(Prepared(), @"C:\Users\Other") is null,
            "The installer accepted another Windows account's marketplace.");

        var state = new JsonObject { ["connected"] = true, ["state"] = "legacy", ["package"] = "legacy.zip" };
        int opened = 0, exported = 0, stopped = 0;
        TaskCompletionSource<JsonObject>? delayed = null;
        Task<JsonObject> Send(string method, JsonObject parameters)
        {
            switch (method)
            {
                case "assistant.status":
                case "assistant.export":
                    BindingRequire(parameters.Count == 0, "A read or ZIP export changed authorization.");
                    break;
                case "assistant.pair":
                    BindingRequire(parameters.Flag("confirmed") && parameters.Flag("full_control") &&
                        parameters.Flag("share_results") && parameters.Text("template_path") == "" &&
                        parameters.Text("source_path") == "" && parameters.Text("output_dir") == "",
                        "One-click authorization requested the wrong access.");
                    if (delayed is not null) return delayed.Task;
                    state = Prepared();
                    break;
                case "assistant.repair":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Repair requested new permissions.");
                    state = Prepared();
                    break;
                case "assistant.disconnect":
                case "assistant.stop":
                    BindingRequire(parameters.Count == 1 && parameters.Flag("confirmed"), "Unconfirmed disconnection.");
                    if (method == "assistant.stop") stopped++;
                    state = new() { ["connected"] = false, ["state"] = "disconnected" };
                    break;
                default: throw new InvalidOperationException("Unexpected connection method.");
            }
            return Task.FromResult(state.DeepClone().AsObject());
        }
        var dialog = new AssistantDialog(this, null, false, Send,
            status => { if (AssistantInstallLink(status, home) == link) opened++; return ""; },
            path => { if (path == "legacy.zip") exported++; return ""; });
        var loaded = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        dialog.Loaded += (_, _) => loaded.TrySetResult();
        Task Click(Button button)
        {
            BindingRequire(button.IsEnabled && button.IsVisible, "Unavailable connection action " + button.Content);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            return dialog.Pending;
        }
        try
        {
            dialog.Show();
            await loaded.Task.WaitAsync(TimeSpan.FromSeconds(15));
            await dialog.Pending;
            await Click(dialog.Export);
            BindingRequire(exported == 1 && opened == 0 && !dialog.Setup.IsVisible && state.Text("state") == "legacy",
                "Exporting a legacy plugin expanded its access.");
            await Click(dialog.Revoke);
            BindingRequire(!state.Flag("connected"), "The disconnect button did not revoke access.");
            await Click(dialog.Connect);
            BindingRequire(opened == 1 && dialog.StatusText == "Ready for the first plugin call",
                "Preparing local files was mistaken for a verified plugin call.");
            state["state"] = "repair";
            state["marketplace"] = false;
            await Click(dialog.Refresh);
            BindingRequire(dialog.Export.IsVisible && !dialog.Setup.IsVisible && !dialog.Connect.IsVisible,
                "Broken marketplace recovery lost the ZIP fallback or offered an unsafe link.");
            await Click(dialog.Repair);
            await Click(dialog.Setup);
            state["state"] = "active";
            await Click(dialog.Refresh);
            BindingRequire(dialog.StatusText != "Recent plugin call verified", "An empty timestamp implied client activity.");
            state["last_seen_utc"] = DateTimeOffset.UtcNow.AddSeconds(-1).ToString("O");
            await Click(dialog.Refresh);
            BindingRequire(opened == 2 && dialog.StatusText == "Recent plugin call verified",
                "A successful plugin call did not update the displayed status.");
            await Click(dialog.Stop);
            delayed = new(TaskCreationOptions.RunContinuationsAsynchronously);
            var pending = Click(dialog.Connect);
            await Click(dialog.Stop);
            delayed.SetResult(Prepared());
            await pending;
            BindingRequire(stopped == 2 && opened == 2 && dialog.StatusText == "No access granted",
                "A delayed pairing response reopened the plugin after emergency stop.");
        }
        finally { dialog.Close(); }
    }
}
