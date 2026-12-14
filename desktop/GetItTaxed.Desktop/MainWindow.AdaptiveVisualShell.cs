using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Threading;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
#if !WINDOWS
    private readonly Grid VisualShell;
    private readonly ScrollViewer ContentScroller, VisualSidebar, VisualHeader, VisualAlerts;
    private ScrollViewer VisualMenu => VisualSidebar;
    private readonly Button VisualToggle = new() { Content = "Hide navigation" };
    private readonly Button VisualPin = new() { Content = "Save sidebar", Margin = new Thickness(6,0,10,0) };
    private readonly GridSplitter VisualSplitter = new() { ResizeDirection = GridResizeDirection.Columns,
        ResizeBehavior = GridResizeBehavior.PreviousAndNext, HorizontalAlignment = HorizontalAlignment.Stretch,
        VerticalAlignment = VerticalAlignment.Stretch, KeyboardIncrement = 15 };
    private readonly TextBlock VisualStatus = new() { TextWrapping = Avalonia.Media.TextWrapping.Wrap, MaxWidth = 460,
        VerticalAlignment = VerticalAlignment.Center };
#endif
    private bool visualReady, visualError, restoredPosition, visualApplying;
    private bool? manualSidebar;
    private bool sidebarHidden;
    private int currentSidebar = 220;
    private bool glassActive;
    private readonly DispatcherTimer appearanceTimer = new() { Interval = TimeSpan.FromSeconds(2) };
    private readonly DispatcherTimer transitionTimer = new() { Interval = TimeSpan.FromMilliseconds(20) };
    private long motionStarted;
    private string? sidebarScope;
    private SystemAppearance? systemPreview;
    private DateTime? timePreview;

    private void InitializeAdaptiveVisuals()
    {
        VisualToggle.Click += (_, _) => ToggleNavigation();
        VisualPin.Click += async (_, _) => await GuardWorkspaceAsync(async () =>
        {
            if (wsDirty || visualPreview is not null)
                throw new UserInputException("Save or discard your draft appearance before saving the sidebar.");
            ReadSidebarWidth();
            await SaveAdaptivePreferencesAsync(new() { ["sidebar_width"] = currentSidebar, ["sidebar_collapsed"] = sidebarHidden });
        });
        AdaptiveName(VisualPin, "Save sidebar width and visibility to this profile");
        AdaptiveName(ContentScroller, "Active workspace");
        AdaptiveName(VisualHeader, "Window options");
        AdaptiveName(VisualAlerts, "Activity and application status");
        AdaptiveName(VisualSidebar, "Application navigation");
        VisualShell.ColumnDefinitions[0].MaxWidth = 450;
        VisualShell.ColumnDefinitions[0].MinWidth = 150;
#if WINDOWS
        SourceInitialized += (_, _) => { visualDesign = null; ApplyAdaptiveVisuals(); };
        SystemParameters.StaticPropertyChanged += VisualSystemChanged;
        PreviewKeyDown += (_, args) =>
        {
            if (Keyboard.Modifiers == ModifierKeys.Control && HandleShellKey(args.Key)) args.Handled = true;
        };
        DpiChanged += (_, _) => UpdateResponsiveLayout();
#else
        if (Application.Current?.PlatformSettings is { } settings) settings.ColorValuesChanged += VisualSystemChanged;
        KeyDown += (_, args) =>
        {
            if (args.KeyModifiers == KeyModifiers.Control && HandleShellKey(args.Key)) args.Handled = true;
        };
        Opened += (_, _) => { visualDesign = null; ApplyAdaptiveVisuals(); };
        PropertyChanged += (_, args) =>
        {
            if (args.Property == ActualTransparencyLevelProperty)
                Dispatcher.UIThread.Post(() => { if (!closing) { visualDesign = null; ApplyAdaptiveVisuals(); } });
        };
#endif
        SizeChanged += (_, _) => UpdateResponsiveLayout();
        appearanceTimer.Tick += (_, _) => ApplyAdaptiveVisuals();
        transitionTimer.Tick += (_, _) =>
        {
            double progress = (Environment.TickCount64 - motionStarted) / 190.0;
            if (progress >= 1 || visualDesign?.Motion is null or 0) FinishTransition();
            else ContentScroller.Opacity = 1 - .001 * visualDesign.Motion * Math.Pow(1 - progress, 2);
        };
        Closed += (_, _) =>
        {
            appearanceTimer.Stop(); transitionTimer.Stop();
#if WINDOWS
            SystemParameters.StaticPropertyChanged -= VisualSystemChanged;
#else
            if (Application.Current?.PlatformSettings is { } platform) platform.ColorValuesChanged -= VisualSystemChanged;
#endif
            if (visualReady && !IntelligenceProbe && WsEffective.Flag("restore_window")) SaveWindowPosition();
        };
        visualReady = true;
        ApplyAdaptiveVisuals();
        appearanceTimer.Start();
    }

    private void VisualSystemChanged(object? sender, object args)
    {
#if WINDOWS
        Dispatcher.InvokeAsync(ApplyAdaptiveVisuals);
#else
        Dispatcher.UIThread.Post(ApplyAdaptiveVisuals);
#endif
    }
    private void FinishTransition()
    {
        transitionTimer.Stop();
        ContentScroller.Opacity = 1;
    }
    private void AnimateNavigation()
    {
        FinishTransition();
        if (visualDesign is not { Motion: > 0 } design || design.Colors.HighContrast) return;
        motionStarted = Environment.TickCount64;
        ContentScroller.Opacity = 1 - .001 * design.Motion;
        transitionTimer.Start();
    }
    private bool HandleShellKey(Key key)
    {
        if (key == Key.F6) { ToggleNavigation(); return true; }
        if (key == Key.OemComma)
        {
            _ = GuardWorkspaceAsync(async () =>
            {
                await NavigateBehaviorPageAsync("Workspace");
                wsPreferences.IsExpanded = true; wsSearch.BringIntoView(); wsSearch.Focus();
            });
            return true;
        }
        int index = (int)key - (int)Key.D1;
        if (index < 0 || index >= pages.Count || index > 8) return false;
#if WINDOWS
        string page = pages.Keys.ElementAt(index);
#else
        string page = navigation.Keys.ElementAt(index);
#endif
        _ = GuardWorkspaceAsync(() => NavigateBehaviorPageAsync(page));
        return true;
    }

    private void ToggleNavigation()
    {
        ReadSidebarWidth();
        manualSidebar = !sidebarHidden;
        UpdateResponsiveLayout();
    }
    private void ReadSidebarWidth()
    {
        if (!sidebarHidden)
            currentSidebar = Math.Clamp((int)Math.Round(VisualShell.ColumnDefinitions[0].Width.Value), 150, 450);
    }
    private void UpdateResponsiveLayout()
    {
        if (!visualReady || visualDesign is not { } style) return;
#if WINDOWS
        double width = ActualWidth > 0 ? ActualWidth : Width;
        double height = ActualHeight > 0 ? ActualHeight : Height;
        VisualHeader.MaxHeight = height * .38;
        VisualAlerts.MaxHeight = height * .20;
#else
        double width = Bounds.Width > 0 ? Bounds.Width : Width;
        double height = Bounds.Height > 0 ? Bounds.Height : Height;
        VisualHeader.MaxHeight = height * .22;
        VisualAlerts.MaxHeight = height * .34;
#endif
        string scope = $"{wsModeIndex}|{wsProfileScope}|{wsSelectedCompany}|{wsSelectedWorkspace}|{style.Sidebar}|{style.Collapsed}";
        var column = VisualShell.ColumnDefinitions[0];
        if (scope != sidebarScope)
        {
            sidebarScope = scope; currentSidebar = style.Sidebar;
            manualSidebar = null;
        }
        else ReadSidebarWidth();
        sidebarHidden = manualSidebar ?? (style.Collapsed || (style.AdaptiveLayout && !style.Locked && width < Math.Max(805, style.Size * 42)));
        if (sidebarHidden) column.MinWidth = 0;
        column.Width = new GridLength(sidebarHidden ? 0 : currentSidebar);
        if (!sidebarHidden) column.MinWidth = 150;
        VisualShell.ColumnDefinitions[1].Width = new GridLength(sidebarHidden ? 0 : 6);
        WsVisible(VisualSidebar, !sidebarHidden); WsVisible(VisualSplitter, !sidebarHidden);
        var words = LanguageForShell();
        string label = sidebarHidden ? words.Show : words.Hide;
        VisualToggle.Content = label; AdaptiveName(VisualToggle, label + ", Control F6");
        VisualSplitter.Background = WsColor(Palette.Border);
        bool narrow = width - (sidebarHidden ? 0 : currentSidebar) < Math.Max(575, style.Size * 39);
        bool large = narrow || style.Size > 21;
        VisualMenu.HorizontalScrollBarVisibility = style.Size > 15 || currentSidebar < 215 ||
            (VisualCulture.TwoLetterISOLanguageName is not ("en" or "iv"))
            ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
        ContentScroller.HorizontalScrollBarVisibility = large ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
        VisualHeader.HorizontalScrollBarVisibility = large ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
        VisualAlerts.HorizontalScrollBarVisibility = large ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
    }

    private sealed record WindowPlacement(double Width, double Height, double Left, double Top, bool Maximized);
    private static string WindowStateFile => Path.Combine(EngineClient.DataDirectory, "display-v1.json");
    private void SaveWindowPosition()
    {
        try
        {
#if WINDOWS
            var bounds = RestoreBounds;
            if (bounds.IsEmpty) return;
            var state = new WindowPlacement(bounds.Width, bounds.Height, bounds.Left, bounds.Top, WindowState == WindowState.Maximized);
#else
            if (WindowState == WindowState.Minimized) return;
            var state = new WindowPlacement(Width, Height, Position.X, Position.Y, WindowState == WindowState.Maximized);
#endif
            SavePlacement(WindowStateFile, state);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException) { }
    }
    private static void SavePlacement(string path, WindowPlacement state)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string temp = path + "." + Guid.NewGuid().ToString("N");
        try
        {
            using (var stream = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                JsonSerializer.Serialize(stream, state);
            File.Move(temp, path, true);
        }
        finally { File.Delete(temp); }
    }

    private static WindowPlacement? ReadPlacement(string path)
    {
        try
        {
            if (new FileInfo(path) is not { Exists: true, Length: <= 4096, LinkTarget: null }) return null;
            var state = JsonSerializer.Deserialize<WindowPlacement>(File.ReadAllBytes(path));
            return state is { Width: >= 400 and <= 20000, Height: >= 300 and <= 20000,
                Left: >= -100000 and <= 100000, Top: >= -100000 and <= 100000 } ? state : null;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }

    private void RestoreWindowPosition()
    {
        if (restoredPosition || IntelligenceProbe || !wsConfig.ContainsKey("effective") || visualPreview is not null) return;
        restoredPosition = true;
        if (!WsEffective.Flag("restore_window") || ReadPlacement(WindowStateFile) is not { } state) return;
#if WINDOWS
        var area = SystemParameters.WorkArea;
        double x = state.Left, y = state.Top;
        Width = Math.Min(state.Width, SystemParameters.VirtualScreenWidth);
        Height = Math.Min(state.Height, SystemParameters.VirtualScreenHeight);
        if (x + 80 < SystemParameters.VirtualScreenLeft || x > SystemParameters.VirtualScreenLeft + SystemParameters.VirtualScreenWidth - 80 ||
            y < SystemParameters.VirtualScreenTop || y > SystemParameters.VirtualScreenTop + SystemParameters.VirtualScreenHeight - 80)
        { x = area.Left; y = area.Top; Width = Math.Min(Width, area.Width); Height = Math.Min(Height, area.Height); }
        Left = x; Top = y;
#else
        var point = new PixelPoint((int)state.Left, (int)state.Top);
        if ((Screens.ScreenFromPoint(point) ?? Screens.Primary) is not { } screen) return;
        var area = screen.WorkingArea;
        Width = Math.Min(state.Width, area.Width / screen.Scaling);
        Height = Math.Min(state.Height, area.Height / screen.Scaling);
        Position = new PixelPoint(Math.Clamp(point.X, area.X, Math.Max(area.X, area.Right - 100)),
                                  Math.Clamp(point.Y, area.Y, Math.Max(area.Y, area.Bottom - 100)));
#endif
        if (state.Maximized) WindowState = WindowState.Maximized;
    }
}
