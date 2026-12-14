using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Platform.Storage;
using Avalonia.Threading;
using System.Diagnostics;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow : Window
{
    private EngineClient? engine;
    private bool ready, closing, closeAllowed, polling, connecting;
    private readonly bool probe;
    private readonly Dictionary<string, StackPanel> pages = new(StringComparer.Ordinal);
    private readonly Dictionary<string, Func<Task>> refreshers = new(StringComparer.Ordinal);
    private readonly List<(Button Button, Func<bool> Enabled)> actions = [];
    private readonly HashSet<Button> inFlightActions = [];
    private readonly Dictionary<Button, Func<Task>> actionHandlers = [];
    private readonly Dictionary<string, Button> navigation = new();
    private readonly ContentControl pageHost = new();
    private readonly TextBlock connection = Hint("Starting…");
    private readonly Button reconnectApp = new() { Content = "Reconnect", IsVisible = false };
    private readonly TextBlock notice = Hint("");
    private readonly Button dismissNotice = new() { Content = "Dismiss", VerticalAlignment = VerticalAlignment.Top };
    private readonly TextBox noticeDetails = Readout(72);
    private readonly Expander noticeMore = new() { Header = "Error details", HorizontalAlignment = HorizontalAlignment.Stretch };
    private bool applicationNotice;
    private readonly DispatcherTimer pollTimer = new() { Interval = TimeSpan.FromSeconds(2) };
    private string pageName = "Workspace";
    private JsonObject settings = new();

    public MainWindow(bool probe = false)
    {
        this.probe = probe;
        Title = "Get It Taxed";
        Width = 1180; Height = 700; MinWidth = 520; MinHeight = 410;
        Background = new SolidColorBrush(Color.Parse("#F5F7FA"));
        var layout = VisualShell = new Grid { ColumnDefinitions = new ColumnDefinitions("220,6,*"), RowDefinitions = new RowDefinitions("Auto,*") };
        var heading = new Grid { Margin = new Thickness(16, 10, 16, 8), ColumnDefinitions = new ColumnDefinitions("Auto,*,Auto,Auto") };
        heading.Children.Add(VisualToggle);
        Grid.SetColumn(VisualPageTitle, 1); heading.Children.Add(VisualPageTitle);
        Grid.SetColumn(AppRefreshButton, 2); heading.Children.Add(AppRefreshButton);
        ToolTip.SetTip(AppRefreshButton, "Refresh all pages (Ctrl+R)");
        Grid.SetColumn(GuideToggle, 3); heading.Children.Add(GuideToggle);
        VisualHeader = new ScrollViewer { Content = heading, HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled };
        Grid.SetColumn(VisualHeader, 2); layout.Children.Add(VisualHeader);
        var nav = new StackPanel { Spacing = 3, Margin = new Thickness(12, 14) };
        nav.Children.Add(BrandHeading());
        foreach (string name in new[] { "Workspace", "Audit", "History", "Providers", "Local models", "Runtime", "Audit memory", "Learning", "Updates", "Diagnostics" })
        {
            var button = new Button { Content = name, HorizontalAlignment = HorizontalAlignment.Stretch, Padding = new Thickness(10, 7) };
            if (name == "Providers") button.Margin = new Thickness(0, 9, 0, 0);
            button.PointerEntered += (_, _) => HighlightPage();
            button.PointerExited += (_, _) => HighlightPage();
            button.Click += async (_, _) => await RunUiAsync(() => NavigateAsync(name));
            button.HorizontalContentAlignment = HorizontalAlignment.Left;
            button.CornerRadius = new CornerRadius(8);
            navigation.Add(name, button);
            nav.Children.Add(button);
        }
        connection.Margin = new Thickness(10, 12, 4, 4);
        nav.Children.Add(connection);
        reconnectApp.Click += async (_, _) => await RunUiAsync(ConnectAsync);
        nav.Children.Add(reconnectApp);
        var navScroll = VisualSidebar = new ScrollViewer { Content = nav, Background = WsColor("#F2F4FF") };
        AdaptiveName(VisualSplitter, "Resize navigation panel");
        Grid.SetRowSpan(VisualSplitter, 2); Grid.SetColumn(VisualSplitter, 1); layout.Children.Add(VisualSplitter);
        HighlightPage();
        Grid.SetRowSpan(navScroll, 2); layout.Children.Add(navScroll);
        var area = new Grid { RowDefinitions = new RowDefinitions("Auto,*"), Margin = new Thickness(18, 8, 18, 14) };
        var alerts = new Grid { ColumnDefinitions = new ColumnDefinitions("*,Auto"), RowDefinitions = new RowDefinitions("Auto,Auto") };
        notice.Margin = new Thickness(8, 0, 8, 12); alerts.Children.Add(notice);
        AdaptiveName(dismissNotice, "Dismiss message");
        dismissNotice.Click += (_, _) => ShowNotice("");
        Grid.SetColumn(dismissNotice, 1); alerts.Children.Add(dismissNotice);
        noticeMore.Content = noticeDetails;
        Grid.SetRow(noticeMore, 1); Grid.SetColumnSpan(noticeMore, 2); alerts.Children.Add(noticeMore);
        var activity = BuildBehaviorPanel();
        VisualAlerts = new ScrollViewer { Content = alerts, IsVisible = false };
        area.Children.Add(VisualAlerts);
        var currentView = new StackPanel { MaxWidth = 1120, HorizontalAlignment = HorizontalAlignment.Stretch };
        currentView.Children.Add(GuidePanel); currentView.Children.Add(pageHost);
        pageHost.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        var scroller = ContentScroller = new ScrollViewer { Content = currentView, HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled };
        Grid.SetRow(scroller, 1); area.Children.Add(scroller); Grid.SetColumn(area, 2); Grid.SetRow(area, 1); layout.Children.Add(area);
        Content = layout;
        BuildAuditPage(); BuildHistoryPage(); BuildProvidersPage(); BuildLocalModelsPage(); BuildRuntimePage(); BuildMemoryPage(); BuildIntelligencePage(); BuildUpdatesPage();
        pages.Add("Workspace", workspacePanel); BuildWorkspace();
        pageHost.Content = pages[pageName];
        pages["Learning"].Children.Insert(1, new Expander { Header = "Activity and privacy", Content = activity,
            HorizontalAlignment = HorizontalAlignment.Stretch });
        var sizing = new StackPanel { Spacing = 6 };
        sizing.Children.Add(VisualStatus); sizing.Children.Add(DisplayActions); DisplayActions.Children.Add(VisualPin);
        pages["Runtime"].Children.Insert(0, new Expander { Header = "Window and text size", Content = sizing,
            HorizontalAlignment = HorizontalAlignment.Stretch });
        InitializeGuide();
        InitializeAdaptiveVisuals();
        Opened += async (_, _) => { if (!probe) await RunUiAsync(ConnectAsync); };
        Closing += async (_, args) =>
        {
            if (closeAllowed) return;
            args.Cancel = true;
            if (closing) return;
            if ((RunIsBusy(activeRun) || localJobRunning || intelligenceBusy || workspaceBusy) && !await ConfirmAsync("Close Get It Taxed?",
                "Active work will stop and its retained checkpoints will remain available. Resume the audit from History when you reopen the application.")) return;
            QueueBehavior("duration", behaviorPage, duration: Environment.TickCount64 - behaviorEnteredAt);
            closing = true; RefreshActions(); pollTimer.Stop();
            await CloseBehaviorAsync();
            await StopEngineAsync(); ClearProfileSecrets(); closeAllowed = true; Close();
        };
        pollTimer.Tick += async (_, _) =>
        {
            if (!ready || closing || polling || refreshingApp) return;
            polling = true;
            try
            {
                if (activeRun.Text("run_id").Length > 0 && (RunIsBusy(activeRun) || activeRun.Flag("configuration_update_pending")))
                    await RefreshActiveAsync();
                if (pageName == "Local models" || localJobRunning) await RefreshLocalModelsAsync();
                if (pageName == "Learning") await PollIntelligenceAsync();
                await PollBehaviorAsync();
                await PollMlProvisioningAsync();
                await PollAliaAsync();
                await MaybeDiscoverAutomaticallyAsync();
                _ = MaybeCheckUpdatesAsync();
            }
            catch (Exception exception) { ShowError(exception, applicationWide: true); }
            finally { polling = false; RefreshActions(); }
        };
        RefreshActions();
    }

    internal void AllowClose() { closeAllowed = true; pollTimer.Stop(); }
    internal static bool IsActiveRun(string state) => state is "queued" or "running" or "planning" or "indexing" or "reporting" or "started" or "cancelling";
    internal static bool RunIsBusy(JsonObject record) => IsActiveRun(record.Text("status")) || record.Flag("invocation_active");
    private static bool CanResume(string state) => state is "interrupted" or "cancelled" or "waiting" or "partial" or "failed" or "verified";
    private bool Idle => ready && !workspaceBusy && !closing && !changingRun && !RunIsBusy(activeRun) && !intelligenceBusy
        && !mlProvisioningBusy && !mlProvisioningRunning && !correctionBusy && !aliaBusy;

    private async Task ConnectAsync()
    {
        if (connecting) return;
        connecting = true;
        activeGeneration++; activeRequestRevision++;
        try
        {
        ready = false; RefreshActions();
        await StopEngineAsync();
        var connected = EngineClient.Start(); engine = connected;
        connected.EventReceived += signal => Dispatcher.UIThread.Post(() => { if (ReferenceEquals(engine, connected)) ApplyEvent(signal); });
        connected.Disconnected += message => Dispatcher.UIThread.Post(() =>
        {
            if (!ReferenceEquals(engine, connected)) return;
            ready = false; connection.Text = "Disconnected";
            ShowNotice("The app lost its connection. Open the menu and choose Reconnect.", true,
                details: RedactDraftKeys(message), applicationWide: true);
            RefreshActions();
        });
        JsonObject hello = await RequestAsync("hello");
        connection.Text = $"Ready · {hello.Text("version")}";
        var result = await RequestAsync("settings.get");
        LoadSettings(result["settings"] as JsonObject ?? throw new InvalidOperationException("The engine did not return settings."));
        ready = true; ShowNotice(""); RefreshActions(); pollTimer.Start();
        behaviorLoaded = false; behaviorScope = ""; behaviorPending.Clear(); behaviorRevision++;
        await PollBehaviorAsync();
        ApplyMlProvisioningStatus(await RequestAsync("intelligence.provisioning.status"));
        aliaDraftLoaded = false; aliaLoaded = false; await PollAliaAsync(true);
        await RefreshHistoryAsync();
        await NavigateAsync(pageName);
        await RunUiAsync(LoadWorkspaceAsync);
        }
        finally { connecting = false; if (!ready) connection.Text = "Disconnected"; RefreshActions(); }
    }

    private async Task StopEngineAsync()
    {
        ready = false;
        var current = engine; engine = null;
        if (current is not null) await current.DisposeAsync();
    }

    private Task<JsonObject> RequestAsync(string method, JsonObject? parameters = null, TimeSpan? timeout = null) =>
        engine is { } connected ? ObserveBehaviorRequestAsync(connected, method, parameters, timeout)
            : throw new InvalidOperationException("Reconnect the private audit engine first.");

    private async Task RunUiAsync(Func<Task> action, Button? button = null)
    {
        if (button is not null) { inFlightActions.Add(button); button.IsEnabled = false; }
        try { await action(); }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        { ShowError(exception, applicationWide: !ready); }
        finally { if (button is not null) inFlightActions.Remove(button); RefreshActions(); }
    }

    private string SafeMessage(Exception exception) => exception is OperationCanceledException
        ? "The action timed out or was cancelled. Refresh to see the latest status."
        : RedactDraftKeys(exception.Message);

    private string RedactDraftKeys(string message)
    {
        foreach (string secret in profileDrafts.Select(p => p.Secret).Append(profileKey.Text ?? "")
            .Where(s => !string.IsNullOrEmpty(s)).OrderByDescending(s => s.Length))
            message = message.Replace(secret, "[credential removed]", StringComparison.Ordinal);
        return message;
    }

    private void ShowError(Exception exception, bool applicationWide)
    {
        string? summary = exception switch
        {
            UnauthorizedAccessException => "The app cannot access that file or folder. Check your permissions.",
            IOException => "The app could not open the file or folder. Check its location and try again.",
            ArgumentException => "Check the file path or setting and try again.",
            EngineException or InvalidOperationException or OperationCanceledException => null,
            _ => "The app could not finish this action. Open Error details for more information."
        };
        string message = SafeMessage(exception);
        ShowNotice(summary ?? message, true, summary is null ? "" : message, applicationWide);
    }

    private void ShowNotice(string message, bool error = false, string details = "", bool applicationWide = false)
    {
        visualError = error;
        applicationNotice = applicationWide;
        notice.Text = error ? "Attention · " + message : message;
        notice.Foreground = WsColor(error ? Palette.Warning : Palette.Text);
        noticeMore.IsExpanded = false;
        noticeDetails.Text = details;
        noticeMore.IsVisible = details.Length > 0;
        VisualAlerts.Offset = default;
        VisualAlerts.IsVisible = message.Length > 0 && (!compactSidebar || sidebarHidden);
    }

    private void HighlightPage()
    {
        foreach (var (name, button) in navigation)
        {
            bool current = pageName == name;
            button.Background = current ? BrushFor(SidebarSelected) : button.IsPointerOver ? BrushFor(SidebarHover) : Brushes.Transparent;
            button.Foreground = BrushFor(current ? SidebarSelectedText : Palette.Text);
            if (button.Content is Grid label && label.Children[1] is TextBlock title)
            {
                title.Foreground = button.Foreground;
                title.FontWeight = current ? FontWeight.SemiBold : FontWeight;
                ((Avalonia.Controls.Shapes.Path)((Viewbox)label.Children[0]).Child!).Stroke = button.Foreground;
            }
            button.FontWeight = current ? FontWeight.SemiBold : FontWeight;
            button.BorderBrush = button.IsKeyboardFocusWithin ? BrushFor(Palette.Focus) : Brushes.Transparent;
            Avalonia.Automation.AutomationProperties.SetHelpText(button, current ? "Current page" : "Open page");
        }
    }

    private async Task NavigateAsync(string name)
    {
        bool changed = pageName != name;
        pageName = name; pageHost.Content = pages[name]; HighlightPage(); RefreshActions();
        ResetGuide();
        if (changed && !applicationNotice) ShowNotice("");
        ContentScroller.Offset = default;
        BehaviorNavigated(name); ApplyAdaptiveVisuals(); AnimateNavigation();
        if (ready && refreshers.TryGetValue(name, out var refresh)) await refresh();
        if (ready && !probe) _ = PollBehaviorAsync();
    }

    private StackPanel Page(string name, string title, string explanation)
    {
        var panel = new StackPanel { Spacing = 14 };
        AdaptiveName(panel, title);
        panel.Children.Add(Hint(explanation)); pages.Add(name, panel); return panel;
    }

    private static StackPanel Section(Panel parent, string title, string? explanation = null)
    {
        var panel = new StackPanel { Spacing = 10 };
        panel.Children.Add(new TextBlock { Text = title, FontSize = 18, FontWeight = FontWeight.SemiBold });
        if (explanation is not null) panel.Children.Add(Hint(explanation));
        parent.Children.Add(new Border { Child = panel, Padding = new Thickness(20), CornerRadius = new CornerRadius(10),
            Background = Brushes.White, BorderBrush = new SolidColorBrush(Color.Parse("#DFE4EA")), BorderThickness = new Thickness(1) });
        return panel;
    }

    private static TextBlock Hint(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap, Foreground = new SolidColorBrush(Color.Parse("#43536A")) };
    private static TextBox Input(string value = "", bool multiline = false) => new() { Text = value, MinWidth = 100,
        AcceptsReturn = multiline, MinHeight = multiline ? 90 : 34, TextWrapping = multiline ? TextWrapping.Wrap : TextWrapping.NoWrap };
    private static TextBox Readout(int height = 140) => new() { IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
        MinHeight = height, MaxHeight = 350, FontSize = 12 };
    private static CheckBox Check(string label, bool value = false) => new() { Content = Hint(label), IsChecked = value };
    private static ComboBox Choices(params string[] choices) => new() { ItemsSource = choices, SelectedIndex = choices.Length > 0 ? 0 : -1,
        HorizontalAlignment = HorizontalAlignment.Stretch, MinWidth = 130 };
    private static string Choice(ComboBox control) => control.SelectedItem?.ToString() ?? "";
    private static string Text(TextBox control) => (control.Text ?? "").Trim();
    private static void Field(Panel parent, string label, Control control)
    {
        AdaptiveName(control, label);
        var group = new StackPanel { Spacing = 4 }; group.Children.Add(Hint(label)); group.Children.Add(control); parent.Children.Add(group);
    }
    private static WrapPanel Row(Panel parent) { var row = new WrapPanel { Orientation = Orientation.Horizontal }; parent.Children.Add(row); return row; }
    private Button Action(Panel parent, string label, Func<Task> handler, Func<bool>? enabled = null)
    {
        var button = new Button { Content = label, Padding = new Thickness(12, 8), Margin = new Thickness(0, 3, 8, 3) };
        actions.Add((button, enabled ?? (() => ready && !closing)));
        actionHandlers.Add(button, handler);
        button.Click += async (_, _) => { Task operation = RunUiAsync(handler, button); if (probe) aliaProbeAction = operation; await operation; }; parent.Children.Add(button); return button;
    }
    private void RefreshActions()
    {
        reconnectApp.IsVisible = !ready && !connecting && !closing;
        foreach (var (button, enabled) in actions) button.IsEnabled = !inFlightActions.Contains(button) && enabled();
        RefreshIntelligencePreferenceAvailability();
        RefreshBehaviorAvailability();
        RefreshCorrectionAvailability();
        RefreshMlProvisioningAvailability();
        RefreshAliaAvailability();
        runCostPanel.IsEnabled = ready && !closing && !savingSettings && !changingRun && !RunIsBusy(activeRun)
            && !activeRun.Flag("configuration_update_pending") && !selectedRun.Flag("configuration_update_pending");
        RefreshWorkspaceAvailability();
    }
    private static long Integer(TextBox control, string label, long min = 1)
    {
        if (!long.TryParse(Text(control), NumberStyles.Integer, CultureInfo.InvariantCulture, out long value) || value < min)
            throw new InvalidOperationException($"{label} must be a whole number of at least {min}.");
        return value;
    }
    private static double Number(TextBox control, string label, double min = 0)
    {
        if (!double.TryParse(Text(control), NumberStyles.Float, CultureInfo.InvariantCulture, out double value) || !double.IsFinite(value) || value < min)
            throw new InvalidOperationException($"{label} must be a number of at least {min}.");
        return value;
    }
    private static string RequireFile(TextBox input, string description)
    {
        string path = Text(input);
        if (!File.Exists(path)) throw new InvalidOperationException($"Choose an existing {description}.");
        return Path.GetFullPath(path);
    }
    private async Task<string[]> PickFilesAsync(string title, string[]? patterns = null, bool multiple = false)
    {
        var options = new FilePickerOpenOptions { Title = title, AllowMultiple = multiple };
        if (patterns is not null) options.FileTypeFilter = [new FilePickerFileType("Supported files") { Patterns = patterns }];
        var files = await StorageProvider.OpenFilePickerAsync(options);
        return files.Select(file => file.TryGetLocalPath() ?? throw new InvalidOperationException("Choose a local file that the private engine can read.")).ToArray();
    }
    private async Task BrowseFileAsync(TextBox destination, string title, params string[] patterns)
    { string[] files = await PickFilesAsync(title, patterns); if (files.Length > 0) destination.Text = files[0]; }
    private async Task<string?> PickFolderAsync(string title)
    {
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions { Title = title });
        return folders.FirstOrDefault()?.TryGetLocalPath();
    }
    private async Task BrowseFolderAsync(TextBox destination, string title)
    { string? path = await PickFolderAsync(title); if (path is not null) destination.Text = path; }
    private async Task<string?> SavePathAsync(string title, string name, string extension)
    {
        var file = await StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions { Title = title, SuggestedFileName = name,
            DefaultExtension = extension, ShowOverwritePrompt = true });
        return file?.TryGetLocalPath();
    }
    private void FileField(Panel panel, string label, TextBox input, bool directory = false, params string[] patterns)
    {
        Field(panel, label, input);
        Action(Row(panel), "Browse…", () => directory ? BrowseFolderAsync(input, label) : BrowseFileAsync(input, label, patterns));
    }
    private static void OpenLocal(string path)
    {
        if (!File.Exists(path) && !Directory.Exists(path)) throw new InvalidOperationException("The saved file or folder is no longer available.");
        Process.Start(new ProcessStartInfo(Path.GetFullPath(path)) { UseShellExecute = true });
    }
    private async Task<bool> ConfirmAsync(string title, string message)
    {
        var dialog = new Window { Title = title, Width = Math.Min(630, Bounds.Width), MaxHeight = Math.Max(240, Bounds.Height * .85), SizeToContent = SizeToContent.Height, CanResize = true,
            WindowStartupLocation = WindowStartupLocation.CenterOwner };
        var content = new StackPanel { Margin = new Thickness(22), Spacing = 15 };
        content.Children.Add(Hint(message)); var buttons = Row(content);
        var cancel = new Button { Content = "Cancel", Margin = new Thickness(0, 0, 8, 0) };
        var confirm = new Button { Content = "Continue" };
        cancel.Click += (_, _) => dialog.Close(false); confirm.Click += (_, _) => dialog.Close(true);
        cancel.IsCancel = true;
        buttons.Children.Add(cancel); buttons.Children.Add(confirm); dialog.Content = new ScrollViewer { Content = content };
        dialog.RequestedThemeVariant = RequestedThemeVariant;
        dialog.Background = WsColor(Palette.Background); dialog.Foreground = WsColor(Palette.Text);
        dialog.FlowDirection = FlowDirection;
        ApplyVisualTree(content);
        return await dialog.ShowDialog<bool>(this);
    }
}
