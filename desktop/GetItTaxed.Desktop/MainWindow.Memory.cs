using Microsoft.Win32;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly CheckBox memoryEnabled = new() { Content = "Use approved audit memory when planning and repairing" };
    private readonly CheckBox memoryAutoLearn = new() { Content = "Automatically learn methods from verified audit runs" };
    private readonly TextBlock memoryStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly ListBox memoryEntries = new() { MinHeight = 120, MaxHeight = 240 };
    private readonly TextBox memoryDetails = new()
    {
        IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MinHeight = 140, MaxHeight = 300
    };
    private readonly TextBox memoryCompany = new();
    private readonly TextBox memoryHistoryTitle = new();
    private readonly TextBox historicalTemplate = new();
    private readonly TextBox historicalSource = new();
    private readonly TextBox historicalReports = new() { AcceptsReturn = true, MinHeight = 60, TextWrapping = TextWrapping.Wrap };
    private readonly TextBox memoryCorrection = new() { AcceptsReturn = true, MinHeight = 60, TextWrapping = TextWrapping.Wrap };
    private readonly ComboBox memoryLayer = new() { MinWidth = 160 };
    private readonly ComboBox memoryCorrectionKind = new() { MinWidth = 160 };
    private readonly ComboBox memoryMappingKind = new() { MinWidth = 160 };
    private readonly TextBox memoryLogical = new();
    private readonly TextBox memoryPhysical = new();
    private readonly List<Button> memoryButtons = [];
    private bool memoryBusy;
    private int memoryOffset;
    private int? memoryNextOffset;
    private Button? memoryNextButton;
    private Button? memoryPreviousButton;
    private Button? memoryApproveButton;
    private Button? memoryGlobalButton;
    private Button? memoryInvalidateButton;
    private Button? memoryDeleteButton;
    private Button? memoryCorrectButton;
    private Button? memoryUsefulButton;
    private Button? memoryNotUsefulButton;
    private bool memoryInitialized;

    private sealed record MemoryRow(string Id, string Title, string Layer, string Trust, string State, string Scope, string Company)
    {
        public override string ToString() => $"{Title} · {JsonFields.Label(Layer)} · {JsonFields.Label(Trust)} · {JsonFields.Label(State)} · {(Scope == "global" ? "Global method" : Company)}";
    }

    private void InitializeMemory()
    {
        if (memoryInitialized) return;
        memoryInitialized = true;
        var content = new StackPanel();
        content.Children.Add(new TextBlock { Text = "Audit Memory & Learning", Style = (Style)FindResource("CardTitle") });
        content.Children.Add(new TextBlock
        {
            Text = "Keep local working checkpoints, past audit evidence, reusable methods, corrections and company terminology across model changes and software updates. Every audit still uses its current template, source records and verification checks.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 12)
        });
        content.Children.Add(memoryEnabled);
        content.Children.Add(memoryAutoLearn);
        content.Children.Add(new TextBlock
        {
            Text = "Changes apply to new audits; active and resumed audits retain their captured guidance.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 3)
        });
        var settings = new WrapPanel { Margin = new Thickness(0, 6, 0, 10) };
        AddMemoryButton(settings, "Save memory preferences", async () =>
        {
            await RequestAsync("memory.configure", new JsonObject
            {
                ["enabled"] = memoryEnabled.IsChecked is true, ["auto_learn"] = memoryAutoLearn.IsChecked is true
            });
            await RefreshMemoryAsync();
        });
        AddMemoryButton(settings, "Refresh memory", RefreshMemoryAsync);
        content.Children.Add(settings);
        content.Children.Add(memoryStatus);

        content.Children.Add(new TextBlock { Text = "Company for historical imports and terminology", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 12, 0, 4) });
        content.Children.Add(memoryCompany);
        content.Children.Add(new TextBlock { Text = "Historical example title (optional)", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        content.Children.Add(memoryHistoryTitle);
        AddHistoricalPathField(content, "Original historical master template (optional)", historicalTemplate, false);
        AddHistoricalPathField(content, "Original historical SOURCE folder (optional)", historicalSource, true);
        content.Children.Add(new TextBlock { Text = "Completed historical reports (one local path per line)", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        content.Children.Add(historicalReports);
        var chooseReports = new WrapPanel { Margin = new Thickness(0, 4, 0, 4) };
        AddMemoryButton(chooseReports, "Choose completed historical reports…", () =>
        {
            var dialog = new OpenFileDialog { Title = "Choose completed historical reports", Filter = "Excel workbooks|*.xlsx;*.xlsm;*.xltx", Multiselect = true };
            if (dialog.ShowDialog(this) is true) historicalReports.Text = string.Join(Environment.NewLine, dialog.FileNames);
            return Task.CompletedTask;
        });
        content.Children.Add(chooseReports);
        var imports = new WrapPanel { Margin = new Thickness(0, 6, 0, 8) };
        AddMemoryButton(imports, "Import historical audit…", ImportHistoricalMemoryAsync);
        AddMemoryButton(imports, "Import memory package…", ImportMemoryPackageAsync);
        AddMemoryButton(imports, "Export / back up memory…", ExportMemoryAsync);
        content.Children.Add(imports);
        content.Children.Add(new TextBlock
        {
            Text = "Import completed historical reports and add their original master and SOURCE only if available. Leave missing inputs blank. Reports alone yield formula and text-style candidates for review; missing inputs remain visible and no source reconciliation is claimed. Imported examples remain pending. Approval trusts method guidance, not old financial answers. Backups include private evidence.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        content.Children.Add(new TextBlock
        {
            Text = "Unsuccessful-attempt entries also remain pending. Approval lets their diagnostic patterns guide a future review; it does not declare a failed method correct. Observation styles retain only format and language markers, never old prose or amounts.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 0)
        });

        var filters = new WrapPanel { Margin = new Thickness(0, 12, 0, 6) };
        foreach (string value in new[] { "All layers", "working", "episodic", "procedural", "corrective", "semantic" })
            memoryLayer.Items.Add(value);
        memoryLayer.SelectedIndex = 0;
        filters.Children.Add(memoryLayer);
        AddMemoryButton(filters, "Apply layer filter", async () => { memoryOffset = 0; await RefreshMemoryAsync(); });
        memoryPreviousButton = AddMemoryButton(filters, "Previous", async () => { memoryOffset = Math.Max(0, memoryOffset - 50); await RefreshMemoryAsync(); });
        memoryNextButton = AddMemoryButton(filters, "Next", async () => { memoryOffset = memoryNextOffset ?? memoryOffset; await RefreshMemoryAsync(); });
        content.Children.Add(filters);
        content.Children.Add(memoryEntries);
        memoryEntries.SelectionChanged += async (_, _) =>
        {
            RefreshMemoryAvailability();
            if (!memoryBusy && ready && memoryEntries.SelectedItem is MemoryRow row)
                await ExecuteUiAsync(() => ReadMemoryDetailsAsync(row));
        };
        var controls = new WrapPanel { Margin = new Thickness(0, 7, 0, 7) };
        memoryApproveButton = AddMemoryButton(controls, "Approve selected example", async () =>
        {
            var row = SelectedMemory();
            await RequestAsync("memory.approve", new JsonObject { ["id"] = row.Id }, timeout: TimeSpan.FromMinutes(30));
            await RefreshMemoryAsync();
        });
        memoryGlobalButton = AddMemoryButton(controls, "Create deidentified global method", async () =>
        {
            var row = SelectedMemory();
            await RequestAsync("memory.approve", new JsonObject { ["id"] = row.Id, ["scope"] = "global" }, timeout: TimeSpan.FromMinutes(30));
            ShowNotice("A global method was created with company labels, aliases, notes and financial values removed. Fresh current bindings remain mandatory.");
            await RefreshMemoryAsync();
        });
        memoryInvalidateButton = AddMemoryButton(controls, "Invalidate example and derived methods", async () =>
        {
            await RequestAsync("memory.invalidate", new JsonObject
            {
                ["id"] = SelectedMemory().Id,
                ["reason"] = string.IsNullOrWhiteSpace(memoryCorrection.Text) ? "User invalidated the historical example or method." : memoryCorrection.Text.Trim()
            });
            await RefreshMemoryAsync();
        });
        memoryDeleteButton = AddMemoryButton(controls, "Delete selected memory", async () =>
        {
            var row = SelectedMemory();
            if (MessageBox.Show(this,
                "Delete this memory, its derived methods and historical snapshots that no other memory uses? Original audit run files and your original workbooks remain available.",
                "Delete audit memory", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes) return;
            await RequestAsync("memory.delete", new JsonObject { ["id"] = row.Id }, timeout: TimeSpan.FromMinutes(30));
            memoryDetails.Clear();
            await RefreshMemoryAsync();
        });
        content.Children.Add(controls);
        var feedback = new WrapPanel { Margin = new Thickness(0, 3, 0, 7) };
        memoryUsefulButton = AddMemoryButton(feedback, "This memory was useful", () => SubmitMemoryUsefulnessAsync(true));
        memoryNotUsefulButton = AddMemoryButton(feedback, "This memory was not useful", () => SubmitMemoryUsefulnessAsync(false));
        content.Children.Add(feedback);
        content.Children.Add(new TextBlock
        {
            Text = "Rate only an approved method, mapping or correction. This teaches relevance preferences; it does not mark a financial answer as correct.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        content.Children.Add(memoryDetails);

        var correction = new StackPanel { Margin = new Thickness(0, 10, 0, 0) };
        correction.Children.Add(new TextBlock { Text = "Correct a learned example", Style = (Style)FindResource("FieldLabel") });
        correction.Children.Add(new TextBlock
        {
            Text = "Explain the reusable method for this company. A bounded copy with historical values, dates and source references replaced by current-input placeholders can guide future audits through your selected model. Review the saved guidance in the entry details; current instructions and evidence always take priority.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 5)
        });
        foreach (string value in new[] { "source_population", "scope_mapping", "threshold", "formula", "dependency", "duplicate", "missing_evidence", "output_mapping", "other" })
            memoryCorrectionKind.Items.Add(value);
        memoryCorrectionKind.SelectedIndex = 0;
        correction.Children.Add(memoryCorrectionKind);
        correction.Children.Add(memoryCorrection);
        var correctionButtons = new WrapPanel();
        memoryCorrectButton = AddMemoryButton(correctionButtons, "Approve correction and invalidate old method", async () =>
        {
            if (string.IsNullOrWhiteSpace(memoryCorrection.Text)) throw new UserInputException("Explain the correction first.");
            await RequestAsync("memory.correct", new JsonObject
            {
                ["id"] = SelectedMemory().Id, ["category"] = memoryCorrectionKind.SelectedItem?.ToString(), ["note"] = memoryCorrection.Text.Trim()
            });
            memoryCorrection.Clear();
            await RefreshMemoryAsync();
        });
        correction.Children.Add(correctionButtons);
        content.Children.Add(correction);

        var mappings = new StackPanel();
        mappings.Children.Add(new TextBlock
        {
            Text = "Approve a company-specific field mapping, scope column, or company alias. Use short labels; amounts, numerical thresholds, paths and formulas are rejected. Current source columns and requirements must still confirm each mapping.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        foreach (string value in new[] { "field", "scope", "alias" }) memoryMappingKind.Items.Add(value);
        memoryMappingKind.SelectedIndex = 0;
        mappings.Children.Add(memoryMappingKind);
        mappings.Children.Add(new TextBlock { Text = "Logical field / company, branch or date / canonical company name", Style = (Style)FindResource("FieldLabel") });
        mappings.Children.Add(memoryLogical);
        mappings.Children.Add(new TextBlock { Text = "Physical source heading / alternative company name", Style = (Style)FindResource("FieldLabel") });
        mappings.Children.Add(memoryPhysical);
        var mappingButtons = new WrapPanel();
        AddMemoryButton(mappingButtons, "Approve company mapping", async () =>
        {
            string company = MemoryCompany();
            await RequestAsync("memory.add_mapping", new JsonObject
            {
                ["company"] = company, ["mapping_kind"] = memoryMappingKind.SelectedItem?.ToString(),
                ["logical"] = memoryLogical.Text.Trim(), ["physical"] = memoryPhysical.Text.Trim()
            });
            await RefreshMemoryAsync();
        });
        mappings.Children.Add(mappingButtons);
        content.Children.Add(new Expander { Header = "Company terminology and source mappings", Content = mappings, Margin = new Thickness(0, 12, 0, 0) });
        RuntimePage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = content });
        RefreshMemoryAvailability();
    }

    private Button AddMemoryButton(Panel panel, string label, Func<Task> action)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 3, 7, 3) };
        button.Click += async (_, _) => await ExecuteUiAsync(async () =>
        {
            RequireIdleOperation();
            memoryBusy = true;
            RefreshAvailability();
            try { await action(); }
            finally { memoryBusy = false; RefreshAvailability(); }
        });
        panel.Children.Add(button);
        memoryButtons.Add(button);
        return button;
    }

    private string MemoryCompany()
    {
        string company = memoryCompany.Text.Trim();
        if (company.Length == 0) throw new UserInputException("Enter the company for this historical evidence or mapping.");
        return company;
    }

    private MemoryRow SelectedMemory() => memoryEntries.SelectedItem as MemoryRow
        ?? throw new UserInputException("Select a memory entry first.");

    private async Task SubmitMemoryUsefulnessAsync(bool useful)
    {
        await RequestAsync("memory.feedback", new JsonObject { ["id"] = SelectedMemory().Id, ["useful"] = useful });
        await RefreshMemoryAsync();
        ShowNotice("Preference saved. Financial verification is unchanged.");
    }

    private void RefreshMemoryAvailability()
    {
        if (!memoryInitialized) return;
        bool available = CanRunIdleOperation;
        foreach (var button in memoryButtons) button.IsEnabled = available;
        var row = memoryEntries.SelectedItem as MemoryRow;
        if (memoryPreviousButton is not null) memoryPreviousButton.IsEnabled = available && memoryOffset > 0;
        if (memoryNextButton is not null) memoryNextButton.IsEnabled = available && memoryNextOffset is not null;
        if (memoryApproveButton is not null) memoryApproveButton.IsEnabled = available && row is { State: "active" } && row.Layer != "working";
        if (memoryGlobalButton is not null) memoryGlobalButton.IsEnabled = available && row is { State: "active", Scope: "company" }
            && row.Layer is "procedural" or "semantic" or "corrective";
        if (memoryInvalidateButton is not null) memoryInvalidateButton.IsEnabled = available && row is { State: "active" };
        if (memoryDeleteButton is not null) memoryDeleteButton.IsEnabled = available && row is not null;
        if (memoryCorrectButton is not null) memoryCorrectButton.IsEnabled = available && row is not null && row.Layer != "working";
        bool canRate = available && row is { State: "active", Trust: "user_approved" or "engine_verified", Layer: "procedural" or "semantic" or "corrective" };
        if (memoryUsefulButton is not null) memoryUsefulButton.IsEnabled = canRate;
        if (memoryNotUsefulButton is not null) memoryNotUsefulButton.IsEnabled = canRate;
        memoryEnabled.IsEnabled = available;
        memoryAutoLearn.IsEnabled = available;
    }

    private async Task RefreshMemoryAsync()
    {
        var status = await RequestAsync("memory.status");
        memoryEnabled.IsChecked = status.Flag("enabled");
        memoryAutoLearn.IsChecked = status.Flag("auto_learn");
        memoryStatus.Text = $"{status.NumberText("entries")} local entries · {status.NumberText("pending")} awaiting approval · {status.NumberText("artifact_bytes")} bytes of retained evidence. "
            + (status.Flag("enabled") ? "Approved hints are available." : "Memory use is disabled; retained history remains inspectable.");
        var request = new JsonObject { ["offset"] = memoryOffset, ["limit"] = 50 };
        if (memoryLayer.SelectedIndex > 0) request["layer"] = memoryLayer.SelectedItem?.ToString();
        var result = await RequestAsync("memory.list", request);
        string? selected = (memoryEntries.SelectedItem as MemoryRow)?.Id;
        var rows = result["entries"].Entries().Select(entry => new MemoryRow(entry.Text("id"), entry.Text("title"), entry.Text("layer"),
            entry.Text("trust"), entry.Text("state"), entry.Text("scope"), entry.Text("company"))).ToList();
        memoryEntries.ItemsSource = rows;
        memoryNextOffset = result["next_offset"] is JsonValue value && value.TryGetValue<int>(out int next) ? next : null;
        memoryEntries.SelectedItem = rows.FirstOrDefault(row => row.Id == selected);
        if (memoryEntries.SelectedItem is MemoryRow current) await ReadMemoryDetailsAsync(current);
        RefreshMemoryAvailability();
    }

    private async Task ReadMemoryDetailsAsync(MemoryRow row)
    {
        var result = await RequestAsync("memory.get", new JsonObject { ["id"] = row.Id });
        // Keep the inspection panel readable for large historical source folders.
        // Complete evidence remains in the retained snapshots and exported package.
        if (result["provenance"] is JsonObject provenance && provenance["artifacts"] is JsonArray artifacts && artifacts.Count > 20)
        {
            provenance["artifact_count"] = artifacts.Count;
            provenance["artifacts"] = new JsonArray(artifacts.Take(20).Select(item => item?.DeepClone()).ToArray());
            provenance["display_note"] = "Showing the first 20 artifact references. Export memory to inspect the complete retained manifest.";
        }
        if ((memoryEntries.SelectedItem as MemoryRow)?.Id == row.Id) memoryDetails.Text = result.ToJsonString(JsonFields.Indented);
    }

    private async Task ImportHistoricalMemoryAsync()
    {
        string company = MemoryCompany();
        string template = historicalTemplate.Text.Trim(), source = historicalSource.Text.Trim();
        if (template.Length > 0) template = RequireFile(template, "Choose an existing original historical master or leave it blank.");
        if (source.Length > 0 && !Directory.Exists(source)) throw new UserInputException("Choose an existing original historical SOURCE folder or leave it blank.");
        string[] reports = historicalReports.Text.Split(['\r', '\n'], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
        if (reports.Length == 0 || reports.Any(path => !File.Exists(path))) throw new UserInputException("Choose existing completed historical report files.");
        var parameters = new JsonObject
        {
            ["company"] = company,
            ["report_paths"] = new JsonArray(reports.Select(name => (JsonNode?)JsonValue.Create(name)).ToArray())
        };
        if (template.Length > 0) parameters["template_path"] = template;
        if (source.Length > 0) parameters["source_path"] = Path.GetFullPath(source);
        if (memoryHistoryTitle.Text.Trim().Length > 0) parameters["title"] = memoryHistoryTitle.Text.Trim();
        memoryStatus.Text = "Retaining and hashing the supplied historical reports and any original inputs…";
        await RequestAsync("memory.import_history", parameters, timeout: TimeSpan.FromMinutes(30));
        memoryOffset = 0;
        await RefreshMemoryAsync();
        ShowNotice("Historical evidence and candidate patterns imported. Select its episodic entry to inspect the provenance and approve the example when appropriate.");
    }

    private void AddHistoricalPathField(StackPanel parent, string label, TextBox input, bool directory)
    {
        parent.Children.Add(new TextBlock { Text = label, Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        parent.Children.Add(input);
        var buttons = new WrapPanel { Margin = new Thickness(0, 3, 0, 3) };
        AddMemoryButton(buttons, "Choose " + (directory ? "original SOURCE folder…" : "original master…"), () =>
        {
            if (directory)
            {
                var dialog = new OpenFolderDialog { Title = label };
                if (dialog.ShowDialog(this) is true) input.Text = dialog.FolderName;
            }
            else
            {
                var dialog = new OpenFileDialog { Title = label, Filter = "Excel workbooks|*.xlsx;*.xlsm;*.xltx" };
                if (dialog.ShowDialog(this) is true) input.Text = dialog.FileName;
            }
            return Task.CompletedTask;
        });
        AddMemoryButton(buttons, "Clear unavailable " + (directory ? "SOURCE" : "master"), () => { input.Text = ""; return Task.CompletedTask; });
        parent.Children.Add(buttons);
    }

    private async Task ImportMemoryPackageAsync()
    {
        var dialog = new OpenFileDialog { Title = "Import an audit memory backup", Filter = "Get It Taxed memory|*.gtmemory;*.zip" };
        if (dialog.ShowDialog(this) is not true) return;
        await RequestAsync("memory.import", new JsonObject { ["package_path"] = dialog.FileName }, timeout: TimeSpan.FromMinutes(30));
        memoryOffset = 0;
        await RefreshMemoryAsync();
        ShowNotice("Memory imported with pending trust. Review and approve the examples you want to use on this installation.");
    }

    private async Task ExportMemoryAsync()
    {
        var dialog = new SaveFileDialog { Title = "Back up private audit memory and evidence", Filter = "Get It Taxed memory|*.gtmemory", DefaultExt = ".gtmemory", FileName = "Get-It-Taxed-Audit-Memory.gtmemory" };
        if (dialog.ShowDialog(this) is not true) return;
        var result = await RequestAsync("memory.backup", new JsonObject { ["output_path"] = dialog.FileName }, timeout: TimeSpan.FromMinutes(30));
        ShowNotice($"Memory backup saved: {result.Text("path")}. Imported copies require approval before use.");
    }
}
