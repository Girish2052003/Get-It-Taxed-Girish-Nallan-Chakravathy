using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Called by the installed WPF workspace probe. Use its private test folder
    // and a fresh named profile, never this Windows account's saved pace.
    private async Task<JsonObject> ExerciseWindowsPersonalizationAsync(Func<Button, Task> click, string folder)
    {
        if (!installationProbe || !ready || engine is null || paceFile is not null)
            throw new InvalidOperationException("The personalization test requires the synthetic WPF workspace.");
        var original = (wsProfileScope, wsSelectedCompany, wsSelectedWorkspace, systemPreview);
        var originalPage = currentPage;
        string path = Path.Combine(folder, $"pace-{Guid.NewGuid():N}.txt");
        Task<JsonObject> Snapshot() => RequestAsync("workspace.settings", ScopedProfile(new() { ["mode"] = WorkspaceMode }));
        try
        {
            await NavigateBehaviorPageAsync("Workspace");
            wsProfileScope = "workspace";
            wsSelectedWorkspace = "Synthetic-" + Guid.NewGuid().ToString("N");
            wsSelectedCompany = "";
            systemPreview = new SystemAppearance(false, false, false, true, BrandAccent, 100, false);
            var baseline = await Snapshot();
            AdoptWorkspaceProfile(wsModeIndex, baseline, preserveSession: true);
            int baselineMode = wsModeIndex;
            await ExerciseAssistantSectionsAsync(engine);
            AdoptWorkspaceProfile(baselineMode, baseline, preserveSession: true);
            var desktopState = AssistantDesktopState();
            LearningRequire(pages.Keys.All(key => desktopState["pages"].Entries().Any(item => item.TextValue() == key)),
                "The assistant did not discover every page in this desktop build.");
            bool rejected = false;
            try { await NavigateFromAssistantAsync("Unknown destination"); }
            catch (UserInputException) { rejected = true; }
            LearningRequire(rejected, "An unknown assistant page was accepted.");
            await ApplyAssistantChangeAsync(engine, new() { ["method"] = "desktop.navigate", ["page"] = "Diagnostics" }, null);
            LearningRequire(currentPage == "Diagnostics", "The assistant could not select an attached page.");
            await ApplyAssistantChangeAsync(engine, new() { ["method"] = "desktop.navigate", ["page"] = AppearanceDestination }, null);
            LearningRequire(currentPage == "Workspace" && wsPreferences.IsExpanded && wsAppearance.IsExpanded,
                "The assistant could not open the appearance controls.");
            string requested = Palette.Dark ? "light" : "dark";
            await RequestAsync("workspace.save", ScopedProfile(new() { ["mode"] = WorkspaceMode,
                ["values"] = new JsonObject { ["theme"] = requested } }));
            await ApplyAssistantChangeAsync(engine, new() { ["method"] = "appearance" }, null);
            LearningRequire(WsEffective.Text("theme") == requested && Palette.Dark == (requested == "dark"),
                "The assistant's saved theme did not reach the live workspace.");
            await AwaitProbeLayoutAsync();
            LearningRequire(fontPicker.IsVisible && fontPicker.Items.Count > 1 && !fineAppearance.IsExpanded &&
                wsSaveButton.Visibility == Visibility.Collapsed, "Quick appearance did not start with the compact controls.");
            LearningRequire(interactionPace == InteractionPace.Medium && ReadInteractionPace(path) == InteractionPace.Medium,
                "The default pace is not medium.");
            paceFile = path;
            var slider = wsLookSliders["font_size"];
            await ApplyAssistantChangeAsync(engine, new() { ["method"] = "desktop.pace", ["pace"] = "Slow" }, null);
            int slow = slider.Interval;
            LearningRequire(AssistantDesktopState().Text("pace") == "Slow" &&
                ReadInteractionPace(path) == InteractionPace.Slow && settingsSearchTimer.Interval.TotalMilliseconds == 400,
                "Slower input did not persist or update the settings search.");
            pacePicker.SelectedItem = "Fast";
            int fast = slider.Interval;
            LearningRequire(ReadInteractionPace(path) == InteractionPace.Fast, "A faster pace failed to replace the saved choice.");
            pacePicker.SelectedItem = "Medium";
            LearningRequire(fast < slider.Interval && slider.Interval < slow &&
                settingsSearchTimer.Interval.TotalMilliseconds == 240 && ReadInteractionPace(path) == InteractionPace.Medium &&
                WheelDistance(InteractionPace.Slow, -120, 3) < WheelDistance(interactionPace, -120, 3) &&
                WheelDistance(interactionPace, -120, 3) < WheelDistance(InteractionPace.Fast, -120, 3) &&
                WheelDistance(interactionPace, 30, 3) * -4 == WheelDistance(interactionPace, -120, 3),
                "Wheel input, slider repeat and search pacing disagree.");
            var wheel = new MouseWheelEventArgs(Mouse.PrimaryDevice, Environment.TickCount, -120)
                { RoutedEvent = Mouse.PreviewMouseWheelEvent };
            pacePicker.RaiseEvent(wheel);
            LearningRequire(wheel.Handled && interactionPace == InteractionPace.Medium,
                "A wheel gesture over a closed selector was not routed to the page.");
            wsSearch.Text = "horizon";
            LearningRequire(settingsSearchTimer.IsEnabled, "Search did not wait for typing to settle.");
            FilterWorkspaceSettings();
            LearningRequire(wsThemeStrip.Visibility == Visibility.Visible && settingGroupRows.Any(pair =>
                pair.Key.Visibility == Visibility.Visible && pair.Key.IsExpanded),
                "Advanced search hid quick appearance controls or lost the requested setting.");
            wsSearch.Text = "";
            LearningRequire(!settingsSearchTimer.IsEnabled && settingGroupRows.All(pair =>
                pair.Key.Visibility != Visibility.Visible || pair.Value.Any(item => item.Visibility == Visibility.Visible)),
                "Clearing search left an empty category or pending filter.");

            var prompt = wsPrompt.Text;
            var result = wsLast;
            foreach (var preset in QuickThemes)
            {
                await click(themeButtons[preset.Name]);
                var persisted = await Snapshot();
                LearningRequire(preset.Values().All(setting => JsonNode.DeepEquals(setting.Value, persisted["editing"]?[setting.Key])) &&
                    Palette.Dark == (preset.Mode == "dark") &&
                    (preset.Background == "auto" || Palette.Background == preset.Background && Palette.Surface == preset.Surface) &&
                    Contrast(Palette.Text, Palette.Surface) >= 4.5 && !wsDirty,
                    "The saved profile and rendered theme disagree for " + preset.Name + ". " + wsStatus.Text);
            }
            string installed = fontPicker.Items.Cast<string>().Skip(1).First(name => name != WsConfigured.Text("font_family"));
            fontPicker.SelectedItem = installed;
            await quickFontOperation;
            LearningRequire((await Snapshot())["editing"].Text("font_family") == installed &&
                string.Equals(wsPrompt.FontFamily.Source, installed, StringComparison.OrdinalIgnoreCase),
                "The font picker failed to save and render an installed family.");
            await click(restoreFont);
            var restored = await Snapshot();
            LearningRequire(restored["editing"].Text("font_family") == "system" &&
                wsPrompt.FontFamily.Source == SystemFonts.MessageFontFamily.Source &&
                restored["saved"]!.AsObject().All(entry => entry.Key == "font_family" || QuickThemes[0].Values().ContainsKey(entry.Key)),
                "Restoring Windows typography changed an unrelated profile field.");
            var unfinished = (TextBox)wsEditors["horizon"];
            unfinished.Text = "";
            await click(themeButtons["Lagoon"]);
            fineAppearance.IsExpanded = true;
            await click(wsPreview);
            LearningRequire(visualPreview.Text("theme") == "light" && visualPreview.Number("horizon") == WsEffective.Number("horizon"),
                "An unfinished calculation setting blocked or leaked into the appearance preview.");
            await click(wsRevertPreview);
            var afterEdit = await Snapshot();
            await ApplyAssistantChangeAsync(engine, new() { ["method"] = "workspace.save" }, null);
            LearningRequire(afterEdit.Number("revision") == restored.Number("revision") && wsProfileDirty &&
                wsSaveButton.Visibility == Visibility.Visible && wsReaders["theme"]()?.ToString() == "light" &&
                ReferenceEquals(unfinished, wsEditors["horizon"]) && unfinished.Text.Length == 0 &&
                prompt == wsPrompt.Text && ReferenceEquals(result, wsLast),
                "A theme choice saved, discarded or replaced work in progress.");
            return new JsonObject
            {
                ["assistant_navigation"] = true, ["assistant_live_theme"] = true, ["assistant_pace"] = true,
                ["assistant_sections"] = true,
                ["themes_selected"] = QuickThemes.Length, ["installed_font_and_restore"] = true,
                ["medium_default"] = true, ["pace_round_trip"] = true, ["closed_selector_wheel"] = true,
                ["search_grouping"] = true, ["appearance_only_autosave"] = true, ["unfinished_draft_retained"] = true
            };
        }
        finally
        {
            paceFile = null;
            File.Delete(path);
            pacePicker.SelectedItem = "Medium";
            wsSearch.Text = "";
            if (wsSelectedWorkspace != original.wsSelectedWorkspace)
                await RequestAsync("workspace.reset", ScopedProfile(new() { ["mode"] = WorkspaceMode }));
            (wsProfileScope, wsSelectedCompany, wsSelectedWorkspace, systemPreview) = original;
            AdoptWorkspaceProfile(wsModeIndex, await Snapshot(), preserveSession: true);
            fineAppearance.IsExpanded = false;
            wsPreferences.IsExpanded = false;
            await NavigateBehaviorPageAsync(originalPage);
        }
    }
}
