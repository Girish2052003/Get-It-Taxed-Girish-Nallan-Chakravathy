using Microsoft.Win32;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly CheckBox memoryEnabled = new() { Content = "Use approved methods when planning or fixing an audit" };
    private readonly CheckBox memoryAutoLearn = new() { Content = "Learn methods from verified audits automatically" };
    private readonly TextBlock memoryStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock memoryActionHelp = AliaHint(""), memorySelectionHelp = AliaHint("");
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
    // The audit ownership probe checks every idle-only memory action.
    private readonly List<Button> memoryButtons = [], memoryReadButtons = [];
    private Button refreshMemoryButton = null!;
    private bool memoryBusy, readingMemoryPage;
    private (bool Enabled, bool AutoLearn)? savedMemoryChoices;
    private (bool Enabled, bool AutoLearn) MemoryChoices => (memoryEnabled.IsChecked is true, memoryAutoLearn.IsChecked is true);
    private Button? saveMemoryChoices;
    private Expander memoryImports = null!;
    private readonly StackPanel selectedMemoryActions = new();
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

    private static string MemoryLabel(string value) => value switch
    {
        "working" => "Work in progress", "episodic" => "Past audits", "procedural" => "Saved methods",
        "corrective" => "Corrections", "semantic" => "Names and labels", "user_approved" => "Approved by you",
        "engine_verified" => "Checked by the app", "pending" => "Needs review",
        _ => JsonFields.Label(value)
    };

    private sealed record MemoryRow(string Id, string Title, string Layer, string Trust, string State, string Scope, string Company)
    {
        public override string ToString() => $"{Title} · {MemoryLabel(Layer)} · {MemoryLabel(Trust)} · {MemoryLabel(State)} · {(Scope == "global" ? "Global method" : Company)}";
    }

    private void InitializeMemory()
    {
        if (memoryInitialized) return;
        memoryInitialized = true;
        var content = new StackPanel();
        content.Children.Add(new TextBlock { Text = "Reuse a checked method", Style = (Style)FindResource("CardTitle") });
        content.Children.Add(new TextBlock
        {
            Text = "Save the way you checked a report. Every audit checks the new figures again.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 12)
        });
        memoryEnabled.ContentTemplate = memoryAutoLearn.ContentTemplate = (DataTemplate)FindResource("WrappedOption");
        foreach (var choice in new[] { memoryEnabled, memoryAutoLearn })
        {
            choice.Checked += (_, _) => RefreshMemoryAvailability();
            choice.Unchecked += (_, _) => RefreshMemoryAvailability();
        }
        content.Children.Add(memoryEnabled);
        content.Children.Add(memoryAutoLearn);
        content.Children.Add(new TextBlock
        {
            Text = "Changes apply to new audits. Approved hints can reach a remote planner only if you authorize remote AI. Historical files stay local.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 3)
        });
        var settings = new WrapPanel { Margin = new Thickness(0, 6, 0, 10) };
        saveMemoryChoices = AddMemoryButton(settings, "Save memory preferences", async () =>
        {
            await RequestAsync("memory.configure", new JsonObject
            {
                ["enabled"] = memoryEnabled.IsChecked is true, ["auto_learn"] = memoryAutoLearn.IsChecked is true
            });
            await RefreshMemoryAsync();
            ShowNotice("Audit memory preferences saved for future audits.");
        });
        refreshMemoryButton = AddMemoryButton(settings, "Refresh memory", RefreshMemoryAsync, readOnly: true);
        content.Children.Add(settings);
        content.Children.Add(memoryActionHelp);
        content.Children.Add(memoryStatus);

        content.Children.Add(new TextBlock { Text = "Company for new examples and field labels", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 12, 0, 4) });
        content.Children.Add(memoryCompany);
        var pastReports = OptionalSection(content, "Past reports and backups", out memoryImports);
        pastReports.Children.Add(new TextBlock { Text = "Example name (optional)", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        pastReports.Children.Add(memoryHistoryTitle);
        AddHistoricalPathField(pastReports, "Original template (optional)", historicalTemplate, false);
        AddHistoricalPathField(pastReports, "Original source folder (optional)", historicalSource, true);
        pastReports.Children.Add(new TextBlock { Text = "Past reports (one file path per line)", Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        pastReports.Children.Add(historicalReports);
        var chooseReports = new WrapPanel { Margin = new Thickness(0, 4, 0, 4) };
        AddMemoryButton(chooseReports, "Choose past reports…", () =>
        {
            var dialog = new OpenFileDialog { Title = "Choose past reports", Filter = "Excel workbooks|*.xlsx;*.xlsm;*.xltx", Multiselect = true };
            if (dialog.ShowDialog(this) is true) historicalReports.Text = string.Join(Environment.NewLine, dialog.FileNames);
            return Task.CompletedTask;
        });
        pastReports.Children.Add(chooseReports);
        var imports = new WrapPanel { Margin = new Thickness(0, 6, 0, 8) };
        AddMemoryButton(imports, "Import past audit…", ImportHistoricalMemoryAsync);
        AddMemoryButton(imports, "Import memory package…", ImportMemoryPackageAsync);
        AddMemoryButton(imports, "Export / back up memory…", ExportMemoryAsync);
        pastReports.Children.Add(imports);
        pastReports.Children.Add(new TextBlock
        {
            Text = "Add original files if available. Without them, the app cannot check the sources. Review imported methods before use. Backups contain private data.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        content.Children.Add(new TextBlock { Text = "Review saved methods", Style = (Style)FindResource("CardTitle"), Margin = new Thickness(0, 12, 0, 5) });
        content.Children.Add(new TextBlock
        {
            Text = "Approving a method or a lesson from a failed attempt never approves past figures.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 0)
        });

        var filters = new WrapPanel { Margin = new Thickness(0, 12, 0, 6) };
        memoryLayer.SelectedValuePath = "Tag";
        foreach (string value in new[] { "", "working", "episodic", "procedural", "corrective", "semantic" })
            memoryLayer.Items.Add(new ComboBoxItem { Tag = value, Content = value.Length == 0 ? "All entries" : MemoryLabel(value) });
        AdaptiveName(memoryLayer, "Type of saved entry");
        memoryLayer.SelectedIndex = 0;
        filters.Children.Add(memoryLayer);
        AddMemoryButton(filters, "Apply filter", async () => { memoryOffset = 0; await RefreshMemoryAsync(); }, readOnly: true);
        memoryPreviousButton = AddMemoryButton(filters, "Previous", async () => { memoryOffset = Math.Max(0, memoryOffset - 50); await RefreshMemoryAsync(); }, readOnly: true);
        memoryNextButton = AddMemoryButton(filters, "Next", async () => { memoryOffset = memoryNextOffset ?? memoryOffset; await RefreshMemoryAsync(); }, readOnly: true);
        content.Children.Add(filters);
        AdaptiveName(memoryEntries, "Saved entries");
        content.Children.Add(memoryEntries);
        content.Children.Add(memorySelectionHelp);
        content.Children.Add(selectedMemoryActions);
        memoryEntries.SelectionChanged += async (_, _) =>
        {
            RefreshMemoryAvailability();
            memoryDetails.Clear();
            if (!memoryBusy && !readingMemoryPage && ready && memoryEntries.SelectedItem is MemoryRow row)
                await ExecuteUiAsync(() => ReadMemoryDetailsAsync(row));
        };
        var controls = new WrapPanel { Margin = new Thickness(0, 7, 0, 7) };
        memoryApproveButton = AddMemoryButton(controls, "Approve selected example", async () =>
        {
            var row = SelectedMemory();
            await RequestAsync("memory.approve", new JsonObject { ["id"] = row.Id }, timeout: TimeSpan.FromMinutes(30));
            await RefreshMemoryAsync();
        });
        memoryGlobalButton = AddMemoryButton(controls, "Copy without company details for all companies", async () =>
        {
            var row = SelectedMemory();
            if (!ConfirmMemoryChange("Share this method across companies?",
                "Approve a copy for every company in this profile? The copy leaves out company names, notes and amounts.")) return;
            await RequestAsync("memory.approve", new JsonObject { ["id"] = row.Id, ["scope"] = "global" }, timeout: TimeSpan.FromMinutes(30));
            ShowNotice("The copy leaves out company names, notes and amounts. The app will check it against each new audit.");
            await RefreshMemoryAsync();
        });
        memoryInvalidateButton = AddMemoryButton(controls, "Stop using this entry and related methods", async () =>
        {
            if (!ConfirmMemoryChange("Retire this entry?", "This also retires related methods and learned models. You cannot reapprove the same entry.")) return;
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
            if (!ConfirmMemoryChange("Delete audit memory",
                "Delete this memory, its derived methods and historical snapshots that no other memory uses? Original audit run files and your original workbooks remain available.")) return;
            await RequestAsync("memory.delete", new JsonObject { ["id"] = row.Id }, timeout: TimeSpan.FromMinutes(30));
            memoryDetails.Clear();
            await RefreshMemoryAsync();
        });
        selectedMemoryActions.Children.Add(controls);
        var feedback = new WrapPanel { Margin = new Thickness(0, 3, 0, 7) };
        memoryUsefulButton = AddMemoryButton(feedback, "This memory was useful", () => SubmitMemoryUsefulnessAsync(true));
        memoryNotUsefulButton = AddMemoryButton(feedback, "This memory was not useful", () => SubmitMemoryUsefulnessAsync(false));
        selectedMemoryActions.Children.Add(feedback);
        selectedMemoryActions.Children.Add(new TextBlock
        {
            Text = "Rating a method helps improve suggestions. It does not approve any financial results.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        OptionalSection(selectedMemoryActions, "Technical details").Children.Add(memoryDetails);

        var correction = OptionalSection(selectedMemoryActions, "Correct a saved method");
        correction.Children.Add(new TextBlock
        {
            Text = "Explain the correction for this company. Review the saved method before using it again.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 3, 0, 5)
        });
        foreach (string value in new[] { "source_population", "scope_mapping", "threshold", "formula", "dependency", "duplicate", "missing_evidence", "output_mapping", "other" })
            memoryCorrectionKind.Items.Add(new ComboBoxItem { Tag = value, Content = MemoryLabel(value) });
        memoryCorrectionKind.SelectedValuePath = "Tag";
        memoryCorrectionKind.SelectedIndex = 0;
        correction.Children.Add(memoryCorrectionKind);
        correction.Children.Add(memoryCorrection);
        var correctionButtons = new WrapPanel();
        memoryCorrectButton = AddMemoryButton(correctionButtons, "Approve correction and retire old method", async () =>
        {
            if (string.IsNullOrWhiteSpace(memoryCorrection.Text)) throw new UserInputException("Explain the correction first.");
            if (!ConfirmMemoryChange("Approve this correction?", "This retires the old method and its derivatives. The correction keeps the same company scope.")) return;
            await RequestAsync("memory.correct", new JsonObject
            {
                ["id"] = SelectedMemory().Id, ["category"] = memoryCorrectionKind.SelectedValue?.ToString(), ["note"] = memoryCorrection.Text.Trim()
            });
            memoryCorrection.Clear();
            await RefreshMemoryAsync();
        });
        correction.Children.Add(correctionButtons);

        var mappings = new StackPanel();
        mappings.Children.Add(new TextBlock
        {
            Text = "Use short names that match the current files. Leave out amounts, limits, paths and formulas.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        foreach (string value in new[] { "field", "scope", "alias" }) memoryMappingKind.Items.Add(value);
        memoryMappingKind.SelectedIndex = 0;
        mappings.Children.Add(memoryMappingKind);
        mappings.Children.Add(new TextBlock { Text = "Name used in the audit", Style = (Style)FindResource("FieldLabel") });
        mappings.Children.Add(memoryLogical);
        mappings.Children.Add(new TextBlock { Text = "Matching name in the source files", Style = (Style)FindResource("FieldLabel") });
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
        content.Children.Add(new Expander { Header = "Company names and field labels", Content = mappings, Margin = new Thickness(0, 12, 0, 0) });
        AuditMemoryPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = content });
        RefreshMemoryAvailability();
    }

    private bool ConfirmMemoryChange(string title, string message) =>
        MessageBox.Show(this, SelectedMemory().Title + "\n\n" + message, title, MessageBoxButton.YesNo,
            MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes;

    private Button AddMemoryButton(Panel panel, string label, Func<Task> action, bool readOnly = false)
    {
        var button = new Button { Content = label, ContentTemplate = (DataTemplate)FindResource("WrappedOption"),
            Margin = new Thickness(0, 3, 7, 3) };
        button.Click += async (_, _) => await ExecuteUiAsync(async () =>
        {
            if (readingMemoryPage || memoryBusy || closing || !ready) return;
            if (!readOnly) RequireIdleOperation();
            if (readOnly) readingMemoryPage = true;
            else memoryBusy = true;
            RefreshAvailability();
            try { await action(); }
            finally
            {
                if (readOnly) readingMemoryPage = false;
                else memoryBusy = false;
                RefreshAvailability();
            }
        });
        panel.Children.Add(button);
        (readOnly ? memoryReadButtons : memoryButtons).Add(button);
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
        bool readable = ready && !closing && !readingMemoryPage && !memoryBusy;
        bool available = CanRunIdleOperation && !readingMemoryPage && savedMemoryChoices.HasValue;
        string wait = readingMemoryPage ? "Reading local memory…" : LearningBusyReason();
        if (wait.Length == 0 && !savedMemoryChoices.HasValue) wait = "Choose Refresh memory to load this profile.";
        bool draft = savedMemoryChoices.HasValue && MemoryChoices != savedMemoryChoices.Value;
        memoryActionHelp.Text = wait.Length > 0 ? wait : draft ? "Unsaved memory choices. Refresh keeps your edits."
            : memoryEnabled.IsChecked != true ? "Automatic collection is paused while memory is off." : "";
        WsVisible(memoryActionHelp, memoryActionHelp.Text.Length > 0);
        selectedMemoryActions.Visibility = memoryEntries.SelectedItem is MemoryRow ? Visibility.Visible : Visibility.Collapsed;
        foreach (var button in memoryButtons) ExplainLearningControl(button, available, wait);
        foreach (var button in memoryReadButtons) ExplainLearningControl(button, readable, wait);
        var row = memoryEntries.SelectedItem as MemoryRow;
        memoryEntries.IsEnabled = memoryLayer.IsEnabled = readable;
        if (memoryPreviousButton is not null) ExplainLearningControl(memoryPreviousButton, readable && memoryOffset > 0, readable ? "This is the first page." : wait);
        if (memoryNextButton is not null) ExplainLearningControl(memoryNextButton, readable && memoryNextOffset is not null, readable ? "There are no more entries." : wait);
        bool method = row is { Layer: "procedural" or "semantic" or "corrective" };
        bool active = row is { State: "active" };
        bool canRate = active && method && row is { Trust: "user_approved" or "engine_verified" };
        memorySelectionHelp.Text = row switch
        {
            null when !savedMemoryChoices.HasValue => "",
            null when memoryEntries.Items.Count > 0 => "Select an entry to review its details and available actions.",
            null when memoryLayer.SelectedIndex > 0 || memoryOffset > 0 => "No entries on this page. Choose All entries and apply the filter.",
            null => "No saved entries yet. You can import past reports or approve a company mapping below.",
            { State: "invalidated" } => "This entry has been retired. You can inspect its history or submit a correction.",
            { Layer: "working" } => "This is a checkpoint for a single audit. It cannot be approved or rated as a method.",
            { Layer: "episodic", Trust: "pending" } => "Approving this example also approves the associated company methods.",
            { Trust: "pending" } => "Review this entry before approving it. Ratings are available for approved methods.",
            _ => MemoryLabel(row.Trust) + (row.Scope == "global" ? " · All companies in this profile" : " · " + row.Company)
        };
        void SetAction(Button? button, bool allowed, string requirement)
        {
            if (button is not null) ExplainLearningControl(button, available && allowed, available ? requirement : wait);
        }
        SetAction(memoryApproveButton, active && row is { Trust: "pending" } && row.Layer != "working", "Choose an active example that needs review.");
        SetAction(memoryGlobalButton, active && method && row?.Scope == "company", "Choose a company method, label or correction.");
        SetAction(memoryInvalidateButton, active, "Only active entries can be retired.");
        SetAction(memoryDeleteButton, row is not null, "Select an entry first.");
        SetAction(memoryCorrectButton, row is not null && row.Layer != "working", "A checkpoint cannot be corrected as a saved method.");
        SetAction(memoryUsefulButton, canRate, "Choose an approved, active method, label or correction.");
        SetAction(memoryNotUsefulButton, canRate, "Choose an approved, active method, label or correction.");
        ExplainLearningControl(memoryEnabled, readable && savedMemoryChoices.HasValue, wait);
        ExplainLearningControl(memoryAutoLearn, readable && savedMemoryChoices.HasValue, wait);
        if (saveMemoryChoices is not null) ExplainLearningControl(saveMemoryChoices, available, wait);
    }

    private async Task RefreshMemoryAsync()
    {
        var connected = engine;
        var status = await RequestAsync("memory.status");
        if (!ready || closing || !ReferenceEquals(connected, engine)) return;
        if (status.ContainsKey("namespace_available") && !status.Flag("namespace_available"))
        {
            memoryEntries.ItemsSource = null;
            memoryDetails.Clear();
            memoryStatus.Text = "Saved work is unavailable for this profile. Choose Refresh memory to try again.";
            memoryStatus.ToolTip = null;
            savedMemoryChoices = null;
            return;
        }
        // A trip to another page or an import must not undo unsaved choices.
        if (savedMemoryChoices is null || MemoryChoices == savedMemoryChoices.Value)
        {
            memoryEnabled.IsChecked = status.Flag("enabled");
            memoryAutoLearn.IsChecked = status.Flag("auto_learn");
        }
        savedMemoryChoices = (status.Flag("enabled"), status.Flag("auto_learn"));
        memoryStatus.Text = $"{status.NumberText("entries")} saved entries · {status.NumberText("pending")} to review · "
            + (status.Flag("enabled") ? "Memory is on." : "Memory is off. You can still review saved entries.");
        memoryStatus.ToolTip = $"{status.NumberText("artifact_bytes")} bytes of saved evidence";
        var request = new JsonObject { ["offset"] = memoryOffset, ["limit"] = 50 };
        if (memoryLayer.SelectedIndex > 0) request["layer"] = memoryLayer.SelectedValue?.ToString();
        var result = await RequestAsync("memory.list", request);
        if (!ready || closing || !ReferenceEquals(connected, engine)) return;
        string? selected = (memoryEntries.SelectedItem as MemoryRow)?.Id;
        var rows = result["entries"].Entries().Select(entry => new MemoryRow(entry.Text("id"), entry.Text("title"), entry.Text("layer"),
            entry.Text("trust"), entry.Text("state"), entry.Text("scope"), entry.Text("company"))).ToList();
        memoryEntries.ItemsSource = rows;
        WsVisible(memoryEntries, rows.Count > 0);
        WsVisible((WrapPanel)memoryLayer.Parent, rows.Count > 0 || memoryLayer.SelectedIndex > 0 || memoryOffset > 0);
        memoryNextOffset = result["next_offset"] is JsonValue value && value.TryGetValue<int>(out int next) ? next : null;
        memoryEntries.SelectedItem = rows.FirstOrDefault(row => row.Id == selected);
        if (memoryEntries.SelectedItem is MemoryRow current) await ReadMemoryDetailsAsync(current);
        RefreshMemoryAvailability();
    }

    private async Task ReadMemoryDetailsAsync(MemoryRow row)
    {
        var connected = engine;
        var result = await RequestAsync("memory.get", new JsonObject { ["id"] = row.Id });
        // Keep the inspection panel readable for large historical source folders.
        // Complete evidence remains in the retained snapshots and exported package.
        if (result["provenance"] is JsonObject provenance && provenance["artifacts"] is JsonArray artifacts && artifacts.Count > 20)
        {
            provenance["artifact_count"] = artifacts.Count;
            provenance["artifacts"] = new JsonArray(artifacts.Take(20).Select(item => item?.DeepClone()).ToArray());
            provenance["display_note"] = "Showing the first 20 artifact references. Export memory to inspect the complete retained manifest.";
        }
        if (!closing && ReferenceEquals(engine, connected) && ReferenceEquals(memoryEntries.SelectedItem, row))
            memoryDetails.Text = result.ToJsonString(JsonFields.Indented);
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
        memoryStatus.Text = "Saving and checking your reports and any original files…";
        await RequestAsync("memory.import_history", parameters, timeout: TimeSpan.FromMinutes(30));
        memoryOffset = 0;
        await RefreshMemoryAsync();
        ShowNotice("Reports imported. Choose Past audits, apply the filter and review the example before approving it.");
    }

    private void AddHistoricalPathField(StackPanel parent, string label, TextBox input, bool directory)
    {
        parent.Children.Add(new TextBlock { Text = label, Style = (Style)FindResource("FieldLabel"), Margin = new Thickness(0, 8, 0, 4) });
        parent.Children.Add(input);
        var buttons = new WrapPanel { Margin = new Thickness(0, 3, 0, 3) };
        AddMemoryButton(buttons, "Choose " + (directory ? "source folder…" : "template…"), () =>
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
        AddMemoryButton(buttons, "Clear " + (directory ? "folder" : "template"), () => { input.Text = ""; return Task.CompletedTask; });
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
