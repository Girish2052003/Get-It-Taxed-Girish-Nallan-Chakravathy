#if WINDOWS
using System.Windows.Input;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Layout;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
#if !WINDOWS
    private readonly Button AppRefreshButton = new()
    {
        Content = "Refresh", Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center
    };
#endif
    private bool refreshingApp;
    private Task<bool> appRefreshTask = Task.FromResult(false);
    private long appRefreshRevision;

    // Both entry points join the same read. Leave the current page and controls
    // mounted so the operation cannot restart work or discard text in an editor.
    private Task<bool> RequestAppRefreshAsync()
    {
        if (refreshingApp) return appRefreshTask;
        return appRefreshTask = RefreshAppAsync();
    }

    private async Task<bool> RefreshAppAsync()
    {
        if (closing) return false;
        if (!ready || engine is null || connecting)
        {
            ShowNotice(connecting ? "The app is starting. Try Refresh in a moment."
                : "Open the menu and choose Reconnect, then try Refresh.", true);
            return false;
        }
        if (savingSettings || savingWorkspace || settingsWriteGate.CurrentCount == 0)
        {
            ShowNotice("Your settings are being saved. Try Refresh when saving finishes.");
            return false;
        }

        long revision = ++appRefreshRevision;
        var client = engine;
        refreshingApp = true;
        AppRefreshButton.IsEnabled = false;
        AppRefreshButton.Content = "Refreshing…";
        bool success = false;
        try
        {
            // Let any timer read already using these controls finish. New ticks
            // are paused until the finally block below, including on failure.
#if WINDOWS
            bool Polling() => pollingWorkspace;
#else
            bool Polling() => polling;
#endif
            for (int attempt = 0; Polling() && attempt < 100 && !closing; attempt++) await Task.Delay(50);
            if (closing || !ReferenceEquals(client, engine)) return false;
            if (Polling()) throw new UserInputException("The app is still checking for changes. Try Refresh again shortly.");

            var problems = new List<string>();
            async Task ReadAsync(Func<Task> refresh, string area)
            {
                if (closing || !ready || !ReferenceEquals(client, engine)) return;
                try { await refresh(); }
                catch (UserInputException ex) { problems.Add(ex.Message); }
                catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
                {
                    problems.Add($"Could not refresh {area}. Try again.");
                }
            }
            await ReadAsync(RefreshDesktopStateAsync, "app information");
#if WINDOWS
            if (!installationProbe) await ReadAsync(connections.CheckAsync, "connections");
#endif
            await ReadAsync(RefreshWorkspaceStateAsync, "the workspace");
            if (closing || !ready || !ReferenceEquals(client, engine)) return false;
            if (problems.Count != 0) throw new UserInputException(string.Join(" ", problems));
            ApplyAdaptiveVisuals();
            UpdateResponsiveLayout();
            success = true;
            return true;
        }
        catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
        {
            if (!closing) ShowNotice(ex is UserInputException ? ex.Message : "Could not finish refreshing. Try again.", true);
            return false;
        }
        finally
        {
            refreshingApp = false;
            AppRefreshButton.IsEnabled = !closing;
            AppRefreshButton.Content = success ? "Refreshed" : "Refresh";
            if (success) _ = RestoreRefreshLabelAsync(revision);
        }
    }

    private async Task RestoreRefreshLabelAsync(long revision)
    {
        await Task.Delay(1800);
        if (!closing && appRefreshRevision == revision) AppRefreshButton.Content = "Refresh";
    }
}
