using System.Globalization;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // All color calculations use sRGB. Adjust colors, never values in the underlying report.
    private sealed record SystemAppearance(bool Dark, bool HighContrast, bool ReducedMotion, bool Opaque,
        string Accent, int Scale, bool Constrained);
    private sealed record VisualDesign(VisualPalette Colors, string Material, int Opacity, int Blur, int Depth,
        int Radius, int Line, int FocusWidth, int Target, bool Gradient, int Motion, int Scale, double Size,
        string Family, string Weight, int Spacing, int Padding, string Locale, string Direction, string Chart,
        int Sidebar, bool Collapsed, bool Locked, bool Restore, bool Constrained, bool AdaptiveLayout);

    private static double RelativeLuminance(string color)
    {
        static double Linear(int value)
        {
            double channel = value / 255.0;
            return channel <= .04045 ? channel / 12.92 : Math.Pow((channel + .055) / 1.055, 2.4);
        }
        int rgb = Convert.ToInt32(color[1..], 16);
        return .2126 * Linear(rgb >> 16) + .7152 * Linear((rgb >> 8) & 255) + .0722 * Linear(rgb & 255);
    }

    private static double Contrast(string a, string b)
    {
        double x = RelativeLuminance(a), y = RelativeLuminance(b);
        return (Math.Max(x, y) + .05) / (Math.Min(x, y) + .05);
    }

    private static string Mix(string a, string b, double amount)
    {
        int first = Convert.ToInt32(a[1..], 16), last = Convert.ToInt32(b[1..], 16);
        int Channel(int shift) => (int)Math.Round(((first >> shift) & 255) * (1 - amount) + ((last >> shift) & 255) * amount);
        return $"#{Channel(16):X2}{Channel(8):X2}{Channel(0):X2}";
    }

    private static string Legible(string preferred, double minimum, params string[] surfaces)
    {
        double Score(string color) => surfaces.Min(background => Contrast(color, background));
        if (Score(preferred) >= minimum) return preferred;
        string pole = Score("#000000") > Score("#FFFFFF") ? "#000000" : "#FFFFFF";
        for (int step = 1; step < 100; step++)
        {
            string candidate = Mix(preferred, pole, step / 100.0);
            if (Score(candidate) >= minimum) return candidate;
        }
        return pole;
    }

    private static VisualDesign ResolveDesign(JsonObject options, SystemAppearance system, int hour)
    {
        bool Flag(string key, bool defaultValue = false) => options[key] is null ? defaultValue : options.Flag(key);
        int Number(string key, int fallback, int low, int high) => Math.Clamp(
            int.TryParse(options[key]?.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out int n) ? n : fallback, low, high);
        string ColorSetting(string key, string fallback)
        {
            string candidate = options.Text(key);
            return candidate.Length == 7 && candidate[0] == '#' && candidate.Skip(1).All(char.IsAsciiHexDigit)
                ? candidate.ToUpperInvariant() : fallback;
        }
        bool follow = Flag("follow_accessibility", true);
        bool high = Flag("high_contrast") || (follow && system.HighContrast);
        int start = Number("light_hour", 7, 0, 23), end = Number("dark_hour", 19, 0, 23);
        bool daytime = start < end ? hour >= start && hour < end : hour >= start || hour < end;
        bool dark = options.Text("theme") switch
        {
            "dark" => true, "light" => false, "scheduled" when start != end => !daytime, _ => system.Dark
        };
        string baseColor = dark ? "#000000" : "#FFFFFF";
        string ink = dark ? "#FFFFFF" : "#000000";
        double minimum = high ? 7 : Flag("adaptive_contrast", true) ? 5 : 4.5;
        string Ground(string preferred)
        {
            if (high) return baseColor;
            // Keep both surfaces on the same side of the contrast threshold.
            return Legible(preferred, minimum + 1, ink, dark ? "#F7F9FA" : "#0A0D11");
        }
        string background = Ground(ColorSetting("background_color", dark ? "#11162B" : "#F5F6FD"));
        string surface = Ground(ColorSetting("surface_color", dark ? "#1C2540" : "#FFFFFF"));
        string requested = ColorSetting("accent", options.Text("accent") == "system" ? system.Accent : BrandAccent);
        bool conserve = Flag("adaptive_effects", true) && system.Constrained;
        bool solid = high || conserve || (follow && system.Opaque);
        string material = solid ? "solid" : options.Text("material", "auto");
        int blur = Number("blur_pct", 60, 0, 100);
        int opacity = material == "solid" ? 100 : Number("opacity_pct", 92, 75, 100);
        // Even a pure black/white desktop behind glass must retain the requested contrast.
        string Extreme(string ground) => Mix(ground, ink, 1 - opacity / 100.0);
        while (opacity < 100 && (Contrast(ink, Extreme(surface)) < minimum || Contrast(ink, Extreme(background)) < minimum)) opacity++;
        string[] grounds = [background, surface, Extreme(surface), Extreme(background)];
        string accent = Legible(requested, high ? 7 : 3.1, grounds);
        string text = Legible(high ? ink : ColorSetting("text_color", dark ? "#F1F4FF" : "#192441"), minimum, grounds);
        string muted = Legible(Mix(text, surface, .23), minimum, grounds);
        string focus = Legible(requested, high ? 7 : 4.5, grounds);
        string onAccent = Legible("#FFFFFF", high ? 7 : 4.5, accent);
        var colors = new VisualPalette(background, surface, text, muted, Legible(Mix(surface, text, .36), high ? 7 : 3, grounds),
            accent, onAccent, focus, Legible(dark ? "#FFC3A9" : "#A5352F", minimum, grounds),
            Legible(dark ? "#ADC5FF" : "#3449AF", minimum, grounds), dark, high);
        string motion = options.Text("motion", "auto");
        int strength = motion == "off" || (follow && system.ReducedMotion) || conserve ? 0
            : Number("motion_pct", 60, 0, motion == "reduced" ? 15 : 100);
        double density = options.Text("density") switch { "compact" => .7, "spacious" => 1.4, _ => 1 };
        int scale = Number("text_scale_pct", 0, 0, 200);
        if (scale == 0) scale = follow ? system.Scale : 100;
        scale = Math.Clamp(scale, 80, 200);
        return new(colors, material, opacity, blur, solid ? 0 : Number("shadow_depth", 3, 0, 12),
            Number("corner_radius", 12, 0, 24), Number("border_width", 1, high ? 2 : 0, 5),
            Number("focus_width", 2, high ? 3 : 1, 6), Number("target_size", 36, 24, 60),
            !solid && Flag("gradients", true), strength, scale,
            Math.Max(10, Number("font_size", 14, 10, 40) * scale / 100.0),
            options.Text("font_family", "system"), options.Text("font_weight", "normal"),
            (int)Math.Round(Number("spacing", 8, 0, 24) * density), (int)Math.Round(Number("padding", 12, 0, 32) * density),
            options.Text("locale", "system"), options.Text("direction", "auto"), options.Text("chart_palette", "auto"),
            Number("sidebar_width", 220, 150, 450), Flag("sidebar_collapsed"), Flag("lock_navigation"), Flag("restore_window", true),
            conserve, Flag("adaptive_layout", true) && !Flag("lock_layout") && options.Text("adaptation_level") != "static");
    }

    private string ChartInk(int index, string? palette = null)
    {
        string[] series = (palette ?? visualDesign?.Chart) switch
        {
            "monochrome" => [Palette.Text, Palette.Muted, Palette.Border],
            "accessible" => ["#0072B2", "#D55E00", "#654AC3", "#CC79A7", "#E69F00", "#56B4E9"],
            _ => [Palette.Accent, "#BF4B5A", "#8057CF", "#B55B16", "#2172AD", "#A24280"]
        };
        return Legible(series[(int)((uint)index % series.Length)], Palette.HighContrast ? 7 : 3.1, Palette.Surface, Palette.Background);
    }
}
