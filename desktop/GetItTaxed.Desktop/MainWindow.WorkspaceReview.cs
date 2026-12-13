using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private void BuildResultExport(Panel parent)
    {
        var row = WsRow(parent);
        var format = new ComboBox { ItemsSource = new[] { "pdf", "docx", "csv", "json" }, SelectedIndex = 0 };
        WsField(row, "Verified result register", format, 210);
        WsButton(row, "Export selected report", async () =>
        {
            string run = CorrectionRunId, report = CorrectionReportPath;
            if (run.Length == 0 || report.Length == 0) throw new UserInputException("Choose a verified audit and one of its workbooks first.");
            string extension = format.SelectedItem?.ToString() ?? "pdf";
            var target = await WsPath("Verified-results." + extension, extension);
            if (target is null) return;
            if (File.Exists(target) || !Path.GetExtension(target).Equals("." + extension, StringComparison.OrdinalIgnoreCase))
                throw new UserInputException("Choose a new file with the selected extension.");
            if (!await WsConfirm($"Export the verified result register from {Path.GetFileName(report)}? It includes business values, company, branch and cell references. The original workbook layout is omitted.")) return;
            if (!CorrectionIdle || run != CorrectionRunId || report != CorrectionReportPath)
                throw new UserInputException("The selected report or workspace state changed. Review your selection again.");
            var response = await RequestAsync("audit.export", new JsonObject
            {
                ["run_id"] = run, ["report_path"] = report, ["output_path"] = target, ["confirmed"] = true
            }, TimeSpan.FromMinutes(10));
            if (!response.Flag("verified")) throw new UserInputException("Register verification did not pass. Review the report before continuing.");
            ShowNotice(response.Text("summary") + "   " + response.Text("export_path"));
        });
        WsButton(row, "Explore cell evidence", async () =>
        {
            string id = CorrectionRunId;
            if (id.Length == 0) throw new UserInputException("Choose an audit first.");
            await NavigateBehaviorPageAsync("Workspace");
            ClearWorkspaceResults();
            wsAuditId = id;
            wsPrompt.Text = "Show audit evidence";
            wsStatus.Text = $"Audit {id} selected. Send this question or add a worksheet and cell address.";
            wsPrompt.Focus(); wsPrompt.BringIntoView();
        });
    }

    private readonly TextBox wsLanguage = new() { Text = "eng" }, wsConfidenceLimit = new() { Text = "90" };
    private void BuildRecognition(Panel parent)
    {
        var controls = new StackPanel();
        parent.Children.Add(new Expander { Header = "Review scanned documents and images", Content = controls });
        WsLabel(controls, "Choose a local image or PDF above. Compare each recognized word with the original before exporting. OCR is a transcription aid. It cannot verify a financial value.");
        var row = WsRow(controls);
        WsField(row, "Language code", wsLanguage, 150);
        WsField(row, "Confidence cutoff (%)", wsConfidenceLimit, 185);
        WsButton(row, "Inspect document", InspectRecognitionAsync);
        wsLanguage.TextChanged += (_, _) => InvalidateRecognition();
        wsConfidenceLimit.TextChanged += (_, _) => InvalidateRecognition();
    }
    private void InvalidateRecognition()
    {
        if (wsLast.Text("status") != "review_required") return;
        ClearWorkspaceResults();
        wsStatus.Text = "Recognition inputs changed. Inspect the document again.";
    }
    private async Task InspectRecognitionAsync()
    {
        if (workspaceBusy || !ready || closing) return;
        var source = WsText(wsSource);
        if (source.Length == 0 || !File.Exists(source)) throw new UserInputException("Choose an existing scan or PDF first.");
        var input = new JsonObject { ["source"] = source, ["language"] = WsText(wsLanguage),
                                     ["min_confidence"] = WsPositive(wsConfidenceLimit, "Confidence cutoff") };
        var client = engine;
        SetWorkspaceBusy(true);
        ClearWorkspaceResults();
        wsStatus.Text = "Reading this document for review…";
        try
        {
            var review = await RequestAsync("workspace.ocr.inspect", input, TimeSpan.FromMinutes(10));
            if (closing || !ReferenceEquals(client, engine)) return;
            wsStatus.Text = review.Text("summary");
            wsLast = review;
            if (review.Text("status") != "review_required" || review.Text("review_sha256").Length == 0) return;
            var words = review["words"].Entries().OfType<JsonObject>().ToArray();
            if (words.Length == 0) throw new UserInputException("No words found. Check the image quality and selected language.");
            var panel = WsCard(wsResults);
            WsLabel(panel, "Review recognized words", 20);
            WsLabel(panel, source + "   ·   " + review.Text("source_sha256"));
            WsLabel(panel, "Compare all words with the source in a trusted viewer. Correct the text in each field. Confirm each block after review.");
            var header = WsLabel(panel, "", 17);
            var fields = new StackPanel(); panel.Children.Add(fields);
            var nav = WsRow(panel);
            const int perBlock = 20;
            int index = 0, count = (words.Length - 1) / perBlock + 1;
            var reviewed = new HashSet<int>();
            var corrections = new Dictionary<string, string>();
            var inputs = new List<(JsonObject Word, TextBox Input)>();
            Button previous = null!, next = null!, save = null!;
            void Capture()
            {
                foreach (var (word, field) in inputs)
                {
                    string value = WsText(field);
                    if (value.Length == 0) throw new UserInputException("Check the blank correction. Each word needs a value.");
                    if (value == word.Text("text")) corrections.Remove(word.Text("id"));
                    else corrections[word.Text("id")] = value;
                }
            }
            void Update()
            {
                header.Text = $"Block {index + 1} of {count}   ·   {reviewed.Count} reviewed   ·   {corrections.Count} corrections";
                WsVisible(previous, index > 0);
                WsVisible(next, index + 1 < count);
                WsVisible(save, reviewed.Count == count);
            }
            void Display(int target)
            {
                Capture();
                index = target;
                inputs.Clear(); fields.Children.Clear();
                var row = WsRow(fields);
                foreach (var word in words.Skip(index * perBlock).Take(perBlock))
                {
                    var value = corrections.GetValueOrDefault(word.Text("id"), word.Text("text"));
                    var box = new TextBox { Text = value };
                    string tag = word.Flag("amount") ? "  Amount" : word.Flag("uncertain") ? "  Check" : "";
                    var group = new StackPanel { Width = 205 };
                    string label = $"Page {word["page"]} · Line {word["line"]} · {word["confidence"]}%{tag}";
                    WsField(group, label, box);
                    WsLabel(group, $"Read {word.Text("text")}  ·  x {word["left"]}  y {word["top"]}");
                    row.Children.Add(group); inputs.Add((word, box));
                    box.TextChanged += (_, _) => { if (WsText(box) != value) { reviewed.Remove(target); Update(); } };
                }
                Update(); ApplyWorkspaceAppearance(); header.BringIntoView();
            }
            previous = WsButton(nav, "Previous block", () => { Display(index - 1); return Task.CompletedTask; });
            next = WsButton(nav, "Next block", () => { Display(index + 1); return Task.CompletedTask; });
            WsButton(nav, "Mark block reviewed", () =>
            {
                Capture(); reviewed.Add(index);
                if (index + 1 < count) Display(index + 1); else Update();
                return Task.CompletedTask;
            });
            save = WsButton(nav, "Confirm and save transcription", async () =>
            {
                if (reviewed.Count != count || !ReferenceEquals(wsLast, review)) throw new UserInputException("Review every block before saving.");
                Capture();
                var target = await WsPath("Reviewed-transcription.jsonl", "jsonl");
                if (target is null || !await WsConfirm($"I checked all {words.Length} words against the source and approve {corrections.Count} corrections for export.")) return;
                if (File.Exists(target) || !ReferenceEquals(wsLast, review) || reviewed.Count != count)
                    throw new UserInputException("Choose a new target and make sure all blocks are still reviewed.");
                var request = (JsonObject)input.DeepClone();
                request["confirmed"] = true; request["export_path"] = target;
                request["review_sha256"] = review.Text("review_sha256");
                request["corrections"] = System.Text.Json.JsonSerializer.SerializeToNode(corrections);
                SetWorkspaceBusy(true);
                try
                {
                    var result = await RequestAsync("workspace.ocr.confirm", request, TimeSpan.FromMinutes(10));
                    if (result.Text("status") != "confirmed") throw new UserInputException("The transcription could not be confirmed.");
                    ClearWorkspaceResults();
                    wsStatus.Text = result.Text("summary") + "   " + result.Text("export_path");
                }
                finally { SetWorkspaceBusy(false); }
            }, true);
            Display(0);
        }
        finally { SetWorkspaceBusy(false); }
    }
}
