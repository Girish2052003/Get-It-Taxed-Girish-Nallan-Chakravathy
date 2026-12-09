using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

/// <summary>Editable provider data, with typed controls and an optional explicit JSON mode.</summary>
internal sealed class ProviderFieldsEditor : StackPanel
{
    private readonly WpfStructuredFields fields;
    private readonly CheckBox rawMode = new() { Content = "Edit as JSON (advanced)", Margin = new Thickness(0, 8, 0, 4) };
    private readonly TextBox raw = new()
    {
        AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 100, MaxHeight = 300,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto, FontFamily = new FontFamily("Consolas"),
        Visibility = Visibility.Collapsed
    };
    private readonly TextBlock validation = new() { TextWrapping = TextWrapping.Wrap, Foreground = Brushes.Firebrick };
    private bool changing;
    internal event Action? Changed;

    internal ProviderFieldsEditor(bool bindings = false)
    {
        fields = new WpfStructuredFields(bindings: bindings);
        Children.Add(fields); Children.Add(rawMode); Children.Add(raw); Children.Add(validation);
        fields.Changed += () => { if (!changing) Changed?.Invoke(); };
        raw.TextChanged += (_, _) => { if (!changing && rawMode.IsChecked is true) Changed?.Invoke(); };
        rawMode.Checked += (_, _) => ChangeMode(true);
        rawMode.Unchecked += (_, _) => ChangeMode(false);
    }

    internal void Load(JsonNode? value)
    {
        changing = true;
        try
        {
            var data = value as JsonObject ?? (value is null ? new JsonObject() : throw new InvalidOperationException("Provider fields must be an object."));
            fields.Load(data); raw.Text = data.ToJsonString(JsonFields.Indented); validation.Text = "";
            fields.Visibility = rawMode.IsChecked is true ? Visibility.Collapsed : Visibility.Visible;
            raw.Visibility = rawMode.IsChecked is true ? Visibility.Visible : Visibility.Collapsed;
        }
        finally { changing = false; }
    }

    internal JsonObject Read()
    {
        if (rawMode.IsChecked is not true) return (JsonObject)fields.Read();
        try { return JsonNode.Parse(raw.Text) as JsonObject ?? throw new InvalidOperationException("Provider fields must be a JSON object."); }
        catch (JsonException) { throw new InvalidOperationException("The advanced provider fields contain invalid JSON."); }
    }

    private void ChangeMode(bool useRaw)
    {
        if (changing) return;
        changing = true;
        try
        {
            if (useRaw) raw.Text = fields.Read().ToJsonString(JsonFields.Indented);
            else fields.Load(JsonNode.Parse(raw.Text) as JsonObject ?? throw new InvalidOperationException("Provider fields must be a JSON object."));
            fields.Visibility = useRaw ? Visibility.Collapsed : Visibility.Visible;
            raw.Visibility = useRaw ? Visibility.Visible : Visibility.Collapsed;
            validation.Text = "";
        }
        catch (Exception exception) when (exception is InvalidOperationException or JsonException)
        {
            rawMode.IsChecked = !useRaw;
            validation.Text = "Correct the current fields before changing editor mode. " + exception.Message;
        }
        finally { changing = false; }
    }
}

internal sealed class WpfStructuredFields : StackPanel
{
    private readonly List<Entry> entries = [];
    private readonly StackPanel rows = new();
    private readonly bool array, bindings;
    private readonly int depth;
    internal event Action? Changed;

    internal WpfStructuredFields(bool array = false, bool bindings = false, int depth = 0)
    {
        this.array = array; this.bindings = bindings; this.depth = depth;
        Children.Add(rows);
        var add = new Button { Content = array ? "Add list item" : "Add field", HorizontalAlignment = HorizontalAlignment.Left, Margin = new Thickness(0, 4, 0, 7) };
        add.Click += (_, _) => { Add("", JsonValue.Create("")); Changed?.Invoke(); };
        Children.Add(add);
    }

    internal void Load(JsonNode? value)
    {
        rows.Children.Clear(); entries.Clear();
        if (value is JsonObject obj) foreach (var (name, item) in obj) Add(name, item);
        else if (value is JsonArray list) foreach (var item in list) Add("", item);
        else if (value is not null) throw new InvalidOperationException("Provider fields must be an object or list.");
    }

    private void Add(string name, JsonNode? value)
    {
        if (depth >= 24) throw new InvalidOperationException("Provider fields exceed the supported nesting depth.");
        var entry = new Entry(this, name, value); entries.Add(entry); rows.Children.Add(entry.View);
    }

    private void Remove(Entry entry) { entries.Remove(entry); rows.Children.Remove(entry.View); Changed?.Invoke(); }

    internal JsonNode Read()
    {
        if (array) return new JsonArray(entries.Select(entry => entry.Read()).ToArray());
        var result = new JsonObject();
        foreach (var entry in entries)
        {
            string name = entry.Name.Text.Trim();
            if (name.Length == 0) throw new InvalidOperationException("Give every provider field a name or remove its row.");
            if (result.ContainsKey(name)) throw new InvalidOperationException("Provider field names cannot repeat within an object.");
            result[name] = entry.Read();
        }
        return result;
    }

    private sealed class Entry
    {
        internal readonly StackPanel View = new();
        internal readonly TextBox Name = new() { Width = 190, ToolTip = "Provider field name" };
        private readonly ComboBox kind;
        private readonly TextBox text = new() { MinWidth = 150, ToolTip = "Field value" };
        private readonly ComboBox boolean = new() { ItemsSource = new[] { "true", "false" }, SelectedIndex = 0, MinWidth = 100 };
        private readonly ComboBox input = new()
        {
            ItemsSource = new[] { "system", "user", "model", "max_output_tokens", "schema", "reasoning_effort", "thinking_budget", "temperature" },
            SelectedIndex = 0, MinWidth = 170
        };
        private readonly ContentControl editor = new();
        private readonly WpfStructuredFields owner;
        private WpfStructuredFields? nested;
        private bool loading;

        internal Entry(WpfStructuredFields owner, string name, JsonNode? value)
        {
            this.owner = owner; loading = true;
            Name.Text = name; Name.Visibility = owner.array ? Visibility.Collapsed : Visibility.Visible;
            var kinds = new List<string> { "Text", "Number", "Boolean", "Object", "List", "Null" };
            if (owner.bindings) kinds.Add("Current request input");
            kind = new ComboBox { ItemsSource = kinds, MinWidth = 130 };
            var heading = new WrapPanel();
            Name.Margin = new Thickness(0, 0, 7, 4); kind.Margin = new Thickness(0, 0, 7, 4);
            heading.Children.Add(Name); heading.Children.Add(kind);
            var remove = new Button { Content = "Remove", Margin = new Thickness(0, 0, 0, 4) };
            remove.Click += (_, _) => owner.Remove(this); heading.Children.Add(remove);
            View.Children.Add(heading); View.Children.Add(editor);
            View.Margin = new Thickness(owner.depth == 0 ? 0 : 12, 0, 0, 8);
            string selected;
            if (value is JsonObject obj && owner.bindings && obj.Count == 1 && obj["$input"] is JsonValue)
            { selected = "Current request input"; input.SelectedItem = obj.Text("$input"); }
            else if (value is JsonObject) selected = "Object";
            else if (value is JsonArray) selected = "List";
            else if (value is null) selected = "Null";
            else if (value is JsonValue flagValue && flagValue.TryGetValue<bool>(out bool flag))
            { selected = "Boolean"; boolean.SelectedItem = flag ? "true" : "false"; }
            else if (value is JsonValue stringValue && stringValue.TryGetValue<string>(out string? literal))
            { selected = "Text"; text.Text = literal; }
            else { selected = "Number"; text.Text = value.ToJsonString(); }
            kind.SelectedItem = selected; SetEditor(value);
            kind.SelectionChanged += (_, _) => { if (!loading) { SetEditor(null); owner.Changed?.Invoke(); } };
            Name.TextChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            text.TextChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            boolean.SelectionChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            input.SelectionChanged += (_, _) => { if (!loading) owner.Changed?.Invoke(); };
            loading = false;
        }

        private void SetEditor(JsonNode? value)
        {
            switch (kind.SelectedItem?.ToString())
            {
                case "Object": case "List":
                    nested = new WpfStructuredFields(kind.SelectedItem.ToString() == "List", owner.bindings, owner.depth + 1);
                    nested.Load(value); nested.Changed += () => owner.Changed?.Invoke(); editor.Content = nested; break;
                case "Boolean": editor.Content = boolean; break;
                case "Current request input": editor.Content = input; break;
                case "Null": editor.Content = new TextBlock { Text = "No value" }; break;
                default: editor.Content = text; break;
            }
        }

        internal JsonNode? Read()
        {
            switch (kind.SelectedItem?.ToString())
            {
                case "Object": case "List": return nested!.Read();
                case "Boolean": return JsonValue.Create(boolean.SelectedItem?.ToString() == "true");
                case "Current request input":
                    return new JsonObject { ["$input"] = input.SelectedItem?.ToString() ?? throw new InvalidOperationException("Choose a current request input.") };
                case "Null": return null;
                case "Number":
                    if (!decimal.TryParse(text.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out _) || string.IsNullOrWhiteSpace(text.Text))
                        throw new InvalidOperationException("A number field requires a finite numerical value.");
                    try
                    {
                        var number = JsonNode.Parse(text.Text.Trim());
                        if (number is not JsonValue || number.GetValueKind() != JsonValueKind.Number) throw new JsonException();
                        return number;
                    }
                    catch (JsonException) { throw new InvalidOperationException("Use a decimal point and no grouping separators in number fields."); }
                default: return JsonValue.Create(text.Text);
            }
        }
    }
}
