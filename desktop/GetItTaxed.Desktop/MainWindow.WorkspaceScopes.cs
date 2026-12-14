using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // An invocation token binds a choice to one live execution, including after a resume.
    private void BuildScopedCancellation(Panel host, Func<string> selectedRunId, bool history = false)
    {
        BuildAuditReview(host, selectedRunId, history);
        var panel = new StackPanel();
        host.Children.Add(new Expander { Header = "Stop one task or branch", Content = panel });
        WsLabel(panel, "Refresh while the audit is running. Completed work is retained. Other branches can continue, but dependent values may remain unresolved.");
        var actions = WsRow(panel);
        var status = WsLabel(panel, "");
        var choices = new StackPanel(); panel.Children.Add(choices);
        long revision = 0;
        WsButton(actions, "Refresh running branches", async () =>
        {
            long snapshot = ++revision;
            choices.Children.Clear(); status.Text = "";
            string run = selectedRunId();
            if (run.Length == 0) throw new UserInputException("Choose a running audit first.");
            var client = engine;
            bool Current() => ready && !closing && ReferenceEquals(client, engine) && run == selectedRunId() && revision == snapshot;
            var options = await RequestAsync("audit.scopes", new() { ["run_id"] = run });
            if (!Current()) return;
            string invocation = options.Text("invocation");
            var branches = options["branches"].Entries().Where(b => b.Number("index", -1) >= 0).ToArray();
            var tasks = options["tasks"].Entries().Where(t => t.Text("id").Length > 0).ToArray();
            if (invocation.Length == 0 || branches.Length == 0)
            {
                status.Text = "No running branches available. Refresh during execution.";
                return;
            }
            status.Text = $"Audit {run}   ·   Select a branch and the exact work to stop.";
            var input = WsRow(choices);
            var branchNames = branches.Select(b => $"{b.Number("index") + 1}   ·   {b.Text("company","All companies")}   ·   {b.Text("branch","All branches")}").ToArray();
            var branch = new ComboBox { ItemsSource = branchNames, SelectedIndex = -1 };
            WsField(input, "Branch", branch, 280);
            var names = tasks.Select(t => $"{t.Text("sheet")}!{t.Text("target")}   ·   {t.Text("id")}")
                .Prepend("All outstanding tasks in this branch").ToArray();
            var task = new ComboBox { ItemsSource = names, SelectedIndex = -1 };
            WsField(input, "Work to stop", task, 315);
            WsButton(WsRow(choices), "Request cancellation", async () =>
            {
                int b = branch.SelectedIndex, t = task.SelectedIndex;
                if (!Current()) throw new UserInputException("Refresh the branches for the selected audit.");
                if (b < 0 || t < 0) throw new UserInputException("Select a branch and the exact work to stop.");
                if (!await WsConfirm($"Stop outstanding work for {branchNames[b]}?\n{names[t]}\nCompleted results will be retained. Dependent work may remain unresolved.")) return;
                if (!Current() || b != branch.SelectedIndex || t != task.SelectedIndex)
                    throw new UserInputException("The selected work changed. Refresh and review it again.");
                var request = new JsonObject { ["run_id"] = run, ["invocation"] = invocation, ["index"] = branches[b].Number("index") };
                if (t > 0) request["task_id"] = tasks[t - 1].Text("id");
                var reply = await RequestAsync("audit.cancel_scope", request);
                if (!Current()) return;
                choices.Children.Clear();
                status.Text = reply.Flag("cancellation_requested")
                    ? $"Cancellation requested for {branchNames[b]}   ·   {names[t]}. Check audit progress for the outcome."
                    : "No cancellation was requested. Refresh to see the current execution.";
            });
        });
    }
}
