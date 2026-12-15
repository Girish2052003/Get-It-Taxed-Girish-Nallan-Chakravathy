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
    private readonly Expander wsPreferences = new(), wsHistory = new(), wsTools = new();
    private readonly WrapPanel wsQuestionExamples = new(), wsShortcuts = new();
    private TextBlock wsPromptHint = null!, wsSourceName = null!;
    private readonly TextBlock wsPlaceholder = new() { Margin = new Thickness(14, 11, 14, 0),
        IsHitTestVisible = false, TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Top };
    private Button wsAttach = null!, wsPickFolder = null!, wsRemove = null!, wsPast = null!, wsOpenTools = null!;
    private Button wsCountExample = null!, wsForecastExample = null!, wsIssuesExample = null!, wsEvidenceExample = null!;
    private readonly TextBlock wsStatus = new(), wsModeHint = new();
    private Button wsCancel = null!;
    private bool wsRunning;
    private Button wsAnalyze = null!, wsPredict = null!, wsSend = null!;
    private JsonObject wsConfig = new(), wsLast = new();
    private bool workspaceBusy, wsLoading, wsBuilt;
    private Task? wsProbeClick;
    private int wsModeIndex;
    private string WorkspaceMode => AuditModes[wsModeIndex].Id;
    private static string[] WorkspaceModeNames => AuditModes.Select(item => item.Id switch
    {
        "deterministic" => "Local rules", "hybrid" => "With AI help", "agentic" => "AI-led", _ => item.Label
    }).ToArray();
    private JsonObject WsEffective => wsConfig["effective"] as JsonObject ?? new();
    private static string WsText(TextBox box) => (box.Text ?? "").Trim();
    private static string WsValue(JsonNode? value) => value?.ToString() ?? "—";
    private static SolidColorBrush WsColor(string hex)
    {
#if WINDOWS
        // WPF can seal a deferred resource the first time a TextBlock draws it.
        // Complete that work now, before any control inherits this brush. Theme
        // changes replace whole brushes, so their contents never need to change.
        var color = new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
        color.Freeze();
        return color;
#else
        return new(Color.Parse(hex));
#endif
    }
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
            BorderBrush = WsColor("#D7DDF2"), BorderThickness = new Thickness(1),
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
            button.Background = WsColor(BrandAccent); button.Foreground = Brushes.White;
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
        var home = new StackPanel { MaxWidth = 760 };
        workspacePanel.Children.Add(home);
        var composer = BuildComposerSurface(home);
        composer.Children.Add(wsQuestionScopeHost);
        wsPrompt.AcceptsReturn = true; wsPrompt.TextWrapping = TextWrapping.Wrap;
        wsPrompt.MinHeight = 68; wsPrompt.MaxHeight = 164;
        wsPrompt.VerticalContentAlignment = VerticalAlignment.Top;
        AutomationProperties.SetName(wsPrompt, "Ask a question. Enter to send, Shift and Enter for a new line.");
        var input = new Grid();
        input.Children.Add(wsPrompt);
        input.Children.Add(wsPlaceholder);
        composer.Children.Add(input);

        var actions = ComposerRow();
        composer.Children.Add(actions);
        var buttons = WsRow(actions);
        wsAttach = WsButton(buttons, "Add file", () => WsBrowse(wsSource));
        wsPickFolder = WsButton(buttons, "Add folder", () => WsBrowse(wsSource, true));
        wsRemove = WsButton(wsAttachment, "Remove", () =>
        {
            if (wsAuditId is not null) ClearWorkspaceResults();
            else wsSource.Text = "";
            wsStatus.Text = "";
            wsPrompt.Focus();
            return Task.CompletedTask;
        });
        Grid.SetColumn(wsRemove, 1);
        wsMode.ItemsSource = WorkspaceModeNames;
        wsMode.SelectedIndex = 0;
        wsMode.Margin = new Thickness(0, 4, 8, 4);
        wsMode.VerticalAlignment = VerticalAlignment.Center;
        AutomationProperties.SetName(wsMode, "How to check your data");
        buttons.Children.Add(wsMode);
        wsMode.SelectionChanged += async (_, _) =>
        {
            if (!wsLoading && wsMode.SelectedIndex >= 0 && wsMode.SelectedIndex != wsModeIndex)
                await GuardWorkspaceAsync(() => ChangeWorkspaceModeAsync(wsMode.SelectedIndex));
        };
        wsSend = WsButton(actions, "Send", () => SubmitWorkspaceAsync("ask"), true);
        Grid.SetColumn(wsSend, 1);
        wsSend.MinWidth = 76;
        wsSend.HorizontalContentAlignment = HorizontalAlignment.Center;
        wsSend.VerticalContentAlignment = VerticalAlignment.Center;
        wsSend.Margin = new Thickness(0, 7, 0, 7);
        wsSend.VerticalAlignment = VerticalAlignment.Bottom;
#if WINDOWS
        wsPrompt.PreviewKeyDown += async (_, args) =>
        {
            if (args.Key != System.Windows.Input.Key.Enter ||
                (System.Windows.Input.Keyboard.Modifiers & ~System.Windows.Input.ModifierKeys.Control) != 0) return;
#else
        wsPrompt.AddHandler(Avalonia.Input.InputElement.KeyDownEvent, async (_, args) =>
        {
            if (args.Key != Avalonia.Input.Key.Enter || (args.KeyModifiers & ~Avalonia.Input.KeyModifiers.Control) != 0) return;
#endif
            args.Handled = true;
            if (wsSend.IsEnabled && !workspaceBusy && WsText(wsPrompt).Length > 0)
                await GuardWorkspaceAsync(() => SubmitWorkspaceAsync("ask"));
#if WINDOWS
        };
#else
        }, Avalonia.Interactivity.RoutingStrategies.Tunnel);
#endif
        wsPrompt.TextChanged += (_, _) => RefreshComposerContext();
        wsPrompt.GotFocus += (_, _) => WsVisible(wsPlaceholder, false);
        wsPrompt.LostFocus += (_, _) => WsVisible(wsPlaceholder, string.IsNullOrEmpty(wsPrompt.Text));
        void ResetSourceOptions()
        {
            ClearAdditionalMeasureDraft();
            wsAccountingSign.SelectedIndex = 0;
            wsDateColumn.Text = ""; wsDateFormat.SelectedIndex = 0;
            ClearWorkspaceResults(); wsStatus.Text = "";
        }
#if WINDOWS
        wsSource.TextChanged += (_, _) => { ClearPreviousGrouping(); ResetSourceOptions(); };
#else
        // Avalonia queues TextChanged. Clear file-specific choices synchronously
        // so an immediate calculation cannot use the previous file's signs or dates.
        wsSource.PropertyChanged += (_, change) =>
        {
            if (change.Property == TextBox.TextProperty) { ClearPreviousGrouping(); ResetSourceOptions(); }
        };
#endif

        var quick = WsRow(home);
        quick.HorizontalAlignment = HorizontalAlignment.Center;
        quick.Children.Add(wsQuestionExamples);
        wsCountExample = WsButton(wsQuestionExamples, "Count rows", () => StartQuestion("Count rows"));
        wsForecastExample = WsButton(wsQuestionExamples, "Forecast row count", () => StartQuestion("Forecast row count for the next six months"));
        wsIssuesExample = WsButton(wsQuestionExamples, "Open issues", () => StartQuestion("Show all unresolved audit requirements"));
        wsEvidenceExample = WsButton(wsQuestionExamples, "Check evidence", () => StartQuestion("Show audit evidence"));
        wsAnalyze = WsButton(quick, "Analyze", () => SubmitWorkspaceAsync("analytics"));
        wsPredict = WsButton(quick, "Forecast", () => SubmitWorkspaceAsync("forecast"));
        var review = WsButton(quick, "Review audits", () => ShowAuditsAsync(""));

        wsStatus.TextWrapping = TextWrapping.Wrap;
        wsStatus.TextAlignment = TextAlignment.Center;
        wsStatus.Margin = new Thickness(0, 3, 0, 2);
        home.Children.Add(wsStatus);
        wsCancel = WsButton(workspacePanel, "Stop calculation", async () =>
        {
            await RequestAsync("workspace.cancel", new());
            if (wsRunning) wsStatus.Text = "Stopping the calculation…";
        });
        wsCancel.HorizontalAlignment = HorizontalAlignment.Center;
        wsShortcuts.HorizontalAlignment = HorizontalAlignment.Center;
        workspacePanel.Children.Add(wsShortcuts);
        wsOpenTools = WsButton(wsShortcuts, "Data options", () =>
        {
            WsVisible(wsTools, true);
            wsTools.IsExpanded = !wsTools.IsExpanded;
            if (wsTools.IsExpanded) wsTools.BringIntoView();
            return Task.CompletedTask;
        });
        wsPast = WsButton(wsShortcuts, "Past questions", () =>
        {
            WsVisible(wsHistory, true);
            wsHistory.IsExpanded = !wsHistory.IsExpanded;
            if (wsHistory.IsExpanded) wsHistory.BringIntoView();
            return Task.CompletedTask;
        });
        var preferences = WsButton(wsShortcuts, "Customize workspace", () =>
        {
            if (wsPreferences.IsExpanded) wsPreferences.IsExpanded = false;
            else OpenWorkspacePreferences();
            return Task.CompletedTask;
        });

        AddComposerIcons(review, preferences);

        var options = new StackPanel();
        wsTools.Header = "Data options";
        wsTools.MaxWidth = 760;
        wsTools.Content = options;
        workspacePanel.Children.Add(wsTools);
        wsModeHint.TextWrapping = TextWrapping.Wrap;
        wsModeHint.Text = AuditModes[0].Description;
        options.Children.Add(wsModeHint);
        WsField(options, "File or folder path", wsSource);
        var sourceActions = WsRow(options);
        WsButton(wsShortcuts, "Template audit", async () =>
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
        WsButton(sourceActions, "What can I do?", ShowCapabilitiesAsync);
        WsButton(sourceActions, "Clear inputs", () =>
        {
            foreach (var box in new[] { wsSource, wsPrompt, wsDimension, wsMetric, wsFilter, wsDateColumn, wsStart, wsEnd, wsPriorStart, wsPriorEnd }) box.Text = "";
            ClearWorkspaceResults(); ClearAnalysisOptions(); LoadWorkspaceOverrides(); wsStatus.Text = "Inputs cleared. Your past questions are still saved.";
            return Task.CompletedTask;
        });
        BuildRecognition(options);
        BuildEventDateFields(options);
        var columns = new StackPanel();
        options.Children.Add(new Expander { Header = "Columns and filters", Content = columns });
        var measure = WsRow(columns);
        AutomationProperties.SetName(wsCountRows, "Count data rows");
        measure.Children.Add(wsCountRows);
        WsLabel(columns, "Each row counts once, including repeated rows.");
#if WINDOWS
        wsCountRows.Checked += (_, _) => wsMetric.IsEnabled = false;
        wsCountRows.Unchecked += (_, _) => wsMetric.IsEnabled = true;
#else
        wsCountRows.IsCheckedChanged += (_, _) => wsMetric.IsEnabled = wsCountRows.IsChecked != true;
#endif
        columns.Children.Add(wsSuggestions);
        var fields = WsRow(columns);
        WsField(fields, "Measure column", wsMetric, 185); WsField(fields, "Group by column", wsDimension, 185);
        WsField(fields, "Keep group value", wsFilter, 165);
        WsLabel(columns, "Leave these blank to let the app choose. To filter a group, enter its column and the value to keep.");
        var periods = new StackPanel();
        options.Children.Add(new Expander { Header = "Compare two periods", Content = periods });
        var comparison = WsRow(periods);
        WsField(comparison, "Current start", wsStart, 152); WsField(comparison, "Current end", wsEnd, 152);
        WsField(comparison, "Earlier start", wsPriorStart, 152); WsField(comparison, "Earlier end", wsPriorEnd, 152);
        WsLabel(periods, "For a custom comparison enter all four dates as YYYY-MM-DD.");
        wsFrequency.ItemsSource = ForecastIntervals; wsFrequency.SelectedItem = "auto";
        var forecast = new StackPanel();
        options.Children.Add(new Expander { Header = "Forecast settings", Content = forecast });
        var forecastRow = WsRow(forecast);
        WsField(forecastRow, "Output frequency", wsFrequency, 165); WsField(forecastRow, "Periods ahead · 0 auto", wsHorizon, 165);
        WsField(forecastRow, "Interval (%)", wsConfidence, 145); WsField(forecastRow, "Scenario change (%)", wsScenario, 175);
        BuildCalendarControls(forecast);
        BuildDecisionOptions(forecast);
        BuildAnalysisOptions(options);
        WsButton(WsRow(options), "Restore saved assumptions", () => { LoadWorkspaceOverrides(); return Task.CompletedTask; });
        wsHistory.Header = "Past questions";
        wsHistory.Content = wsConversation;
        workspacePanel.Children.Add(wsHistory);
        BuildWorkspaceSettings();
        WsVisible(wsTools, false);
        WsVisible(wsHistory, false);
        WsVisible(adaptiveSettingsHost!, false);
        wsHistory.Expanded += (_, _) =>
        {
            if (!wsHistory.IsExpanded) return;
            wsTools.IsExpanded = wsPreferences.IsExpanded = false;
            WsVisible(wsHistory, true);
        };
        wsHistory.Collapsed += (_, _) => { if (!wsHistory.IsExpanded) WsVisible(wsHistory, false); };
        wsPreferences.Expanded += (_, _) =>
        {
            if (!wsPreferences.IsExpanded) return;
            wsTools.IsExpanded = wsHistory.IsExpanded = false;
            WsVisible(adaptiveSettingsHost!, true);
        };
        wsPreferences.Collapsed += (_, _) => { if (!wsPreferences.IsExpanded) WsVisible(adaptiveSettingsHost!, false); };
        wsTools.Expanded += (_, _) =>
        {
            if (!wsTools.IsExpanded) return;
            wsHistory.IsExpanded = wsPreferences.IsExpanded = false;
            WsVisible(wsTools, true);
        };
        wsTools.Collapsed += (_, _) => { if (!wsTools.IsExpanded) WsVisible(wsTools, false); };
        workspacePanel.Children.Add(wsResults);
        ContentScroller.SizeChanged += (_, _) => ArrangeComposerWelcome();
        foreach (var panel in new[] { wsPreferences, wsTools, wsHistory })
        {
            panel.Expanded += (_, _) => ArrangeComposerWelcome();
            panel.Collapsed += (_, _) => ArrangeComposerWelcome();
        }
        wsBuilt = true;
        RefreshWorkspaceAvailability();
    }

    private void OpenWorkspacePreferences()
    {
        WsVisible(adaptiveSettingsHost!, true);
        wsPreferences.IsExpanded = true;
#if WINDOWS
        wsAppearance.IsExpanded = true;
        wsPreferences.BringIntoView();
        wsAppearance.Focus();
#else
        wsSearch.BringIntoView();
        wsSearch.Focus();
#endif
    }

    private Task StartQuestion(string question)
    {
        wsPrompt.Text = question;
        wsPrompt.CaretIndex = question.Length;
        wsPrompt.BringIntoView();
        wsPrompt.Focus();
        return Task.CompletedTask;
    }

    private void RefreshComposerContext()
    {
        if (!wsBuilt) return;
        if (questionScopeContext != QuestionScopeContext()) ClearQuestionScope();
        bool audit = wsAuditId is not null;
        string path = WsText(wsSource);
        bool hasSource = !audit && path.Length > 0;
        bool writing = WsText(wsPrompt).Length > 0;
        string name = Path.GetFileName(Path.TrimEndingDirectorySeparator(path));
        wsSourceName.Text = audit ? selectedAuditCaption : name.Length > 0 ? name : path;
        WsVisible(wsAttachment, audit || hasSource);
        WsVisible(wsSourceName, audit || hasSource);
        WsVisible(wsRemove, audit || hasSource);
        WsVisible(wsAttach, !audit); WsVisible(wsPickFolder, !audit);
        WsVisible(wsOpenTools, !audit);
        WsVisible(wsQuestionScopeHost, !audit);
        WsVisible(wsQuestionExamples, !writing && wsLast.Count == 0);
        wsPlaceholder.Text = audit ? "Ask about this audit" : hasSource ? "Ask about this data" : "Ask a question about your data";
        WsVisible(wsPlaceholder, string.IsNullOrEmpty(wsPrompt.Text) && !wsPrompt.IsKeyboardFocusWithin);
        WsVisible(wsCountExample, !audit); WsVisible(wsForecastExample, !audit);
        WsVisible(wsIssuesExample, audit); WsVisible(wsEvidenceExample, audit);
        WsVisible(wsAnalyze, hasSource); WsVisible(wsPredict, hasSource);
        wsPromptHint.Text = audit ? "Ask about open issues or the evidence behind a result."
            : writing ? "Press Enter to send. Shift + Enter starts a new line."
            : !hasSource ? "Ask about a file, compare figures or forecast a trend."
            : wsLast.Count > 0 ? "Ask another question about the same data or choose a new file."
            : "Ask about totals, compare two periods or make a forecast.";
        ArrangeComposerWelcome();
    }

    private void RefreshWorkspaceAvailability()
    {
        if (!wsBuilt) return;
        foreach (var child in workspacePanel.Children.OfType<Element>())
            child.IsEnabled = ready && !closing && !(savingWorkspace && ReferenceEquals(child, adaptiveSettingsHost)) && (!workspaceBusy || ReferenceEquals(child, wsCancel) ||
                (wsRunning && (ReferenceEquals(child, adaptiveSettingsHost) || ReferenceEquals(child, wsShortcuts))));
        wsPast.IsEnabled = wsOpenTools.IsEnabled = !workspaceBusy;
        RefreshComposerContext();
        WsVisible(wsCancel, wsRunning);
#if WINDOWS
        // The Settings page hosts additional profile editors. Guard both
        // surfaces while a profile write is reloading the saved layer.
        advancedPreferences.IsEnabled = ready && !closing && !savingWorkspace;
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
    private void ClearWorkspaceResults(bool keepAudit = false)
    {
        wsDateWarning.Text = ""; WsVisible(wsDateWarning, false);
        wsReplyHeading = null;
        wsDateEvidence = null; wsDateReview = null; wsDateBasis = null;
        ClearAdaptiveComponents(); wsResults.Children.Clear(); wsSuggestions.Children.Clear(); wsLast = new();
        if (!keepAudit) wsAuditId = null;
        else RefreshComposerContext();
    }
    private static int WsPositive(TextBox box, string label)
    {
        if (!int.TryParse(WsText(box), NumberStyles.None, CultureInfo.InvariantCulture, out int amount) || amount <= 0)
            throw new UserInputException($"{label} needs a positive whole number.");
        return amount;
    }
    private string[] wsMultiDimensions = [];
    private string wsMultiDimensionSource = "";
    private string MultiDimensionCaption => string.Join(" | ", wsMultiDimensions);
    private void ClearPreviousGrouping()
    {
        if (wsMultiDimensions.Length > 1 && WsText(wsSource) != wsMultiDimensionSource)
        {
            if (WsText(wsDimension) == MultiDimensionCaption) wsDimension.Text = "";
            wsMultiDimensions = []; wsMultiDimensionSource = "";
        }
    }

    private JsonObject BuildWorkspaceRequest(string action, string? export = null)
    {
        var data = new JsonObject { ["mode"] = WorkspaceMode, ["action"] = action, ["source"] = WsText(wsSource),
            ["prompt"] = action == "ask" ? WsText(wsPrompt) : "", ["frequency"] = wsFrequency.SelectedItem?.ToString() ?? "auto" };
        if (action == "ask" && WsText(wsPrompt).Length == 0) throw new UserInputException("Type a question first.");
        if (export is not null) data["export_path"] = export;
        if (wsAuditId is not null)
        {
            if (action != "ask" || export is not null)
                throw new UserInputException("Leave this audit before working with a file.");
            return new JsonObject { ["action"] = action, ["mode"] = WorkspaceMode, ["run_id"] = wsAuditId, ["prompt"] = WsText(wsPrompt) };
        }
        if (wsCountRows.IsChecked == true)
        {
            if (wsDuplicates.SelectedIndex != 0 || WsText(wsOptions["unpivot"]).Length > 0)
                throw new UserInputException("Counting data rows requires retaining duplicates and leaving Unpivot columns blank.");
            if (action != "analytics" && WsText(wsOptions["stock_on_hand"]).Length > 0)
                throw new UserInputException("Clear Stock on hand before forecasting row counts. Use a demand measure for inventory simulations.");
            data["metric"] = RowCountMetric;
        }
        else if (WsText(wsMetric).Length > 0) data["metric"] = WsText(wsMetric);
        bool multi = wsMultiDimensions.Length > 1 && WsText(wsSource) == wsMultiDimensionSource
            && WsText(wsDimension) == MultiDimensionCaption;
        if (multi)
            data["dimensions"] = new JsonArray(wsMultiDimensions.Select(value => (JsonNode)JsonValue.Create(value)!).ToArray());
        else if (WsText(wsDimension).Length > 0) data["dimension"] = WsText(wsDimension);
        if (WsText(wsDateColumn).Length > 0) data["date_column"] = WsText(wsDateColumn);
        if (WsText(wsFilter).Length > 0)
        {
            if (multi) throw new UserInputException("Choose a single grouping column before using the group filter.");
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
        ApplyQuestionScope(data);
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
#if WINDOWS
                    await NavigateBehaviorPageAsync("Runtime");
                    advancedPreferences.IsExpanded = true;
                    wsSearch.BringIntoView();
                    wsSearch.Focus();
#else
                    OpenWorkspacePreferences();
#endif
                    return;
                }
            }
            var input = BuildWorkspaceRequest(action, path);
            wsStatus.Text = "Reading your selection and checking results…";
            // A failed or cancelled question must still target the selected audit
            // when retried, even when a file was attached before the audit.
            ClearWorkspaceResults(keepAudit: input.ContainsKey("run_id"));
            long revision = ++workspaceSelectionRevision;
            JsonObject response;
            wsRunning = true; RefreshWorkspaceAvailability();
            try { response = await RequestAsync("workspace.run", input, TimeSpan.FromMinutes(120)); }
            finally { wsRunning = false; }
            if (closing || !ReferenceEquals(client, engine) || revision != workspaceSelectionRevision) return;
            wsLast = response;
            if (response["resolved"] is JsonObject bound)
            {
                AdoptQuestionScope(bound["question_scope"]);
                AdoptAdditionalMeasures(bound["additional_metrics"]);
                wsMultiDimensions = bound["dimensions"].Entries().Select(value => value.TextValue()).Where(value => value.Length > 0).ToArray();
                wsMultiDimensionSource = WsText(wsSource);
                wsDimension.Text = wsMultiDimensions.Length > 1 ? MultiDimensionCaption : bound.Text("dimension", WsText(wsDimension));
                bool count = response["analytics"].Text("metric_type") == "physical_row_count";
                wsCountRows.IsChecked = count;
                if (!count) wsMetric.Text = bound.Text("metric", WsText(wsMetric));
                if (action == "ask" || input.Text("frequency") != "auto")
                    wsFrequency.SelectedItem = bound.Text("frequency", wsFrequency.SelectedItem?.ToString() ?? "auto");
                if (action == "ask" && response["analytics"]?["calendar"] is JsonObject schedule)
                    AdoptRequestedCalendar(schedule);
            }
            if (action == "ask" && response["forecast"] is JsonObject { Count: > 0 } projection && projection["settings"] is JsonObject actual)
            {
                wsHorizon.Text = actual.NumberText("horizon", WsText(wsHorizon));
                wsFrequency.SelectedItem = actual.Text("frequency", wsFrequency.SelectedItem?.ToString() ?? "auto");
                if (projection["decisions"]?["scenario_pct"] is JsonValue percentage) wsScenario.Text = percentage.ToString();
            }
            wsStatus.Text = "";
            wsTools.IsExpanded = wsHistory.IsExpanded = wsPreferences.IsExpanded = false;
            if (response["history"] is JsonArray history) RenderWorkspaceHistory(history);
            RenderWorkspaceResults(response, action);
            ShowPeriodEvidence(response);
            if (action == "ask" && WsText(wsPrompt) == input.Text("prompt")) wsPrompt.Text = "";
            ApplyWorkspaceAppearance();
            wsReplyHeading?.BringIntoView();
        }
        finally { SetWorkspaceBusy(false); }
    }
}
