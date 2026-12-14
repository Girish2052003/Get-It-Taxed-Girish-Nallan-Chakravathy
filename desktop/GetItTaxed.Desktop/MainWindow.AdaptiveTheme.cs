#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Paint = System.Windows.Media.Brush;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Paint = Avalonia.Media.IBrush;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private const string BrandAccent = "#3956DC";
    // The thin line around a card is decorative. Controls that rely on a
    // boundary for identification and all focus indicators use stronger ink.
    private string SoftOutline => Palette.HighContrast ? Palette.Border :
        Mix(Palette.Surface, Palette.Text, Palette.Dark ? .16 : .12);
    private string SidebarHover => Palette.HighContrast ? Palette.Background : Mix(Palette.Surface, Palette.Accent, .085);
    private string SidebarSelected => Palette.HighContrast ? Palette.Accent :
        Mix(Palette.Surface, Palette.Accent, Palette.Dark ? .22 : .14);
    private string SidebarSelectedText => Palette.HighContrast ? Palette.OnAccent : Legible(Palette.Focus, 4.5, SidebarSelected);
    private static double ControlRadius(VisualDesign style) => Math.Round(style.Radius * .75);
    private Paint primaryFill = Brushes.Transparent;
    private Paint sideFill = Brushes.Transparent;
    private string AccentHoverInk => Legible(Mix(Palette.Accent, Palette.OnAccent, .08),
        Palette.HighContrast ? 7 : 4.5, Palette.OnAccent);

    private static bool IsPrimary(Button button)
    {
#if WINDOWS
        if (button.TryFindResource("PrimaryButton") is Style primary && button.Style == primary) return true;
#endif
        return button.Background is SolidColorBrush solid &&
            solid.Color == WsColor(BrandAccent).Color;
    }

    private Paint PrimaryFill(VisualDesign style)
    {
        if (!style.Gradient) return BrushFor(Palette.Accent);
        string end = Mix(Palette.Accent, Palette.Dark ? "#C2A8FF" : "#7545DC", .78);
        // Keep a custom accent recognizable. Do not mix in a second hue if
        // this would place the chosen foreground on an unreadable background.
        if (Contrast(end, Palette.OnAccent) < 4.5 || Contrast(end, Palette.Surface) < 3)
            return BrushFor(Palette.Accent);
        var fill = new LinearGradientBrush();
#if WINDOWS
        fill.StartPoint = new Point(0, .1); fill.EndPoint = new Point(1, .9);
#else
        fill.StartPoint = new RelativePoint(0, .1, RelativeUnit.Relative);
        fill.EndPoint = new RelativePoint(1, .9, RelativeUnit.Relative);
#endif
        fill.GradientStops.Add(new GradientStop(BrushFor(Palette.Accent).Color, 0));
        fill.GradientStops.Add(new GradientStop(BrushFor(end).Color, 1));
#if WINDOWS
        fill.Freeze();
#endif
        return fill;
    }

    // Two stationary brushes share the existing window and shell. They need
    // no background image, new layout elements, bitmap capture or timer.
    private RadialGradientBrush DiffuseLight(double x, double y, double rx, double ry, string center, string edge)
    {
        var glow = new RadialGradientBrush();
#if WINDOWS
        glow.Center = glow.GradientOrigin = new Point(x, y);
        glow.RadiusX = rx; glow.RadiusY = ry;
#else
        glow.Center = glow.GradientOrigin = new RelativePoint(x, y, RelativeUnit.Relative);
        glow.RadiusX = new RelativeScalar(rx, RelativeUnit.Relative);
        glow.RadiusY = new RelativeScalar(ry, RelativeUnit.Relative);
#endif
        glow.GradientStops.Add(new GradientStop(BrushFor(center).Color, 0));
        glow.GradientStops.Add(new GradientStop(BrushFor(edge).Color, 1));
#if WINDOWS
        glow.Freeze();
#endif
        return glow;
    }

    private void PaintCanvas(VisualDesign style)
    {
        primaryFill = PrimaryFill(style);
        int opacity = glassActive ? Math.Max(style.Opacity, 100 - style.Blur / 4) : 100;
        string canvas = WithAlpha(Palette.Background, opacity);
        sideFill = BrushFor(WithAlpha(Palette.Surface, MaterialOpacity(style)));
        if (!style.Gradient)
        {
            Background = BrushFor(canvas);
            VisualShell.Background = null;
            return;
        }

        string violet = Mix(Palette.Accent, "#9861FB", .78);
        string blue = Mix(Palette.Accent, "#5798FF", .7);
        // Fade to the selected base rather than washing the entire window
        // in an accent. Solid fallback always paints an opaque bottom layer.
        string glow = Mix(Palette.Background, violet, Palette.Dark ? .23 : .15);
        Background = DiffuseLight(.93, -.08, .68, .84, WithAlpha(glow, opacity), canvas);
        VisualShell.Background = DiffuseLight(.1, .94, .72, .87, WithAlpha(blue, Palette.Dark ? 17 : 15), WithAlpha(blue, 0));
    }

    // Retain native editor, keyboard, accessibility and popup behavior. Both
    // Fluent themes expose these tokens for their built-in controls.
    private void ApplyControlTheme(VisualDesign style)
    {
        var corners = new CornerRadius(ControlRadius(style));
#if WINDOWS
        Resources["InterfaceCorners"] = corners;
        Resources["FocusLine"] = new Thickness(style.FocusWidth);
#endif
        Resources["ControlCornerRadius"] = corners;
        Resources["OverlayCornerRadius"] = new CornerRadius(style.Radius);
        foreach (var (key, value) in new Dictionary<string, string>
        {
            ["ButtonBackgroundPointerOver"] = SidebarHover, ["ButtonBackgroundPressed"] = SidebarSelected,
            ["ButtonForegroundPointerOver"] = Palette.Text, ["ButtonForegroundPressed"] = SidebarSelectedText,
            ["ButtonBorderBrushPointerOver"] = Palette.Focus, ["ButtonBorderBrushPressed"] = Palette.Focus,
            ["ComboBoxBackgroundPointerOver"] = SidebarHover, ["ComboBoxBackgroundPressed"] = SidebarHover,
            ["ComboBoxForeground"] = Palette.Text, ["ComboBoxBorderBrushPointerOver"] = Palette.Focus,
            ["TextControlBackgroundPointerOver"] = Palette.Surface, ["TextControlForegroundPointerOver"] = Palette.Text,
            ["TextControlBorderBrushPointerOver"] = Palette.Focus, ["TextControlBorderBrushFocused"] = Palette.Focus,
            ["ExpanderHeaderBackground"] = Palette.Surface, ["ExpanderHeaderForeground"] = Palette.Text,
            ["ExpanderHeaderBackgroundPointerOver"] = SidebarHover, ["ExpanderHeaderForegroundPointerOver"] = Palette.Text,
            ["ExpanderHeaderBorderBrush"] = SoftOutline, ["ExpanderContentBackground"] = Palette.Surface,
            ["ExpanderContentBorderBrush"] = SoftOutline
        }) Resources[key] = BrushFor(value);
    }
}
