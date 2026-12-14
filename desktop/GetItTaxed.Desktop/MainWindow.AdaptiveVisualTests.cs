using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Media;
using System.Windows.Input;
#else
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Media;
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
