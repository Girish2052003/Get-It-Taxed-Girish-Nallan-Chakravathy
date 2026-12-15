using System.Globalization;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using Element = System.Windows.FrameworkElement;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Element = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private Expander wsAppearance = null!;
    private StackPanel wsLookInfo = null!;
    private readonly StackPanel wsThemeStrip = new(), wsAccentStrip = new();
    private readonly WrapPanel wsLookFields = new(), wsSurfaceFields = new();
    private readonly Dictionary<string, Slider> wsLookSliders = new();
    private readonly Dictionary<string, RadioButton> wsThemeChoices = new();

    private void ClearAppearanceEditors()
    {
        wsThemeStrip.Children.Clear();
        wsAccentStrip.Children.Clear();
        wsLookFields.Children.Clear();
        wsSurfaceFields.Children.Clear();
        wsLookInfo.Children.Clear();
        wsThemeChoices.Clear();
        wsLookSliders.Clear();
    }

    // Use the ordinary profile readers for every change. Preview, save, undo and
    // profile switching see the exact same draft, including partially typed values.
    private bool AddAppearanceEditor(JsonObject item, string key, string label, Element editor, ref string keywords)
    {
        Element displayed;
        switch (key)
        {
            case "theme" when editor is ComboBox choice && item["options"] is JsonArray options:
                BuildThemeChoices(choice, options);
                displayed = wsThemeStrip;
                break;
            case "accent" when editor is TextBox code:
                BuildAccentChoices(code);
                keywords += " color blue cobalt violet iris berry amber custom";
                displayed = wsAccentStrip;
                break;
            case "material":
                WsField(wsLookFields, "Panel style", editor, 274);
                editor.MinHeight = 52;
                keywords += " panel style";
                displayed = wsLookFields.Children.OfType<Element>().Last();
                break;
            case "font_size" or "blur_pct" or "opacity_pct":
                label = key switch { "font_size" => "Text size", "blur_pct" => "Background blur", _ => "Panel opacity" };
                var fields = key == "font_size" ? wsLookFields : wsSurfaceFields;
                if (!AddAppearanceSlider(fields, item, key, label, editor)) return false;
                keywords += " slider " + label;
                displayed = fields.Children.OfType<Element>().Last();
                break;
            default: return false;
        }
        keywords += " appearance";
#if !WINDOWS
        wsSearchIndex.Add((displayed, keywords));
#endif
        var details = new StackPanel();
        wsLookInfo.Children.Add(details);
        WsLabel(details, $"{label} · {item.Text("description")}");
        WsLabel(details, $"Default {WsValue(wsConfig["defaults"]?[key])}   ·   In use {WsValue(WsEffective[key])}");
        DescribeSetting(details, item, key);
        WsButton(WsRow(details), "Reset " + label.ToLowerInvariant(),
            () => ResetWorkspaceAsync(new() { ["key"] = key }, $"Reset {label}?"));
#if !WINDOWS
        wsSearchIndex.Add((details, keywords));
#endif
        return true;
    }

    private void BuildThemeChoices(ComboBox choice, JsonArray options)
    {
        // Keep the profile choice as the single source of truth. This also lets
        // new options supplied by the engine work without a matching thumbnail.
        WsVisible(choice, false);
        AdaptiveName(choice, "Theme");
        wsThemeStrip.Children.Add(choice);
        var row = WsRow(wsThemeStrip);
        var hint = WsLabel(wsThemeStrip, "");
        string group = "Theme" + Guid.NewGuid().ToString("N");
        foreach (var value in options.Entries().Select(WsValue))
        {
            var card = new StackPanel { Width = 99 };
            card.Children.Add(ThemeSample(value));
            string name = JsonFields.Label(value);
            WsLabel(card, name);
            var pick = new RadioButton
            {
                Content = card, GroupName = group, Margin = new Thickness(0, 3, 14, 4),
                VerticalAlignment = VerticalAlignment.Top
            };
            AdaptiveName(pick, name + " theme");
            wsThemeChoices[value] = pick;
            row.Children.Add(pick);
#if WINDOWS
            pick.Checked += (_, _) => choice.SelectedItem = value;
#else
            pick.IsCheckedChanged += (_, _) => { if (pick.IsChecked == true) choice.SelectedItem = value; };
#endif
        }
        void Sync()
        {
            string key = choice.SelectedItem?.ToString() ?? "";
            if (wsThemeChoices.TryGetValue(key, out var selected)) selected.IsChecked = true;
            hint.Text = key switch
            {
                "system" => "Light and dark follow your computer.",
#if WINDOWS
                "scheduled" => "Search All preferences for light hour and dark hour to set the schedule.",
#else
                "scheduled" => "Set both start times under Appearance and themes below.",
#endif
                _ => "Choose Preview appearance to try this look before saving."
            };
        }
        choice.SelectionChanged += (_, _) => Sync();
        Sync();
    }

    // A small illustration, not an image of the user's screen or data.
    private static Canvas ThemeSample(string theme)
    {
        var sample = new Canvas { Width = 94, Height = 50, HorizontalAlignment = HorizontalAlignment.Left, IsHitTestVisible = false };
        void Paint(double left, double top, double width, double height, string color, double radius)
        {
            var shape = new Border { Width = width, Height = height, Background = WsColor(color), CornerRadius = new CornerRadius(radius) };
            Canvas.SetLeft(shape, left);
            Canvas.SetTop(shape, top);
            sample.Children.Add(shape);
        }
        bool dark = theme == "dark", split = theme is "system" or "scheduled";
        Paint(0, 0, 94, 50, "#94A1CB", 7);
        Paint(1, 1, 92, 48, dark ? "#17203C" : "#EEF1FF", 6);
        Paint(6, 6, 21, 38, dark || split ? "#2C385F" : "#CDD6F8", 4);
        Paint(10, 11, 12, 4, "#647FEF", 2);
        Paint(10, 20, 10, 2, dark || split ? "#B5C5EE" : "#596995", 1);
        Paint(10, 26, 13, 2, dark || split ? "#B5C5EE" : "#596995", 1);
        Paint(33, 11, 31, 4, dark ? "#EEF1FF" : "#384669", 2);
        Paint(33, 20, 48, 3, dark ? "#98A9DC" : "#A7B3D8", 2);
        Paint(33, 32, 21, 8, "#3956DC", 4);
        if (theme == "scheduled")
        {
            Paint(65, 24, 21, 21, "#6D45D1", 11);
            Paint(74, 28, 2, 8, "#FFFFFF", 1);
            Paint(75, 34, 6, 2, "#FFFFFF", 1);
        }
        return sample;
    }

    private void BuildAccentChoices(TextBox editor)
    {
        WsLabel(wsAccentStrip, "Accent color");
        var row = WsRow(wsAccentStrip);
        var swatches = new[] { ("Cobalt", "#3956DC"), ("Iris", "#7243CB"), ("Berry", "#B62F68"), ("Amber", "#AE510D"), ("Device", "system") };
        foreach (var (name, value) in swatches)
        {
            var content = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            if (value != "system")
                content.Children.Add(new Border { Background = WsColor(value), CornerRadius = new CornerRadius(8),
                    Width = 15, Height = 15, Margin = new Thickness(0, 0, 7, 0) });
            var title = new TextBlock { Text = name, VerticalAlignment = VerticalAlignment.Center };
            content.Children.Add(title);
            var choose = new Button { Content = content, Margin = new Thickness(0, 2, 8, 2) };
            AdaptiveName(choose, "Use " + name.ToLowerInvariant() + " accent color");
            choose.Click += (_, _) => { editor.Text = value; if (!wsLoading) wsProfileDirty = true; };
            row.Children.Add(choose);
            void ShowSelection() => title.Text = string.Equals(WsText(editor), value, StringComparison.OrdinalIgnoreCase) ? "✓ " + name : name;
            ObserveLookInput(editor, ShowSelection);
            ShowSelection();
        }
        AdaptiveName(editor, "Custom accent color");
        editor.Width = 149;
        editor.VerticalAlignment = VerticalAlignment.Center;
        row.Children.Add(editor);
        WsLabel(wsAccentStrip, "Choose a color or type a code like #3956DC. Glass and blur depend on your computer.");
    }

    private static void ObserveLookInput(TextBox input, Action changed)
    {
#if WINDOWS
        input.TextChanged += (_, _) => changed();
#else
        // TextChanged can be queued in Avalonia. Use the actual property so
        // dragging and typing in quick succession keep the user's latest edit.
        input.PropertyChanged += (_, e) => { if (e.Property == TextBox.TextProperty) changed(); };
#endif
    }

    private bool AddAppearanceSlider(Panel parent, JsonObject item, string key, string label, Element editor)
    {
        // Only the appearance categories have slider shortcuts. The profile
        // schema owns the valid range. Never clamp a typed or inherited draft.
        if (editor is not TextBox input || item.Text("type") != "int" || item.Number("category_id") is < 2 or > 8 ||
            item["min"] is null || item["max"] is null) return false;
        int low = item.Number("min"), high = item.Number("max"), first = item.Number("min_nonzero", low);
        if (first < low || first >= high || (first != low && low != 0)) return false;
        var unit = item.Text("unit");
        string caption = label + (unit.Length == 0 ? "" : $" ({unit})");
        var slider = new Slider
        {
            Minimum = first, Maximum = high, TickFrequency = 1, SmallChange = 1,
            LargeChange = Math.Max(1, (high - first) / 10), IsSnapToTickEnabled = true,
            VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 9, 0)
        };
#if WINDOWS
        SetSliderPace(slider);
#endif
        wsLookSliders.Add(key, slider);
        var block = new StackPanel { Width = 274, Margin = new Thickness(0, 4, 16, 5) };
        WsLabel(block, caption);
        var controls = new Grid();
        controls.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        controls.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        AdaptiveName(slider, caption);
        AdaptiveName(input, "Exact " + caption.ToLowerInvariant());
        input.Width = 91;
        input.VerticalContentAlignment = VerticalAlignment.Center;
        Grid.SetColumn(input, 1);
        controls.Children.Add(slider);
        controls.Children.Add(input);
        block.Children.Add(controls);
        parent.Children.Add(block);
        bool changing = false;
        CheckBox? follow = null;
        void SetNumber(double value)
        {
            if (changing) return;
            input.Text = Math.Round(value).ToString(CultureInfo.InvariantCulture);
            if (!wsLoading) wsProfileDirty = true;
        }
        if (first != low)
        {
            // The profile uses zero for automatic text scaling. The manual
            // slider starts at the first valid nonzero value, not one.
            follow = new CheckBox { Content = "Follow device" };
            AdaptiveName(follow, "Follow device for " + label);
            block.Children.Add(follow);
            slider.Value = Math.Clamp(100, first, high);
#if WINDOWS
            follow.Checked += (_, _) => SetNumber(0);
            follow.Unchecked += (_, _) => SetNumber(slider.Value);
#else
            follow.IsCheckedChanged += (_, _) => SetNumber(follow.IsChecked == true ? 0 : slider.Value);
#endif
        }
        void Sync()
        {
            bool valid = int.TryParse(WsText(input), NumberStyles.Integer, CultureInfo.InvariantCulture, out int number);
            changing = true;
            try
            {
                if (follow is not null)
                {
                    bool automatic = valid && number == 0;
                    follow.IsChecked = automatic;
                    slider.IsEnabled = !automatic;
                }
                if (valid && number >= first && number <= high) slider.Value = number;
            }
            finally { changing = false; }
        }
        Sync();
        ObserveLookInput(input, Sync);
        slider.ValueChanged += (_, _) => SetNumber(slider.Value);
        return true;
    }
}
