using System.Numerics;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Shapes;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Shapes;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private void DrawSeries(Panel parent, ChartView view, int length, int[] keys, List<ChartMark> marks,
        string type, ChartOptions style)
    {
        const double width = 720, height = 172;
        var canvas = new Canvas { Width = width, Height = height + 42, Background = WsColor(Palette.Surface) };
        PreserveChart(canvas);
        AdaptiveName(canvas, view.Name + " " + type + " chart. Select the numbered points below for exact values.");
        var box = new Viewbox { Child = canvas, Stretch = Stretch.Uniform, MaxHeight = 285 };
        int scale = marks.Max(m => m.Number.Scale);
        BigInteger low = marks.Min(m => m.Number.At(scale));
        BigInteger high = marks.Max(m => m.Number.At(scale));
        bool includeZero = type == "bars" || style.Axis == "zero";
        if (includeZero) { low = BigInteger.Min(0, low); high = BigInteger.Max(0, high); }
        if (low == high)
        {
            // Centre constant series in a finite domain. This is purely an
            // axis decision, never an extra observation.
            low -= 1; high += 1;
        }
        // Only a bounded, dimensionless display coordinate becomes a double.
        double Y(BigInteger value) => 12 + height * (double)((high - value) * 1_000_000 / (high - low)) / 1_000_000;
        double step = width / length;
        double X(int i) => (i + 0.5) * step;
        void Stroke(double x1, double y1, double x2, double y2, string colour, double size)
        {
            var line = new Line { Stroke = WsColor(colour), StrokeThickness = size,
#if WINDOWS
                X1 = x1, Y1 = y1, X2 = x2, Y2 = y2
#else
                StartPoint = new Point(x1, y1), EndPoint = new Point(x2, y2)
#endif
            };
            PreserveChart(line); canvas.Children.Add(line);
        }
        void Marker(double x, double y, int series, string colour)
        {
            if (series == 2)
            {
                Stroke(x - 4, y - 4, x + 4, y + 4, colour, 2.8);
                Stroke(x + 4, y - 4, x - 4, y + 4, colour, 2.8);
                return;
            }
            Shape mark = series == 1 ? new Rectangle() : new Ellipse();
            mark.Width = mark.Height = 8;
            mark.Fill = WsColor(series == 1 ? Palette.Surface : colour);
            mark.Stroke = WsColor(colour); mark.StrokeThickness = 2;
            PreserveChart(mark); Canvas.SetLeft(mark, x - 4); Canvas.SetTop(mark, y - 4);
            canvas.Children.Add(mark);
        }
        string Endpoint(BigInteger value) => new AxisNumber(value, scale).Format(-1, style.Unit, VisualCulture);
        WsLabel(parent, $"Vertical range   {Endpoint(low)} – {Endpoint(high)}   ·   {(includeZero ? "includes zero" : "fitted")}   ·   — unavailable");
        Stroke(0, 12, width, 12, Palette.Border, 1);
        Stroke(0, height + 12, width, height + 12, Palette.Border, 1);
        if (low <= 0 && high >= 0) Stroke(0, Y(0), width, Y(0), Palette.Text, 1.5);
        var legend = style.Legend ? WsRow(parent) : null;
        for (int i = 0; i < length; i++)
        {
            var text = new TextBlock { Text = (i + 1).ToString(VisualCulture), Foreground = WsColor(Palette.Text),
                TextAlignment = TextAlignment.Center, Width = step, FontSize = 14 };
            PreserveChart(text); Canvas.SetLeft(text, i * step); Canvas.SetTop(text, height + 20);
            canvas.Children.Add(text);
        }
        // The shape and stable per-series position remain distinct when the
        // user chooses monochrome or bounds coincide with point estimates.
        for (int j = 0; j < keys.Length; j++)
        {
            int k = keys[j];
            string ink = SeriesColor(k, style.Colors);
            if (legend is not null)
            {
                string symbol = k switch { 0 => "●", 1 => "□", _ => "×" };
                var note = WsLabel(legend, $"{symbol}  {view.Series[k].Name}");
                note.Foreground = WsColor(Legible(ink, 4.5, Palette.Surface, Palette.Background));
                PreserveChart(note);
            }
            (int Row, double X, double Y)? previous = null;
            foreach (var mark in marks.Where(m => m.Series == k))
            {
                double offset = (j - (keys.Length - 1) / 2.0) * (type == "bars" ? step * .78 / keys.Length : Math.Min(9, step * .28));
                double x = X(mark.Row) + offset;
                double y = Y(mark.Number.At(scale));
                if (type == "bars" && mark.Number.Coefficient.Sign != 0)
                    Stroke(x, Y(0), x, y, ink, Math.Min(52, step * .6 / keys.Length));
                if (type == "line" && previous is { } last && last.Row + 1 == mark.Row)
                    Stroke(last.X, last.Y, x, y, ink, k == 0 ? 2.8 : 1.5);
                Marker(x, y, k, ink);
                previous = (mark.Row, x, y);
            }
        }
        parent.Children.Add(box);
    }
}
