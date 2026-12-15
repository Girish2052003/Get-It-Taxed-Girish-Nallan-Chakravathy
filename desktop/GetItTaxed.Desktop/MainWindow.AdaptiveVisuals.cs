using System.Globalization;
using System.Runtime.CompilerServices;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Media;
using Element = System.Windows.FrameworkElement;
using Widget = System.Windows.Controls.Control;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Automation;
using Element = Avalonia.Controls.Control;
using Widget = Avalonia.Controls.Primitives.TemplatedControl;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record VisualPalette(string Background, string Surface, string Text, string Muted, string Border,
        string Accent, string OnAccent, string Focus, string Warning, string Good, bool Dark, bool HighContrast);

    private VisualPalette Palette { get; set; } = new("#F5F6FD", "#FFFFFF", "#192441", "#4E5A77", "#777F97",
        BrandAccent, "#FFFFFF", BrandAccent, "#A5352F", "#3449AF", false, false);
    private CultureInfo VisualCulture { get; set; } = CultureInfo.CurrentCulture;
    private static readonly ConditionalWeakTable<object, object> Charts = new();
    private static void PreserveChart(object node) => Charts.GetOrCreateValue(node);
    private static void AdaptiveName(Element node, string name) => AutomationProperties.SetName(node, name);
    private JsonObject? visualPreview;
    private VisualDesign? visualDesign;
    private string SeriesColor(int index, string? palette = null) => ChartInk(index, palette);
    private int visualRevision;
    private bool fontUnavailable;
    private string? lastFont;
    private FontFamily? visualFont;
    private readonly Dictionary<string, SolidColorBrush> visualBrushes = new();
    private SolidColorBrush BrushFor(string key)
    {
        if (!visualBrushes.TryGetValue(key, out var value)) visualBrushes[key] = value = WsColor(key);
        return value;
    }

    private void PreviewAdaptiveVisuals(JsonObject? values)
    {
        visualPreview = values?.DeepClone().AsObject();
        ApplyAdaptiveVisuals();
    }

    private void ResolveFont(string requested)
    {
        if (lastFont == requested) return;
        lastFont = requested;
        bool useSystem = string.IsNullOrWhiteSpace(requested) || requested.Equals("system", StringComparison.OrdinalIgnoreCase);
#if WINDOWS
        visualFont = useSystem ? null : Fonts.SystemFontFamilies.FirstOrDefault(x => string.Equals(x.Source, requested, StringComparison.OrdinalIgnoreCase));
        fontUnavailable = !useSystem && visualFont is null;
        visualFont ??= SystemFonts.MessageFontFamily;
#else
        visualFont = null;
        if (!useSystem)
        {
            // Some Linux system font catalogs contain web-only fonts that the
            // renderer cannot parse. Validate the family before styling controls.
            try
            {
                visualFont = FontManager.Current.SystemFonts.FirstOrDefault(x => string.Equals(x.Name, requested, StringComparison.OrdinalIgnoreCase));
                if (visualFont is not null)
                    foreach (var weight in new[] { FontWeight.Normal, FontWeight.Medium, FontWeight.SemiBold, FontWeight.Bold })
                        _ = new Typeface(visualFont, FontStyle.Normal, weight).GlyphTypeface;
            }
            catch (Exception ex) when (ex is not OutOfMemoryException) { visualFont = null; }
        }
        fontUnavailable = !useSystem && visualFont is null;
        visualFont ??= new FontFamily("avares://Avalonia.Fonts.Inter/Assets#Inter");
#endif
    }

    private static FontWeight Weight(VisualDesign style) => style.Weight switch
    {
#if WINDOWS
        "medium" => FontWeights.Medium, "bold" => FontWeights.Bold, _ => FontWeights.Normal
#else
        "medium" => FontWeight.Medium, "bold" => FontWeight.Bold, _ => FontWeight.Normal
#endif
    };

    private static string WithAlpha(string value, int percent) => $"#{(int)Math.Ceiling(percent * 2.55):X2}{value[1..]}";
    private int MaterialOpacity(VisualDesign style) => glassActive || style.Material == "tint" ? style.Opacity : 100;

    private void ConfigureWindow(VisualDesign style)
    {
        Palette = style.Colors;
        visualRevision++;
        visualBrushes.Clear();
        ResolveFont(style.Family);
        try { VisualCulture = style.Locale == "system" ? CultureInfo.CurrentCulture : CultureInfo.GetCultureInfo(style.Locale); }
        catch (CultureNotFoundException) { VisualCulture = CultureInfo.CurrentCulture; }
        FlowDirection = style.Direction == "rtl" || (style.Direction == "auto" && VisualCulture.TextInfo.IsRightToLeft)
            ? FlowDirection.RightToLeft : FlowDirection.LeftToRight;
#if WINDOWS
        if (!string.IsNullOrEmpty(VisualCulture.Name)) Language = System.Windows.Markup.XmlLanguage.GetLanguage(VisualCulture.IetfLanguageTag);
#endif
        NativeTheme();
        ApplyControlTheme(style);
        glassActive = NativeBackdrop(style);
        FontFamily = visualFont!;
        FontSize = style.Size;
        FontWeight = Weight(style);
        Foreground = BrushFor(Palette.Text);
        PaintCanvas(style);
        if (style.Motion == 0 || Palette.HighContrast) FinishTransition();
        UpdateResponsiveLayout();
        string material = glassActive ? "native glass" : style.Material == "tint" ? "tinted" : "opaque";
        if (!glassActive && style.Blur > 0 && style.Material is "auto" or "glass") material = "opaque fallback";
        if (style.Constrained) material = systemPreview is null && (visualPreview ?? WsEffective).Flag("adaptive_ui_latency") && uiResponsiveness.Constrained
            ? "optional effects reduced to keep the interface responsive" : "reduced effects under load";
        var words = LanguageForShell();
        LocalizeShell(words);
        string theme = Palette.Dark ? words.Dark : words.Light;
        VisualStatus.Text = $"{theme} · Text size {style.Size:0.#} · {style.Scale}%" + (Palette.HighContrast ? " · " + words.HighContrast : "") +
            (fontUnavailable ? " · Using your computer’s font" : "");
        string hint = $"{material}. Text contrast {Math.Min(Contrast(Palette.Text, Palette.Background), Contrast(Palette.Text, Palette.Surface)):F1} to 1. " +
            $"Regional formats   {DateTime.Today.ToString("d", VisualCulture)} · {12345.67m.ToString("N2", VisualCulture)}. " +
            "Control F6 toggles navigation. Control K finds a page. Control 1–9 and 0 open pages. Control comma opens settings.";
#if WINDOWS
        VisualStatus.ToolTip = hint;
#else
        ToolTip.SetTip(VisualStatus, hint);
#endif
        AdaptiveName(VisualStatus, VisualStatus.Text + ". " + hint);
        RefreshAdaptiveCharts();
    }

    // Both UI frameworks already apply display DPI. Adapt the factory font to
    // usable logical space without double-scaling or replacing accessibility choices.
    internal static int AutomaticTextSize(double width, double height) =>
        width >= 1480 && height >= 850 ? 16 : width >= 1050 && height >= 620 ? 15 : 14;
    private int responsiveFont;

    private VisualDesign FitTypography(VisualDesign style)
    {
        responsiveFont = AutomaticTextSize(ShellWidth, ShellHeight);
        if (!style.AdaptiveLayout || visualPreview is not null || style.Scale != 100 || style.Size != 14 ||
            wsConfig["overrides"] is JsonObject overrides &&
            (overrides.ContainsKey("font_size") || overrides.ContainsKey("text_scale_pct"))) return style;
        return style with { Size = responsiveFont };
    }

    private void ApplyAdaptiveVisuals()
    {
        if (!visualReady || closing || visualApplying) return;
        visualApplying = true;
        try
        {
            var values = visualPreview ?? WsEffective;
            var system = systemPreview ?? ObserveSystem();
            if (systemPreview is null && values.Flag("adaptive_ui_latency") && uiResponsiveness.Constrained)
                system = system with { Constrained = true };
            var next = ResolveDesign(values, system, (timePreview ?? DateTime.Now).Hour);
            next = FitTypography(next);
            if (next != visualDesign)
            {
                visualDesign = next;
                ConfigureWindow(next);
            }
            RestoreWindowPosition();
            ApplyVisualTree(VisualShell);
            if (visualDesign is { } design) StyleWorkspaceComposer(design);
#if WINDOWS
            NoticeSeverity.Foreground = BrushFor(Palette.Warning);
            NoticeText.Foreground = BrushFor(visualError ? Palette.Warning : Palette.Text);
            NoticeBar.Background = BrushFor(Palette.Surface);
            ConnectionStatus.Foreground = BrushFor(Palette.Text);
#else
            notice.Foreground = BrushFor(visualError ? Palette.Warning : Palette.Text);
            VisualSidebar.Background = sideFill;
            HighlightPage();
#endif
        }
        finally { visualApplying = false; }
    }

    private sealed class Baseline(Element node)
    {
        // An inherited enlarged size is already scaled. Only rescale headings
        // with their own typography, even when generated during live preview.
        public readonly double Size = node switch
        {
#if WINDOWS
            TextBlock b when b.ReadLocalValue(TextBlock.FontSizeProperty) != DependencyProperty.UnsetValue || b.Style != null => b.FontSize,
#else
            TextBlock b when b.IsSet(TextBlock.FontSizeProperty) => b.FontSize,
#endif
            _ => 0
        };
        public readonly double Width = node.Width, MinHeight = node.MinHeight, MinWidth = node.MinWidth;
        public readonly Thickness Margin = node.Margin;
        public readonly bool Primary = node is Button button && IsPrimary(button);
        public int Revision;
    }

    private readonly ConditionalWeakTable<Element, Baseline> visualBaselines = new();

    // Walk only the application-owned logical content. Platform templates,
    // popups, list virtualization and chart geometry retain their own lifecycle.
    private void ApplyVisualTree(Element element, bool onAccent = false)
    {
        if (visualDesign is not { } style || Charts.TryGetValue(element, out _)) return;
        var basis = visualBaselines.GetValue(element, static e => new Baseline(e));
        bool first = basis.Revision == 0;
        if (basis.Revision != visualRevision)
        {
            basis.Revision = visualRevision;
            double size = style.Size;
            if (basis.Size > 15 && element is TextBlock)
                size = Math.Max(size, basis.Size * style.Scale / 100.0);
            if (element is TextBlock label)
            {
                label.FontSize = size;
                label.TextWrapping = TextWrapping.Wrap;
                label.FontFamily = visualFont!;
                label.Foreground = BrushFor(onAccent ? Palette.OnAccent : label == wsPlaceholder || label == wsPromptHint ? Palette.Muted : Palette.Text);
                if (basis.Size <= 15) label.FontWeight = Weight(style);
            }
            else if (element is Border border) StyleSurface(border, style);
            else if (element is Widget widget) StyleWidget(widget, style, basis, first);
            if (element is StackPanel or Button or TextBox or CheckBox or ComboBox or TextBlock)
            {
                var old = basis.Margin;
                element.Margin = new Thickness(old.Left, old.Top, old.Right > 0 ? style.Spacing : 0,
                    old.Bottom > 0 ? Math.Max(1, style.Spacing * .65) : 0);
                if (double.IsFinite(basis.Width) && basis.Width >= 80)
                    element.Width = Math.Min(650, basis.Width * Math.Max(1, style.Size / 16.0));
            }
        }
        // The navigation shell owns the selected icon and label as a unit.
#if WINDOWS
        if (element is RadioButton { GroupName: "Page" }) return;
#else
        if (element is Button nav && navigation.ContainsValue(nav)) return;
#endif
        switch (element)
        {
            case Panel p:
                foreach (Element child in p.Children.OfType<Element>()) ApplyVisualTree(child, onAccent);
                break;
            case Border { Child: Element child }: ApplyVisualTree(child, onAccent); break;
            case ContentControl { Content: Element child }: ApplyVisualTree(child, basis.Primary); break;
        }
    }

    private void StyleSurface(Border border, VisualDesign style)
    {
        if (border.Child is null) return;
        if (ReferenceEquals(VisualSidebar, border))
        {
            border.Background = sideFill;
            return;
        }
        if (border.Child is not StackPanel)
        {
            if (border.Background is not null) border.Background = BrushFor(Palette.Surface);
            return;
        }
        int opacity = MaterialOpacity(style);
        border.Background = BrushFor(WithAlpha(Palette.Surface, opacity));
        border.CornerRadius = new CornerRadius(style.Radius);
        border.BorderBrush = BrushFor(SoftOutline);
        border.BorderThickness = new Thickness(style.Line);
        border.Padding = new Thickness(style.Padding);
#if WINDOWS
        border.Effect = style.Depth > 0 ? new System.Windows.Media.Effects.DropShadowEffect
        { BlurRadius = 4 + style.Depth * 4, Direction = 270, ShadowDepth = style.Depth,
          Color = BrushFor("#121B52").Color, Opacity = Palette.Dark ? .12 : .055 } : null;
#else
        border.BoxShadow = style.Depth > 0 ? new BoxShadows(new BoxShadow
        { Blur = 4 + style.Depth * 4, OffsetY = style.Depth,
          Color = Color.FromArgb(Palette.Dark ? (byte)61 : (byte)24, 18, 27, 82) }) : default;
#endif
    }

    private void StyleWidget(Widget control, VisualDesign style, Baseline basis, bool first)
    {
        control.FontFamily = visualFont!;
        control.FontSize = style.Size;
        control.FontWeight = Weight(style);
        control.Foreground = BrushFor(basis.Primary ? Palette.OnAccent : Palette.Text);
        if (control is GridSplitter) return;
        if (control is ScrollViewer or Expander || control.GetType() == typeof(ContentControl))
        {
            if (control is Expander expander)
            {
                control.Background = BrushFor(Palette.Surface);
                control.BorderBrush = BrushFor(SoftOutline);
#if !WINDOWS
                control.CornerRadius = new CornerRadius(style.Radius);
#endif
                if (expander.Header is string header) AdaptiveName(control, header);
            }
            return;
        }
        bool interactive = control is TextBox or ComboBox or Button or CheckBox or RadioButton or ListBox or Slider;
#if WINDOWS
        interactive |= control is PasswordBox or DataGrid;
        if (control is DataGrid grid)
        {
            grid.RowBackground = grid.Background = BrushFor(Palette.Surface);
            grid.AlternatingRowBackground = BrushFor(Palette.Background);
            grid.HorizontalGridLinesBrush = BrushFor(SoftOutline);
            grid.MinRowHeight = Math.Max(style.Target, style.Size * 1.8);
            grid.RowHeight = grid == HistoryGrid && HistorySummaryColumn.Visibility == Visibility.Visible
                ? double.NaN : grid.MinRowHeight;
        }
#endif
        if (control is ProgressBar bar)
        {
            bar.Foreground = BrushFor(Palette.Accent); bar.Background = BrushFor(Palette.Background);
        }
        if (!interactive) return;
        if (first)
        {
            control.GotFocus += (_, _) => MarkFocus(control, true);
            control.LostFocus += (_, _) => MarkFocus(control, false);
            NameInteractive(control);
        }
        control.MinHeight = Math.Max(basis.MinHeight, Math.Max(style.Target,
            style.Size * 1.55 + Math.Max(4, style.Padding * .9) + Math.Max(style.FocusWidth, style.Line) * 2));
        control.MinWidth = Math.Max(basis.MinWidth, style.Target);
        if (control is Button or TextBox or ComboBox)
            control.Padding = new Thickness(style.Padding, Math.Max(2, style.Padding * .45), style.Padding, Math.Max(2, style.Padding * .45));
#if WINDOWS
        if (control == wsMode)
        {
            // The first WPF wrap pass can size the box to the selection alone.
            // Reserve room for every label and the drop-down button before layout.
            var face = new Typeface(wsMode.FontFamily, wsMode.FontStyle, wsMode.FontWeight, wsMode.FontStretch);
            double pixelsPerDip = VisualTreeHelper.GetDpi(wsMode).PixelsPerDip;
            double label = WorkspaceModeNames.Max(name => new FormattedText(name, VisualCulture, FlowDirection,
                face, wsMode.FontSize, wsMode.Foreground, pixelsPerDip).WidthIncludingTrailingWhitespace);
            double arrow = Math.Max(SystemParameters.VerticalScrollBarWidth, style.Target);
            wsMode.MinWidth = Math.Max(wsMode.MinWidth, Math.Ceiling(label + wsMode.Padding.Left +
                wsMode.Padding.Right + arrow + 2 * style.FocusWidth));
        }
#endif
        if (control is not (CheckBox or RadioButton or Slider))
            control.Background = basis.Primary ? primaryFill : BrushFor(Palette.Surface);
        if (basis.Primary)
        {
#if WINDOWS
            control.FontWeight = style.Weight == "bold" ? FontWeights.Bold : FontWeights.SemiBold;
#else
            control.FontWeight = style.Weight == "bold" ? FontWeight.Bold : FontWeight.SemiBold;
            control.Resources["ButtonForegroundPointerOver"] = control.Resources["ButtonForegroundPressed"] = BrushFor(Palette.OnAccent);
            control.Resources["ButtonBackgroundPointerOver"] = control.Resources["ButtonBackgroundPressed"] = BrushFor(AccentHoverInk);
#endif
        }
#if WINDOWS
        if (control is Button button && button.Tag is null or Brush) button.Tag = BrushFor(basis.Primary ? AccentHoverInk : SidebarHover);
        if (control is RadioButton { GroupName: "Page" } nav)
        {
            nav.ClearValue(ForegroundProperty);
            nav.ClearValue(BackgroundProperty);
        }
#else
        control.CornerRadius = new CornerRadius(ControlRadius(style));
#endif
        MarkFocus(control, control.IsKeyboardFocusWithin);
    }

    private void MarkFocus(Widget control, bool active)
    {
        if (visualDesign is not { } style) return;
        bool colored = visualBaselines.TryGetValue(control, out var baseline) && baseline.Primary;
        bool subtle = control == wsPrompt || control == GuideToggle || control == AppRefreshButton || control == VisualToggle ||
            control == wsSend || control == wsAttach || control == wsPickFolder || control == wsRemove ||
            (control is Button button && button.Parent == wsShortcuts);
        control.BorderBrush = !active && (subtle || control is CheckBox || control is RadioButton { GroupName: "AuditExecutionMode" }) && !Palette.HighContrast ? Brushes.Transparent :
            BrushFor(active ? colored ? Palette.OnAccent : Palette.Focus : control is Button ? SoftOutline : Palette.Border);
        control.BorderThickness = new Thickness(active ? style.FocusWidth : Math.Max(1, style.Line));
    }

    private static void NameInteractive(Widget control)
    {
        if (!string.IsNullOrWhiteSpace(AutomationProperties.GetName(control))) return;
        if (control is ContentControl content)
        {
            string? label = content.Content switch { string s => s, TextBlock b => b.Text, _ => null };
            if (!string.IsNullOrWhiteSpace(label)) { AdaptiveName(control, label.Replace("_", "")); return; }
        }
        if (control.Parent is Panel panel)
        {
            string? caption = panel.Children.OfType<Element>().TakeWhile(node => node != control)
                .OfType<TextBlock>().LastOrDefault()?.Text;
            if (!string.IsNullOrWhiteSpace(caption)) { AdaptiveName(control, caption); return; }
        }
        if (!string.IsNullOrWhiteSpace(control.Name)) AdaptiveName(control, control.Name);
        else if (control is TextBox { IsReadOnly: true }) AdaptiveName(control, "Read-only details");
    }

}
