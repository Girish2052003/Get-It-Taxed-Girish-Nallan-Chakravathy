#if WINDOWS
using System.Windows.Controls;
using System.Windows.Media;
#else
using Avalonia.Controls;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private void ExerciseTheme()
    {
#if WINDOWS
        LearningRequire(WsColor(BrandAccent).IsFrozen, "A new theme color must be ready before layout.");
#endif
        var action = new Button { Content = "Check", Background = WsColor(BrandAccent) };
        PreviewAdaptiveVisuals(new() { ["theme"] = "light", ["material"] = "auto", ["gradients"] = true });
        ApplyVisualTree(action);
        LearningRequire(Palette.Accent == BrandAccent && Background is RadialGradientBrush &&
            VisualShell.Background is RadialGradientBrush && action.Background is LinearGradientBrush &&
            Contrast(SidebarSelectedText, SidebarSelected) >= 4.5,
            "The default light theme lost its accent, depth or readable navigation.");
#if WINDOWS
        LearningRequire(action.Background.IsFrozen && Background.IsFrozen && VisualShell.Background.IsFrozen &&
            Resources["Ink"] is SolidColorBrush { IsFrozen: true } && Resources["ButtonForegroundPointerOver"] is SolidColorBrush { IsFrozen: true },
            "Windows theme brushes were still mutable when a control received them.");
#endif
        PreviewAdaptiveVisuals(new() { ["theme"] = "dark", ["gradients"] = false, ["material"] = "solid" });
        ApplyVisualTree(action);
        LearningRequire(Palette.Dark && Background is SolidColorBrush paint && paint.Color.A == 255 &&
            VisualShell.Background is null && action.Background is SolidColorBrush &&
            Contrast(SidebarSelectedText, SidebarSelected) >= 4.5,
            "Solid dark mode must remove gradients and keep selected items readable.");
    }
}
