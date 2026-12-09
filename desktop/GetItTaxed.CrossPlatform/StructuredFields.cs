using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

/// <summary>Typed, recursive data fields for provider extensions; never scripts or a JSON-only editor.</summary>
internal sealed class StructuredFields : StackPanel
{
    private readonly List<Entry> entries = [];
    private readonly StackPanel fields = new() { Spacing = 8 };
    private readonly bool array, bindings;
    private readonly int depth;
    internal event Action? Changed;

    internal StructuredFields(bool array = false, bool bindings = false, int depth = 0)
    {
        this.array = array; this.bindings = bindings; this.depth = depth; Spacing = 7;
        Children.Add(fields);
        var add = new Button { Content = array ? "Add list item" : "Add field", HorizontalAlignment = HorizontalAlignment.Left };
        add.Click += (_, _) => { Add("", null); Changed?.Invoke(); }; Children.Add(add);
    }

    internal void Load(JsonNode? value)
    {
        fields.Children.Clear(); entries.Clear();
        if (value is JsonObject obj) foreach (var (name, item) in obj) Add(name, item);
        else if (value is JsonArray list) foreach (var item in list) Add("", item);
        else if (value is not null) throw new InvalidOperationException("Provider fields must be an object or list.");
    }

    private void Add(string name, JsonNode? value)
    {
        if (depth >= 24) throw new InvalidOperationException("Provider fields exceed the supported nesting depth.");
        var entry = new Entry(this, name, value); entries.Add(entry); fields.Children.Add(entry.View);
    }
    private void Remove(Entry entry) { entries.Remove(entry); fields.Children.Remove(entry.View); Changed?.Invoke(); }
    internal JsonNode Read()
    {
        if (array) return new JsonArray(entries.Select(entry => entry.Read()).ToArray());
        var value = new JsonObject();
        foreach (var entry in entries)
        {
            string key = (entry.Name.Text ?? "").Trim();
            if (key.Length == 0) throw new InvalidOperationException("Give every additional provider field a name or remove its row.");
            if (value.ContainsKey(key)) throw new InvalidOperationException("Additional provider fields cannot repeat a name.");
            value[key] = entry.Read();
        }
        return value;
    }

    private sealed class Entry
    {
        internal readonly StackPanel View = new() { Spacing = 5 };
        internal readonly TextBox Name = new() { Width = 200, PlaceholderText = "Field name" };
        private readonly ComboBox type;
        private readonly TextBox text = new() { MinWidth = 160, PlaceholderText = "Value" };
        private readonly ComboBox boolean = new() { ItemsSource = new[] { "true", "false" }, SelectedIndex = 0, MinWidth = 100 };
        private readonly ComboBox binding = new() { ItemsSource = new[] { "system", "user", "model", "max_output_tokens", "schema", "reasoning_effort", "thinking_budget", "temperature" }, SelectedIndex = 0, MinWidth = 180 };
        private readonly ContentControl valueHost = new();
        private StructuredFields? nested;
        private readonly StructuredFields owner;
        private bool loading;

        internal Entry(StructuredFields owner, string name, JsonNode? value)
        {
            this.owner = owner; loading = true;
            Name.Text = name; Name.IsVisible = !owner.array;
            var types = new List<string> { "Text", "Number", "Boolean", "Object", "List", "Null" };
            if (owner.bindings) types.Add("Current request input");
            type = new ComboBox { ItemsSource = types, MinWidth = 130 };
            var bar = new WrapPanel();
            Name.Margin = new Thickness(0, 0, 7, 0); type.Margin = new Thickness(0, 0, 7, 0);
            bar.Children.Add(Name); bar.Children.Add(type);
            var remove = new Button { Content = "Remove" }; remove.Click += (_, _) => owner.Remove(this); bar.Children.Add(remove);
            View.Children.Add(bar); View.Children.Add(valueHost); View.Margin = new Thickness(owner.depth == 0 ? 0 : 12, 0, 0, 4);
            string selected;
            if (value is JsonObject obj && owner.bindings && obj.Count == 1 && obj["$input"] is JsonValue)
            { selected = "Current request input"; binding.SelectedItem = obj.Text("$input"); }
            else if (value is JsonObject) selected = "Object";
            else if (value is JsonArray) selected = "List";
            else if (value is null) selected = "Text";
            else if (value is JsonValue primitive && primitive.TryGetValue<bool>(out bool flag))
            { selected = "Boolean"; boolean.SelectedItem = flag ? "true" : "false"; }
            else if (value is JsonValue stringValue && stringValue.TryGetValue<string>(out string? literal))
            { selected = "Text"; text.Text = literal; }
            else { selected = "Number"; text.Text = value.ToJsonString(); }
            type.SelectedItem = selected; SetEditor(value);
            type.SelectionChanged += (_, _) => { if (!loading) { SetEditor(null); owner.Changed?.Invoke(); } };
            Name.TextChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            text.TextChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            boolean.SelectionChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            binding.SelectionChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            loading = false;
        }
        private void SetEditor(JsonNode? value)
        {
            switch (type.SelectedItem?.ToString())
            {
                case "Object": case "List":
                    nested = new StructuredFields(type.SelectedItem.ToString() == "List", owner.bindings, owner.depth + 1);
                    nested.Load(value); nested.Changed += () => owner.Changed?.Invoke(); valueHost.Content = nested; break;
                case "Boolean": valueHost.Content = boolean; break;
                case "Current request input": valueHost.Content = binding; break;
                case "Null": valueHost.Content = new TextBlock { Text = "No value" }; break;
                default: valueHost.Content = text; break;
            }
        }
        internal JsonNode? Read()
        {
            switch (type.SelectedItem?.ToString())
            {
                case "Object": case "List": return nested!.Read();
                case "Boolean": return JsonValue.Create(boolean.SelectedItem?.ToString() == "true");
                case "Current request input": return new JsonObject { ["$input"] = binding.SelectedItem?.ToString() };
                case "Null": return null;
                case "Number":
                    string number = (text.Text ?? "").Trim();
                    if (!decimal.TryParse(number, NumberStyles.Float, CultureInfo.InvariantCulture, out _) || number.Length == 0)
                        throw new InvalidOperationException("A number field requires a finite numerical value.");
                    try
                    {
                        var parsed = JsonNode.Parse(number);
                        if (parsed is not JsonValue || parsed.GetValueKind() != JsonValueKind.Number) throw new JsonException();
                        return parsed;
                    }
                    catch (JsonException) { throw new InvalidOperationException("Use a decimal point and no grouping separators in number fields."); }
                default: return JsonValue.Create(text.Text ?? "");
            }
        }
    }
}
