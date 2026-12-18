using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

// Explorer uses this ID on the installed shortcuts and on the WPF window.
// Its normal taskbar button handles active/minimized/inactive clicks itself.
// An older pin can still start a second launcher. Send one signal to the
// existing desktop in that case, without opening another engine or receiving
// arguments, paths or instructions from a second process.
internal sealed class TaskbarShortcut : IDisposable
{
    private const string Identity = "GetItTaxed.Desktop";
    private const int Minimize = 6, Restore = 9; // SW_MINIMIZE, SW_RESTORE
    private static readonly NamedWaitHandleOptions Scope = new() { CurrentUserOnly = true, CurrentSessionOnly = true };
    private static string EventName(string profile) => $"{Identity}.Shortcut.{profile}";
    private readonly EventWaitHandle signal;
    private readonly RegisteredWaitHandle listener;

    [DllImport("shell32.dll", ExactSpelling = true, CharSet = CharSet.Unicode)]
    private static extern int SetCurrentProcessExplicitAppUserModelID(string appId);
    [DllImport("shell32.dll", ExactSpelling = true)]
    private static extern int GetCurrentProcessExplicitAppUserModelID([MarshalAs(UnmanagedType.LPWStr)] out string appId);
    [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr window, int command);
    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll")] private static extern IntPtr GetLastActivePopup(IntPtr window);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);

    internal static void SetIdentity()
    {
        // Keep native window controls available even if a restricted shell
        // does not allow an explicit grouping ID.
        _ = SetCurrentProcessExplicitAppUserModelID(Identity);
    }

    private TaskbarShortcut(string profile, Application app, Window? isolatedWindow)
    {
        signal = new EventWaitHandle(false, EventResetMode.AutoReset, EventName(profile), Scope);
        listener = ThreadPool.RegisterWaitForSingleObject(signal, (_, _) =>
        {
            // Normal startup registers before MainWindow is assigned. Resolve it
            // on the dispatcher, but keep a separate probe tied to its own HWND.
            if (!app.Dispatcher.HasShutdownStarted)
                app.Dispatcher.InvokeAsync(() => OnShortcut(isolatedWindow ?? app.MainWindow), DispatcherPriority.Normal);
        }, null, Timeout.Infinite, executeOnlyOnce: false);
    }

    internal static TaskbarShortcut? Listen(string profile, Application app, Window? isolatedWindow = null)
    {
        try { return new TaskbarShortcut(profile, app, isolatedWindow); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or WaitHandleCannotBeOpenedException)
        { return null; }
    }

    internal static bool TrySignal(string profile)
    {
        try
        {
            if (!EventWaitHandle.TryOpenExisting(EventName(profile), Scope, out var existing)) return false;
            using (existing) return existing.Set();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or WaitHandleCannotBeOpenedException)
        { return false; }
    }

    public void Dispose()
    {
        listener.Unregister(null);
        signal.Dispose();
    }

    private static void OnShortcut(Window? window)
    {
        if (window is null) return;
        var main = new WindowInteropHelper(window).Handle;
        if (main == IntPtr.Zero) return;
        if (!window.IsVisible)
        {
            // A second launcher or pin must also restore a window parked
            // in the notification area. Do not immediately minimize it.
            window.Show();
            if (IsIconic(main)) ShowWindow(main, Restore);
            SetForegroundWindow(main);
            return;
        }
        // A modal dialog disables the owner. Never enable it or dismiss a
        // pending decision. Minimizing the owner hides its owned windows too.
        var target = IsWindowEnabled(main) ? main : GetLastActivePopup(main);
        if (IsIconic(main)) ShowWindow(main, Restore);
        else if (IsIconic(target)) ShowWindow(target, Restore);
        else if (target != IntPtr.Zero && target == GetForegroundWindow())
        {
            ShowWindow(main, Minimize);
            return;
        }
        if (target != IntPtr.Zero && IsWindowEnabled(target)) SetForegroundWindow(target);
    }

    // The installed check uses the main window. The layout check creates a
    // second window while the screenshot host remains open on the same thread.
    internal static async Task VerifyWindowAsync(Window window)
    {
        var handle = new WindowInteropHelper(window).Handle;
        if (handle == IntPtr.Zero || !window.ShowInTaskbar || window.ResizeMode == ResizeMode.NoResize ||
            GetCurrentProcessExplicitAppUserModelID(out var id) != 0 || id != Identity)
            throw new InvalidOperationException("The desktop lacks its taskbar identity or minimize control.");

        string profile = Guid.NewGuid().ToString("N");
        var app = Application.Current;
        var host = app.MainWindow;
        var originalHost = (host.WindowState, host.IsVisible);
        using var probe = Listen(profile, app, ReferenceEquals(host, window) ? null : window)
            ?? throw new InvalidOperationException("Could not register the isolated window signal.");
        var state = window.WindowState;
        SystemCommands.MinimizeWindow(window);
        for (int i = 0; i < 100 && !IsIconic(handle); i++) await Task.Delay(25);
        if (!IsIconic(handle) || window.WindowState != WindowState.Minimized || !TrySignal(profile))
            throw new InvalidOperationException("The taskbar minimize or shortcut signal failed.");
        for (int i = 0; i < 100 && IsIconic(handle); i++) await Task.Delay(25);
        if (IsIconic(handle) || window.WindowState != state || !window.IsVisible)
            throw new InvalidOperationException("The shortcut did not restore the existing desktop.");
        window.Hide();
        if (window.IsVisible || !TrySignal(profile))
            throw new InvalidOperationException("Could not signal the hidden test desktop.");
        for (int i = 0; i < 100 && !window.IsVisible; i++) await Task.Delay(25);
        if (!window.IsVisible || !window.ShowInTaskbar || IsIconic(handle) || window.WindowState != state)
            throw new InvalidOperationException("A fresh shortcut did not restore the hidden desktop.");
        if (!ReferenceEquals(host, app.MainWindow) || (host.WindowState, host.IsVisible) != originalHost)
            throw new InvalidOperationException("The isolated shortcut changed the host desktop.");
    }
}
