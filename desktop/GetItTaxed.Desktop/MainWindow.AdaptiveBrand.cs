#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using StrokePath = System.Windows.Shapes.Path;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using BitmapSource = Avalonia.Media.Imaging.Bitmap;
using StrokePath = Avalonia.Controls.Shapes.Path;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // One embedded master, shared by the navigation, welcome screen and task switcher.
    private readonly BitmapSource brandArtwork = ReadBrandArtwork();

#if WINDOWS
    private static BitmapSource ReadBrandArtwork()
#else
    private static Bitmap ReadBrandArtwork()
#endif
    {
        using var source = typeof(MainWindow).Assembly.GetManifestResourceStream("BrandMark.png")
            ?? throw new InvalidOperationException("The app icon is missing.");
#if WINDOWS
        var bitmap = new BitmapImage();
        bitmap.BeginInit();
        bitmap.CacheOption = BitmapCacheOption.OnLoad;
        bitmap.StreamSource = source;
        bitmap.EndInit();
        bitmap.Freeze();
        return bitmap;
#else
        return new Bitmap(source);
#endif
    }

    private Image CreateBrandMark(int size) => new()
    {
        Source = brandArtwork, Width = size, Height = size, Stretch = Stretch.Uniform,
        VerticalAlignment = VerticalAlignment.Center, IsHitTestVisible = false,
    };

    private static Grid BrandRow()
    {
        var grid = new Grid();
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        return grid;
    }

    private Grid BrandHeading()
    {
        var row = BrandRow();
        var name = new TextBlock
        {
            Text = "Get It Taxed", FontSize = 18, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(10, 0, 0, 0),
            VerticalAlignment = VerticalAlignment.Center,
#if WINDOWS
            FontWeight = FontWeights.SemiBold,
#else
            FontWeight = FontWeight.SemiBold,
#endif
        };
        Grid.SetColumn(name, 1);
        row.Children.Add(CreateBrandMark(32));
        row.Children.Add(name);
        row.Margin = new Thickness(5, 2, 0, 15);
        return row;
    }

    private void InitializeBrand()
    {
#if WINDOWS
        BrandHeader.Content = BrandHeading();
        Icon = brandArtwork;
#else
        // Some non-desktop backends deliberately have no native icon service.
        if (!probe) Icon = new WindowIcon(brandArtwork);
        Closed += (_, _) => brandArtwork.Dispose();
#endif
    }

    // Shared viewbox coordinates keep all strokes optically aligned, independent of OS fonts.
    private Viewbox NavigationIcon(string key, int size)
    {
        string path = key switch
        {
            "Workspace" => "M5 4 H19 Q22 4 22 7 V15 Q22 18 19 18 H10 L4 22 V18 Q2 18 2 15 V7 Q2 4 5 4 Z M7 9 H17 M7 13 H13",
            "Audit" => "M7 3 H4 Q3 3 3 5 V19 Q3 21 5 21 H19 Q21 21 21 19 V5 Q21 3 19 3 H17 M8 2 H16 V6 H8 Z M8 13 L11 16 L16 10",
            "History" => "M3 10 A9 9 0 1 1 4 17 M2 4 L3 10 L9 9 M12 7 V12 L16 15",
            "Connections" => "M9 15 L15 9 M10 7 L13 4 A5 5 0 0 1 20 11 L17 14 M14 17 L11 20 A5 5 0 0 1 4 13 L7 10",
            "Providers" => "M8 7 L16 12 L8 17 M8 6 A3 3 0 1 1 2 6 A3 3 0 1 1 8 6 M8 18 A3 3 0 1 1 2 18 A3 3 0 1 1 8 18 M22 12 A3 3 0 1 1 16 12 A3 3 0 1 1 22 12",
            "Local models" => "M4 4 H20 Q22 4 22 6 V15 Q22 17 20 17 H4 Q2 17 2 15 V6 Q2 4 4 4 M12 17 V21 M7 21 H17 M8 11 L11 13 L16 8",
            "Runtime" => "M3 6 H8 M14 6 H21 M3 17 H12 M18 17 H21 M14 6 A3 3 0 1 1 8 6 A3 3 0 1 1 14 6 M18 17 A3 3 0 1 1 12 17 A3 3 0 1 1 18 17",
            "Audit memory" => "M3 6 L12 2 L21 6 L12 10 Z M3 11 L12 15 L21 11 M3 16 L12 21 L21 16",
            "Learning" => "M12 6 Q7 3 2 4 V18 Q7 17 12 20 Q17 17 22 18 V4 Q17 3 12 6 V20",
            "Updates" => "M12 2 V15 M7 10 L12 15 L17 10 M3 15 V19 Q3 21 5 21 H19 Q21 21 21 19 V15",
            "Search" => "M18 10.5 A7.5 7.5 0 1 1 3 10.5 A7.5 7.5 0 1 1 18 10.5 M16 16 L22 22",
            _ => "M22 12 A10 10 0 1 1 2 12 A10 10 0 1 1 22 12 M9 9 C9 5 16 5 15 10 Q15 11 12 13 V14 M12 17 V18",
        };
        var shape = new StrokePath
        {
            Data = Geometry.Parse(path), Width = 24, Height = 24, StrokeThickness = 1.8, Stroke = BrushFor(Palette.Text),
#if WINDOWS
            StrokeLineJoin = PenLineJoin.Round, StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
#else
            StrokeJoin = PenLineJoin.Round, StrokeLineCap = PenLineCap.Round,
#endif
        };
        return new Viewbox { Width = size, Height = size, Child = shape, IsHitTestVisible = false,
            VerticalAlignment = VerticalAlignment.Center };
    }

    private void UpdateBrandShell()
    {
        if (pageSearchIcon?.Child is StrokePath magnifier) magnifier.Stroke = BrushFor(Palette.Muted);
        foreach (var (key, button) in menuItems)
        {
            if (button.Content is not string caption) continue;
            var row = BrandRow();
            var icon = NavigationIcon(key, 18);
#if WINDOWS
            var text = new AccessText { Text = caption, TextWrapping = TextWrapping.Wrap };
            ((StrokePath)icon.Child).SetBinding(StrokePath.StrokeProperty,
                new System.Windows.Data.Binding("Foreground") { Source = button });
#else
            var text = new TextBlock { Text = caption, TextWrapping = TextWrapping.Wrap };
#endif
            text.VerticalAlignment = VerticalAlignment.Center;
            text.Margin = new Thickness(10, 0, 0, 0);
            Grid.SetColumn(text, 1);
            row.Children.Add(icon);
            row.Children.Add(text);
            button.Content = row;
        }
    }
}
