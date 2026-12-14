using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
#else
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task ExerciseAppRefreshAsync()
    {
        if (!IntelligenceProbe || !ready || !wsLast["analytics"].Flag("verified"))
            throw new InvalidOperationException("Refresh testing requires a verified synthetic workspace result.");
        string source = WsText(wsSource), page = GuidePage;
        var result = wsLast;
        var firstCard = wsResults.Children[0];
        var priorPrompt = wsPrompt.Text;
        const string question = "Which periods were included?";
        wsPrompt.Text = question;
        var before = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = WorkspaceMode }));
        var prior = before["saved"]?["horizon"]?.DeepClone();
        try
        {
            // Simulate a change in a second window. The button must pick it up
            // without rerunning the analysis or submitting the draft question.
            int horizon = before["effective"].Number("horizon") == 7 ? 8 : 7;
            var saved = await RequestAsync("workspace.save", ScopedProfile(new() {
                ["mode"] = WorkspaceMode, ["values"] = new JsonObject { ["horizon"] = horizon }
            }));
            long revision = appRefreshRevision;
            AppRefreshButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            var click = appRefreshTask;
            LearningRequire(refreshingApp && !AppRefreshButton.IsEnabled && HandleShellKey(Key.R) &&
                ReferenceEquals(click, appRefreshTask), "An overlapping refresh started a second read.");
            bool success = await click;
#if WINDOWS
            string? noticeText = NoticeText.Text;
#else
            string? noticeText = notice.Text;
#endif
            LearningRequire(success && AppRefreshButton.IsEnabled && appRefreshRevision == revision + 1,
                "The full refresh button failed. " + noticeText);
            var editor = (TextBox)wsEditors["horizon"];
            LearningRequire(WsText(editor) == horizon.ToString() && WsText(wsHorizon) == horizon.ToString(),
                $"The saved forecast setting did not refresh. Editor {editor.Text}, horizon {wsHorizon.Text}, dirty {wsDirty}.");
            editor.Text = "15";
#if WINDOWS
            bool handled = HandleShellKey(Key.R);
#else
            var shortcut = new KeyEventArgs { RoutedEvent = KeyDownEvent, Key = Key.R, KeyModifiers = KeyModifiers.Control };
            wsPrompt.RaiseEvent(shortcut);
            bool handled = shortcut.Handled;
#endif
            LearningRequire(handled && await appRefreshTask && appRefreshRevision == revision + 2,
                "Ctrl+R did not reload the app.");
            var current = await RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = WorkspaceMode }));
            LearningRequire(ReferenceEquals(editor, wsEditors["horizon"]) && WsText(editor) == "15" &&
                current.Number("revision", -1) == saved.Number("revision", -2) && current["effective"].Number("horizon") == horizon &&
                GuidePage == page && wsPrompt.Text == question && source.Length > 0 && WsText(wsSource) == source &&
                ReferenceEquals(wsLast, result) && ReferenceEquals(wsResults.Children[0], firstCard),
                "Refresh changed a draft, saved a setting, replaced the selected file or regenerated a result.");
        }
        finally
        {
            wsPrompt.Text = priorPrompt;
            if (prior is null) await WriteWorkspaceAsync("workspace.reset", new() { ["key"] = "horizon" });
            else await WriteWorkspaceAsync("workspace.save", new() { ["values"] = new JsonObject { ["horizon"] = prior } });
        }
    }
}
