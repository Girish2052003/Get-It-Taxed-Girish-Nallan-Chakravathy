using System.Globalization;
using System.IO;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record ConsolidationEdit(string Group, JsonObject Item, string Label);
    private sealed record ConsolidationCell(string Measure, string Branch, string Cell, string Label)
    {
        public JsonObject Reference() => new() { ["measure"] = Measure, ["branch"] = Branch, ["cell"] = Cell };
    }

    private void BuildConsolidation(Panel host)
    {
        var panel = new StackPanel();
        host.Children.Add(new Expander { Header = "Consolidate verified branches", Content = panel });
        WsLabel(panel, "Select a verified multi-branch audit. Load its available cells, then choose additive measures that use the same unit across branches. This creates a separate Excel workbook.");
        var actions = WsRow(panel);
        var form = new StackPanel(); panel.Children.Add(form);
        long revision = 0;
#if WINDOWS
        HistoryGrid.SelectionChanged += (_, _) => { if (!replacingHistoryRows) { revision++; form.Children.Clear(); } };
#else
        historyList.SelectionChanged += (_, _) => { if (!refreshingHistory) { revision++; form.Children.Clear(); } };
#endif
        WsButton(actions, "Load verified choices", async () =>
        {
            string run = ReviewedRunId;
            if (run.Length == 0) throw new UserInputException("Choose a verified audit first.");
            if (!CorrectionIdle) throw new UserInputException("Wait for active work to finish.");
            if (form.Children.Count != 0 && !await WsConfirm("Reload verified choices and discard the current consolidation draft?")) return;
            if (run != ReviewedRunId || !CorrectionIdle) return;
            long generation = ++revision;
            var client = engine;
            string scope = behaviorScope;
            bool Current() => generation == revision && ready && !closing && ReferenceEquals(client, engine)
                && run == ReviewedRunId && scope == behaviorScope;
            form.Children.Clear();
            var options = await RequestAsync("audit.consolidation.options", new() { ["run_id"] = run }, TimeSpan.FromMinutes(5));
            if (!Current()) return;
            BuildConsolidationDraft(form, run, options, Current);
        });
    }

    private static string SelectionName(JsonNode item) => item.Text("cell").Length > 0
        ? $"{item.Text("sheet")}!{item.Text("cell")}"
        : $"{item.Text("sheet")}   ·   column {item.Text("column")}   ·   task {item.Text("task_id")}";

    private static bool IncludesCell(JsonNode selection, JsonNode cell)
    {
        if (selection.Text("sheet") != cell.Text("sheet")) return false;
        string address = cell.Text("cell");
        if (selection.Text("cell").Length > 0) return selection.Text("cell") == address;
        return selection.Text("task_id") == cell.Text("task_id") &&
               selection.Text("column") == new string(address.TakeWhile(char.IsAsciiLetter).ToArray());
    }

    private static JsonObject ConsolidationRequest(string run, string digest, List<ConsolidationEdit> edits, string target)
    {
        var request = new JsonObject { ["run_id"] = run, ["options_sha256"] = digest,
            ["output_path"] = target, ["confirmed"] = true };
        foreach (var group in edits.GroupBy(e => e.Group))
            request[group.Key] = new JsonArray(group.Select(e => e.Item.DeepClone()).ToArray());
        if (!request.ContainsKey("measures") || digest.Length == 0)
            throw new UserInputException("Load verified choices and add at least one measure.");
        return request;
    }

    private void BuildConsolidationDraft(StackPanel panel, string run, JsonObject options, Func<bool> current)
    {
        string digest = options.Text("options_sha256");
        var branches = options["branches"].Entries().Select(x => x.TextValue()).ToArray();
        var choices = options["selections"].Entries().OfType<JsonObject>().ToArray();
        var cells = options["cells"].Entries().ToArray();
        if (branches.Length < 2 || choices.Length == 0 || cells.Length == 0 || digest.Length == 0)
            throw new UserInputException("This audit has no verified choices shared by multiple branches.");
        WsLabel(panel, $"Audit {run}   ·   {options.Text("company")}   ·   {options.Text("period_start")} to {options.Text("period_end")}", 16);
        WsLabel(panel, "Branches   ·   " + string.Join("   ·   ", branches));
        var selection = new ComboBox { ItemsSource = choices.Select(SelectionName).ToArray(), SelectedIndex = -1 };
        WsField(panel, "1. Choose one cell or table column to sum across branches", selection);
        var matchInfo = WsLabel(panel, "");
        selection.SelectionChanged += (_, _) =>
        {
            if (selection.SelectedIndex < 0) { matchInfo.Text = ""; return; }
            var choice = choices[selection.SelectedIndex];
            var matches = cells.Where(c => IncludesCell(choice, c)).ToArray();
            matchInfo.Text = $"{matches.Length} matching cells. " + string.Join("   ·   ",
                matches.Take(8).Select(c => $"{c.Text("branch")} {c.Text("cell")} = {c.Text("value")}"))
                + (matches.Length > 8 ? "   ·   More in the report" : "");
        };
        var measure = new TextBox(); var unit = new TextBox();
        var fields = WsRow(panel);
        WsField(fields, "Measure name", measure, 230); WsField(fields, "Unit, such as a currency code", unit, 210);
        var add = WsRow(panel);
        WsLabel(panel, "Each selected amount is counted once. Skip adjustments unless a transfer or internal pair must be accounted for.");
        var adjustments = new StackPanel();
        panel.Children.Add(new Expander { Header = "2. Optional allocations and eliminations", Content = adjustments });
        WsLabel(panel, "3. Review included measures and adjustments", 17);
        var list = new StackPanel(); panel.Children.Add(list);
        var undo = WsRow(panel);
        var consent = new CheckBox { Content = "I authorize these sums, units and adjustments across the listed branches." };
        panel.Children.Add(consent);
        var finish = WsRow(panel);
        var result = new StackPanel(); panel.Children.Add(result);
        var edits = new List<ConsolidationEdit>();
        long version = 0;
        void RequireCurrent()
        {
            if (!current() || !CorrectionIdle) throw new UserInputException("Wait for active work to finish, then reload verified choices for this audit.");
        }
        void RefreshDraft()
        {
            version++;
            list.Children.Clear(); result.Children.Clear(); consent.IsChecked = false;
            if (edits.Count == 0) WsLabel(list, "Add a measure to begin. Unadded inputs are excluded.");
            foreach (var edit in edits) WsLabel(list, edit.Label);
            adjustments.Children.Clear();
            var eligible = new List<ConsolidationCell>();
            var consumed = new HashSet<(string, string, string)>();
            void Claim(JsonNode? cell) => consumed.Add((cell.Text("measure"), cell.Text("branch"), cell.Text("cell")));
            foreach (var edit in edits)
            {
                if (edit.Group == "allocations") Claim(edit.Item);
                if (edit.Group == "eliminations") { Claim(edit.Item["left"]); Claim(edit.Item["right"]); }
            }
            foreach (var entry in edits.Where(e => e.Group == "measures"))
            {
                string name = entry.Item.Text("id");
                foreach (var cell in cells.Where(c => IncludesCell(entry.Item, c)))
                {
                    string branch = cell.Text("branch"), address = cell.Text("cell");
                    if (consumed.Contains((name, branch, address))) continue;
                    eligible.Add(new(name, branch, address,
                        $"{name}   ·   {branch}   ·   {cell.Text("sheet")}!{address}   ·   {cell.Text("value")} {entry.Item.Text("unit")}"));
                }
            }
            if (eligible.Count == 0) WsLabel(adjustments, edits.Count == 0 ? "Add a measure first." : "All selected cells have an adjustment.");
            else BuildConsolidationRules(adjustments, branches, eligible, edit =>
            {
                RequireCurrent(); edits.Add(edit); RefreshDraft();
            });
        }
        WsButton(add, "Add measure", () =>
        {
            RequireCurrent();
            if (selection.SelectedIndex < 0 || WsText(measure).Length == 0 || WsText(unit).Length == 0)
                throw new UserInputException("Choose an output, give it a name and confirm its unit.");
            var choice = choices[selection.SelectedIndex];
            if (edits.Any(e => e.Group == "measures" && (StringComparer.OrdinalIgnoreCase.Equals(e.Item.Text("id"), WsText(measure))
                || SelectionName(e.Item) == SelectionName(choice))))
                throw new UserInputException("Choose an unused name and an output that has not already been added.");
            var item = new JsonObject { ["id"] = WsText(measure), ["unit"] = WsText(unit), ["sheet"] = choice.Text("sheet") };
            if (choice.Text("cell").Length > 0) item["cell"] = choice.Text("cell");
            else { item["column"] = choice.Text("column"); item["task_id"] = choice.Text("task_id"); }
            edits.Add(new("measures", item, $"Sum {WsText(measure)} in {WsText(unit)}   ·   {SelectionName(choice)}"));
            selection.SelectedIndex = -1; measure.Text = ""; unit.Text = "";
            RefreshDraft(); return Task.CompletedTask;
        });
        WsButton(undo, "Undo last addition", () =>
        {
            RequireCurrent();
            if (edits.Count > 0) edits.RemoveAt(edits.Count - 1);
            RefreshDraft(); return Task.CompletedTask;
        });
        WsButton(finish, "Save consolidation", async () =>
        {
            RequireCurrent();
            if (edits.Count == 0 || consent.IsChecked is not true)
                throw new UserInputException("Add a measure, review the list and authorize the selected sums first.");
            long reviewed = version;
            var target = await WsPath("Consolidated-branches.xlsx", "xlsx");
            if (target is null) return;
            if (File.Exists(target) || !Path.GetExtension(target).Equals(".xlsx", StringComparison.OrdinalIgnoreCase))
                throw new UserInputException("Choose a new Excel workbook ending in .xlsx.");
            RequireCurrent();
            if (reviewed != version || consent.IsChecked is not true)
                throw new UserInputException("The selected measures changed. Review them again.");
            var request = ConsolidationRequest(run, digest, edits, target);
            SetWorkspaceBusy(true); panel.IsEnabled = false; result.Children.Clear();
            try
            {
                var response = await RequestAsync("audit.consolidate", request, TimeSpan.FromMinutes(10));
                if (!response.Flag("verified")) throw new UserInputException("The consolidated results could not be verified.");
                if (!current()) { ShowNotice("Saved the reviewed consolidation.   " + response.Text("export_path")); return; }
                WsLabel(result, response.Text("summary"), 17);
                foreach (var row in response["totals"].Entries())
                    WsLabel(result, $"{row.Text("measure")}   ·   Gross {row.Text("gross")}   ·   Eliminated {row.Text("eliminated")}   ·   Consolidated {row.Text("consolidated")} {row.Text("unit")}");
                WsField(result, "Verified workbook", WsReadout(response.Text("export_path")));
                WsField(result, "SHA-256", WsReadout(response.Text("sha256")));
                result.BringIntoView();
            }
            finally { panel.IsEnabled = true; consent.IsChecked = false; SetWorkspaceBusy(false); }
        }, true);
        RefreshDraft();
    }

    private static ConsolidationCell ChosenCell(ComboBox selector, List<ConsolidationCell> options)
    {
        if (selector.SelectedIndex < 0) throw new UserInputException("Choose the exact branch cell for each part of the rule.");
        return options[selector.SelectedIndex];
    }

    private void BuildConsolidationRules(Panel host, string[] branches, List<ConsolidationCell> eligible, Action<ConsolidationEdit> add)
    {
        WsLabel(host, "An adjustment consumes the whole selected cell. Each cell can be adjusted only once. Add a reason so the workbook records why the rule was used.");
        ComboBox Pick(string label)
        {
            var control = new ComboBox { ItemsSource = eligible.Select(c => c.Label).ToArray(), SelectedIndex = -1 };
            WsField(host, label, control); return control;
        }
        var from = Pick("Allocate a shared amount from this cell");
        WsLabel(host, "Enter decimal shares totaling 1, for example 0.4 and 0.6. Leave unallocated destinations blank.");
        var row = WsRow(host);
        var weights = branches.Select(branch =>
        {
            var box = new TextBox(); WsField(row, branch, box, 158); return (branch, box);
        }).ToArray();
        var reason = new TextBox();
        WsField(host, "Reason for allocation", reason);
        WsButton(WsRow(host), "Add allocation", () =>
        {
            var cell = ChosenCell(from, eligible);
            var shares = new JsonObject();
            decimal total = 0;
            foreach (var (branch, box) in weights)
            {
                if (WsText(box).Length == 0) continue;
                if (!decimal.TryParse(WsText(box), NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var share)
                    || share <= 0 || share > 1)
                    throw new UserInputException("Use positive decimal shares up to 1, with a decimal point.");
                shares[branch] = WsText(box); total += share;
            }
            if (total != 1 || WsText(reason).Length == 0) throw new UserInputException("Enter shares totaling 1 and an allocation reason.");
            var item = cell.Reference(); item["weights"] = shares; item["reason"] = WsText(reason);
            add(new("allocations", item, $"Allocate {cell.Label}   →   {string.Join(", ", shares.Select(s => s.Key + " × " + s.Value))}   ·   {WsText(reason)}"));
            return Task.CompletedTask;
        });
        WsLabel(host, "An internal pair must use the same unit, different branches and equal nonzero absolute amounts.");
        var left = Pick("Eliminate the first side of an internal pair");
        var right = Pick("Matching cell in another branch");
        var explanation = new TextBox(); WsField(host, "Reason for elimination", explanation);
        WsButton(WsRow(host), "Add elimination", () =>
        {
            var a = ChosenCell(left, eligible); var b = ChosenCell(right, eligible);
            if (a.Branch == b.Branch || WsText(explanation).Length == 0)
                throw new UserInputException("Choose two different branches and provide an elimination reason.");
            var item = new JsonObject { ["left"] = a.Reference(), ["right"] = b.Reference(), ["reason"] = WsText(explanation) };
            add(new("eliminations", item, $"Eliminate {a.Label}   ↔   {b.Label}   ·   {WsText(explanation)}"));
            return Task.CompletedTask;
        });
    }
}
