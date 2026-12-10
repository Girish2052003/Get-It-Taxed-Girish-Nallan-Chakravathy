using Avalonia.Controls;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly CheckBox memoryEnabled = Check("Use approved memory when planning and repairing"), memoryAutoLearn = Check("Automatically learn reusable methods from verified audits");
    private readonly TextBlock memoryStatus = Hint("");
    private readonly TextBox memoryCompany = Input(), memoryTitle = Input(), memoryNote = Input(multiline: true), memoryLogical = Input(), memoryPhysical = Input();
    private readonly ComboBox memoryLayer = Choices("All layers", "working", "episodic", "procedural", "corrective", "semantic");
    private readonly ComboBox correctionCategory = Choices("source_population", "scope_mapping", "threshold", "formula", "dependency", "duplicate", "missing_evidence", "output_mapping", "other");
    private readonly ComboBox mappingKind = Choices("field", "scope", "alias");
    private readonly ListBox memoryEntries = new() { MinHeight = 140, MaxHeight = 300 };
    private readonly TextBox memoryDetails = Readout(180);
    private readonly TextBox historicalTemplate = Input(), historicalSource = Input(), historicalReports = Input(multiline: true);
    private int memoryOffset;
    private int? memoryNextOffset;
    private bool memoryBusy, refreshingMemory;
    private long memoryRevision;
    private sealed record MemoryItem(string Id, string Title, string Layer, string Trust, string State, string Scope, string Company)
    {
        public override string ToString() => $"{Title} · {JsonFields.Label(Layer)} · {JsonFields.Label(Trust)} · {JsonFields.Label(State)} · {(Scope == "global" ? "Global method" : Company)}";
    }
    private MemoryItem? SelectedMemory => memoryEntries.SelectedItem as MemoryItem;
    private bool MemoryAvailable => Idle && !memoryBusy;
    private string MemoryId() => SelectedMemory?.Id ?? throw new InvalidOperationException("Select a memory entry first.");
    private string MemoryCompany()
    {
        if (Text(memoryCompany).Length == 0) throw new InvalidOperationException("Enter the company for this historical example or mapping.");
        return Text(memoryCompany);
    }
    private void BuildMemoryPage()
    {
        var page = Page("Audit memory", "Audit Memory & Learning", "Retain working checkpoints, past evidence, reusable methods, corrections and company terminology across model switches and software updates. Current instructions, source records and verified calculations always take priority.");
        var preferences = Section(page, "Learning preferences"); preferences.Children.Add(memoryEnabled); preferences.Children.Add(memoryAutoLearn);
        preferences.Children.Add(Hint("Changes apply to new audits; active and resumed audits retain their captured guidance."));
        var preferencesButtons = Row(preferences);
        MemoryAction(preferencesButtons, "Save memory preferences", async () =>
        {
            await RequestAsync("memory.configure", new JsonObject { ["enabled"] = memoryEnabled.IsChecked is true, ["auto_learn"] = memoryAutoLearn.IsChecked is true });
            await RefreshMemoryAsync();
        });
        Action(preferencesButtons, "Refresh memory", RefreshMemoryAsync); preferences.Children.Add(memoryStatus);
        var imports = Section(page, "Historical examples and backups", "Import completed historical reports. Add their original master and SOURCE folder if you have them; leave unavailable inputs blank. Imported examples remain pending until you approve them. Approval trusts method guidance, not historical financial answers.");
        Field(imports, "Company for historical imports and mappings", memoryCompany); Field(imports, "Historical example title (optional)", memoryTitle);
        FileField(imports, "Original historical master template (optional)", historicalTemplate, false, "*.xlsx", "*.xlsm", "*.xltx");
        FileField(imports, "Original historical SOURCE folder (optional)", historicalSource, true);
        Field(imports, "Completed historical reports (one local path per line)", historicalReports);
        Action(Row(imports), "Choose completed historical reports…", async () =>
        {
            string[] paths = await PickFilesAsync("Choose completed historical reports", ["*.xlsx", "*.xlsm", "*.xltx"], true);
            if (paths.Length > 0) historicalReports.Text = string.Join(Environment.NewLine, paths);
        });
        var importButtons = Row(imports);
        MemoryAction(importButtons, "Import historical audit…", ImportHistoryAsync);
        MemoryAction(importButtons, "Import memory package…", async () =>
        {
            string[] files = await PickFilesAsync("Import a memory package", ["*.gtmemory", "*.zip"]); if (files.Length == 0) return;
            await RequestAsync("memory.import", new JsonObject { ["package_path"] = files[0] }, TimeSpan.FromMinutes(30));
            memoryOffset = 0; await RefreshMemoryAsync(); ShowNotice("Memory imported with pending trust. Inspect and approve the examples you want to use.");
        });
        MemoryAction(importButtons, "Export / back up memory…", async () =>
        {
            string? path = await SavePathAsync("Back up private audit memory and retained evidence", "Get-It-Taxed-Audit-Memory.gtmemory", "gtmemory"); if (path is null) return;
            await RequestAsync("memory.backup", new JsonObject { ["output_path"] = path }, TimeSpan.FromMinutes(30));
            ShowNotice("Private memory backup saved: " + path + ". Imported copies require approval before use.");
        });
        imports.Children.Add(Hint("Use original inputs from the historical audit only. With reports alone, the app offers formula and text-style candidates for review; missing original inputs stay visible and no source reconciliation is claimed. Backups contain private evidence. Historical values and thresholds never become current answers."));
        var review = Section(page, "Inspect and review learned entries"); Field(review, "Layer filter", memoryLayer);
        var paging = Row(review);
        Action(paging, "Apply filter", async () => { memoryOffset = 0; await RefreshMemoryAsync(); });
        Action(paging, "Previous", async () => { memoryOffset = Math.Max(0, memoryOffset - 50); await RefreshMemoryAsync(); }, () => ready && !memoryBusy && memoryOffset > 0);
        Action(paging, "Next", async () => { memoryOffset = memoryNextOffset ?? memoryOffset; await RefreshMemoryAsync(); }, () => ready && !memoryBusy && memoryNextOffset is not null);
        review.Children.Add(memoryEntries);
        memoryEntries.SelectionChanged += async (_, _) =>
        {
            RefreshActions(); if (!refreshingMemory && ready && SelectedMemory is { } entry) await RunUiAsync(() => ReadMemoryAsync(entry.Id));
        };
        var actions = Row(review);
        MemoryAction(actions, "Approve selected example", async () => { await RequestAsync("memory.approve", new JsonObject { ["id"] = MemoryId() }, TimeSpan.FromMinutes(30)); await RefreshMemoryAsync(); },
            () => SelectedMemory is { State: "active" } entry && entry.Layer != "working");
        MemoryAction(actions, "Create deidentified global method", async () =>
        {
            await RequestAsync("memory.approve", new JsonObject { ["id"] = MemoryId(), ["scope"] = "global" }, TimeSpan.FromMinutes(30));
            await RefreshMemoryAsync(); ShowNotice("A deidentified global method was created. Company labels, notes and financial values were removed; fresh bindings remain mandatory.");
        }, () => SelectedMemory is { State: "active", Scope: "company" } entry && entry.Layer is "procedural" or "semantic" or "corrective");
        MemoryAction(actions, "Invalidate entry and derived methods", async () =>
        {
            await RequestAsync("memory.invalidate", new JsonObject { ["id"] = MemoryId(), ["reason"] = Text(memoryNote).Length > 0 ? Text(memoryNote) : "User invalidated this learned example." });
            await RefreshMemoryAsync();
        }, () => SelectedMemory is { State: "active" });
        MemoryAction(actions, "Delete selected memory", async () =>
        {
            string id = MemoryId();
            if (!await ConfirmAsync("Delete retained memory?", "Delete this entry, its derived methods and snapshots no other memory uses? Original workbooks and audit run files remain available.")) return;
            await RequestAsync("memory.delete", new JsonObject { ["id"] = id }, TimeSpan.FromMinutes(30)); memoryDetails.Text = ""; await RefreshMemoryAsync();
        }, () => SelectedMemory is not null);
        review.Children.Add(memoryDetails);
        var feedback = Row(review);
        MemoryAction(feedback, "This memory was useful", () => SubmitMemoryUsefulnessAsync(true),
            () => SelectedMemory is { State: "active", Trust: "user_approved" or "engine_verified", Layer: "procedural" or "semantic" or "corrective" });
        MemoryAction(feedback, "This memory was not useful", () => SubmitMemoryUsefulnessAsync(false),
            () => SelectedMemory is { State: "active", Trust: "user_approved" or "engine_verified", Layer: "procedural" or "semantic" or "corrective" });
        review.Children.Add(Hint("Rate only an approved method, mapping or correction. This teaches relevance preferences; it does not mark a financial answer as correct."));
        review.Children.Add(Hint("Unsuccessful-attempt candidates remain pending. Their approved diagnostic patterns can guide review but do not declare a failed method correct. Learned observation styles retain finite language and format features, without old prose or amounts."));
        var corrections = Section(page, "Correct a reusable method", "Describe the method meaning for this company. Saved guidance removes historical numbers, dates and source references and remains advisory. Inspect the saved result before using it in future audits.");
        Field(corrections, "Correction category", correctionCategory); Field(corrections, "Correction or invalidation explanation", memoryNote);
        MemoryAction(Row(corrections), "Approve correction and invalidate the old method", async () =>
        {
            if (Text(memoryNote).Length == 0) throw new InvalidOperationException("Explain the correction first.");
            await RequestAsync("memory.correct", new JsonObject { ["id"] = MemoryId(), ["category"] = Choice(correctionCategory), ["note"] = Text(memoryNote) });
            memoryNote.Text = ""; await RefreshMemoryAsync();
        }, () => SelectedMemory is { } entry && entry.Layer != "working");
        var mappings = Section(page, "Company terminology and source mappings", "Approve bounded field labels, company aliases or scope columns. Current source schemas and requirements must still confirm each mapping. Amounts, thresholds, paths and formulas are rejected.");
        Field(mappings, "Mapping kind", mappingKind); Field(mappings, "Logical field / scope field / canonical company name", memoryLogical);
        Field(mappings, "Source heading / alternative company name", memoryPhysical);
        MemoryAction(Row(mappings), "Approve company mapping", async () =>
        {
            await RequestAsync("memory.add_mapping", new JsonObject { ["company"] = MemoryCompany(), ["mapping_kind"] = Choice(mappingKind), ["logical"] = Text(memoryLogical), ["physical"] = Text(memoryPhysical) });
            await RefreshMemoryAsync();
        });
        refreshers["Audit memory"] = RefreshMemoryAsync;
    }
    private void MemoryAction(Panel parent, string label, Func<Task> handler, Func<bool>? selection = null) => Action(parent, label, async () =>
    {
        memoryBusy = true; RefreshActions();
        try { await handler(); } finally { memoryBusy = false; RefreshActions(); }
    }, () => MemoryAvailable && (selection?.Invoke() ?? true));
    private async Task SubmitMemoryUsefulnessAsync(bool useful)
    {
        await RequestAsync("memory.feedback", new JsonObject { ["id"] = MemoryId(), ["useful"] = useful });
        await RefreshMemoryAsync();
        ShowNotice("Preference saved. Financial verification is unchanged.");
    }
    private async Task RefreshMemoryAsync()
    {
        if (refreshingMemory) return;
        refreshingMemory = true;
        try
        {
            var status = await RequestAsync("memory.status"); memoryEnabled.IsChecked = status.Flag("enabled"); memoryAutoLearn.IsChecked = status.Flag("auto_learn");
            memoryStatus.Text = $"{status.NumberText("entries")} retained entries · {status.NumberText("pending")} awaiting approval · {Bytes(status, "artifact_bytes")} of retained evidence. " +
                (status.Flag("enabled") ? "Approved hints are enabled." : "Memory use is disabled; retained history remains inspectable.");
            var parameters = new JsonObject { ["offset"] = memoryOffset, ["limit"] = 50 }; if (memoryLayer.SelectedIndex > 0) parameters["layer"] = Choice(memoryLayer);
            var result = await RequestAsync("memory.list", parameters); string? selected = SelectedMemory?.Id;
            var rows = result["entries"].Entries().Select(entry => new MemoryItem(entry.Text("id"), entry.Text("title"), entry.Text("layer"), entry.Text("trust"), entry.Text("state"), entry.Text("scope"), entry.Text("company"))).ToArray();
            memoryEntries.ItemsSource = rows; memoryEntries.SelectedItem = rows.FirstOrDefault(entry => entry.Id == selected);
            memoryNextOffset = result["next_offset"] is JsonValue value && value.TryGetValue<int>(out int next) ? next : null;
            if (SelectedMemory is { } current) await ReadMemoryAsync(current.Id);
        }
        finally { refreshingMemory = false; RefreshActions(); }
    }
    private async Task ReadMemoryAsync(string id)
    {
        long revision = ++memoryRevision;
        var result = await RequestAsync("memory.get", new JsonObject { ["id"] = id });
        if (revision != memoryRevision || SelectedMemory?.Id != id) return;
        if (result["provenance"] is JsonObject provenance && provenance["artifacts"] is JsonArray artifacts && artifacts.Count > 20)
        {
            provenance["artifact_count"] = artifacts.Count; provenance["artifacts"] = new JsonArray(artifacts.Take(20).Select(item => item?.DeepClone()).ToArray());
            provenance["display_note"] = "First 20 references shown. Export memory for the complete retained artifact manifest.";
        }
        memoryDetails.Text = result.ToJsonString(JsonFields.Indented);
    }
    private async Task ImportHistoryAsync()
    {
        string company = MemoryCompany(); string master = Text(historicalTemplate), source = Text(historicalSource);
        if (master.Length > 0) master = RequireFile(historicalTemplate, "original historical master");
        if (source.Length > 0 && !Directory.Exists(source)) throw new InvalidOperationException("Choose an existing original historical SOURCE folder or leave it blank.");
        string[] reports = Text(historicalReports).Split(['\r', '\n'], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
        if (reports.Length == 0 || reports.Any(path => !File.Exists(path))) throw new InvalidOperationException("Choose existing completed historical report files.");
        var parameters = new JsonObject { ["company"] = company,
            ["report_paths"] = new JsonArray(reports.Select(path => (JsonNode?)JsonValue.Create(path)).ToArray()) };
        if (master.Length > 0) parameters["template_path"] = master;
        if (source.Length > 0) parameters["source_path"] = Path.GetFullPath(source);
        if (Text(memoryTitle).Length > 0) parameters["title"] = Text(memoryTitle);
        memoryStatus.Text = "Retaining and hashing the supplied historical reports and any original inputs…";
        await RequestAsync("memory.import_history", parameters, TimeSpan.FromMinutes(30));
        memoryOffset = 0; await RefreshMemoryAsync(); ShowNotice("Historical evidence imported with pending trust. Review its provenance before approving the example.");
    }
}
