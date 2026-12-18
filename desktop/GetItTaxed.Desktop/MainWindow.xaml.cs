using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow : Window
{
    private readonly Dictionary<string, FrameworkElement> pages;
    private EngineClient? engine;
    private bool ready;
    private bool connecting;
    private bool closing;
    private bool shutdownComplete;
    private string currentPage = "Workspace";
    private readonly bool installationProbe;
    private readonly System.Windows.Threading.DispatcherTimer workspaceTimer = new() { Interval = TimeSpan.FromSeconds(1) };
    private bool pollingWorkspace, applicationNotice;

    public MainWindow() : this(false)
    {
    }

    internal MainWindow(bool smokeTest)
    {
        installationProbe = smokeTest;
        InitializeComponent();
        pages = new()
        {
            ["Workspace"] = workspacePanel,
            ["Audit"] = AuditPage,
            ["History"] = HistoryPage,
            ["Providers"] = ProvidersPage,
            ["Runtime"] = RuntimePage,
            ["Learning"] = LearningPage,
            ["Updates"] = UpdatesPage,
            ["Diagnostics"] = DiagnosticsPage,
            // Append new destinations to retain existing Ctrl+number shortcuts.
            ["Local models"] = LocalModelsPage,
            ["Audit memory"] = AuditMemoryPage,
            ["Connections"] = ConnectionsHost,
        };
        InitializeSettings();
        InitializeLocalModels();
        InitializeAcceptance();
        InitializeMemory();
        InitializeIntelligence();
        InitializeMaintenance();
        InitializeBehavior();
        InitializeCorrections();
        InitializeMlProvisioning();
        InitializeAlia();
        BuildWorkspace();
        BuildAuditDiscovery(AuditDiscoveryHost, TemplatePath);
        foreach (var input in new[] { TemplatePath, SourcePath, PlanPath, extraSourceFolders })
            input.TextChanged += (_, _) => { FirstRowHeadings.IsChecked = false; UpdateHeadingChoice(); };
        LocalPreviewChoice.Checked += (_, _) => UpdateHeadingChoice();
        LocalPreviewChoice.Unchecked += (_, _) => UpdateHeadingChoice();
        BuildResultExport(ResultExportHost);
        BuildScopedCancellation(ScopedCancellationHost, () => activeRun.Text("run_id"));
        InitializeGuide();
        InitializeConnections();
        InitializeBackNavigation();
        InitializeAdaptiveVisuals();
        CaptureAssistantSections();
        RefreshAvailability();
        if (!smokeTest)
        {
            Loaded += Window_Loaded;
            Closing += Window_Closing;
            workspaceTimer.Tick += async (_, _) => await PollWorkspaceAsync();
            workspaceTimer.Start();
            Closed += (_, _) => workspaceTimer.Stop();
        }
    }

    private async void Window_Loaded(object sender, RoutedEventArgs args)
    {
        Loaded -= Window_Loaded;
        ShowPublisherCheck();
        await ConnectAsync();
    }

    private async void Reconnect_Click(object sender, RoutedEventArgs args) => await ConnectAsync();

    private async Task ConnectAsync()
    {
        if (connecting || closing)
        {
            return;
        }
        connecting = true;
        activeRequestRevision++;
        ready = false;
        ConnectionStatus.Text = "Starting…";
        ReconnectButton.Visibility = Visibility.Collapsed;
        RefreshAvailability();
        try
        {
            if (engine is not null)
            {
                await engine.DisposeAsync();
                engine = null;
            }
            if (closing)
            {
                return;
            }

            var client = EngineClient.Start();
            engine = client;
            client.EventReceived += signal => _ = Dispatcher.InvokeAsync(() =>
            {
                if (ReferenceEquals(engine, client) && !closing)
                {
                    ApplyEngineEvent(signal);
                }
            });
            client.Disconnected += message => _ = Dispatcher.InvokeAsync(() =>
            {
                if (ReferenceEquals(engine, client) && !closing)
                {
                    SetDisconnected(message);
                }
            });

            JsonObject hello = await client.RequestAsync("hello");
            if (hello.Number("protocol") != 1)
            {
                throw new EngineException("protocol_version", "This desktop app requires audit engine protocol 1.");
            }
            JsonObject reply = await client.RequestAsync("settings.get");
            LoadSettings(reply["settings"] as JsonObject
                ?? throw new EngineException("settings_response", "The audit engine did not provide settings."));
            if (closing)
            {
                return;
            }
            ready = true;
            behaviorLoaded = false; behaviorScope = ""; behaviorPending.Clear(); behaviorRevision++;
            ConnectionStatus.Text = "Ready";
            InstalledVersion.Text = $"Installed version {hello.Text("version", "unknown")}";
            NoticeBar.Visibility = Visibility.Collapsed;
            CompleteLauncherHandoff(hello.Text("version"));
            RefreshAvailability();
            if (activeRunId is not null)
            {
                await ExecuteUiAsync(() => RefreshRunAsync(activeRunId));
            }
            if (currentPage == "History")
            {
                await ExecuteUiAsync(() => RefreshHistoryAsync());
            }
            if (currentPage == "Learning") await ExecuteUiAsync(() => RefreshIntelligenceAsync());
            await LoadSelectedToolsAsync();
            await PollBehaviorAsync();
            ApplyMlProvisioningStatus(await RequestAsync("intelligence.provisioning.status"));
            aliaDraftLoaded = false; aliaLoaded = false; await PollAliaAsync(true);
            await ExecuteUiAsync(LoadWorkspaceAsync);
            await ExecuteUiAsync(RegisterAssistantDesktopAsync);
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (engine is not null)
            {
                await engine.DisposeAsync();
                engine = null;
            }
            if (launcherReadyEvent is not null)
            {
                // A failed activation must release its files before recovery.
                closing = shutdownComplete = true;
                DisposeCredentialDrafts();
                Close();
                return;
            }
            if (!closing)
            {
                SetDisconnected(UserMessage(exception));
            }
        }
        finally
        {
            connecting = false;
        }
        if (ready && !closing) await MaybeCheckUpdatesAsync(startup: true);
        if (ready && !closing && requiredVersion is null && !installationProbe)
            _ = ExecuteUiAsync(connections.CheckAsync);
    }

    private async Task PollWorkspaceAsync()
    {
        if (!ready || closing || pollingWorkspace || refreshingApp || maintenanceBusy) return;
        pollingWorkspace = true;
        bool checkingAudit = TrackedAuditActive;
        try
        {
            if (activeRunId is not null && RunIsBusy(activeRun))
                await RefreshRunAsync(activeRunId, refreshHistoryDetails: currentPage == "History", compact: true);
            else if (historyRun is not null && RunIsBusy(historyRun)) await LoadHistoryDetailsAsync(historyRun.Text("run_id"));
            checkingAudit = false;
            if (currentPage == "Learning") await PollIntelligenceAsync();
            await PollBehaviorAsync();
            await PollMlProvisioningAsync();
            await PollAliaAsync();
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (!closing) ShowNotice(UserMessage(exception), error: true, applicationWide: checkingAudit || !ready);
        }
        finally { pollingWorkspace = false; OfferUpdateWhenIdle(); }
    }

    private void SetDisconnected(string message)
    {
        ready = false;
        connections.Offline();
        if (requiredVersion is null) ShowUpdatePanel(false);
        else PublisherFailure(message);
        ClearAssistantResult();
        ConnectionStatus.Text = "Disconnected";
        NetworkStatus.Text = "";
        ReconnectButton.Visibility = Visibility.Visible;
        ShowNotice(message, error: true, applicationWide: true);
        RefreshAvailability();
    }

    private Task<JsonObject> RequestAsync(string method, JsonObject? parameters = null, TimeSpan? timeout = null)
    {
        if (!ready || engine is null || closing)
        {
            throw new EngineException("engine_closed", "Connect to the audit engine to continue.");
        }
        return ObserveBehaviorRequestAsync(engine, method, parameters, timeout);
    }

    private async Task ExecuteUiAsync(Func<Task> action, Button? button = null)
    {
        if (closing)
        {
            return;
        }
        if (button is not null)
        {
            button.IsEnabled = false;
        }
        bool auditAction = currentPage is "Audit" or "History";
        try
        {
            await action();
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (!closing)
            {
                ShowNotice(UserMessage(exception), error: true, applicationWide: !ready || (auditAction && AuditOwnsWorkspace));
            }
        }
        finally
        {
            RefreshAvailability();
        }
    }

    private static bool IsUiException(Exception exception) =>
        exception is EngineException or IOException or UnauthorizedAccessException
            or ArgumentException or Win32Exception or InvalidOperationException;

    private string UserMessage(Exception exception) => exception switch
    {
        EngineException or UserInputException => RedactKeys(exception.Message),
        UnauthorizedAccessException => "The selected location could not be accessed.",
        IOException => "The selected file or location could not be opened.",
        ArgumentException => "A supplied file path or setting is invalid.",
        Win32Exception => "Windows could not open the selected item.",
        _ => "The requested action could not be completed.",
    };

    private void ShowNotice(string message, bool error = false, bool applicationWide = false)
    {
        applicationNotice = applicationWide;
        VisualAlerts.ScrollToHome();
        visualError = error;
        NoticeSeverity.Visibility = error ? Visibility.Visible : Visibility.Collapsed;
        NoticeSeverity.Foreground = WsColor(Palette.Warning);
        NoticeText.Text = message;
        NoticeText.Foreground = WsColor(error ? Palette.Warning : Palette.Text);
        NoticeBar.Visibility = message.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    private void DismissNotice_Click(object sender, RoutedEventArgs args) => NoticeBar.Visibility = Visibility.Collapsed;

    private async void Navigate_Checked(object sender, RoutedEventArgs args)
    {
        if (sender is not RadioButton { Tag: string page } || currentPage == page)
        {
            return;
        }
        var previous = TrackPageChange(page);
        foreach (var (name, view) in pages)
        {
            view.Visibility = name == page ? Visibility.Visible : Visibility.Collapsed;
        }
        currentPage = page;
        ResetGuide();
        assistantSection = "";
        PublishAssistantView();
        if (ready && !applicationNotice) NoticeBar.Visibility = Visibility.Collapsed;
        BehaviorNavigated(page);
        UpdateBackButton();
        if (previous is null) ContentScroller.ScrollToHome();
        else
        {
            ContentScroller.ScrollToHorizontalOffset(previous.Left);
            ContentScroller.ScrollToVerticalOffset(previous.Top);
        }
        ApplyAdaptiveVisuals(); AnimateNavigation();
        if (page == "Connections" && ready && !installationProbe) await connections.OnVisitAsync();
        if (page == "History" && ready)
        {
            await ExecuteUiAsync(() => RefreshHistoryAsync(), RefreshHistoryButton);
        }
        if (page == "Learning" && ready) await ExecuteUiAsync(() => RefreshIntelligenceAsync());
        await LoadSelectedToolsAsync();
        if (ready && !installationProbe) _ = PollBehaviorAsync();
    }

    private async Task LoadSelectedToolsAsync()
    {
        if (!ready || closing) return;
        // Opening and closing the compact menu changes visibility, but must
        // never start a fresh model catalogue request or hardware measurement.
        if (currentPage == "Providers") QueueModelDiscovery(catalogue: true);
        else if (currentPage == "Runtime" && !measuringHardware)
            await ExecuteUiAsync(RefreshHardwareRecommendationAsync);
        // Loading these pages only reads local state. Their changes require
        // a separate user action and the existing idle / settings guards.
        if (currentPage == "Local models" && !localModelsBusy && !readingLocalRecommendations && !readingLocalPage)
        {
            readingLocalPage = true;
            RefreshLocalModelsAvailability();
            try { await ExecuteUiAsync(RefreshLocalModelsAsync); }
            finally { readingLocalPage = false; RefreshLocalModelsAvailability(); }
        }
        else if (currentPage == "Audit memory" && !memoryBusy && !readingMemoryPage)
        {
            readingMemoryPage = true;
            RefreshMemoryAvailability();
            try { await ExecuteUiAsync(RefreshMemoryAsync); }
            finally { readingMemoryPage = false; RefreshMemoryAvailability(); }
        }
    }

    private void RefreshAvailability()
    {
        RefreshAuditAvailability();
        RefreshSettingsAvailability();
        RefreshMaintenanceAvailability();
        RefreshLocalModelsAvailability();
        RefreshAcceptanceAvailability();
        RefreshMemoryAvailability();
        RefreshIntelligenceAvailability();
        RefreshBehaviorAvailability();
        RefreshCorrectionAvailability();
        RefreshMlProvisioningAvailability();
        RefreshAliaAvailability();
        RefreshWorkspaceAvailability();
    }

    private async void Window_Closing(object? sender, CancelEventArgs args)
    {
        if (shutdownComplete)
        {
            return;
        }
        args.Cancel = true;
        if (closing || flushingProviderEdits || !AllowDesktopExit())
        {
            return;
        }
        QueueBehavior("duration", behaviorPage, duration: Environment.TickCount64 - behaviorEnteredAt);
        await FlushProviderEditsAsync();
        closing = true;
        // Even a disconnected engine can complete shutdown synchronously.
        // Leave the original Closing event before calling Close again.
        await System.Windows.Threading.Dispatcher.Yield();
        await CloseBehaviorAsync();
        try
        {
            await StopEngineAsync();
        }
        finally
        {
            shutdownComplete = true;
            DisposeCredentialDrafts();
            Close();
        }
    }

    private async Task StopEngineAsync()
    {
        if (engine is { } client)
        {
            ready = false;
            engine = null;
            await client.DisposeAsync();
        }
    }

    private static void OpenLocalItem(string path, bool directory)
    {
        if (string.IsNullOrWhiteSpace(path) || !(directory ? Directory.Exists(path) : File.Exists(path)))
        {
            throw new UserInputException(directory ? "This output folder is unavailable." : "This report file is unavailable.");
        }
        Process.Start(new ProcessStartInfo(Path.GetFullPath(path)) { UseShellExecute = true })?.Dispose();
    }
}
