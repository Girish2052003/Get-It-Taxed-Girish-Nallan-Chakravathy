using System.IO;
using System.Security;
using System.Windows;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private BackgroundOptions? preferences;
    private TrayIcon? tray;
    private bool exitFromTray;

    private BackgroundOptions BackgroundChoices => preferences ??= installationProbe ? default(BackgroundOptions) : BackgroundOptions.Read();
    internal bool KeepRunningInTray => BackgroundChoices.KeepRunning;
    internal bool StartWithWindows => BackgroundChoices.StartWithWindows;
    // This is a visible suggestion on the initial Connect action, never an
    // implicit preference change when an existing installation is upgraded.
    internal bool SuggestTrayOnFirstConnection => KeepRunningInTray || installationProbe || !BackgroundOptions.HasChoice();

    internal bool InitializeBackground(bool logon)
    {
        if (installationProbe) return false;
        Closed += (_, _) => RemoveTray();
        if (!KeepRunningInTray && !StartWithWindows) return false;
        bool available = EnsureTray();
        if (!logon || !StartWithWindows) return false;
        StartHidden(this, available);
        return true;
    }

    private static void StartHidden(Window window, bool trayAvailable = true)
    {
        // Give the embedded account view a presentation source and Loaded
        // event without stealing focus. Keep the same HWND as the tray icon.
        // The normal Loaded handler starts the engine and checks updates.
        window.ShowActivated = false;
        // A minimized WPF window may not finish initial layout until the
        // first restore. Run one invisible, nonactivating layout instead.
        double opacity = window.Opacity;
        window.Opacity = 0;
        window.Loaded += HideAfterSignIn;
        window.Show();
        void HideAfterSignIn(object sender, RoutedEventArgs args)
        {
            window.Loaded -= HideAfterSignIn;
            ParkWindow(window, trayAvailable);
            window.Opacity = opacity;
            window.ShowInTaskbar = true;
            window.ShowActivated = true;
        }
    }

    private bool EnsureTray()
    {
        if (tray?.Recheck() == true) return true;
        RemoveTray();
        tray = new TrayIcon(this, TrayCommand, () =>
        {
            if (closing || tray is not { Visible: false }) return;
            RestoreDesktop();
            ShowNotice("The notification area is unavailable. Keep Get It Taxed open or minimized.", error: true, applicationWide: true);
        });
        if (tray.Visible) return true;
        RemoveTray();
        return false;
    }

    private void RemoveTray()
    {
        tray?.Dispose();
        tray = null;
    }

    internal void SetBackgroundOptions(bool keepRunning, bool startWithWindows)
    {
        if (installationProbe || closing)
            throw new UserInputException("Windows startup cannot be changed during an installation check or shutdown.");
        var selected = new BackgroundOptions(keepRunning, startWithWindows);
        if ((keepRunning || startWithWindows) && !EnsureTray())
            ShowNotice("Windows cannot display a tray icon. Closing will minimize to the taskbar. Use Exit app in Connections to quit.", applicationWide: true);
        try { selected.Save(); preferences = selected; }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            preferences = BackgroundOptions.Read();
            throw new UserInputException("Windows could not save these choices. Check Startup apps and the installed Get It Taxed launcher.");
        }
        finally
        {
            if (BackgroundChoices == default) RemoveTray();
        }
    }

    internal static void ParkWindow(Window window, bool trayAvailable)
    {
        if (trayAvailable) window.Hide();
        else
        {
            window.ShowInTaskbar = true;
            window.WindowState = WindowState.Minimized;
        }
    }

    private void ExitBackgroundApp()
    {
        if (closing || applyingMandatoryUpdate || maintenanceBusy || flushingProviderEdits) return;
        exitFromTray = true;
        try { Close(); }
        finally { exitFromTray = false; }
    }

    private void RestoreDesktop()
    {
        if (closing) return;
        if (!IsVisible) Show();
        if (WindowState == WindowState.Minimized) SystemCommands.RestoreWindow(this);
        Activate();
    }

    private async void TrayCommand(TrayIcon.Command command)
    {
        if (closing || tray is null) return;
        if (command == TrayIcon.Command.Exit)
        {
            if (applyingMandatoryUpdate || maintenanceBusy || flushingProviderEdits)
            {
                RestoreDesktop();
                return;
            }
            ExitBackgroundApp();
            return;
        }
        // Stop the connection before activation or navigation can trigger
        // another automatic status check or wait for a pending sign-in.
        var pause = command == TrayIcon.Command.Pause ? ExecuteUiAsync(PauseChatAsync) : Task.CompletedTask;
        RestoreDesktop();
        if (command != TrayIcon.Command.Open) await ExecuteUiAsync(OpenConnectionsAsync);
        await pause;
    }

    private enum CloseAction { Exit, Hide, Wait, Confirm }

    private static CloseAction ClosingChoice(bool keepRunning, bool exit, bool updating, bool busy) =>
        updating ? CloseAction.Wait : keepRunning && !exit ? CloseAction.Hide :
        busy ? CloseAction.Confirm : CloseAction.Exit;

    private bool AllowDesktopExit()
    {
        var choice = ClosingChoice(KeepRunningInTray, exitFromTray, applyingMandatoryUpdate || maintenanceBusy,
            AuditOwnsWorkspace || wsRunning || savingWorkspace || savingSettings ||
            (ready && !connecting && !CanRunIdleOperation) || (exitFromTray && ready && HasUpdateDrafts));
        switch (choice)
        {
            case CloseAction.Wait:
                if (!applyingMandatoryUpdate)
                    ShowNotice("Wait for maintenance to finish before exiting Get It Taxed.", applicationWide: true);
                return false;
            case CloseAction.Hide:
                // Defer until WPF has cancelled Closing. Never hide without
                // a usable way to restore or exit, even if Explorer failed.
                Dispatcher.InvokeAsync(() =>
                {
                    if (!closing && KeepRunningInTray) ParkWindow(this, EnsureTray());
                });
                return false;
            case CloseAction.Confirm:
                return MessageBox.Show(this, "Work or unsaved changes may be lost. Exit Get It Taxed anyway?",
                    "Exit Get It Taxed", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) == MessageBoxResult.Yes;
            default:
                return true;
        }
    }

    private static void VerifyBackgroundExitGuards()
    {
        if (ClosingChoice(false, false, false, false) != CloseAction.Exit ||
            ClosingChoice(true, false, false, true) != CloseAction.Hide ||
            ClosingChoice(true, true, false, false) != CloseAction.Exit ||
            ClosingChoice(true, true, false, true) != CloseAction.Confirm ||
            ClosingChoice(false, false, false, true) != CloseAction.Confirm ||
            ClosingChoice(true, true, true, false) != CloseAction.Wait)
            throw new InvalidOperationException("The update, audit or tray close policy failed.");
    }

    private static async Task VerifyHiddenStartupAsync()
    {
        var probe = new Window { Width = 260, Height = 140 };
        try
        {
            StartHidden(probe);
            for (int i = 0; i < 200 && probe.IsVisible; i++) await Task.Delay(25);
            if (probe.IsVisible || !probe.ShowInTaskbar || !probe.ShowActivated || probe.Opacity != 1 || probe.WindowState != WindowState.Normal)
                throw new InvalidOperationException("The startup window was not hidden after initialization.");
            probe.ShowActivated = false;
            probe.Show();
            await System.Windows.Threading.Dispatcher.Yield(System.Windows.Threading.DispatcherPriority.ApplicationIdle);
            if (!probe.IsVisible) throw new InvalidOperationException("Restoring a sign-in window hid it again.");
            ParkWindow(probe, false);
            if (!probe.ShowInTaskbar || !probe.IsVisible || probe.WindowState != WindowState.Minimized)
                throw new InvalidOperationException("A missing notification icon left the app inaccessible.");
            probe.WindowState = WindowState.Normal;
            if (!probe.IsVisible || probe.WindowState != WindowState.Normal)
                throw new InvalidOperationException("Could not restore the background window from the taskbar.");
        }
        finally { probe.Close(); }
    }
}
