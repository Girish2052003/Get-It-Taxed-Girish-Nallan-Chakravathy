#if WINDOWS
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Threading;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // All values here are logical units, including the origin of a secondary monitor.
    // Constrain the entire frame on one work area, never on the virtual desktop.
    internal static (double Left, double Top, double Width, double Height) FitWorkArea(
        double left, double top, double width, double height, double workLeft, double workTop,
        double workWidth, double workHeight, bool center)
    {
        static (double Position, double Size) Fit(double position, double size, double origin, double extent, bool center)
        {
            double margin = Math.Min(12, Math.Max(0, (extent - 1) / 2));
            double available = Math.Max(1, Math.Floor(extent - 2 * margin));
            size = double.IsFinite(size) ? Math.Clamp(size, 1, available) : available;
            position = center || !double.IsFinite(position) ? origin + Math.Floor((extent - size) / 2) : position;
            return (Math.Clamp(position, origin + margin, origin + margin + available - size), size);
        }
        var x = Fit(left, width, workLeft, workWidth, center);
        var y = Fit(top, height, workTop, workHeight, center);
        return (x.Position, y.Position, x.Size, y.Size);
    }

    private bool displayReady, fittingWindow, fitQueued;
    private WindowPlacement? normalPlacement;
    private double originalMinWidth, originalMinHeight;
    private readonly DispatcherTimer monitorTimer = new() { Interval = TimeSpan.FromMilliseconds(350) };
#if WINDOWS
    private IntPtr fittedMonitor;
#else
    private PixelRect fittedArea;
#endif

    private void WindowMoved()
    {
        CaptureNormalPosition();
        if (!displayReady || fittingWindow || closing || WindowState != WindowState.Normal) return;
        // Moving to a smaller display with the same scale raises no DPI event.
        // Wait for the drag to settle before checking the title bar.
        monitorTimer.Stop();
        monitorTimer.Start();
    }

    // Native resize borders can extend a few pixels beyond a snapped edge.
    // Test a point inside the title bar in physical pixels, including on a
    // neighbouring display. Never pull back an intentionally spanning window.
    internal static bool CaptionPointVisible(double x, double y, double left, double top, double right, double bottom) =>
        x >= left && x < right && y >= top && y < bottom;

    private void CheckWindowMonitor()
    {
        monitorTimer.Stop();
        if (closing || fittingWindow || WindowState != WindowState.Normal) return;
#if WINDOWS
        var handle = new WindowInteropHelper(this).Handle;
        if (handle == IntPtr.Zero || !GetWindowRect(handle, out var rect)) return;
        if (MonitorFromWindow(handle, 2) != fittedMonitor) { QueueWindowFit(); return; }
        int inset = (int)Math.Ceiling(12 * VisualTreeHelper.GetDpi(this).DpiScaleX);
        int x = rect.Right - inset, y = rect.Top + inset;
        var point = new MonitorRect { Left = x, Top = y, Right = x + 1, Bottom = y + 1 };
        var info = new MonitorWorkArea { Size = Marshal.SizeOf<MonitorWorkArea>() };
        if (GetMonitorInfo(MonitorFromRect(ref point, 2), ref info) &&
            !CaptionPointVisible(x, y, info.Work.Left, info.Work.Top, info.Work.Right, info.Work.Bottom))
            QueueWindowFit();
#else
        if (Screens.ScreenFromTopLevel(this) is not { } display || display.Scaling <= 0) return;
        if (!display.WorkingArea.Equals(fittedArea)) { QueueWindowFit(); return; }
        double width = FrameSize?.Width ?? Bounds.Width;
        var point = new PixelPoint(Position.X + (int)Math.Round((width - 12) * display.Scaling),
            Position.Y + (int)Math.Round(12 * display.Scaling));
        var area = (Screens.ScreenFromPoint(point) ?? display).WorkingArea;
        if (area.Width > 0 && area.Height > 0 &&
            !CaptionPointVisible(point.X, point.Y, area.X, area.Y, area.X + area.Width, area.Y + area.Height))
            QueueWindowFit();
#endif
    }

    private void InitializeWindowBounds()
    {
        originalMinWidth = MinWidth;
        originalMinHeight = MinHeight;
        monitorTimer.Tick += (_, _) => CheckWindowMonitor();
        Closed += (_, _) => monitorTimer.Stop();
#if WINDOWS
        // Avoid the first oversized frame while WPF is still creating its HWND.
        var area = SystemParameters.WorkArea;
        if (area.Width > 0 && area.Height > 0)
        {
            var initial = FitWorkArea(0, 0, Width, Height, 0, 0, area.Width, area.Height, true);
            MinWidth = Math.Min(originalMinWidth, initial.Width);
            MinHeight = Math.Min(originalMinHeight, initial.Height);
            Width = initial.Width;
            Height = initial.Height;
        }
        Loaded += (_, _) => StartWindowBounds();
        DpiChanged += (_, _) => QueueWindowFit();
        StateChanged += (_, _) => QueueWindowFit();
        LocationChanged += (_, _) => WindowMoved();
#else
        Opened += (_, _) =>
        {
            StartWindowBounds();
            var displays = Screens;
            displays.Changed += ScreenLayoutChanged;
            Closed += (_, _) => displays.Changed -= ScreenLayoutChanged;
        };
        ScalingChanged += (_, _) => QueueWindowFit();
        PositionChanged += (_, _) => WindowMoved();
        PropertyChanged += (_, args) =>
        {
            if (args.Property == WindowStateProperty) QueueWindowFit();
        };
#endif
        SizeChanged += (_, _) => WindowMoved();
    }

#if !WINDOWS
    private void ScreenLayoutChanged(object? sender, EventArgs args) => QueueWindowFit();
#endif

    private void StartWindowBounds()
    {
        if (displayReady) return;
        displayReady = true;
        FitWindow(null, center: true);
        RestoreWindowPosition();
    }

    private void CaptureNormalPosition()
    {
        if (!displayReady || fittingWindow || closing || WindowState != WindowState.Normal) return;
#if WINDOWS
        // Preserve the physical origin as well as v1 logical coordinates. A
        // different startup DPI must not send a saved window to another screen.
        var handle = new WindowInteropHelper(this).Handle;
        if (handle == IntPtr.Zero || !GetWindowRect(handle, out var current)) return;
        double scale = VisualTreeHelper.GetDpi(this).DpiScaleX;
        if (current.Right > current.Left && current.Bottom > current.Top)
            normalPlacement = new WindowPlacement((current.Right - current.Left) / scale,
                (current.Bottom - current.Top) / scale, current.Left / scale, current.Top / scale,
                false, current.Left, current.Top);
#else
        if (Bounds.Width > 0 && Bounds.Height > 0)
            normalPlacement = new WindowPlacement(Bounds.Width, Bounds.Height, Position.X, Position.Y, false);
#endif
    }

    private void QueueWindowFit()
    {
        if (!displayReady || fitQueued || closing) return;
        fitQueued = true;
        void FitAfterDisplayChange()
        {
            fitQueued = false;
            if (closing) return;
            FitWindow(null);
            UpdateResponsiveLayout();
            ApplyAdaptiveVisuals();
        }
#if WINDOWS
        Dispatcher.InvokeAsync(FitAfterDisplayChange);
#else
        Dispatcher.UIThread.Post(FitAfterDisplayChange);
#endif
    }

#if WINDOWS
    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorRect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorWorkArea
    {
        public int Size;
        public MonitorRect Monitor, Work;
        public uint Flags;
    }
    [DllImport("user32.dll")]
    private static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
    [DllImport("user32.dll")]
    private static extern IntPtr MonitorFromRect(ref MonitorRect bounds, uint flags);
    [DllImport("user32.dll", EntryPoint = "GetMonitorInfoW")]
    private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorWorkArea area);
    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out MonitorRect rectangle);
    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("shcore.dll")]
    private static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint dpiX, out uint dpiY);
#endif

    private void FitWindow(WindowPlacement? saved, bool center = false)
    {
        // The window manager owns maximized and minimized geometry.
        if (fittingWindow || !displayReady || WindowState != WindowState.Normal) return;
        fittingWindow = true;
        try
        {
#if WINDOWS
            var handle = new WindowInteropHelper(this).Handle;
            if (handle == IntPtr.Zero || !GetWindowRect(handle, out var current)) return;
            double scale = VisualTreeHelper.GetDpi(this).DpiScaleX;
            const uint nearest = 2;
            IntPtr display;
            if (saved is not null)
            {
                int x = saved.DeviceX ?? (int)Math.Round(saved.Left * scale);
                int y = saved.DeviceY ?? (int)Math.Round(saved.Top * scale);
                var wanted = new MonitorRect
                {
                    Left = x, Top = y, Right = x + (int)Math.Round(saved.Width * scale),
                    Bottom = y + (int)Math.Round(saved.Height * scale)
                };
                display = MonitorFromRect(ref wanted, nearest);
            }
            else display = MonitorFromWindow(handle, nearest);
            var info = new MonitorWorkArea { Size = Marshal.SizeOf<MonitorWorkArea>() };
            if (!GetMonitorInfo(display, ref info)) return;
            if (OperatingSystem.IsWindowsVersionAtLeast(6, 3) &&
                GetDpiForMonitor(display, 0, out uint dpi, out _) == 0 && dpi > 0) scale = dpi / 96d;
            var work = info.Work;
            double availableWidth = (work.Right - work.Left) / scale;
            double availableHeight = (work.Bottom - work.Top) / scale;
            if (availableWidth <= 0 || availableHeight <= 0) return;
            fittedMonitor = display;
            MinWidth = Math.Min(originalMinWidth, Math.Max(1, availableWidth - 24));
            MinHeight = Math.Min(originalMinHeight, Math.Max(1, availableHeight - 24));
            var fit = FitWorkArea(saved?.DeviceX / scale ?? saved?.Left ?? current.Left / scale,
                saved?.DeviceY / scale ?? saved?.Top ?? current.Top / scale,
                Math.Max(MinWidth, saved?.Width ?? (current.Right - current.Left) / scale),
                Math.Max(MinHeight, saved?.Height ?? (current.Bottom - current.Top) / scale),
                work.Left / scale, work.Top / scale, availableWidth, availableHeight, center);
            const uint noZOrderOrActivation = 0x0004 | 0x0010;
            SetWindowPos(handle, IntPtr.Zero, (int)Math.Round(fit.Left * scale), (int)Math.Round(fit.Top * scale),
                (int)Math.Round(fit.Width * scale), (int)Math.Round(fit.Height * scale), noZOrderOrActivation);
#else
            var point = saved is null ? Position : new PixelPoint((int)saved.Left, (int)saved.Top);
            var display = saved is null ? Screens.ScreenFromTopLevel(this) : Screens.ScreenFromPoint(point);
            if ((display ?? Screens.Primary) is not { } screen || screen.Scaling <= 0) return;
            var work = screen.WorkingArea;
            double scale = screen.Scaling;
            if (work.Width <= 0 || work.Height <= 0) return;
            fittedArea = work;
            // Avalonia reports client dimensions in DIP and screen coordinates in pixels.
            // Account for the native title bar as well as the desktop panel.
            var frame = FrameSize;
            double edges = frame is { } outer ? Math.Max(0, outer.Width - Bounds.Width) : 0;
            double bar = frame is { } native ? Math.Max(0, native.Height - Bounds.Height) : 36;
            double availableWidth = work.Width / scale, availableHeight = work.Height / scale;
            MinWidth = Math.Min(originalMinWidth, Math.Max(1, availableWidth - 24 - edges));
            MinHeight = Math.Min(originalMinHeight, Math.Max(1, availableHeight - 24 - bar));
            var fit = FitWorkArea(point.X / scale, point.Y / scale,
                Math.Max(MinWidth, saved?.Width ?? Width) + edges, Math.Max(MinHeight, saved?.Height ?? Height) + bar,
                work.X / scale, work.Y / scale, availableWidth, availableHeight, center);
            Width = Math.Max(MinWidth, fit.Width - edges);
            Height = Math.Max(MinHeight, fit.Height - bar);
            Position = new PixelPoint((int)Math.Round(fit.Left * scale), (int)Math.Round(fit.Top * scale));
#endif
        }
        finally { fittingWindow = false; }
        CaptureNormalPosition();
    }
}
