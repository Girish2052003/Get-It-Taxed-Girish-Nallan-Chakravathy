using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly TextBox extraSourceFolders = new() { AcceptsReturn = true, MinHeight = 70, MaxHeight = 180, TextWrapping = TextWrapping.Wrap };
    private readonly ComboBox discoveredMasters = new();
    private readonly TextBlock discoveryNote = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBox templateFolder = new();
    private void BuildAuditDiscovery(Panel host, TextBox master)
    {
        var panel = new StackPanel();
        host.Children.Add(new Expander { Header = "Find a master or add more source folders", Content = panel, Margin = new Thickness(0, 8, 0, 8) });
        WsField(panel, "Folder to inspect for a master", templateFolder);
        var row = WsRow(panel);
        WsButton(row, "Choose folder", () => WsBrowse(templateFolder, true));
        WsButton(row, "Find templates", DiscoverTemplatesAsync);
        panel.Children.Add(discoveryNote);
        WsField(panel, "Choose a discovered master", discoveredMasters);
        WsButton(WsRow(panel), "Use selected master", () =>
        {
            if (discoveredMasters.SelectedItem is not string path) throw new UserInputException("Choose a template from the list.");
            master.Text = path;
            return Task.CompletedTask;
        });
        templateFolder.TextChanged += (_, _) => { discoveredMasters.ItemsSource = Array.Empty<string>(); discoveryNote.Text = ""; };
        WsField(panel, "Additional source folders, one per line", extraSourceFolders);
        WsButton(WsRow(panel), "Add source folder", async () =>
        {
            var input = new TextBox(); await WsBrowse(input, true);
            if (WsText(input).Length == 0) return;
            extraSourceFolders.Text = string.Join(Environment.NewLine, new[] { WsText(extraSourceFolders), WsText(input) }.Where(s => s.Length > 0));
        });
    }
    private async Task DiscoverTemplatesAsync()
    {
        var client = engine;
        string folder = WsText(templateFolder);
        if (folder.Length == 0) throw new UserInputException("Choose a template folder.");
        discoveredMasters.ItemsSource = Array.Empty<string>();
        discoveryNote.Text = "Looking for compatible workbooks…";
        var result = await RequestAsync("workspace.discover", new() { ["directory"] = folder });
        if (closing || !ReferenceEquals(client, engine) || folder != WsText(templateFolder)) return;
        var names = result["templates"].Entries().Select(t => t.Text("path")).Where(p => p.Length != 0).ToArray();
        discoveredMasters.ItemsSource = names;
        bool readyToUse = result.Text("status") == "ready" && names.Length == 1;
        discoveredMasters.SelectedIndex = readyToUse ? 0 : -1;
        discoveryNote.Text = readyToUse ? "One candidate. Review the path and choose Use selected master."
            : names.Length > 0 ? "Several candidates. Select the intended workbook before continuing."
            : "No template found. Review the folder or browse for the workbook directly.";
    }
    private static void AddAuditSources(JsonObject input, string roots)
    {
        var extra = new JsonArray();
        foreach (var folder in roots.Split(['\r','\n'], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
        {
            if (!Directory.Exists(folder)) throw new UserInputException("An additional source folder was not found. Check each line.");
            extra.Add(Path.GetFullPath(folder));
        }
        if (extra.Count > 0) input["extra_source_paths"] = extra;
    }
}
