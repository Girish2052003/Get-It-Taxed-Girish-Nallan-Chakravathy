using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private bool correctionBusy, correctionReading;
    private long correctionRevision;
    private string correctionLoadedRun = "";
    private CorrectionEntry[] correctionEntries = [];
    private sealed record ReportCorrectionCategory(string Id, string Label) { public override string ToString() => Label; }
    private static readonly ReportCorrectionCategory[] ReportCorrectionCategories =
    [
        new("mapping", "A field matched to the wrong source"),
        new("calculation", "A calculation looks wrong"),
        new("population", "Some records were missed or included incorrectly"),
        new("interpretation", "An audit instruction was misunderstood"),
        new("other", "Something else")
    ];
    private sealed record CorrectionEntry(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => $"{JsonFields.Label(Value.Text("status"))} · {JsonFields.Label(Value.Text("category"))} · "
            + Value.Text("reason").Replace('\r', ' ').Replace('\n', ' ')[..Math.Min(Value.Text("reason").Length, 100)];
    }
    private CorrectionEntry? SelectedCorrection => correctionLoadedRun == CorrectionRunId
        ? correctionReviews.SelectedItem as CorrectionEntry : null;

    private async Task RefreshCorrectionsAsync()
    {
        string run = CorrectionRunId;
        long revision = ++correctionRevision;
        var connected = engine;
        if (!ready || closing || run.Length == 0)
        {
            correctionReviews.ItemsSource = Array.Empty<CorrectionEntry>(); correctionDetails.Text = "";
            correctionLoadedRun = ""; return;
        }
        correctionReading = true; RefreshCorrectionAvailability();
        try
        {
            string selected = SelectedCorrection?.Id ?? "";
            var result = await RequestAsync("corrections.list", new JsonObject { ["run_id"] = run });
            if (closing || !ReferenceEquals(connected, engine) || revision != correctionRevision || run != CorrectionRunId) return;
            correctionEntries = result["reviews"].Entries().OfType<JsonObject>()
                .Select(value => new CorrectionEntry((JsonObject)value.DeepClone())).ToArray();
            correctionLoadedRun = run;
            correctionReviews.ItemsSource = correctionEntries;
            correctionReviews.SelectedItem = correctionEntries.FirstOrDefault(row => row.Id == selected) ?? correctionEntries.FirstOrDefault();
            correctionState.Text = correctionEntries.Length == 0
                ? "No correction reviews are saved for this audit. Explain the issue below if a result needs investigation."
                : $"{correctionEntries.Length} correction review(s). A proposed change stays pending until a fresh audit verifies its evidence and you approve it.";
            ShowCorrectionDetails();
        }
        finally { correctionReading = false; RefreshCorrectionAvailability(); }
    }

    private void ShowCorrectionDetails()
    {
        correctionDetails.Text = SelectedCorrection is { } row ? row.Value.ToJsonString(JsonFields.Indented) : "";
        correctionConfirmed.IsChecked = false;
        RefreshCorrectionAvailability();
    }

    private async Task RunCorrectionActionAsync(Func<Task> action)
    {
        if (correctionBusy || !CorrectionIdle) throw new InvalidOperationException("Finish the active audit or other change before reviewing a correction.");
        correctionBusy = true; RefreshCorrectionAvailability();
        try { await action(); }
        finally { correctionBusy = false; RefreshCorrectionAvailability(); }
    }

    private async Task SubmitCorrectionAsync()
    {
        string run = CorrectionRunId, report = CorrectionReportPath;
        string scope = behaviorScope; var connected = engine;
        if (run.Length == 0 || report.Length == 0) throw new InvalidOperationException("Choose an audit and one of its generated reports first.");
        string explanation = (correctionReason.Text ?? "").Trim();
        if (explanation.Length == 0) throw new InvalidOperationException("Explain the suspected mapping, source selection or calculation issue so it can be investigated.");
        var parameters = new JsonObject
        {
            ["run_id"] = run, ["report_path"] = report,
            ["category"] = (reviewCorrectionCategory.SelectedItem as ReportCorrectionCategory)?.Id ?? "other", ["reason"] = explanation
        };
        string edited = (correctionEditedPath.Text ?? "").Trim();
        if (edited.Length > 0)
        {
            if (!System.IO.File.Exists(edited)) throw new InvalidOperationException("Choose an existing edited workbook, or leave this optional field blank.");
            parameters["edited_path"] = System.IO.Path.GetFullPath(edited);
        }
        var response = await RequestAsync("corrections.submit", parameters, TimeSpan.FromMinutes(2));
        if (run != CorrectionRunId || scope != behaviorScope || closing || !ReferenceEquals(connected, engine)) return;
        correctionReason.Text = ""; correctionEditedPath.Text = "";
        await RefreshCorrectionsAsync();
        string id = response["review"].Text("id");
        correctionReviews.SelectedItem = correctionEntries.FirstOrDefault(row => row.Id == id) ?? correctionReviews.SelectedItem;
        ShowCorrectionDetails();
        correctionState.Text = response.Text("summary", "The correction was saved for review. Its edited values are proposals, not learned financial answers.");
    }

    private async Task InvestigateCorrectionAsync()
    {
        var row = SelectedCorrection ?? throw new InvalidOperationException("Choose a correction review first.");
        string origin = CorrectionRunId, scope = behaviorScope; var connected = engine;
        var result = await RequestAsync("corrections.investigate", new JsonObject { ["id"] = row.Id }, TimeSpan.FromMinutes(2));
        if (origin != CorrectionRunId || scope != behaviorScope || closing || !ReferenceEquals(connected, engine)) return;
        string run = result.Text("run_id");
        if (run.Length == 0) throw new InvalidOperationException("The investigation did not return a new audit identifier.");
        correctionState.Text = result.Text("summary", "A fresh audit is investigating this correction using current evidence.");
        await ShowCorrectionInvestigationAsync(run);
    }

    private async Task ApproveCorrectionAsync()
    {
        var row = SelectedCorrection ?? throw new InvalidOperationException("Choose the original correction review first.");
        if (correctionConfirmed.IsChecked is not true)
            throw new InvalidOperationException("Confirm that you reviewed the follow-up audit and the proposed method before approving learning.");
        string run = CorrectionRunId, report = CorrectionReportPath;
        string scope = behaviorScope; var connected = engine;
        if (run.Length == 0 || report.Length == 0) throw new InvalidOperationException("Select the verified follow-up audit and its matching report in History.");
        var result = await RequestAsync("corrections.approve", new JsonObject
        { ["id"] = row.Id, ["verified_run_id"] = run, ["report_path"] = report, ["confirmed"] = true }, TimeSpan.FromMinutes(2));
        if (run != CorrectionRunId || scope != behaviorScope || closing || !ReferenceEquals(connected, engine)) return;
        await RefreshCorrectionsAsync();
        correctionState.Text = result.Text("summary", "The checked correction method is available for future learning.");
    }

    private async Task RejectCorrectionAsync()
    {
        var row = SelectedCorrection ?? throw new InvalidOperationException("Choose a correction review first.");
        string run = CorrectionRunId, scope = behaviorScope; var connected = engine;
        var result = await RequestAsync("corrections.reject", new JsonObject { ["id"] = row.Id });
        if (run != CorrectionRunId || scope != behaviorScope || closing || !ReferenceEquals(connected, engine)) return;
        await RefreshCorrectionsAsync(); correctionState.Text = result.Text("summary", "The correction proposal was rejected.");
    }
}
