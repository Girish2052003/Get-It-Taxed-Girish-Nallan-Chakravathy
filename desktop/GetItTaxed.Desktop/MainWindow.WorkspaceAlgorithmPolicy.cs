using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
using Element = System.Windows.FrameworkElement;
#else
using Avalonia.Controls;
using Element = Avalonia.Controls.Control;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private Element BuildAlgorithmExclusions(JsonNode item, out Func<JsonNode?> reader)
    {
        var current = item["current"].Entries().Select(x => x.TextValue()).ToArray();
        var chosen = current.ToHashSet(StringComparer.Ordinal);
        var entries = item["options"].Entries().OfType<JsonObject>().ToArray();
        var body = new StackPanel();
        var summary = WsLabel(body, "");
        var list = new StackPanel();
        var search = new TextBox();
        WsField(body, "Find an algorithm", search, 235);
        body.Children.Add(list);
        int page = 0;
        const int size = 10;
        void Draw()
        {
            string query = WsText(search);
            var shown = entries.Where(row => string.Join(" ", new[] { row.Text("id"), row.Text("domain"),
                row.Text("backend"), string.Join(" ", row["engines"].Entries().Select(x => x.TextValue())) })
                .Contains(query, StringComparison.OrdinalIgnoreCase)).ToArray();
            page = Math.Clamp(page, 0, Math.Max(0, (shown.Length-1)/size));
            summary.Text = $"{chosen.Count} excluded · {entries.Length} registered or retained choices";
            list.Children.Clear();
            foreach (var row in shown.Skip(page*size).Take(size))
            {
                string key = row.Text("id");
                bool excluded = chosen.Contains(key), mandatory = row.Flag("mandatory"), retired = row.Flag("retired");
                var line = WsRow(list);
                WsLabel(line, JsonFields.Label(key) + " · " + JsonFields.Label(row.Text("domain")));
                if (retired) WsLabel(line, "Old or unavailable identifier");
                else if (mandatory) WsLabel(line, "Required comparison method");
                else WsLabel(line, row.Text("backend") + " · " + string.Join(", ", row["engines"].Entries().Select(x => x.TextValue())));
                if (excluded || (!mandatory && !retired))
                    WsButton(line, excluded ? "Allow" : "Exclude", () =>
                    {
                        if (chosen.Contains(key)) chosen.Remove(key); else chosen.Add(key);
                        Draw(); ApplyWorkspaceAppearance(); return Task.CompletedTask;
                    });
            }
            var navigation = WsRow(list);
            WsLabel(navigation, shown.Length == 0 ? "No matching algorithms" : $"{page*size+1}–{Math.Min(shown.Length, (page+1)*size)} of {shown.Length}");
            if (page > 0) WsButton(navigation, "Previous", () => { page--; Draw(); return Task.CompletedTask; });
            if ((page+1)*size < shown.Length) WsButton(navigation, "Next", () => { page++; Draw(); return Task.CompletedTask; });
        }
        search.TextChanged += (_, _) => { page = 0; Draw(); };
        WsButton(WsRow(body), "Allow all registered algorithms", () =>
        {
            chosen.Clear(); Draw(); ApplyWorkspaceAppearance(); return Task.CompletedTask;
        });
        var expand = new Expander { Header = "Choose algorithm exclusions", Content = body };
        expand.Expanded += (_, _) => Draw();
        summary.Text = $"{chosen.Count} excluded · {entries.Length} registered or retained choices";
        reader = () => chosen.SetEquals(current) ? item["current"]?.DeepClone()
            : new JsonArray(chosen.OrderBy(x => x, StringComparer.Ordinal).Select(x => (JsonNode?)JsonValue.Create(x)).ToArray());
        return expand;
    }
}
