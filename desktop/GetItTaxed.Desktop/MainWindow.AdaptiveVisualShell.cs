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
    private double renderedSidebar = 220;
    private bool compactSidebar;
    private bool glassActive;
    private readonly DispatcherTimer appearanceTimer = new() { Interval = TimeSpan.FromSeconds(2) };
    private readonly AdaptiveResponsiveness uiResponsiveness = new();
    private long previousAppearanceTick;
    private readonly DispatcherTimer transitionTimer = new() { Interval = TimeSpan.FromMilliseconds(20) };
    private long motionStarted;
    private string? sidebarScope;
    private SystemAppearance? systemPreview;
    private DateTime? timePreview;

    private void InitializeAdaptiveVisuals()
    {
        InitializeWindowBounds();
        InitializeBrand();
        InitializePageFinder();
        AdaptiveName(AppRefreshButton, "Refresh all pages, Control R");
        AppRefreshButton.Click += async (_, _) => await RequestAppRefreshAsync();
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
            if (UpdateCurtain.Visibility == Visibility.Visible) return;
            if (Keyboard.Modifiers == ModifierKeys.Control && args.Key == Key.R && args.IsRepeat) args.Handled = true;
            else if (Keyboard.Modifiers == ModifierKeys.Control && HandleShellKey(args.Key)) args.Handled = true;
            else if (args.Key == Key.Escape && LeaveMenu()) args.Handled = true;
        };
#else
        if (Application.Current?.PlatformSettings is { } settings) settings.ColorValuesChanged += VisualSystemChanged;
        // Catch refresh before a focused editor can consume the shortcut.
        AddHandler(KeyDownEvent, (_, args) =>
        {
            if (args.KeyModifiers == KeyModifiers.Control && args.Key == Key.R)
                args.Handled = HandleShellKey(args.Key);
        }, Avalonia.Interactivity.RoutingStrategies.Tunnel);
        KeyDown += (_, args) =>
        {
            if (args.KeyModifiers == KeyModifiers.Control && HandleShellKey(args.Key)) args.Handled = true;
            else if (args.Key == Key.Escape && LeaveMenu()) args.Handled = true;
        };
        Opened += (_, _) => { visualDesign = null; ApplyAdaptiveVisuals(); };
        PropertyChanged += (_, args) =>
        {
            if (args.Property == ActualTransparencyLevelProperty)
                Dispatcher.UIThread.Post(() => { if (!closing) { visualDesign = null; ApplyAdaptiveVisuals(); } });
        };
#endif
        SizeChanged += (_, _) =>
        {
            if (visualReady && responsiveFont != AutomaticTextSize(ShellWidth, ShellHeight)) ApplyAdaptiveVisuals();
            UpdateResponsiveLayout();
        };
        appearanceTimer.Tick += (_, _) =>
        {
            long now = Environment.TickCount64;
            double interval = previousAppearanceTick == 0 ? double.NaN : now - previousAppearanceTick;
            previousAppearanceTick = now;
            var elapsed = System.Diagnostics.Stopwatch.StartNew();
            ApplyAdaptiveVisuals();
            if (!IntelligenceProbe && systemPreview is null)
                uiResponsiveness.Observe(interval, elapsed.Elapsed.TotalMilliseconds, appearanceTimer.Interval.TotalMilliseconds,
                    IsActive && WindowState != WindowState.Minimized);
        };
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
        Dispatcher.InvokeAsync(() =>
        {
            if (args is System.ComponentModel.PropertyChangedEventArgs { PropertyName: "WorkArea" or "VirtualScreenWidth" or "VirtualScreenHeight" })
                QueueWindowFit();
            ApplyAdaptiveVisuals();
        });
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
        FinishPageChoice();
        FinishTransition();
        if (visualDesign is not { Motion: > 0 } design || design.Colors.HighContrast) return;
        motionStarted = Environment.TickCount64;
        ContentScroller.Opacity = 1 - .001 * design.Motion;
        transitionTimer.Start();
    }
    private bool HandleShellKey(Key key)
    {
        if (key == Key.R) { _ = RequestAppRefreshAsync(); return true; }
        if (key == Key.K) { FocusPageFinder(); return true; }
        if (key == Key.F6) { ToggleNavigation(); return true; }
        if (key == Key.OemComma)
        {
            _ = GuardWorkspaceAsync(async () =>
            {
                await ChoosePageAsync("Workspace");
                OpenWorkspacePreferences();
            });
            return true;
        }
        if ((int)key < (int)Key.D0 || (int)key > (int)Key.D9) return false;
        int index = key == Key.D0 ? 9 : (int)key - (int)Key.D1;
        if (index < 0 || index >= pages.Count || index > 9) return false;
#if WINDOWS
        string page = pages.Keys.ElementAt(index);
#else
        string page = navigation.Keys.ElementAt(index);
#endif
        _ = GuardWorkspaceAsync(() => ChoosePageAsync(page));
        return true;
    }

    private void ToggleNavigation()
    {
        ReadSidebarWidth();
        manualSidebar = !sidebarHidden;
        UpdateResponsiveLayout();
        if (sidebarHidden) VisualToggle.Focus();
        else if (compactSidebar) FocusPageFinder();
    }
    private void ReadSidebarWidth()
    {
        // A temporary width cap on a small screen is not a user resize.
        double width = VisualShell.ColumnDefinitions[0].Width.Value;
        if (!sidebarHidden && !compactSidebar && Math.Abs(width - renderedSidebar) > .5)
            currentSidebar = Math.Clamp((int)Math.Round(width), 150, 450);
    }

#if WINDOWS
    private double ShellWidth => ActualWidth > 0 ? ActualWidth : Width;
    private double ShellHeight => ActualHeight > 0 ? ActualHeight : Height;
#else
    private double ShellWidth => Bounds.Width > 0 ? Bounds.Width : Width;
    private double ShellHeight => Bounds.Height > 0 ? Bounds.Height : Height;
#endif
    internal static int SidebarLimit(double width) => Math.Clamp((int)Math.Floor(width / 5), 220, 450);
    internal static bool CompactNavigation(double width, double fontSize) => width < Math.Max(900, fontSize * 54 + 64);

    private void UpdateResponsiveLayout()
    {
        if (!visualReady || visualDesign is not { } style) return;
        double width = ShellWidth, height = ShellHeight;
        VisualHeader.MaxHeight = height * .24;
        VisualAlerts.MaxHeight = height * .22;
        string scope = $"{wsModeIndex}|{wsProfileScope}|{wsSelectedCompany}|{wsSelectedWorkspace}|{style.Sidebar}|{style.Collapsed}";
        var column = VisualShell.ColumnDefinitions[0];
        if (scope != sidebarScope)
        {
            sidebarScope = scope; currentSidebar = style.Sidebar;
            manualSidebar = null;
        }
        else ReadSidebarWidth();
        bool responsive = style.AdaptiveLayout && !style.Locked;
        bool compact = responsive && CompactNavigation(width, style.Size);
        if (compact != compactSidebar && manualSidebar == false) manualSidebar = null;
        compactSidebar = compact;
        sidebarHidden = manualSidebar ?? (style.Collapsed || compact);
        int limit = Math.Min(responsive ? SidebarLimit(width) : 450, Math.Max(150, (int)width - 260));
        column.MaxWidth = limit;
        bool docked = !compact && !sidebarHidden;
        column.MinWidth = docked ? 150 : 0;
        renderedSidebar = docked ? Math.Min(currentSidebar, limit) : 0;
        column.Width = new GridLength(renderedSidebar);
        VisualShell.ColumnDefinitions[1].Width = new GridLength(docked ? 6 : 0);
        WsVisible(VisualSidebar, !sidebarHidden); WsVisible(VisualSplitter, docked);
        ArrangePageMenu(compact && !sidebarHidden);
        var words = LanguageForShell();
        string label = sidebarHidden ? words.Show : words.Hide;
        VisualToggle.Content = VisualCulture.TwoLetterISOLanguageName is "en" or "iv"
            ? (sidebarHidden ? "☰  Menu" : "☰  Hide menu") : label;
        AdaptiveName(VisualToggle, label + ", Control F6");
        VisualSplitter.Background = WsColor(Palette.HighContrast ? Palette.Border : Mix(Palette.Surface, Palette.Background, .65));
        // A horizontally scrollable parent measures its children at infinite
        // width. Bound each page so text and action rows reflow before scrolling.
        double available = width - renderedSidebar - (docked ? 6 : 0);
#if WINDOWS
        bool stacked = available < Math.Max(760, style.Size * 63);
        foreach (var item in HistoryGrid.Columns)
            item.Visibility = (item == HistorySummaryColumn) == stacked ? Visibility.Visible : Visibility.Collapsed;
        HistoryGrid.RowHeight = stacked ? double.NaN : Math.Max(style.Target, style.Size * 1.8);
#endif
        bool narrow = available < Math.Max(500, style.Size * 30);
        if (ContentScroller.Content is StackPanel page)
            page.MaxWidth = narrow ? Math.Clamp(available - 76, 280, 1120) : 1120;
        ContentScroller.HorizontalScrollBarVisibility = narrow ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
        VisualMenu.HorizontalScrollBarVisibility = docked && (style.Size > 15 || renderedSidebar < 215 ||
            VisualCulture.TwoLetterISOLanguageName is not ("en" or "iv"))
            ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
#if WINDOWS
        UpdateBackButton();
        // Keep Back reachable alongside the menu, title and guide at large text sizes.
        VisualHeader.HorizontalScrollBarVisibility = available < style.Size * 34 ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
#else
        VisualHeader.HorizontalScrollBarVisibility = available < style.Size * 16 ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
#endif
        VisualAlerts.HorizontalScrollBarVisibility = available < style.Size * 14 ? ScrollBarVisibility.Auto : ScrollBarVisibility.Disabled;
    }

    private sealed record WindowPlacement(double Width, double Height, double Left, double Top, bool Maximized,
        int? DeviceX = null, int? DeviceY = null);
    private static string WindowStateFile => Path.Combine(EngineClient.DataDirectory, "display-v1.json");
    private void SaveWindowPosition()
    {
        try
        {
            if (normalPlacement is not { } placement) return;
            var state = placement with { Maximized = WindowState == WindowState.Maximized };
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
                Left: >= -100000 and <= 100000, Top: >= -100000 and <= 100000,
                DeviceX: null or >= -100000 and <= 100000, DeviceY: null or >= -100000 and <= 100000 } ? state : null;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException) { return null; }
    }

    private void RestoreWindowPosition()
    {
        if (!displayReady || restoredPosition || IntelligenceProbe || !wsConfig.ContainsKey("effective") || visualPreview is not null) return;
        restoredPosition = true;
        if (!WsEffective.Flag("restore_window") || ReadPlacement(WindowStateFile) is not { } state) return;
        FitWindow(state);
        if (state.Maximized) WindowState = WindowState.Maximized;
    }
}
