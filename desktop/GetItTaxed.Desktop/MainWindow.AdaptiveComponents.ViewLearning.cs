using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static readonly IReadOnlyDictionary<string, string> ViewNames = new Dictionary<string, string>
    {
        ["cards"] = "Key figures", ["chart"] = "Charts", ["comparison"] = "Period comparison",
        ["scenario"] = "What-if analysis", ["table"] = "Observed values", ["projection"] = "Forecast estimates",
        ["evidence"] = "Evidence and exclusions", ["audit"] = "Audit evidence"
    };
    private sealed record ViewOption(string Id, string Label)
    {
        public override string ToString() => Label;
    }

    private void BuildLearnedViewControls(Panel host, JsonObject result, string[] ids, Action<string> reveal)
    {
        if (!WsEffective.Flag("personalize_ui") || !DynamicEnabled || WsEffective.Flag("lock_components")
            || WsEffective.Flag("lock_layout") || WsEffective.Text("preferred_component", "auto") != "auto"
            || WsEffective.Text("recommendation_frequency") == "off"
            || result["ui_learning"] is not JsonObject learning || learning.Text("token").Length != 32) return;
        var choices = learning["choices"].Entries().Select(x => x.TextValue())
            .Where(id => ids.Contains(id) && ViewNames.ContainsKey(id)).Distinct().ToArray();
        if (choices.Length < 2 || choices.Length != learning["choices"].Entries().Count()) return;
        var body = new StackPanel();
        host.Children.Add(new Expander { Header = "Learn my preferred view", Content = body });
        WsLabel(body, "Optional local learning from your chosen view, not financial values. Nothing changes automatically.");
        var pick = new ComboBox { ItemsSource = choices.Select(id => new ViewOption(id, ViewNames[id])).ToArray(), SelectedIndex = -1 };
        WsField(body, "Preferred view for this task", pick, 245);
        string mode = WorkspaceMode, company = wsSelectedCompany, workspace = wsSelectedWorkspace;
        var client = engine;
        bool Current() => ReferenceEquals(result, wsLast) && ReferenceEquals(client, engine)
            && !closing && ready && WorkspaceMode == mode && wsSelectedCompany == company
            && wsSelectedWorkspace == workspace && WsEffective.Flag("personalize_ui")
            && !WsEffective.Flag("lock_components") && !WsEffective.Flag("lock_layout");
        JsonObject Request()
        {
            if (!Current()) throw new UserInputException("Use the current result to teach or review a view.");
            var args = new JsonObject { ["mode"] = mode, ["token"] = learning.Text("token") };
            if (company.Length > 0) args["company"] = company;
            if (workspace.Length > 0) args["workspace_id"] = workspace;
            return args;
        }
        var status = WsLabel(body, "");
        var actions = WsRow(body);
        var recommendation = new StackPanel(); body.Children.Add(recommendation);
        WsButton(actions, "Teach this view", async () =>
        {
            if (pick.SelectedItem is not ViewOption selected) throw new UserInputException("Choose a view first.");
            var args = Request(); args["component"] = selected.Id;
            var reply = await RequestAsync("workspace.ui.feedback", args);
            if (!Current()) return;
            status.Text = reply.Text("status") is "recorded" or "already_recorded"
                ? "Your local choice is recorded. Saved settings are unchanged."
                : "Local learning is unavailable or turned off.";
        });
        WsButton(actions, "Suggest my usual view", async () =>
        {
            var reply = await RequestAsync("workspace.ui.recommend", Request());
            if (!Current()) return;
            recommendation.Children.Clear();
            string selected = reply.Text("component");
            if (!reply.Flag("learned") || !choices.Contains(selected) || reply.Flag("settings_changed"))
            {
                status.Text = "More independent view choices are needed before a learned suggestion is available.";
                return;
            }
            status.Text = "Evaluated local learning suggests " + ViewNames[selected] + ".";
            WsButton(WsRow(recommendation), "Show suggested view", () =>
            {
                if (!Current()) throw new UserInputException("Review the current result first.");
                reveal(selected); return Task.CompletedTask;
            });
            ApplyWorkspaceAppearance();
        });
    }
}
