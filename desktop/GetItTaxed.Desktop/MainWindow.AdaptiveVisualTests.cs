using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Media;
using System.Windows.Input;
using ProbeElement = System.Windows.FrameworkElement;
#else
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Media;
using Avalonia.VisualTree;
using ProbeElement = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Tests use the production resolver, control tree and rendering paths. A
    // simulated OS snapshot does not constitute a native compositor test.
    internal async Task<JsonObject> ExerciseVisualDuringAuditAsync(EngineClient client, string runId)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        async Task<JsonObject> State() => await client.RequestAsync("audit.status", new JsonObject { ["run_id"] = runId });
        var before = await State();
        LearningRequire(before.Flag("demonstration") && before.Text("run_id") == runId, "Visual probe needs a synthetic audit.");
        var saved = visualPreview;
        try
        {
            PreviewAdaptiveVisuals(new() { ["theme"] = "dark", ["motion"] = "off", ["material"] = "solid" });
            LearningRequire(Palette.Dark && visualDesign is { Motion: 0 }, "A visual change did not reach the running desktop.");
#if !WINDOWS
            // The Linux test host starts the demonstration before constructing a
            // saved run list. Refresh that same engine while its audit is live.
            var previous = (engine, ready, activeRun);
            try
            {
                engine = client; ready = true; activeRun = before;
                LoadSettings((await client.RequestAsync("settings.get"))["settings"]!.AsObject());
                bool refreshed = await RequestAppRefreshAsync();
                LearningRequire(refreshed && activeRun.Text("run_id") == runId &&
                    historyList.Items.OfType<HistoryItem>().Count(item => item.Id == runId) == 1,
                    "App refresh did not preserve the current audit. " + notice.Text);
            }
            finally { (engine, ready, activeRun) = previous; }
#endif
            var after = await State();
            LearningRequire(after.Text("run_id") == runId && (RunIsBusy(after) || after.Text("status") == "verified"),
                "Appearance change disrupted the audit.");
            return new JsonObject { ["before"] = before.Text("status"), ["after"] = after.Text("status"),
                ["overlapped"] = RunIsBusy(before), ["same_run"] = true, ["preview_applied"] = true };
        }
        finally { PreviewAdaptiveVisuals(saved); }
    }

    private static int ExercisePaletteContracts(SystemAppearance system)
    {
        var random = new Random(4903);
        string Color() => $"#{random.Next(16777216):X6}";
        const int trials = 512;
        for (int i = 0; i < trials; i++)
        {
            bool high = i % 3 == 0;
            var options = new JsonObject
            {
                ["theme"] = i % 2 == 0 ? "light" : "dark", ["high_contrast"] = high, ["material"] = "glass",
                ["surface_color"] = Color(), ["text_color"] = Color(), ["background_color"] = Color(), ["accent"] = Color(),
                ["opacity_pct"] = 75 + i % 26, ["adaptive_contrast"] = i % 5 == 0,
            };
            var design = ResolveDesign(options, system, 12);
            var p = design.Colors;
            string extreme = p.Dark ? "#FFFFFF" : "#000000";
            foreach (string surface in new[] { p.Background, p.Surface })
            foreach (string ground in new[] { surface, Mix(surface, extreme, 1 - design.Opacity / 100.0) })
            {
                foreach (string ink in new[] { p.Text, p.Muted, p.Warning, p.Good })
                    LearningRequire(Contrast(ink, ground) >= (high ? 7 : 4.5), $"Insufficient text contrast on palette {i}.");
                foreach (string mark in new[] { p.Border, p.Accent, p.Focus })
                    LearningRequire(Contrast(mark, ground) >= (high ? 7 : 3), $"Insufficient control contrast on palette {i}.");
            }
            LearningRequire(Contrast(p.OnAccent, p.Accent) >= (high ? 7 : 4.5), $"Insufficient button contrast on palette {i}.");
        }
        return trials;
    }

    private static void ExercisePlacement()
    {
        // The taskbar occupies the last 40 physical pixels. Test the same work
        // area on a second monitor at a negative origin and after a DPI change.
        foreach (int percent in new[] { 100, 125, 150, 200 })
        {
            double scale = percent / 100.0;
            double w = 1366 / scale, h = (768 - 40) / scale;
            foreach (double x in new[] { 0.0, -w })
            foreach (bool center in new[] { false, true })
            {
                var placed = FitWorkArea(900, -80, 1190, 820, x, 0, w, h, center);
                LearningRequire(placed.Width >= 520 && placed.Height >= 300 &&
                    placed.Left >= x && placed.Top >= 0 &&
                    placed.Left + placed.Width <= x + w + .01 && placed.Top + placed.Height <= h + .01,
                    $"A saved or new window extended beyond the work area at {percent}%.");
            }
        }
        LearningRequire(CaptionPointVisible(-1, 12, -1366, 0, 0, 728) &&
            CaptionPointVisible(1362, 4, 0, 0, 1366, 728) &&
            !CaptionPointVisible(1366, 12, 0, 0, 1366, 728) &&
            !CaptionPointVisible(1040, -1, 0, 0, 1366, 728) &&
            !CaptionPointVisible(1040, 732, 0, 0, 1366, 728),
            "The title bar must be reachable inside a display work area.");
        LearningRequire(CompactNavigation(760, 14) && CompactNavigation(1068, 28) &&
            !CompactNavigation(1068, 14) && SidebarLimit(1068) <= 232 && SidebarLimit(1190) <= 248,
            "The sidebar would obscure the working area on a small display.");
        LearningRequire(AutomaticTextSize(1068, 558) == 14 && AutomaticTextSize(1190, 704) == 15 &&
            AutomaticTextSize(1480, 850) == 16, "Default text size did not adapt to the available space.");
        var directory = Directory.CreateTempSubdirectory("GetItTaxed-Display-");
        try
        {
            string path = Path.Combine(directory.FullName, "state.json");
            var snapshot = new WindowPlacement(1216, 780, -420, 120, true);
            SavePlacement(path, snapshot);
            LearningRequire(ReadPlacement(path) == snapshot, "Display restoration changed a secondary-screen position.");
            SavePlacement(path, snapshot with { Width = -900 });
            LearningRequire(ReadPlacement(path) is null, "Invalid window bounds were accepted.");
            File.WriteAllText(path, "{");
            LearningRequire(ReadPlacement(path) is null, "Interrupted display preferences did not recover safely.");
        }
        finally { directory.Delete(recursive: true); }
    }

    private async Task AwaitProbeLayoutAsync()
    {
#if WINDOWS
        await Dispatcher.InvokeAsync(UpdateLayout, System.Windows.Threading.DispatcherPriority.ApplicationIdle);
#else
        await Avalonia.Threading.Dispatcher.UIThread.InvokeAsync(UpdateLayout, Avalonia.Threading.DispatcherPriority.ApplicationIdle);
#endif
    }

    // Measure the actual desktop controls after layout. The work-area sizes
    // are injected, independently of the monitor available to a build runner.
    private async Task<JsonObject> ExerciseSmallScreenAsync()
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        var saved = (Width, Height, manualSidebar, visualPreview, systemPreview);
        var sizes = new JsonArray();
        // A 1024-wide Windows host caps even a programmatic resize at 1044.
        // Exercise the real, smaller work area there. ExercisePlacement still
        // checks the full 1366 by 768 geometry for every scale on every host.
        double workWidth = 1366, workHeight = 728;
#if WINDOWS
        workWidth = Math.Min(workWidth, SystemParameters.WorkArea.Width);
        workHeight = Math.Min(workHeight, SystemParameters.WorkArea.Height);
#endif
        void CheckPage(string key)
        {
#if WINDOWS
            bool single = AppRefreshButton.IsVisible && currentPage == key && pages[key].IsVisible && pages.Values.Count(p => p.IsVisible) == 1;
            double offset = Math.Max(ContentScroller.HorizontalOffset, ContentScroller.VerticalOffset);
#else
            bool single = AppRefreshButton.IsEffectivelyVisible && pageName == key && ReferenceEquals(pageHost.Content, pages[key]);
            double offset = Math.Max(ContentScroller.Offset.X, ContentScroller.Offset.Y);
#endif
            LearningRequire(single && offset < 1 && !GuidePanel.IsVisible &&
                VisualPageTitle.Text?.Replace("_", "") == PageCaption(key),
                $"Navigation did not show just {key} from the top with its matching title.");
        }
        void CheckAction(ProbeElement element, string label, bool allowVerticalScroll = false)
        {
#if WINDOWS
            var origin = element.TranslatePoint(new Point(), ContentScroller);
            double width = element.ActualWidth, height = element.ActualHeight;
            double right = ContentScroller.ActualWidth, bottom = ContentScroller.ActualHeight;
            bool visible = element.IsVisible;
            if (element == wsMode && System.Windows.Controls.Primitives.LayoutInformation.GetLayoutClip(element) is { } clip)
                LearningRequire(clip.Bounds.Left <= 1 && clip.Bounds.Right >= width - 1,
                    $"The mode selector was clipped to {clip.Bounds} at width {width}.");
#else
            var origin = element.TranslatePoint(new Point(), ContentScroller)
                ?? throw new InvalidOperationException($"Missing {label} in the active page.");
            double width = element.Bounds.Width, height = element.Bounds.Height;
            double right = ContentScroller.Bounds.Width, bottom = ContentScroller.Bounds.Height;
            bool visible = element.IsEffectivelyVisible;
#endif
            LearningRequire(visible && width > 0 && height > 0 && origin.X >= -1 && origin.Y >= -1 &&
                origin.X + width <= right + 1 && (allowVerticalScroll || origin.Y + height <= bottom + 1),
                $"{label} did not fit in the initial view ({origin.X},{origin.Y},{width},{height} in {right}×{bottom}).");
        }
        try
        {
#if WINDOWS
            LearningRequire(WindowStyle != WindowStyle.None && ResizeMode is ResizeMode.CanResize or ResizeMode.CanResizeWithGrip,
                "The Windows title bar must retain standard window controls.");
#else
            LearningRequire(CanResize && CanMaximize && CanMinimize && !ExtendClientAreaToDecorationsHint,
                "The desktop must retain the system window controls.");
#endif
            systemPreview = new SystemAppearance(false, false, false, false, "#124C7A", 100, false);
            PreviewAdaptiveVisuals(new() { ["sidebar_width"] = 420, ["adaptive_layout"] = true, ["motion"] = "off" });
            LearningRequire(!wsTools.IsExpanded && !wsEventDateOptions.IsExpanded && !wsPreferences.IsExpanded,
                "The initial workspace exposed advanced tools or preferences.");
            foreach (int percent in new[] { 100, 125 })
            {
                double scale = percent / 100.0;
                var area = FitWorkArea(0, 0, 1190, 820, 0, 0, workWidth / scale, workHeight / scale, true);
                Width = area.Width; Height = area.Height;
                // A window manager can acknowledge a resize after the UI queue goes idle.
                // Wait for the new native frame before measuring the controls it contains.
                for (int attempt = 0; attempt < 100; attempt++)
                {
                    await AwaitProbeLayoutAsync();
                    if (Math.Abs(ShellWidth - area.Width) <= 1 && Math.Abs(ShellHeight - area.Height) <= 1
                        && VisualShell.ColumnDefinitions[0].ActualWidth <= SidebarLimit(area.Width) + 1) break;
                    await Task.Delay(20);
                }
                await AwaitProbeLayoutAsync();
                LearningRequire(Math.Abs(ShellWidth - area.Width) <= 1 && Math.Abs(ShellHeight - area.Height) <= 1,
                    $"The desktop did not resize to {area.Width} by {area.Height}. Got {ShellWidth} by {ShellHeight}.");
                CheckPage("Workspace");
                double sidebar = VisualShell.ColumnDefinitions[0].ActualWidth;
                LearningRequire(sidebar <= SidebarLimit(area.Width) + 1, $"The saved sidebar took {sidebar} of {ShellWidth}.");
                CheckAction(wsPrompt, "Question box");
                CheckAction(wsSend, "Send");
                CheckAction(wsAttach, "Add file");
                CheckAction(wsPickFolder, "Add folder");
                CheckAction(wsMode, "How to check your data");
                sizes.Add(new JsonObject { ["display_scale_pct"] = percent, ["width_dip"] = area.Width,
                    ["height_dip"] = area.Height, ["sidebar_dip"] = sidebar });
            }
            // With enlarged text the user may scroll down, but the question,
            // attachments and Send must all fit without sideways movement.
            Width = 520; Height = Math.Min(530, workHeight - 24);
            PreviewAdaptiveVisuals(new() { ["font_size"] = 20, ["adaptive_layout"] = true, ["motion"] = "off" });
            for (int attempt = 0; attempt < 100 && Math.Abs(ShellWidth - 520) > 1; attempt++)
            {
                await AwaitProbeLayoutAsync();
                await Task.Delay(20);
            }
            await AwaitProbeLayoutAsync();
            LearningRequire(Math.Abs(ShellWidth - 520) <= 1 && compactSidebar && sidebarHidden &&
                wsPrompt.FontSize == 20, "Narrow windows must collapse the menu and keep the chosen text size.");
            CheckAction(wsPrompt, "Large question box", true);
            CheckAction(wsAttach, "Large Add file", true);
            CheckAction(wsPickFolder, "Large Add folder", true);
            CheckAction(wsMode, "Large mode selector", true);
            CheckAction(wsSend, "Large Send", true);
            LearningRequire(wsQuestionExamples.IsVisible && !wsAnalyze.IsVisible && !wsPredict.IsVisible,
                "The empty workspace must offer examples and defer file actions until data is selected.");
            LearningRequire(wsWelcome.IsVisible && !wsWelcomeMark.IsVisible && !wsAttachment.IsVisible,
                "The compact workspace should keep the heading and give decorative space back to the editor.");
            CheckAction(wsCountExample, "Count rows shortcut", true);
            CheckAction(wsForecastExample, "Forecast shortcut", true);
            CheckAction(wsPast, "Past questions shortcut", true);
            foreach (var (button, icon, caption, _) in wsIconButtons)
                LearningRequire(icon.Data is not null && icon.Stroke is not null && !string.IsNullOrWhiteSpace(caption.Text) &&
                    AutomationProperties.GetName(button) == caption.Text, "An illustrated workspace button lost its label or icon.");
            wsCountExample.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await AwaitProbeLayoutAsync();
            LearningRequire(wsPrompt.Text == "Count rows" && !wsQuestionExamples.IsVisible && !wsRunning && wsLast.Count == 0,
                "A suggestion must fill the prompt and hide examples without starting a calculation.");
            LearningRequire(!HandleShellKey(Key.A), "Page shortcuts must leave Select All available.");
            LearningRequire(HandleShellKey(Key.K), "The page shortcut was not handled.");
            findPage.Text = "not-a-page";
            await AwaitProbeLayoutAsync();
            LearningRequire(!sidebarHidden && closeMenu.IsVisible && !ContentScroller.IsVisible && menuHint.IsVisible &&
                menuItems.Values.All(item => !item.IsVisible), "The compact menu overlapped the page or showed stale choices.");
            findPage.Text = "reports";
            await AwaitProbeLayoutAsync();
            LearningRequire(MatchingPages().Single() == "History" && menuItems["History"].IsVisible &&
                !menuItems["Workspace"].IsVisible, "Task search did not isolate audit history.");
            LearningRequire(LeaveMenu(), "Escape did not leave the menu.");
            await AwaitProbeLayoutAsync();
            CheckPage("Workspace");
            LearningRequire(WsText(findPage).Length == 0 && wsPrompt.Text == "Count rows",
                "Closing search changed the question or retained a filter.");

            // Exercise every real menu destination without starting unrelated network
            // or refresh operations. The live form probes cover their data bindings.
            bool connected = ready;
            int visited = 0;
            try
            {
                ready = false;
#if WINDOWS
                const int expectedPages = 11;
#else
                const int expectedPages = 10;
#endif
                LearningRequire(menuItems.Count == pages.Count && pages.Count == expectedPages, "A page is missing from the menu.");
                foreach (var key in menuItems.Keys)
                {
                    FocusPageFinder();
                    await AwaitProbeLayoutAsync();
                    LearningRequire(menuItems[key].IsVisible && !ContentScroller.IsVisible, $"Menu did not offer {key}.");
                    await ChoosePageAsync(key);
                    await AwaitProbeLayoutAsync();
                    CheckPage(key);
                    LearningRequire(sidebarHidden && ContentScroller.IsVisible, $"Selecting {key} left its menu open.");
                    GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                    await AwaitProbeLayoutAsync();
                    LearningRequire(GuidePanel.IsVisible && !string.IsNullOrWhiteSpace(guideTip.Text) &&
                        pages.ContainsKey(guideDestination), $"Missing guide or destination for {key}.");
                    visited++;
                }
                await NavigateBehaviorPageAsync("Workspace");
            }
            finally
            {
                ready = connected;
#if WINDOWS
                RefreshAvailability();
#else
                RefreshActions();
#endif
            }
            await AwaitProbeLayoutAsync();
            GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await AwaitProbeLayoutAsync();
            LearningRequire(GuidePanel.IsVisible && !string.IsNullOrWhiteSpace(guideTip.Text) && pages.ContainsKey(guideDestination),
                "Workspace help did not provide guidance and a valid destination.");
#if WINDOWS
            guideQuestion.Text = "How do I reset my profile?"; AskOffline();
            guideQuestion.Text = "next"; AskOffline();
            LearningRequire(guideTopic?.Title == "Reset or back up" && guideStep == 1, "The guide lost the active task.");
            guideQuestion.Text = "How do I discover models?"; AskOffline();
            LearningRequire(guideDestination == "Providers", "The guide could not find model setup.");
            CheckGuideConversation();
#endif
            wsTools.IsExpanded = true;
            await AwaitProbeLayoutAsync();
            LearningRequire(!wsWelcome.IsVisible && wsPrompt.Text == "Count rows",
                "Opening data options should make room without touching the question.");
            ContentScroller.ScrollToEnd();
            await AwaitProbeLayoutAsync();
            await NavigateBehaviorPageAsync("Updates");
            await AwaitProbeLayoutAsync();
            CheckPage("Updates");
            wsTools.IsExpanded = false;
            await NavigateBehaviorPageAsync("Workspace");
            await AwaitProbeLayoutAsync();
            CheckPage("Workspace");
            LearningRequire(wsPrompt.Text == "Count rows", "Switching pages lost an unsent question.");
            wsPrompt.Text = "";
            return new JsonObject { ["simulated_work_area"] = true, ["placement_reference_pixels"] = "1366x768",
                ["work_pixels"] = $"{workWidth}x{workHeight}", ["layouts"] = sizes, ["single_page"] = true,
                ["native_controls_enabled"] = true, ["composer_and_attachments_visible"] = true,
                ["illustrated_shortcuts"] = wsIconButtons.Count, ["suggestion_preserves_draft"] = true,
                ["narrow_width"] = 520, ["text_size"] = 20, ["guided_pages"] = visited, ["task_search"] = true };
        }
        finally
        {
            Width = saved.Width; Height = saved.Height; systemPreview = saved.systemPreview;
            PreviewAdaptiveVisuals(saved.visualPreview);
            manualSidebar = saved.manualSidebar; UpdateResponsiveLayout();
        }
    }

    internal async Task<JsonObject> ExerciseAdaptiveVisualsAsync()
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        JsonObject? saved = visualPreview;
        var originalDraft = (wsPrompt.Text, wsSource.Text, wsMetric.Text, wsConfig.ToJsonString(), wsLast.ToJsonString());
        var previousSidebar = manualSidebar;
        var normal = new SystemAppearance(false, false, false, false, "#124C7A", 100, false);
        var settings = new JsonObject
        {
            ["theme"] = "system", ["accent"] = "system", ["material"] = "solid", ["font_size"] = 16,
            ["motion_pct"] = 70, ["focus_width"] = 5, ["target_size"] = 48, ["follow_accessibility"] = true,
            ["corner_radius"] = 17, ["border_width"] = 3, ["spacing"] = 10, ["padding"] = 12,
            ["lock_navigation"] = true, ["font_family"] = "Missing-font-synthetic-040792",
        };
        try
        {
            systemPreview = normal;
            ExerciseTheme();
            PreviewAdaptiveVisuals(settings);
            LearningRequire(!Palette.Dark && Palette.Accent == normal.Accent && visualDesign is { Size: 16 } && fontUnavailable,
                "System accent, font fallback or text-size binding failed.");
            var original = Palette;
            systemPreview = normal with { Dark = true, Scale = 150, Accent = "#AFE8FC" };
            ApplyAdaptiveVisuals();
            LearningRequire(Palette.Dark && Palette.Accent == "#AFE8FC" && Palette != original &&
                wsPrompt.FontSize == 24 && wsPrompt.MinHeight >= 48 &&
                wsPrompt.Foreground is SolidColorBrush brush && brush.Color == WsColor(Palette.Text).Color,
                "Live appearance did not reach the real workspace prompt.");
            bool shown = !sidebarHidden;
            VisualToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            LearningRequire(sidebarHidden == shown && HandleShellKey(Key.F6) && sidebarHidden != shown,
                "The visual toggle and keyboard action disagree.");
            AnimateNavigation();
            LearningRequire(transitionTimer.IsEnabled && ContentScroller.Opacity < 1, "The configured transition did not run.");
            systemPreview = normal with { Opaque = true, HighContrast = true, ReducedMotion = true, Scale = 200 };
            ApplyAdaptiveVisuals();
            LearningRequire(wsIconButtons.All(item => item.Icon.Stroke is SolidColorBrush stroke &&
                stroke.Color == BrushFor(Palette.Text).Color), "A shortcut retained decorative ink in high contrast.");
            LearningRequire(Palette.HighContrast && visualDesign is { Motion: 0, Gradient: false, Depth: 0, Opacity: 100 } &&
                wsSource.FontSize == 32 && !transitionTimer.IsEnabled && ContentScroller.Opacity == 1,
                "Operating-system accessibility choices did not suppress motion and translucent surfaces.");
            var host = new StackPanel();
            var card = WsCard(host);
            var field = new TextBox { Text = "17.55" };
            WsField(card, "Net amount", field);
            ApplyVisualTree(host);
            MarkFocus(field, true);
            LearningRequire(AutomationProperties.GetName(field) == "Net amount" && field.BorderThickness.Left == 5 &&
                field.FontSize == wsSource.FontSize && field.Text == "17.55" && host.Children[0] is Border frame &&
                frame.CornerRadius.TopLeft == 17 && frame.BorderThickness.Left == 3 && frame.Padding.Left == 12,
                "Newly generated controls lost their label, focus geometry, typography or value.");
            settings["theme"] = "scheduled"; settings["light_hour"] = 20; settings["dark_hour"] = 6;
            settings["material"] = "glass"; settings["opacity_pct"] = 82;
            settings["locale"] = "ar-SA"; settings["direction"] = "auto";
            systemPreview = normal;
            timePreview = new DateTime(2026, 1, 1, 20, 0, 0);
            PreviewAdaptiveVisuals(settings);
            LearningRequire(!Palette.Dark && FlowDirection == FlowDirection.RightToLeft && VisualCulture.Name == "ar-SA" && wsSend.Content as string == "إرسال",
                "Overnight appearance schedule or right-to-left layout failed.");
            timePreview = timePreview.Value.AddHours(10);
            ApplyAdaptiveVisuals();
            LearningRequire(Palette.Dark && (glassActive || MaterialOpacity(visualDesign!) == 100),
                "Scheduled dark mode or opaque fallback failed.");
            bool nativeBackdrop = glassActive;
            systemPreview = normal with { Constrained = true };
            ApplyAdaptiveVisuals();
            LearningRequire(visualDesign is { Constrained: true, Depth: 0, Gradient: false, Motion: 0, Opacity: 100 },
                "Resource-pressure fallback was not applied.");
            settings["theme"] = "light"; settings["locale"] = "fi-FI"; settings["direction"] = "ltr";
            settings["material"] = "tint"; settings["motion"] = "reduced"; settings["density"] = "compact";
            systemPreview = normal;
            PreviewAdaptiveVisuals(settings);
            ApplyVisualTree(host);
            LearningRequire(visualDesign is { Motion: 15, Spacing: 7, Gradient: true } &&
                host.Children[0] is Border { Background: SolidColorBrush tinted } && tinted.Color.A < 255 &&
                FlowDirection == FlowDirection.LeftToRight && wsAnalyze.Content as string == "Analysoi" && 12.5m.ToString("N1", VisualCulture) == "12,5",
                "Compact tint, regional formats or reduced motion did not take effect.");
            settings["density"] = "spacious"; settings["motion"] = "off"; settings["theme"] = "dark";
            settings["accent"] = "#9AFB98"; settings["font_weight"] = "bold";
            PreviewAdaptiveVisuals(settings);
            await Task.Yield();
            LearningRequire(visualDesign is { Motion: 0, Spacing: 14, Weight: "bold" } &&
                Palette.Dark && Palette.Accent == "#9AFB98" && originalDraft ==
                (wsPrompt.Text, wsSource.Text, wsMetric.Text, wsConfig.ToJsonString(), wsLast.ToJsonString()),
                "Appearance preview changed workspace inputs, evidence or stored settings.");
            ExercisePlacement();
            return new JsonObject
            {
                ["system_theme_switch"] = true, ["live_accent_change"] = true,
                ["new_control_accessibility"] = true, ["opaque_fallback"] = true,
                ["palette_trials"] = ExercisePaletteContracts(normal), ["synthetic_platform_events"] = true,
                ["native_backdrop_reported"] = nativeBackdrop, ["live_workspace_controls"] = true,
                ["schedule_across_midnight"] = true, ["simulated_pressure"] = true, ["navigation_click_and_key"] = true,
                ["high_contrast"] = true, ["text_scale_pct"] = 200, ["motion_suppression"] = true,
                ["regional_and_rtl"] = true, ["placement_roundtrip"] = true, ["preserved_results_and_drafts"] = true
            };
        }
        finally
        {
            systemPreview = null; timePreview = null;
            PreviewAdaptiveVisuals(saved);
            manualSidebar = previousSidebar; UpdateResponsiveLayout();
        }
    }
}
