using System.Globalization;
using System.IO;
using System.Numerics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // A view never writes to the JSON result. Preserve the decimal spelling of
    // every engine value and compare coordinates without double conversion.
    private readonly record struct AxisNumber(BigInteger Coefficient, int Scale) : IComparable<AxisNumber>
    {
        public static AxisNumber? Parse(string? literal)
        {
            if (string.IsNullOrEmpty(literal) || literal.Length > 2048) return null;
            var text = literal.AsSpan();
            bool negative = text.StartsWith("-");
            if (negative) text = text[1..];
            int point = text.IndexOf('.');
            int digits = point < 0 ? 0 : text.Length - point - 1;
            if (text.IsEmpty || point == 0 || point == text.Length - 1) return null;
            string number = point == -1 ? text.ToString() : string.Concat(text[..point], text[(point + 1)..]);
            if (number.Any(c => !char.IsAsciiDigit(c)) || !BigInteger.TryParse(number, NumberStyles.None,
                    CultureInfo.InvariantCulture, out var coefficient)) return null;
            return new(negative ? -coefficient : coefficient, digits);
        }
        public BigInteger At(int scale) => Coefficient * BigInteger.Pow(10, scale - Scale);
        public int CompareTo(AxisNumber other)
        {
            int scale = Math.Max(Scale, other.Scale);
            return At(scale).CompareTo(other.At(scale));
        }
        public string Format(int precision, string unit, CultureInfo culture)
        {
            int scale = Scale + (unit switch { "thousands" => 3, "millions" => 6, _ => 0 });
            int places = precision < 0 ? scale : precision;
            var abs = BigInteger.Abs(Coefficient);
            if (places >= scale) abs *= BigInteger.Pow(10, places - scale);
            else
            {
                var divisor = BigInteger.Pow(10, scale - places);
                abs = BigInteger.DivRem(abs, divisor, out var rem);
                if (rem * 2 > divisor || (rem * 2 == divisor && !abs.IsEven)) abs++;
            }
            var whole = BigInteger.DivRem(abs, BigInteger.Pow(10, places), out var part);
            return (Coefficient.Sign < 0 && !abs.IsZero ? culture.NumberFormat.NegativeSign : "")
                + whole.ToString("N0", culture)
                + (places == 0 ? "" : culture.NumberFormat.NumberDecimalSeparator +
                    part.ToString(CultureInfo.InvariantCulture).PadLeft(places, '0'));
        }
    }

    private static JsonObject[] SortAdaptiveRows(JsonObject[] source, string key, bool reverse, bool byMeasure)
    {
        var items = source.Select(row => (Row: row, Value: row[key]?.ToString())).ToArray();
        // Sort numerically only when the entire available column is numeric.
        // Leave identifiers as text and keep unavailable values last both ways.
        if (byMeasure && items.All(i => i.Value is null || AxisNumber.Parse(i.Value) is not null))
        {
            var set = items.OrderBy(i => i.Value is null);
            return (reverse ? set.ThenByDescending(i => AxisNumber.Parse(i.Value))
                : set.ThenBy(i => AxisNumber.Parse(i.Value))).Select(i => i.Row).ToArray();
        }
        var words = items.OrderBy(i => i.Value is null);
        return (reverse ? words.ThenByDescending(i => i.Value, StringComparer.CurrentCultureIgnoreCase)
            : words.ThenBy(i => i.Value, StringComparer.CurrentCultureIgnoreCase)).Select(i => i.Row).ToArray();
    }

    // Match workspace_settings._validate_text. Count Unicode scalar values,
    // including currency symbols represented by a UTF-16 surrogate pair.
    private static bool ValidChartCaption(string value) => value.EnumerateRunes().Count() <= 8
        && value.EnumerateRunes().All(c => (c.IsAscii && Rune.IsLetter(c))
            || Rune.GetUnicodeCategory(c) == UnicodeCategory.CurrencySymbol);

    private sealed record ChartOptions(string Kind, string Axis, bool Legend, bool Labels, string Series, int Precision,
        string Unit, string Currency, string Colors)
    {
        public static readonly string[] Kinds = ["auto", "bars", "line", "dots"];
        public static readonly string[] Axes = ["zero", "fit"];
        public static readonly string[] SeriesChoices = ["all", "values", "intervals"];
        public static readonly string[] Units = ["raw", "thousands", "millions"];
        public static readonly string[] Palettes = ["auto", "accessible", "monochrome"];

        public static ChartOptions Read(JsonObject data)
        {
            string Choice(string key, string[] options) => options.Contains(data.Text(key)) ? data.Text(key) : options[0];
            string money = data.Text("chart_currency");
            return new(Choice("chart_type", Kinds), Choice("chart_axis", Axes),
                !data.ContainsKey("chart_legend") || data.Flag("chart_legend"),
                !data.ContainsKey("chart_labels") || data.Flag("chart_labels"),
                Choice("chart_series", SeriesChoices), Math.Clamp(data.Number("chart_precision", -1), -1, 12),
                Choice("chart_unit", Units), ValidChartCaption(money) ? money : "",
                Choice("chart_palette", Palettes));
        }
        public JsonObject Export() => new()
        {
            ["chart_type"] = Kind, ["chart_axis"] = Axis, ["chart_legend"] = Legend,
            ["chart_labels"] = Labels, ["chart_series"] = Series, ["chart_precision"] = Precision,
            ["chart_unit"] = Unit, ["chart_currency"] = Currency, ["chart_palette"] = Colors
        };
        public static ChartOptions Import(Stream stream)
        {
            if (stream.Length > 8192) throw new UserInputException("Choose a chart profile smaller than 8 KB.");
            using var json = JsonDocument.Parse(stream, new() { MaxDepth = 3 });
            var root = json.RootElement;
            if (root.ValueKind != JsonValueKind.Object || root.EnumerateObject().Count() != 2
                || !root.TryGetProperty("version", out var version) || version.GetRawText() != "1"
                || !root.TryGetProperty("chart", out var options) || options.ValueKind != JsonValueKind.Object)
                throw new UserInputException("Unsupported chart profile version.");
            var settings = new JsonObject();
            foreach (var item in options.EnumerateObject())
            {
                if (settings.ContainsKey(item.Name)) throw new UserInputException("Chart setting repeated.");
                settings[item.Name] = JsonNode.Parse(item.Value.GetRawText());
            }
            var config = Read(settings);
            if (!JsonNode.DeepEquals(settings, config.Export()))
                throw new UserInputException("The selected file contains missing, unrecognized or invalid chart settings.");
            return config;
        }

        public async Task WriteAsync(Stream output) => await JsonSerializer.SerializeAsync(output,
            new JsonObject { ["version"] = 1, ["chart"] = Export() }, JsonFields.Indented);
    }
}
