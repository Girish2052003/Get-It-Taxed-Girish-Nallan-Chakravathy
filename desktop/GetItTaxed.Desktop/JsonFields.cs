using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

internal static class JsonFields
{
    internal static readonly JsonSerializerOptions Indented = new() { WriteIndented = true };

    internal static string Text(this JsonNode? parent, string key, string fallback = "") =>
        parent is JsonObject map ? map[key].TextValue(fallback) : fallback;

    internal static string TextValue(this JsonNode? node, string fallback = "") =>
        node is JsonValue scalar && scalar.TryGetValue<string>(out string? value) ? value ?? fallback : fallback;

    internal static bool Flag(this JsonNode? parent, string key) =>
        parent is JsonObject map && map[key] is JsonValue scalar
        && scalar.TryGetValue<bool>(out bool value) && value;

    internal static int Number(this JsonNode? parent, string key, int fallback = 0) =>
        parent is JsonObject map && map[key] is JsonValue scalar
        && scalar.TryGetValue<int>(out int value) ? value : fallback;

    internal static string NumberText(this JsonNode? parent, string key, string fallback = "") =>
        parent is JsonObject map && map[key] is JsonValue scalar && scalar.GetValueKind() == JsonValueKind.Number
            ? scalar.ToJsonString()
            : fallback;

    internal static IEnumerable<JsonNode> Entries(this JsonNode? node) =>
        node is JsonArray array ? array.OfType<JsonNode>() : Enumerable.Empty<JsonNode>();

    internal static string Label(string wireValue)
    {
        if (string.IsNullOrWhiteSpace(wireValue))
        {
            return "—";
        }
        string words = wireValue.Replace('_', ' ').Replace('-', ' ');
        return char.ToUpper(words[0], CultureInfo.CurrentCulture) + words[1..];
    }
}
