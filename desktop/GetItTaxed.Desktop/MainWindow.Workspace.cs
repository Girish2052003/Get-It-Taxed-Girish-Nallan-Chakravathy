using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Automation;
using Microsoft.Win32;
using Element = System.Windows.FrameworkElement;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Automation;
using Element = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

// Both native applications use these same controls, input checks and commands.
// The engine returns data only. It never specifies callbacks, URLs or markup.
public partial class MainWindow
{
#if !WINDOWS
    private readonly StackPanel workspacePanel = new();
#endif
    private readonly TextBox wsSource = new(), wsPrompt = new(), wsMetric = new(), wsDimension = new(),
        wsFilter = new(), wsDateColumn = new(), wsHorizon = new(), wsScenario = new(), wsConfidence = new(),
        wsStart = new(), wsEnd = new(), wsPriorStart = new(), wsPriorEnd = new(), wsSearch = new();
    private readonly ComboBox wsFrequency = new(), wsMode = new();
    private const string RowCountMetric = "Count of rows";
    private readonly CheckBox wsCountRows = new() { Content = "Count data rows" };
    private readonly StackPanel wsResults = new(), wsConversation = new(), wsSettings = new(), wsSuggestions = new();
    private readonly Expander wsPreferences = new(), wsHistory = new();
    private readonly TextBlock wsStatus = new(), wsModeHint = new();
    private Button wsCancel = null!;
    private bool wsRunning;
    private Button wsAnalyze = null!, wsPredict = null!, wsSend = null!;
    private JsonObject wsConfig = new(), wsLast = new();
    private bool workspaceBusy, wsLoading, wsBuilt;
    private Task? wsProbeClick;
    private int wsModeIndex;
    private string WorkspaceMode => AuditModes[wsModeIndex].Id;
    private JsonObject WsEffective => wsConfig["effective"] as JsonObject ?? new();
    private static string WsText(TextBox box) => (box.Text ?? "").Trim();
    private static string WsValue(JsonNode? value) => value?.ToString() ?? "—";
    private static SolidColorBrush WsColor(string hex) =>
#if WINDOWS
        new((Color)ColorConverter.ConvertFromString(hex));
#else
        new(Color.Parse(hex));
#endif
    private static void WsVisible(Element node, bool visible)
    {
#if WINDOWS
        node.Visibility = visible ? Visibility.Visible : Visibility.Collapsed;
#else
        node.IsVisible = visible;
#endif
    }
    private static WrapPanel WsRow(Panel host)
    {
        var row = new WrapPanel { Margin = new Thickness(0, 3, 0, 3) };
        host.Children.Add(row);
        return row;
    }
    private static StackPanel WsCard(Panel host)
    {
        var panel = new StackPanel();
        host.Children.Add(new Border { Background = Brushes.White, CornerRadius = new CornerRadius(12),
            BorderBrush = WsColor("#D7E3E4"), BorderThickness = new Thickness(1),
            Padding = new Thickness(18), Margin = new Thickness(0, 0, 0, 12), Child = panel });
        return panel;
    }
    private static TextBlock WsLabel(Panel host, string label, int size = 0)
    {
        var block = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 8, 5) };
        block.Tag = size;
        if (size > 0) { block.FontSize = size; block.FontWeight =
#if WINDOWS
            FontWeights.SemiBold;
#else
            FontWeight.SemiBold;
#endif
        }
        host.Children.Add(block);
        return block;
    }
    private static TextBlock WsField(Panel host, string label, Element control, int width = 0)
    {
        var box = new StackPanel { Margin = new Thickness(0, 4, 10, 4) };
        if (width > 0) box.Width = width;
        var caption = WsLabel(box, label);
        control.HorizontalAlignment = HorizontalAlignment.Stretch;
        AutomationProperties.SetName(control, label);
        box.Children.Add(control);
        host.Children.Add(box);
        return caption;
    }
    private Button WsButton(Panel panel, string label, Func<Task> command, bool accent = false)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 4, 8, 4), Padding = new Thickness(12, 7, 12, 7) };
        if (accent)
        {
#if WINDOWS
            button.Style = (Style)FindResource("PrimaryButton");
#endif
            button.Background = WsColor("#096658"); button.Foreground = Brushes.White;
        }
        button.Click += async (_, _) =>
        {
            if (!button.IsEnabled || closing) return;
            button.IsEnabled = false;
            Task operation = GuardWorkspaceAsync(command);
            if (IntelligenceProbe) wsProbeClick = operation;
            try { await operation; }
            finally
            {
                button.IsEnabled = !ReferenceEquals(button, wsRuntimeUndo) || wsConfig.Flag("runtime_undo_available");
                RefreshWorkspaceAvailability();
            }
        };
        panel.Children.Add(button);
        return button;
    }
    private async Task GuardWorkspaceAsync(Func<Task> action)
    {
        try { await action(); }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        {
#if WINDOWS
            string message = UserMessage(exception);
#else
            string message = SafeMessage(exception);
#endif
            wsStatus.Text = message;
            ShowNotice(message, true);
            if (exception is EngineException { Code: "ValueError" } &&
                (message.StartsWith("Multiple possible dates.", StringComparison.Ordinal)
                 || message.StartsWith("Invalid or ambiguous date at ", StringComparison.Ordinal)))
            {
                wsDateWarning.Text = message;
                WsVisible(wsDateWarning, true);
                RevealEventDateFields();
            }
        }
    }
    private Task WsBrowse(TextBox input, bool folder = false)
    {
#if WINDOWS
        return folder ? PickFolderAsync(input, "Choose business data") : PickFileAsync(input, "Choose a local file", "All files|*.*");
#else
        return folder ? BrowseFolderAsync(input, "Choose business data") : BrowseFileAsync(input, "Choose a local file", "*");
#endif
    }
    private Task<string?> WsPath(string fileName, string extension)
    {
#if WINDOWS
        var dialog = new SaveFileDialog { Title = "Choose a new file", FileName = fileName, DefaultExt = "." + extension, Filter = $"{extension} files|*.{extension}" };
        return Task.FromResult(dialog.ShowDialog(this) is true ? dialog.FileName : null);
#else
        return SavePathAsync("Choose a new file", fileName, extension);
#endif
    }
    private Task<bool> WsConfirm(string message)
    {
#if WINDOWS
        return Task.FromResult(MessageBox.Show(this, message, "Confirm changes", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes);
#else
        return ConfirmAsync("Confirm changes", message);
#endif
    }

    private void BuildWorkspace()
    {
        wsCancel = WsButton(workspacePanel, "Cancel workspace calculation", async () =>
        {
            await RequestAsync("workspace.cancel", new());
            if (wsRunning) wsStatus.Text = "Cancellation requested. Waiting for the engine to finish.";
        });
        var composer = WsCard(workspacePanel);
        WsLabel(composer, "What would you like to explore?", 26);
        var modeRow = WsRow(composer);
        wsMode.ItemsSource = AuditModes.Select(item => item.Label).ToArray();
        wsMode.SelectedIndex = 0;
        WsField(modeRow, "Workspace mode", wsMode, 265);
        wsModeHint.MaxWidth = 440; wsModeHint.TextWrapping = TextWrapping.Wrap;
        wsModeHint.Margin = new Thickness(0, 13, 0, 0); modeRow.Children.Add(wsModeHint);
        wsModeHint.Text = AuditModes[0].Description;
        wsMode.SelectionChanged += async (_, _) =>
        {
            if (!wsLoading && wsMode.SelectedIndex >= 0 && wsMode.SelectedIndex != wsModeIndex)
                await GuardWorkspaceAsync(() => ChangeWorkspaceModeAsync(wsMode.SelectedIndex));
        };
        WsField(composer, "Local file or folder   ·   use raw data without a template", wsSource);
        var sourceActions = WsRow(composer);
        WsButton(sourceActions, "Choose file", () => WsBrowse(wsSource));
        WsButton(sourceActions, "Choose folder", () => WsBrowse(wsSource, true));
        WsButton(sourceActions, "Prepare an audit", async () =>
        {
            var folder = WsText(wsSource);
            if (folder.Length > 0 && !Directory.Exists(folder))
                throw new UserInputException("Choose the folder containing your evidence before transferring it to an audit.");
#if WINDOWS
            var destination = SourcePath;
            if (AuditOwnsWorkspace) throw new UserInputException("Wait for the current audit to finish.");
#else
            var destination = sourcePath;
            if (RunIsBusy(activeRun)) throw new UserInputException("Wait for the current audit to finish.");
#endif
            if (folder.Length > 0 && WsText(destination).Length > 0 && folder != WsText(destination)
                && !await WsConfirm("Replace the source folder in your draft audit?")) return;
            if (folder.Length > 0) destination.Text = folder;
            await NavigateBehaviorPageAsync("Audit");
            auditModeButtons[WorkspaceMode].IsChecked = true;
        });
        WsButton(sourceActions, "Capabilities", ShowCapabilitiesAsync);
        WsButton(sourceActions, "Settings", () => { wsPreferences.IsExpanded = true; wsPreferences.BringIntoView(); wsSearch.Focus(); return Task.CompletedTask; });
        wsPrompt.AcceptsReturn = true; wsPrompt.TextWrapping = TextWrapping.Wrap;
        wsPrompt.MinHeight = 64; wsPrompt.MaxHeight = 150;
        WsField(composer, "Ask about the data   ·   try “Compare this quarter with the previous quarter”", wsPrompt);
        var buttons = WsRow(composer);
        wsSend = WsButton(buttons, "Send", () => SubmitWorkspaceAsync("ask"), true);
        wsPrompt.KeyDown += async (_, args) =>
        {
#if WINDOWS
            if (args.Key != System.Windows.Input.Key.Enter || !System.Windows.Input.Keyboard.Modifiers.HasFlag(System.Windows.Input.ModifierKeys.Control)) return;
#else
            if (args.Key != Avalonia.Input.Key.Enter || !args.KeyModifiers.HasFlag(Avalonia.Input.KeyModifiers.Control)) return;
#endif
            args.Handled = true;
            if (wsSend.IsEnabled) await GuardWorkspaceAsync(() => SubmitWorkspaceAsync("ask"));
        };
        wsAnalyze = WsButton(buttons, "Analyze", () => SubmitWorkspaceAsync("analytics"));
        wsPredict = WsButton(buttons, "Forecast", () => SubmitWorkspaceAsync("forecast"));
        WsButton(buttons, "Review audits", () => ShowAuditsAsync(""));
        WsButton(buttons, "Clear inputs", () =>
        {
            foreach (var box in new[] { wsSource, wsPrompt, wsDimension, wsMetric, wsFilter, wsDateColumn, wsStart, wsEnd, wsPriorStart, wsPriorEnd }) box.Text = "";
            ClearWorkspaceResults(); ClearAnalysisOptions(); LoadWorkspaceOverrides(); wsStatus.Text = "Inputs cleared. Saved conversation history has its own delete control.";
            return Task.CompletedTask;
        });
        wsSource.TextChanged += (_, _) =>
        {
            wsAccountingSign.SelectedIndex = 0;
            wsDateColumn.Text = ""; wsDateFormat.SelectedIndex = 0;
            ClearWorkspaceResults(); wsStatus.Text = "";
        };
        var measure = WsRow(composer);
        AutomationProperties.SetName(wsCountRows, "Count data rows");
        measure.Children.Add(wsCountRows);
        WsLabel(measure, "Count each retained detail row once. Try “Count rows” or “Forecast row count for the next six months”.").MaxWidth = 570;
#if WINDOWS
        wsCountRows.Checked += (_, _) => wsMetric.IsEnabled = false;
        wsCountRows.Unchecked += (_, _) => wsMetric.IsEnabled = true;
#else
        wsCountRows.IsCheckedChanged += (_, _) => wsMetric.IsEnabled = wsCountRows.IsChecked != true;
#endif
        BuildEventDateFields(composer);
        var options = new StackPanel();
        composer.Children.Add(new Expander { Header = "Measures, filters, comparisons and what-if assumptions", Content = options });
        options.Children.Add(wsSuggestions);
        var fields = WsRow(options);
        WsField(fields, "Measure column", wsMetric, 185); WsField(fields, "Group by column", wsDimension, 185);
        WsField(fields, "Keep group value", wsFilter, 165);
        WsLabel(options, "Leave columns blank for automatic discovery. Row counting ignores the measure column and needs duplicate handling set to retain. A group filter requires a grouping column.");
        var comparison = WsRow(options);
        WsField(comparison, "Current start", wsStart, 152); WsField(comparison, "Current end", wsEnd, 152);
        WsField(comparison, "Earlier start", wsPriorStart, 152); WsField(comparison, "Earlier end", wsPriorEnd, 152);
        WsLabel(options, "For a custom comparison enter all four dates as YYYY-MM-DD.");
        wsFrequency.ItemsSource = ForecastIntervals; wsFrequency.SelectedItem = "auto";
        BuildAnalysisOptions(options);
        var forecastRow = WsRow(options);
        WsField(forecastRow, "Output frequency", wsFrequency, 165); WsField(forecastRow, "Periods ahead · 0 auto", wsHorizon, 165);
        WsField(forecastRow, "Interval (%)", wsConfidence, 145); WsField(forecastRow, "Scenario change (%)", wsScenario, 175);
        BuildCalendarControls(options);
        BuildDecisionOptions(options);
        BuildRecognition(composer);
        WsButton(WsRow(options), "Restore saved assumptions", () => { LoadWorkspaceOverrides(); return Task.CompletedTask; });
        wsStatus.TextWrapping = TextWrapping.Wrap; wsStatus.Margin = new Thickness(0, 8, 0, 4);
        composer.Children.Add(wsStatus);
        workspacePanel.Children.Add(wsResults);
        wsHistory.Header = "Conversation history"; wsHistory.Content = wsConversation;
        workspacePanel.Children.Add(wsHistory);
        BuildWorkspaceSettings();
        wsBuilt = true;
        RefreshWorkspaceAvailability();
    }

    private void RefreshWorkspaceAvailability()
    {
        if (!wsBuilt) return;
        foreach (var child in workspacePanel.Children.OfType<Element>())
            child.IsEnabled = ready && !closing && !(savingWorkspace && ReferenceEquals(child, adaptiveSettingsHost)) && (!workspaceBusy || ReferenceEquals(child, wsCancel) ||
                (wsRunning && ReferenceEquals(child, adaptiveSettingsHost)));
        WsVisible(wsCancel, wsRunning);
#if WINDOWS
        bool available = CanRunIdleOperation;
#else
        bool available = AliaIdle;
#endif
        wsSend.IsEnabled = wsAnalyze.IsEnabled = wsPredict.IsEnabled = available && wsConfig.ContainsKey("effective");
    }
    private void SetWorkspaceBusy(bool busy)
    {
        workspaceBusy = busy;
#if WINDOWS
        RefreshAvailability();
#else
        RefreshActions();
#endif
    }
    private void ClearWorkspaceResults()
    {
        wsDateWarning.Text = ""; WsVisible(wsDateWarning, false);
        wsDateEvidence = null; wsDateReview = null; wsDateBasis = null;
        ClearAdaptiveComponents(); wsAuditId = null; wsResults.Children.Clear(); wsSuggestions.Children.Clear(); wsLast = new();
    }
    private static int WsPositive(TextBox box, string label)
    {
        if (!int.TryParse(WsText(box), NumberStyles.None, CultureInfo.InvariantCulture, out int amount) || amount <= 0)
            throw new UserInputException($"{label} needs a positive whole number.");
        return amount;
    }
    private JsonObject BuildWorkspaceRequest(string action, string? export = null)
    {
        var data = new JsonObject { ["mode"] = WorkspaceMode, ["action"] = action, ["source"] = WsText(wsSource),
            ["prompt"] = action == "ask" ? WsText(wsPrompt) : "", ["frequency"] = wsFrequency.SelectedItem?.ToString() ?? "auto" };
        if (action == "ask" && WsText(wsPrompt).Length == 0) throw new UserInputException("Enter a question or choose Analyze or Forecast.");
        if (export is not null) data["export_path"] = export;
        if (action == "ask" && wsAuditId is not null)
            return new JsonObject { ["action"] = action, ["mode"] = WorkspaceMode, ["run_id"] = wsAuditId, ["prompt"] = WsText(wsPrompt) };
        if (wsCountRows.IsChecked == true)
        {
            if (wsDuplicates.SelectedIndex != 0 || WsText(wsOptions["unpivot"]).Length > 0)
                throw new UserInputException("Counting data rows requires retaining duplicates and leaving Unpivot columns blank.");
            if (action != "analytics" && WsText(wsOptions["stock_on_hand"]).Length > 0)
                throw new UserInputException("Clear Stock on hand before forecasting row counts. Use a demand measure for inventory simulations.");
            data["metric"] = RowCountMetric;
        }
        else if (WsText(wsMetric).Length > 0) data["metric"] = WsText(wsMetric);
        foreach (var (key, box) in new[] { ("dimension",wsDimension), ("date_column",wsDateColumn) })
            if (WsText(box).Length > 0) data[key] = WsText(box);
        if (WsText(wsFilter).Length > 0)
        {
            if (WsText(wsDimension).Length == 0) throw new UserInputException("Choose a grouping column to filter on.");
            data["filters"] = new JsonObject { [WsText(wsDimension)] = WsText(wsFilter) };
        }
        if (new[] { wsStart, wsEnd, wsPriorStart, wsPriorEnd }.Any(box => WsText(box).Length > 0))
        {
            foreach (var (key, start, end) in new[] { ("current", wsStart, wsEnd), ("previous", wsPriorStart, wsPriorEnd) })
            {
                if (!DateOnly.TryParseExact(WsText(start), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var first)
                    || !DateOnly.TryParseExact(WsText(end), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var last) || last < first)
                    throw new UserInputException("Enter both date ranges in YYYY-MM-DD order, with the start on or before the end.");
                data[key] = new JsonArray(WsText(start), WsText(end));
            }
        }
        if (action != "analytics")
        {
            data["horizon"] = ReadFuturePeriods(wsHorizon, allowAuto: true);
            int confidence = WsPositive(wsConfidence, "Interval");
            if (confidence >= 100) throw new UserInputException("Interval must be below 100%.");
            data["confidence"] = (confidence / 100m).ToString(CultureInfo.InvariantCulture);
            if (WsText(wsScenario).Length > 0) data["scenario_pct"] = WsText(wsScenario);
        }
        ApplyAnalysisOptions(data, action);
        ApplyCalendarControls(data);
        return data;
    }
    private async Task SubmitWorkspaceAsync(string action, bool export = false)
    {
        if (workspaceBusy || !ready || closing) return;
        if (action == "ask" && !export && await TryWorkspacePreferenceAsync(WsText(wsPrompt))) return;
        var client = engine;
        SetWorkspaceBusy(true);
        try
        {
            string? path = null;
            if (export)
            {
                path = await WsPath("Business-report.xlsx", "xlsx");
                if (path is null) return;
                if (File.Exists(path)) throw new UserInputException("Choose a new workbook name. Existing workbooks are never replaced.");
            }
            if (action == "ask" && !export)
            {
                var query = WsText(wsPrompt);
                if (wsAuditId is null && (query.Contains("audit", StringComparison.OrdinalIgnoreCase) || query.Contains("unresolved", StringComparison.OrdinalIgnoreCase)
                    || query.Contains("annexure", StringComparison.OrdinalIgnoreCase)))
                {
                    await ShowAuditsAsync(query);
                    return;
                }
                if (query.StartsWith("settings", StringComparison.OrdinalIgnoreCase) || query.StartsWith("find setting", StringComparison.OrdinalIgnoreCase))
                {
                    wsSearch.Text = query[(query.StartsWith("settings", StringComparison.OrdinalIgnoreCase) ? 8 : 12)..].Trim();
                    wsPreferences.IsExpanded = true; wsPreferences.BringIntoView();
                    return;
                }
            }
            var input = BuildWorkspaceRequest(action, path);
            wsStatus.Text = "Reading your selection and checking results…";
            ClearWorkspaceResults();
            JsonObject response;
            wsRunning = true; RefreshWorkspaceAvailability();
            try { response = await RequestAsync("workspace.run", input, TimeSpan.FromMinutes(120)); }
            finally { wsRunning = false; }
            if (closing || !ReferenceEquals(client, engine)) return;
            wsLast = response;
            if (response["resolved"] is JsonObject bound)
            {
                wsDimension.Text = bound.Text("dimension", WsText(wsDimension));
                bool count = response["analytics"].Text("metric_type") == "physical_row_count";
                wsCountRows.IsChecked = count;
                if (!count) wsMetric.Text = bound.Text("metric", WsText(wsMetric));
                if (action == "ask" || input.Text("frequency") != "auto")
                    wsFrequency.SelectedItem = bound.Text("frequency", wsFrequency.SelectedItem?.ToString() ?? "auto");
                if (action == "ask" && response["analytics"]?["calendar"] is JsonObject schedule)
                    AdoptRequestedCalendar(schedule);
            }
            if (response.Text("action") == "audit") wsAuditId = input.Text("run_id");
            if (action == "ask" && response["forecast"] is JsonObject { Count: > 0 } projection && projection["settings"] is JsonObject actual)
            {
                wsHorizon.Text = actual.NumberText("horizon", WsText(wsHorizon));
                wsFrequency.SelectedItem = actual.Text("frequency", wsFrequency.SelectedItem?.ToString() ?? "auto");
                if (projection["decisions"]?["scenario_pct"] is JsonValue percentage) wsScenario.Text = percentage.ToString();
            }
            wsStatus.Text = response.Text("message", response.Text("summary"));
            if (response["history"] is JsonArray history) RenderWorkspaceHistory(history);
            RenderWorkspaceResults(response, action);
            ShowPeriodEvidence(response);
            ApplyWorkspaceAppearance();
        }
        finally { SetWorkspaceBusy(false); }
    }
}
