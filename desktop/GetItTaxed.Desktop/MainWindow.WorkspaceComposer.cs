#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using InkPath = System.Windows.Shapes.Path;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using InkPath = Avalonia.Controls.Shapes.Path;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly StackPanel wsWelcome = new();
    private readonly Border wsComposer = new();
    private readonly Grid wsAttachment = ComposerRow();
    private Image wsWelcomeMark = null!;
    private TextBlock wsHeadline = null!;
    private readonly List<(Button Button, InkPath Icon, TextBlock Caption, string? Accent)> wsIconButtons = [];
    private int composerRevision = -1;

    private static Grid ComposerRow()
    {
        var row = new Grid();
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        return row;
    }

    private StackPanel BuildComposerSurface(Panel home)
    {
        home.Children.Add(wsWelcome);
        wsWelcomeMark = CreateBrandMark(52);
        wsWelcomeMark.HorizontalAlignment = HorizontalAlignment.Center;
        wsWelcomeMark.Margin = new Thickness(0, 0, 0, 14);
        wsWelcomeMark.IsHitTestVisible = false;
        wsWelcome.Children.Add(wsWelcomeMark);
        wsHeadline = WsLabel(wsWelcome, "What would you like to explore?", 30);
        wsHeadline.TextAlignment = TextAlignment.Center;
        wsHeadline.Margin = new Thickness(0);
        wsPromptHint = WsLabel(home, "");
        wsPromptHint.TextAlignment = TextAlignment.Center;
        wsPromptHint.Margin = new Thickness(0, 7, 0, 0);

        var body = new StackPanel();
        wsComposer.Child = body;
        home.Children.Add(wsComposer);
        wsSourceName = WsLabel(wsAttachment, "", 15);
        wsSourceName.VerticalAlignment = VerticalAlignment.Center;
        body.Children.Add(wsAttachment);
        return body;
    }

    // Only the empty workspace uses spare height. Keep the question still as
    // the user types, and give the space back for results or expanded tools.
    private void ArrangeComposerWelcome()
    {
        if (!wsBuilt || visualDesign is not { } style) return;
#if WINDOWS
        double height = ContentScroller.ActualHeight, width = ContentScroller.ActualWidth;
#else
        double height = ContentScroller.Bounds.Height, width = ContentScroller.Bounds.Width;
#endif
        bool empty = wsAuditId is null && WsText(wsSource).Length == 0 &&
            wsResults.Children.Count == 0 && wsLast.Count == 0;
        bool welcome = empty && !wsTools.IsExpanded && !wsHistory.IsExpanded && !wsPreferences.IsExpanded;
        bool roomy = welcome && height >= 470 && width >= 535 && style.Size <= 19 && style.Scale <= 125;
        WsVisible(wsWelcome, welcome);
        WsVisible(wsWelcomeMark, roomy);
        double space = roomy ? Math.Min(190, (height - 460) * .4) : 0;
        wsWelcome.Margin = new Thickness(0, Math.Max(0, Math.Floor(space)), 0, 0);
        wsHeadline.FontSize = Math.Max(style.Size, (width < 590 || height < 420 ? 24 : 30) * style.Scale / 100.0);
    }

    // Use vector paths for these application-owned actions. The native button
    // retains its accessible name, click handler and keyboard behavior.
    private void AddComposerIcons(Button review, Button preferences)
    {
        void Icon(Button button, string path, string? accent = null)
        {
            string caption = (string)button.Content!;
            var line = new Grid { IsHitTestVisible = false };
            line.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            line.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var icon = new InkPath
            {
                Data = Geometry.Parse(path), Stretch = Stretch.Uniform, Fill = null, StrokeThickness = 1.55,
                Width = 16, Height = 16, Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center,
#if WINDOWS
                StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round, StrokeLineJoin = PenLineJoin.Round
#else
                StrokeLineCap = PenLineCap.Round, StrokeJoin = PenLineJoin.Round
#endif
            };
            var text = new TextBlock { Text = caption, TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(text, 1);
            line.Children.Add(icon);
            line.Children.Add(text);
            button.Content = line;
            AdaptiveName(button, caption);
            wsIconButtons.Add((button, icon, text, accent));
        }

        Icon(wsAttach, "M8 13 L15 6 C17 4 20 7 18 9 L9 18 C5 22 -1 16 3 12 L12 3 C18 -3 27 6 21 12 L12 21");
        Icon(wsPickFolder, "M2 8 L2 5 Q2 3 4 3 L9 3 L12 6 L20 6 Q22 6 22 8 L22 18 Q22 20 20 20 L4 20 Q2 20 2 18 Z M2 9 L22 9");
        Icon(wsCountExample, "M5 3 H19 Q21 3 21 5 V19 Q21 21 19 21 H5 Q3 21 3 19 V5 Q3 3 5 3 Z M3 9 H21 M3 15 H21 M9 3 V21", "#365FDA");
        Icon(wsForecastExample, "M3 3 V21 H22 M6 16 L11 10 L15 13 L22 5 M16 5 H22 V11", "#7850CE");
        Icon(wsIssuesExample, "M11 4 Q12 2 13 4 L22 19 Q23 21 20 21 H4 Q1 21 2 19 Z M12 9 V14 M12 17 V17.4", "#B35521");
        Icon(wsEvidenceExample, "M3 10 A7 7 0 1 1 17 10 A7 7 0 1 1 3 10 M15 15 L22 22 M7 10 L9 12 L13 8", "#365FDA");
        Icon(review, "M5 2 H14 L20 8 V20 Q20 22 18 22 H5 Q3 22 3 20 V4 Q3 2 5 2 Z M14 2 V8 H20 M7 14 L10 17 L16 11", "#B05428");
        Icon(wsOpenTools, "M2 6 H8 M14 6 H22 M2 17 H13 M19 17 H22 M8 6 A3 3 0 1 1 14 6 A3 3 0 1 1 8 6 M13 17 A3 3 0 1 1 19 17 A3 3 0 1 1 13 17");
        Icon(wsPast, "M3 3 V9 H9 M3 9 A9 9 0 1 1 4 17 M12 7 V12 L16 14");
        Icon(preferences, "M10 2 H14 L15 5 L17 6 L20 5 L22 9 L20 11 V13 L22 15 L20 19 L17 18 L15 19 L14 22 H10 L9 19 L7 18 L4 19 L2 15 L4 13 V11 L2 9 L4 5 L7 6 L9 5 Z M9 12 A3 3 0 1 1 15 12 A3 3 0 1 1 9 12");
    }

    private void StyleWorkspaceComposer(VisualDesign style)
    {
        // Avalonia detaches inactive pages. Wait until the tree has actually
        // picked up the new font, focus geometry and native surface material.
        if (!wsBuilt || composerRevision == visualRevision ||
            !visualBaselines.TryGetValue(wsPrompt, out var basis) || basis.Revision != visualRevision) return;
        composerRevision = visualRevision;
        ArrangeComposerWelcome();
        wsComposer.Margin = new Thickness(0, Math.Max(8, style.Spacing * 2), 0, Math.Max(6, style.Spacing));
        wsComposer.CornerRadius = new CornerRadius(Math.Min(30, style.Radius * 1.55));
        wsComposer.BorderBrush = BrushFor(Palette.HighContrast ? Palette.Border : Mix(Palette.Surface, Palette.Accent, .29));
#if !WINDOWS
        // WPF fades the primary fill. Avalonia substitutes an opaque gray
        // brush, so use a separate subdued fill while the engine is busy.
        string waiting = Palette.HighContrast ? Palette.Surface : Mix(Palette.Surface, Palette.Accent, .24);
        wsSend.Resources["ButtonBackgroundDisabled"] = BrushFor(waiting);
        wsSend.Resources["ButtonForegroundDisabled"] = BrushFor(Legible(Palette.Muted, Palette.HighContrast ? 7 : 4.5, waiting));
        wsSend.Resources["ButtonBorderBrushDisabled"] = BrushFor(Palette.HighContrast ? Palette.Border : waiting);
#endif
        // Match the bottom edge of the final attachment row even after wrapping.
        wsSend.Margin = new Thickness(0, 7, 0, wsMode.Margin.Bottom + 3);
        wsPrompt.Background = Brushes.Transparent;
        wsPlaceholder.Margin = new Thickness(wsPrompt.Padding.Left + Math.Max(1, style.Line),
            wsPrompt.Padding.Top + Math.Max(1, style.Line), style.Padding, 0);
        foreach (var (button, icon, caption, accent) in wsIconButtons)
        {
            bool link = button.Parent == wsShortcuts;
            bool quiet = accent is null;
            if (quiet && !Palette.HighContrast) button.Background = Brushes.Transparent;
            string ink = link ? Palette.Muted : Palette.Text;
            caption.Foreground = BrushFor(ink);
            icon.Stroke = BrushFor(Palette.HighContrast ? Palette.Text : quiet ? (link ? Palette.Muted : Palette.Focus)
                : Legible(accent!, 3.2, Palette.Surface, Palette.Background));
            icon.Width = icon.Height = Math.Clamp(style.Size + 1, 15, 26);
        }
    }
}
