using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
#if WINDOWS
using System.Windows;
using System.Windows.Media;
using System.Windows.Interop;
using Microsoft.Win32;
#else
using Avalonia;
using Avalonia.Media;
using Avalonia.Platform;
using Avalonia.Controls;
using Avalonia.Styling;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private long loadSample;
    private double cpuTime;
    private bool haveCpuSample;
    private readonly AdaptiveResourcePolicy resourcePolicy = new();
    private bool HardwareBusy()
    {
        long now = Environment.TickCount64;
        if (now - loadSample < 3000 && loadSample != 0) return resourcePolicy.Constrained;
        var memory = GC.GetGCMemoryInfo();
        double? memoryRatio = memory.HighMemoryLoadThresholdBytes > 0 && memory.MemoryLoadBytes > 0
            ? (double)memory.MemoryLoadBytes / memory.HighMemoryLoadThresholdBytes : null;
        double? cpuRatio = null;
        try
        {
            using var process = Process.GetCurrentProcess();
            double cpu = process.TotalProcessorTime.TotalMilliseconds;
            if (haveCpuSample && now > loadSample && cpu >= cpuTime)
                cpuRatio = (cpu - cpuTime) / ((double)(now - loadSample) * Math.Max(1, Environment.ProcessorCount));
            cpuTime = cpu;
            haveCpuSample = true;
        }
        catch (Exception e) when (e is System.ComponentModel.Win32Exception or PlatformNotSupportedException or InvalidOperationException)
        {
            haveCpuSample = false;
        }
        loadSample = now;
        return resourcePolicy.Observe(memoryRatio, cpuRatio);
    }

#if WINDOWS
    private static int Preference(string path, string name, int fallback)
    {
        try { return Registry.GetValue(@"HKEY_CURRENT_USER\" + path, name, fallback) is int v ? v : fallback; }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Security.SecurityException) { return fallback; }
    }

    private SystemAppearance ObserveSystem()
    {
        const string personalization = @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize";
        var accent = SystemParameters.WindowGlassColor;
        return new(Preference(personalization, "AppsUseLightTheme", 1) == 0,
            SystemParameters.HighContrast, !SystemParameters.ClientAreaAnimation,
            Preference(personalization, "EnableTransparency", 1) == 0,
            $"#{accent.R:X2}{accent.G:X2}{accent.B:X2}", Preference(@"Software\Microsoft\Accessibility", "TextScaleFactor", 100), HardwareBusy());
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    private bool NativeBackdrop(VisualDesign style)
    {
        var handle = new WindowInteropHelper(this).Handle;
        if (handle == IntPtr.Zero || !OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22621)) return false;
        int dark = Palette.Dark ? 1 : 0;
        int backdrop = style.Material is "glass" or "auto" && style.Blur > 0 ? (style.Blur > 35 ? 3 : 2) : 1;
        try
        {
            DwmSetWindowAttribute(handle, 20, ref dark, sizeof(int));
            int result = DwmSetWindowAttribute(handle, 38, ref backdrop, sizeof(int));
            bool active = result == 0 && backdrop != 1 && SystemParameters.IsGlassEnabled;
            if (HwndSource.FromHwnd(handle)?.CompositionTarget is { } target)
                target.BackgroundColor = active ? Colors.Transparent : WsColor(Palette.Background).Color;
            return active;
        }
        catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException) { return false; }
    }

    private void NativeTheme()
    {
#pragma warning disable WPF0001
        ThemeMode = Palette.Dark ? ThemeMode.Dark : ThemeMode.Light;
#pragma warning restore WPF0001
        foreach (var (key, color) in new Dictionary<string, string>
        {
            ["Surface"] = Palette.Background, ["Ink"] = Palette.Text, ["Line"] = Palette.Border, ["Muted"] = Palette.Muted,
            ["Sidebar"] = Palette.Surface, ["SidebarText"] = Palette.Text, ["SidebarMuted"] = Palette.Muted,
            ["SidebarActive"] = Palette.Accent, ["OnAccent"] = Palette.OnAccent, ["SidebarHover"] = Palette.Background,
            ["Danger"] = Palette.Warning, ["Accent"] = Palette.Accent, ["AccentHover"] = Palette.Accent, ["FocusColor"] = Palette.Focus,
        }) Resources[key] = WsColor(color);
        Resources[SystemColors.ControlBrushKey] = WsColor(Palette.Surface);
        Resources[SystemColors.WindowBrushKey] = WsColor(Palette.Surface);
        Resources[SystemColors.ControlTextBrushKey] = Resources[SystemColors.WindowTextBrushKey] = WsColor(Palette.Text);
        Resources[SystemColors.HighlightBrushKey] = WsColor(Palette.Accent);
        Resources[SystemColors.HighlightTextBrushKey] = WsColor(Palette.OnAccent);
        Resources["InterfaceCorners"] = new CornerRadius(visualDesign!.Radius / 2);
        Resources["FocusLine"] = new Thickness(visualDesign.FocusWidth);
    }
#else
    // GTK desktops expose motion and scaling preferences separately from the
    // color preference received through Avalonia's platform settings.
    private const string Gio = "libgio-2.0.so.0";
    [DllImport(Gio)] private static extern IntPtr g_settings_schema_source_get_default();
    [DllImport(Gio)] private static extern IntPtr g_settings_schema_source_lookup(IntPtr source, string schema, int recursive);
    [DllImport(Gio)] private static extern int g_settings_schema_has_key(IntPtr schema, string key);
    [DllImport(Gio)] private static extern IntPtr g_settings_new_full(IntPtr schema, IntPtr backend, IntPtr path);
    [DllImport(Gio)] private static extern int g_settings_get_boolean(IntPtr settings, string key);
    [DllImport(Gio)] private static extern double g_settings_get_double(IntPtr settings, string key);
    [DllImport(Gio)] private static extern void g_settings_schema_unref(IntPtr schema);
    [DllImport("libgobject-2.0.so.0")] private static extern void g_object_unref(IntPtr instance);

    private static (bool ReduceMotion, int Scale) PlatformAccessibility()
    {
        if (!OperatingSystem.IsLinux() || string.IsNullOrEmpty(Environment.GetEnvironmentVariable("XDG_CURRENT_DESKTOP")))
            return (false, 100);
        try
        {
            var source = g_settings_schema_source_get_default();
            if (source == IntPtr.Zero) return (false, 100);
            var schema = g_settings_schema_source_lookup(source, "org.gnome.desktop.interface", 1);
            if (schema == IntPtr.Zero) return (false, 100);
            try
            {
                var settings = g_settings_new_full(schema, IntPtr.Zero, IntPtr.Zero);
                if (settings == IntPtr.Zero) return (false, 100);
                try
                {
                    bool reduce = g_settings_schema_has_key(schema, "enable-animations") != 0 &&
                        g_settings_get_boolean(settings, "enable-animations") == 0;
                    double factor = g_settings_schema_has_key(schema, "text-scaling-factor") != 0
                        ? g_settings_get_double(settings, "text-scaling-factor") : 1;
                    return (reduce, (int)Math.Round(factor * 100));
                }
                finally { g_object_unref(settings); }
            }
            finally { g_settings_schema_unref(schema); }
        }
        catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException or BadImageFormatException)
        { return (false, 100); }
    }

    private SystemAppearance ObserveSystem()
    {
        var values = Application.Current?.PlatformSettings?.GetColorValues();
        var accent = values?.AccentColor1;
        var (reduce, scale) = PlatformAccessibility();
        return new(values?.ThemeVariant == PlatformThemeVariant.Dark,
            values?.ContrastPreference.ToString().Contains("High", StringComparison.OrdinalIgnoreCase) == true,
            reduce, false, accent is { } c ? $"#{c.R:X2}{c.G:X2}{c.B:X2}" : "#096658", scale, HardwareBusy());
    }

    private bool NativeBackdrop(VisualDesign style)
    {
        TransparencyLevelHint = style.Material is "glass" or "auto" && style.Blur > 0
            ? style.Blur > 35 ? [WindowTransparencyLevel.AcrylicBlur, WindowTransparencyLevel.Blur, WindowTransparencyLevel.None]
                              : [WindowTransparencyLevel.Blur, WindowTransparencyLevel.None]
            : [WindowTransparencyLevel.None];
        return style.Material is "glass" or "auto" && style.Blur > 0 &&
            (ActualTransparencyLevel == WindowTransparencyLevel.AcrylicBlur || ActualTransparencyLevel == WindowTransparencyLevel.Blur);
    }

    private void NativeTheme()
    {
        RequestedThemeVariant = Palette.Dark ? ThemeVariant.Dark : ThemeVariant.Light;
        if (Application.Current is { } app)
        {
            app.RequestedThemeVariant = RequestedThemeVariant;
            app.Resources["SystemAccentColor"] = Color.Parse(Palette.Accent);
        }
        Resources["SystemAccentColor"] = Color.Parse(Palette.Accent);
        Resources["SystemControlHighlightAccentBrush"] = WsColor(Palette.Accent);
        Resources["TextControlForegroundFocused"] = WsColor(Palette.Text);
        Resources["TextControlBackgroundFocused"] = WsColor(Palette.Surface);
        Resources["SystemControlForegroundBaseHighBrush"] = WsColor(Palette.Text);
        Resources["SystemControlBackgroundAltHighBrush"] = WsColor(Palette.Surface);
    }
#endif
}
