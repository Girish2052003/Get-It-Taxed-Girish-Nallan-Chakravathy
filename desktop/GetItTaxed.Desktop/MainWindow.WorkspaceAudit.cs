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
        BuildAuditPreferences(host);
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
        BuildMasterClarification(host, master);
        BuildSnapshotBinding(host, master);
    }
    private void BuildSnapshotBinding(Panel host, TextBox master)
    {
        var panel = new StackPanel();
        host.Children.Add(new Expander { Header = "Use an approved snapshot for linked Excel formulas", Content = panel });
        WsLabel(panel, "Select a separate XLSX source for the master above. Only direct numeric references to a single book can be copied. Confirm that the snapshot belongs to the correct company and reporting dates. Excel's stored link is never followed.");
        var input = new TextBox();
        WsField(panel, "Source snapshot", input);
        var actions = WsRow(panel);
        WsButton(actions, "Choose source workbook", () => WsBrowse(input));
        var preview = new StackPanel(); panel.Children.Add(preview);
        long revision = 0;
        foreach (var box in new[] { master, input })
            box.TextChanged += (_, _) => { revision++; preview.Children.Clear(); };
        WsButton(actions, "Check linked formulas", async () =>
        {
            if (!CorrectionIdle || WsText(master).Length == 0 || WsText(input).Length == 0)
                throw new UserInputException("Choose both files when the app is idle.");
            var client = engine;
            long generation = ++revision;
            preview.Children.Clear();
            var request = new JsonObject { ["template_path"] = WsText(master), ["source"] = WsText(input) };
            var review = await RequestAsync("workspace.bind_snapshot", request, TimeSpan.FromMinutes(5));
            if (closing || !ReferenceEquals(client, engine) || generation != revision) return;
            if (review.Text("review_sha256").Length == 0) throw new UserInputException("The selected snapshot could not be verified.");
            WsLabel(preview, review.Text("summary"), 16);
            WsLabel(preview, review.Text("snapshot_sha256"));
            WsField(preview, "Formula changes", WsReadout(WsDetails(review["edits"])));
            WsField(preview, "Input tabs and cells", WsReadout(WsDetails(review["inputs"])));
            var consent = new CheckBox { Content = "I approve these formulas and all copied numeric inputs." };
            preview.Children.Add(consent);
            WsButton(WsRow(preview), "Save a linked master with local inputs", async () =>
            {
                if (consent.IsChecked is not true || revision != generation)
                    throw new UserInputException("Check and approve these inputs first.");
                var target = await WsPath("Local-inputs.xlsx", "xlsx");
                if (target is null) return;
                if (closing || !ReferenceEquals(client, engine) || !CorrectionIdle || revision != generation || consent.IsChecked is not true)
                    throw new UserInputException("The selection changed. Review it again.");
                var approved = (JsonObject)request.DeepClone();
                approved["review_sha256"] = review.Text("review_sha256");
                approved["confirmed"] = true;
                approved["export_path"] = target;
                var result = await RequestAsync("workspace.bind_snapshot", approved, TimeSpan.FromMinutes(5));
                if (closing || !ReferenceEquals(client, engine)) return;
                if (revision == generation) master.Text = result.Text("export_path");
                ShowNotice("Saved a separate master for a fresh audit at " + result.Text("export_path"));
            });
        });
    }
    private static JsonObject ClarificationChoices(string path, string reference)
    {
        var request = new JsonObject { ["template_path"] = path, ["action"] = "choices" };
        if (reference.Length == 0) return request;
        if (!Path.IsPathFullyQualified(reference) || Path.GetExtension(reference).ToLowerInvariant() is not (".xlsx" or ".xlsm"))
            throw new UserInputException("Choose a completed XLSX or XLSM workbook using its full path, or clear the optional field.");
        request["reference_path"] = Path.GetFullPath(reference);
        return request;
    }

    private void BuildMasterClarification(Panel host, TextBox master)
    {
        var panel = new StackPanel();
        host.Children.Add(new Expander { Header = "Clarify a template instruction in a new copy", Content = panel });
        WsLabel(panel, "Choose the master above. Only replace an existing text instruction when you know its intended meaning. The original workbook stays intact.");
        var sheet = new TextBox(); var cell = new TextBox();
        var instruction = new TextBox { AcceptsReturn = true, MinHeight = 75, MaxHeight = 180, TextWrapping = TextWrapping.Wrap };
        var reference = new TextBox();
        WsField(panel, "Previous completed workbook (optional)", reference);
        var search = WsRow(panel);
        WsButton(search, "Choose completed workbook", () =>
#if WINDOWS
            PickFileAsync(reference, "Choose a completed workbook", "Excel workbooks|*.xlsx;*.xlsm"));
#else
            BrowseFileAsync(reference, "Choose a completed workbook", "*.xlsx", "*.xlsm"));
#endif
        WsLabel(panel, "A previous formula can suggest a calculation. Check that it still applies. No figures are copied.");
        var choices = new StackPanel();
        string? selectedDigest = null;
        long optionsRevision = 0;
        void ClearChoices()
        {
            optionsRevision++;
            choices.Children.Clear();
            if (selectedDigest is null) return;
            selectedDigest = null;
            sheet.Text = cell.Text = instruction.Text = "";
        }
        master.TextChanged += (_, _) => ClearChoices();
        reference.TextChanged += (_, _) => ClearChoices();
        WsButton(search, "Find calculation choices", async () =>
        {
            if (!CorrectionIdle || WsText(master).Length == 0)
                throw new UserInputException("Choose your template and wait for any active audit to finish.");
            ClearChoices();
            var client = engine;
            long lookup = optionsRevision;
            string path = WsText(master), prior = WsText(reference);
            bool Current() => !closing && ReferenceEquals(client, engine) && lookup == optionsRevision &&
                path == WsText(master) && prior == WsText(reference);
            var result = await RequestAsync("workspace.clarify", ClarificationChoices(path, prior));
            if (!Current()) return;
            bool Suggested(JsonNode option) => prior.Length > 0 && option.Number("reference_rows") > 0;
            if (prior.Length > 0 && !result["choices"].Entries().Any(Suggested))
                WsLabel(choices, "No matching formula was found in the previous workbook. Review the current instructions.");
            WsLabel(choices, result["choices"].Entries().Any()
                ? "Choose only the calculation you intend. Review the wording below and save a new copy. Repeat for another choice."
                : "No calculation choices were found. You can still change a text instruction below.");
            foreach (var group in result["choices"].Entries().GroupBy(item => (item.Text("sheet"), item.Text("cell"))))
            {
                WsLabel(choices, $"{group.Key.Item1} · {group.Key.Item2}   {group.First().Text("text")}");
                foreach (var match in group.Where(Suggested))
                    WsLabel(choices, $"Suggested from the previous formula  ·  {match.Text("label")}  ·  " +
                        $"{match.Number("reference_rows"):N0} matching rows on {match.Text("reference_sheet")}", 16);
                var buttons = WsRow(choices);
                foreach (var option in group)
                    WsButton(buttons, option.Text("label"), () =>
                    {
                        if (!Current()) throw new UserInputException("The selected files changed. Find calculation choices again.");
                        sheet.Text = option.Text("sheet");
                        cell.Text = option.Text("cell");
                        instruction.Text = option.Text("instruction");
                        selectedDigest = result.Text("template_sha256");
                        return Task.CompletedTask;
                    }, Suggested(option));
            }
            ApplyVisualTree(choices);
        });
        panel.Children.Add(choices);
        var location = WsRow(panel);
        WsField(location, "Worksheet name", sheet, 220);
        WsField(location, "Cell address", cell, 148);
        WsField(panel, "Complete replacement instruction", instruction);
        var actions = WsRow(panel);
        var preview = new StackPanel(); panel.Children.Add(preview);
        long revision = 0;
        foreach (var box in new[] { master, reference, sheet, cell, instruction })
            box.TextChanged += (_, _) => { revision++; preview.Children.Clear(); };
        WsButton(actions, "Review change", async () =>
        {
            if (!CorrectionIdle) throw new UserInputException("Wait for the current operation to finish before changing the template.");
            var client = engine;
            long generation = ++revision;
            preview.Children.Clear();
            if (new[] { master, sheet, cell, instruction }.Any(box => WsText(box).Length == 0))
                throw new UserInputException("Choose the master and enter the worksheet, cell and complete replacement instruction.");
            var request = new JsonObject { ["template_path"] = WsText(master), ["sheet"] = sheet.Text,
                ["cell"] = WsText(cell).ToUpperInvariant(), ["instruction"] = instruction.Text };
            if (selectedDigest is not null) request["expected_template_sha256"] = selectedDigest;
            var review = await RequestAsync("workspace.clarify", request);
            if (closing || !ReferenceEquals(client, engine) || generation != revision) return;
            if (review.Text("review_sha256").Length == 0 || review.Text("original").Length == 0 || review.Text("proposed").Length == 0)
                throw new UserInputException("A verified preview is unavailable. Recheck the selected master and cell.");
            WsLabel(preview, review.Text("message"), 16);
            WsField(preview, $"Original   ·   {request["sheet"]}!{request["cell"]}", WsReadout(review.Text("original")));
            WsField(preview, "Replacement in new copy", WsReadout(review.Text("proposed")));
            WsLabel(preview, "Changing an instruction can change which records qualify, how amounts are calculated and which later cells depend on them. Review a new audit against the evidence.");
            var consent = new CheckBox { Content = "I approve the exact replacement shown above." };
            preview.Children.Add(consent);
            WsButton(WsRow(preview), "Save and use a new master", async () =>
            {
                if (consent.IsChecked is not true || revision != generation)
                    throw new UserInputException("Review and approve this exact change first.");
                string suffix = Path.GetExtension(request.Text("template_path")).TrimStart('.');
                var target = await WsPath("Clarified-master." + suffix, suffix);
                if (target is null) return;
                if (!ReferenceEquals(client, engine) || closing || !CorrectionIdle || revision != generation || consent.IsChecked is not true)
                    throw new UserInputException("The selected input or operation changed. Review the change again.");
                if (File.Exists(target) || !Path.GetExtension(target).Equals("." + suffix, StringComparison.OrdinalIgnoreCase))
                    throw new UserInputException("Choose an unused file name with the original workbook extension.");
                var approved = (JsonObject)request.DeepClone();
                approved["review_sha256"] = review.Text("review_sha256");
                approved["confirmed"] = true; approved["export_path"] = target;
                SetWorkspaceBusy(true);
                try
                {
                    var copy = await RequestAsync("workspace.clarify", approved);
                    if (closing || !ReferenceEquals(client, engine)) return;
                    string path = copy.Text("export_path");
                    if (path.Length == 0) throw new UserInputException("The new master could not be verified. Your selection is unchanged.");
                    if (generation == revision)
                    {
                        master.Text = path;
                        ShowNotice(copy.Text("message") + "   " + path);
                    }
                    else ShowNotice("Saved a new copy. Your later edits are unchanged.   " + path);
                }
                finally { SetWorkspaceBusy(false); }
            }, true);
            preview.BringIntoView();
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
