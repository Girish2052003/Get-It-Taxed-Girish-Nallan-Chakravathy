using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;

namespace GetItTaxed.Desktop;

// Use the existing dispatcher and HWND. No second application, background
// service, separate message loop or visible window is needed at sign-in.
internal sealed class TrayIcon : IDisposable
{
    internal enum Command { Open = 1, Connections, Pause, Exit }
    private const int Callback = 0x8001; // WM_APP + 1
    private const uint Add = 0, Modify = 1, Delete = 2, SetVersion = 4;
    private const int ContextMenu = 0x007B, Select = 0x0400, KeySelect = 0x0401;
    private const int LeftButtonUp = 0x0202, RightButtonUp = 0x0205;
    private readonly uint taskbarCreated = RegisterWindowMessage("TaskbarCreated");
    private readonly HwndSource source;
    private readonly Window owner;
    private readonly Action<Command> clicked;
    private readonly System.Action unavailable;
    private IconData data;
    private bool modern;
    internal bool Visible { get; private set; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct IconData
    {
        public uint Size;
        public nint Window;
        public uint Id, Flags, Message;
        public nint Icon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Tip;
        public uint State, StateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string Info;
        public uint Version;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string Title;
        public uint InfoFlags;
        public Guid Guid;
        public nint Balloon;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] private static extern bool Shell_NotifyIcon(uint command, ref IconData data);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] private static extern uint ExtractIconEx(string path, int index, nint large, out nint small, uint count);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern uint RegisterWindowMessage(string name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern nint LoadIcon(nint instance, nint id);
    [DllImport("user32.dll")] private static extern nint CopyIcon(nint icon);
    [DllImport("user32.dll")] private static extern uint GetMessagePos();
    [DllImport("user32.dll")] private static extern bool DestroyIcon(nint icon);
    [DllImport("user32.dll")] private static extern nint CreatePopupMenu();
    [DllImport("user32.dll")] private static extern bool DestroyMenu(nint menu);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern bool AppendMenu(nint menu, uint flags, nuint id, string? text);
    [DllImport("user32.dll")] private static extern int TrackPopupMenuEx(nint menu, uint flags, int x, int y, nint owner, nint options);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(nint window);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(nint window);
    [DllImport("user32.dll", SetLastError = true)] private static extern bool PostMessage(nint window, uint message, nint wParam, nint lParam);

    internal TrayIcon(Window owner, Action<Command> clicked, System.Action unavailable)
    {
        this.owner = owner;
        this.clicked = clicked;
        this.unavailable = unavailable;
        nint handle = new WindowInteropHelper(owner).EnsureHandle();
        source = HwndSource.FromHwnd(handle);
        data = new IconData
        {
            Size = (uint)Marshal.SizeOf<IconData>(), Window = handle, Id = 1, Message = Callback,
            Flags = 1 | 2 | 4, // message, icon and tooltip
            Tip = "Get It Taxed · Right-click for connections or Exit", Info = "", Title = ""
        };
        if (Environment.ProcessPath is string exe) _ = ExtractIconEx(exe, 0, 0, out data.Icon, 1);
        // Some Windows installations cannot extract a small icon from a
        // native apphost. Copy the shared Windows icon so we still own it.
        if (data.Icon == 0) data.Icon = CopyIcon(LoadIcon(0, 32512)); // IDI_APPLICATION
        source.AddHook(Receive);
        Recheck();
    }

    internal bool Recheck()
    {
        // A taskbar broadcast can also accompany a monitor scale change.
        // Keep the existing registration if Explorer still has it.
        if (Visible && Shell_NotifyIcon(Modify, ref data)) return true;
        Visible = modern = false;
        data.Flags = 1 | 2 | 4;
        data.Version = 0;
        if (data.Icon == 0 || taskbarCreated == 0) return false;
        data.Size = (uint)Marshal.SizeOf<IconData>();
        if (!Shell_NotifyIcon(Add, ref data))
        {
            // A restarted shell may already have the entry. Try an update
            // before a second add with the smaller pre-GUID structure.
            if (!Shell_NotifyIcon(Modify, ref data))
            {
                data.Size = (uint)Marshal.OffsetOf<IconData>(nameof(IconData.Guid));
                if (!Shell_NotifyIcon(Add, ref data)) return false;
            }
        }
        // Set the callback protocol only after registration. A shell that
        // accepts the icon but declines v4 still delivers legacy messages.
        data.Version = 4;
        modern = Shell_NotifyIcon(SetVersion, ref data);
        if (modern)
        {
            data.Flags |= 0x80; // NIF_SHOWTIP for a v4 icon
            Shell_NotifyIcon(Modify, ref data);
        }
        else data.Version = 0;
        return Visible = true;
    }

    private nint Receive(nint hwnd, int message, nint wParam, nint lParam, ref bool handled)
    {
        if (message == taskbarCreated && taskbarCreated != 0)
        {
            // Explorer may be restarted independently of Get It Taxed.
            if (!Recheck()) owner.Dispatcher.InvokeAsync(unavailable);
        }
        else if (message == Callback && (modern ? ((uint)lParam >> 16) : (uint)wParam) == data.Id)
        {
            handled = true;
            int notification = (int)lParam & 0xFFFF;
            if (notification is Select or KeySelect || (!modern && notification == LeftButtonUp))
                owner.Dispatcher.InvokeAsync(() => clicked(Command.Open));
            else if (notification == ContextMenu || (!modern && notification == RightButtonUp))
            {
                uint point = modern ? (uint)wParam : GetMessagePos();
                owner.Dispatcher.InvokeAsync(() => Menu((short)point, (short)(point >> 16)));
            }
        }
        return 0;
    }

    private void Menu(int x, int y)
    {
        if (!Visible) return;
        nint menu = CreatePopupMenu();
        if (menu == 0) { clicked(Command.Open); return; }
        try
        {
            uint disabled = IsWindowEnabled(data.Window) ? 0u : 1u;
            AppendMenu(menu, 0, (nuint)Command.Open, "&Open Get It Taxed");
            AppendMenu(menu, disabled, (nuint)Command.Connections, "&Connections");
            AppendMenu(menu, disabled, (nuint)Command.Pause, "&Pause ChatGPT");
            AppendMenu(menu, 0x800, 0, null);
            AppendMenu(menu, disabled, (nuint)Command.Exit, "E&xit");
            SetForegroundWindow(data.Window);
            int selected = TrackPopupMenuEx(menu, 0x102, x, y, data.Window, 0); // return command, right button
            PostMessage(data.Window, 0, 0, 0);
            if (Visible && Enum.IsDefined(typeof(Command), selected)) clicked((Command)selected);
        }
        finally { DestroyMenu(menu); }
    }

    // On an interactive Windows runner install the real icon and exercise
    // its dispatcher route using a synthetic keyboard selection. A headless
    // runner cannot prove that Explorer accepted an icon.
    internal static async Task<string> VerifyIsolatedAsync(Window window, Action restore)
    {
        var received = new TaskCompletionSource<Command>(TaskCreationOptions.RunContinuationsAsynchronously);
        using var probe = new TrayIcon(window, command =>
        {
            if (command == Command.Open) restore();
            received.TrySetResult(command);
        }, () => received.TrySetException(new InvalidOperationException("The test icon was lost.")));
        try
        {
            // A noninteractive desktop can contain a Shell_TrayWnd stub
            // without a desktop shell. Always verify the real HWND callback
            // and restoration. Only report an icon if Windows accepted it.
            if (probe.data.Icon == 0 || probe.taskbarCreated == 0)
                throw new InvalidOperationException("Windows could not load a notification icon or register TaskbarCreated.");
            for (int i = 0; !probe.Visible && i < 5; i++)
            {
                await Task.Delay(200);
                probe.Recheck();
            }
            // Exercise the same close behavior the user gets. A shell that
            // refuses the icon must retain a visible, restorable taskbar entry.
            MainWindow.ParkWindow(window, probe.Visible);
            if (probe.Visible ? window.IsVisible : !window.IsVisible || !window.ShowInTaskbar || window.WindowState != WindowState.Minimized)
                throw new InvalidOperationException("Background mode lost its taskbar or tray recovery path.");
            if (!PostMessage(probe.data.Window, Callback, probe.modern ? 0 : 1,
                    probe.modern ? (1 << 16) | KeySelect : KeySelect))
                throw new InvalidOperationException($"Windows rejected the keyboard selection message ({Marshal.GetLastWin32Error()}).");
            if (await received.Task.WaitAsync(TimeSpan.FromSeconds(5)) != Command.Open)
                throw new InvalidOperationException("The notification keyboard action did not select Open.");
            // SystemCommands.RestoreWindow posts a Windows system command.
            // Wait for that message to run before observing the window state.
            for (int i = 0; i < 80 && window.WindowState == WindowState.Minimized; i++) await Task.Delay(25);
            if (!window.IsVisible || !window.ShowInTaskbar || window.WindowState == WindowState.Minimized)
                throw new InvalidOperationException("The notification keyboard action did not restore the main window.");
            return probe.Visible ? "verified" : "taskbar_fallback";
        }
        finally { if (!window.IsVisible) restore(); }
    }

    public void Dispose()
    {
        if (!source.IsDisposed) source.RemoveHook(Receive);
        if (Visible) Shell_NotifyIcon(Delete, ref data);
        Visible = false;
        if (data.Icon != 0) DestroyIcon(data.Icon);
        data.Icon = 0;
    }
}
