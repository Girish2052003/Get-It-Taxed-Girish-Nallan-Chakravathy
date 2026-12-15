using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Use regular profile keys so a preset can be edited, exported or undone like
    // any other appearance change. Contrast and OS accessibility still win.
    private sealed record ThemePreset(string Name, string Mode, string Background, string Surface, string Ink, string Accent)
    {
        public JsonObject Values() => new()
        {
            ["theme"] = Mode, ["background_color"] = Background, ["surface_color"] = Surface,
            ["text_color"] = Ink, ["accent"] = Accent
        };
    }

    private static readonly ThemePreset[] QuickThemes =
    [
        new("System", "system", "auto", "auto", "auto", BrandAccent),
        new("Lagoon", "light", "#E6F4F2", "#FAFFFE", "#123B40", "#006B67"),
        new("Parchment", "light", "#F8EEDD", "#FFFBF4", "#40291B", "#94481E"),
        new("Midnight", "dark", "#0B1726", "#172A40", "#EFF7FF", "#70C7FF"),
        new("Plum", "dark", "#211527", "#35243E", "#FFF2FD", "#EBA2DB")
    ];

    private const string WindowsFont = "Windows default";
    private readonly Dictionary<string, Button> themeButtons = new();
    private readonly ComboBox fontPicker = new() { IsTextSearchEnabled = true, MaxDropDownHeight = 310 };
    private readonly TextBlock quickStatus = new() { TextWrapping = TextWrapping.Wrap };
    private Button restoreFont = null!;
    private bool syncingQuickFont;
    private Task quickFontOperation = Task.CompletedTask;

    private void BuildQuickAppearance(StackPanel host)
    {
        WsLabel(host, "Quick themes");
        var swatches = WsRow(host);
        foreach (var preset in QuickThemes)
        {
            var button = WsButton(swatches, preset.Name, () => ChooseQuickAppearanceAsync(preset.Values(), preset.Name));
            themeButtons.Add(preset.Name, button);
            var contents = new StackPanel { Orientation = Orientation.Horizontal };
            foreach (string color in new[] { preset.Background == "auto" ? "#EDF0FF" : preset.Background, preset.Accent })
                contents.Children.Add(new Border { Background = WsColor(color), BorderBrush = WsColor("#8591A4"),
                    BorderThickness = new Thickness(1), Width = 14, Height = 14, CornerRadius = new CornerRadius(7),
                    VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 4, 0) });
            contents.Children.Add(new TextBlock { Text = preset.Name, VerticalAlignment = VerticalAlignment.Center });
            button.Content = contents;
            button.ToolTip = preset.Mode == "system" ? "Follow Windows and restore automatic colors." :
                $"Use {preset.Name} with {preset.Mode} panels and matching text and accent colors.";
            AdaptiveName(button, preset.Name + " theme");
        }
        var fields = WsRow(host);
        WsField(fields, "Installed font", fontPicker, 220);
        restoreFont = WsButton(fields, "Restore font", () => ChooseQuickAppearanceAsync(new() { ["font_family"] = "system" }, WindowsFont));
        restoreFont.VerticalAlignment = VerticalAlignment.Bottom;
        InitializeInteractionPace(fields);
        host.Children.Add(quickStatus);
        host.Children.Add(paceNote);

        // Query local families only when the panel opens. Offer text faces,
        // keeping symbol fonts and unavailable families out of the quick picker.
        wsAppearance.Expanded += (_, args) =>
        {
            if (args.OriginalSource != wsAppearance || fontPicker.Items.Count != 0) return;
            var installed = Fonts.SystemFontFamilies.Select(family => family.Source)
                .ToHashSet(StringComparer.OrdinalIgnoreCase);
            string[] candidates = ["Segoe UI", "Segoe UI Variable", "Arial", "Aptos", "Calibri", "Cambria",
                "Cascadia Mono", "Consolas", "Georgia", "Lucida Sans Unicode", "Tahoma", "Times New Roman",
                "Trebuchet MS", "Verdana", "Atkinson Hyperlegible", "Inter", "Open Sans", "Roboto", "Noto Sans"];
            fontPicker.ItemsSource = candidates.Where(installed.Contains).Prepend(WindowsFont).ToArray();
            SyncQuickFont();
        };
        fontPicker.SelectionChanged += (_, _) => { if (!fontPicker.IsDropDownOpen) CommitQuickFont(); };
        fontPicker.DropDownClosed += (_, _) => CommitQuickFont();
    }

    private void SyncQuickFont()
    {
        if (fontPicker.Items.Count == 0 || !wsEditors.TryGetValue("font_family", out var editor)) return;
        string family = WsText((TextBox)editor);
        syncingQuickFont = true;
        try
        {
            fontPicker.SelectedItem = family == "system" ? WindowsFont :
                fontPicker.Items.Cast<string>().FirstOrDefault(name => string.Equals(name, family, StringComparison.OrdinalIgnoreCase));
            fontPicker.ToolTip = fontPicker.SelectedItem ?? $"Profile font: {family}. Change a custom name in All preferences.";
        }
        finally { syncingQuickFont = false; }
    }

    private void CommitQuickFont()
    {
        if (syncingQuickFont || wsLoading || savingWorkspace || fontPicker.SelectedItem is not string selection ||
            !wsEditors.TryGetValue("font_family", out var editor)) return;
        string family = selection == WindowsFont ? "system" : selection;
        if (!string.Equals(WsText((TextBox)editor), family, StringComparison.OrdinalIgnoreCase))
            quickFontOperation = GuardWorkspaceAsync(async () =>
            {
                try { await ChooseQuickAppearanceAsync(new() { ["font_family"] = family }, selection); }
                finally { SyncQuickFont(); }
            });
    }

    private void RefreshQuickAppearance()
    {
        SyncQuickFont();
        string name = QuickThemes.FirstOrDefault(preset =>
            preset.Values().All(option => JsonNode.DeepEquals(option.Value, WsConfigured[option.Key])))?.Name ?? "Custom";
        string scope = wsProfileScope == "mode" ? WorkspaceModeNames[wsModeIndex] : wsProfileScope;
        quickStatus.Text = $"Saved theme · {name}. " + (wsProfileScope == "global"
            ? "Use Save changes to apply global edits."
            : $"Themes and fonts save automatically to {scope} when there are no other edits.");
    }

    private async Task ChooseQuickAppearanceAsync(JsonObject selection, string label)
    {
        if (wsLoading || savingWorkspace || wsReviewApply is not null || HasSharedDrafts())
            throw new UserInputException("Finish your pending settings review before choosing a theme or font.");
        var changes = new JsonObject();
        foreach (var (key, value) in selection)
        {
            if (key is not ("theme" or "background_color" or "surface_color" or "text_color" or "accent" or "font_family")
                || !wsEditors.ContainsKey(key))
                throw new UserInputException("Reload your workspace before choosing a theme or font.");
            if (!JsonNode.DeepEquals(value, wsReaders[key]())) changes[key] = value?.DeepClone();
        }
        if (changes.Count == 0) return;

        // A normal profile reload replaces all profile editors. Never trigger it
        // over another draft, an active preview or a change affecting all modes.
        if (wsProfileDirty || visualPreview is not null || wsProfileScope == "global")
        {
            foreach (var (key, value) in changes)
            {
                if (wsEditors[key] is ComboBox choice) choice.SelectedItem = WsValue(value);
                else ((TextBox)wsEditors[key]).Text = WsValue(value);
            }
            SyncQuickFont();
            quickStatus.Text = $"{label} added to your draft. Open Fine-tune to preview it or choose Save changes.";
            return;
        }
        await WriteWorkspaceAsync("workspace.save", new()
        {
            ["values"] = changes, ["revision"] = wsConfig["revision"]?.DeepClone()
        });
    }
}
