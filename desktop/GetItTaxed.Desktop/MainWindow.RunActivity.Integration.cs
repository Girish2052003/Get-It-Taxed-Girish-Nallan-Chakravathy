using System.Text.Json.Nodes;
using System.Windows;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private async Task<JsonObject> ExerciseRunCardAsync(JsonObject original)
    {
        string template = TemplatePath.Text;
        try
        {
            CurrentNetworkMode = "online";
            await SaveLimitChoiceAsync("planning_page_bytes", 65536, "Largest");
            var read = (await RequestAsync("settings.get"))["settings"];
            BindingRequire(read.Number("planning_page_bytes") == 65536 && PlanningPageBytes.Text == "65536" &&
                read.Text("network_mode") == "offline" && CurrentNetworkMode == "online" && !read.Flag("allow_remote_ai"),
                "Choosing a limit lost a draft, committed unrelated consent or did not persist.");
            FirstRowHeadings.IsChecked = true;
            TemplatePath.Text = "draft.xlsx";
            BindingRequire(FirstRowHeadings.IsChecked == false,
                "A heading confirmation carried over to a different template.");
            await RefreshCurrentCardAsync();
            BindingRequire(activeRun.Text("status") == "verified" && TemplatePath.Text == "draft.xlsx" &&
                CurrentNetworkMode == "online" && ActiveRunCount.Text.Length > 0 && RunTiming.Text.Contains("Finished"),
                "Refreshing only the card discarded input or lost the finished result.");
            // Exercise the same presentation path with a private synthetic receipt.
            activeRun = JsonNode.Parse("""
                {"run_id":"sample-card","status":"planning","execution_mode":"agentic","elapsed":13,"typical_seconds":180,
                 "progress":{"total":8,"completed":2,"message":"Checking instructions"},
                 "usage":{"requests":1,"input_tokens":43,"output_tokens":12,"reasoning_tokens":8,
                 "events":[{"sequence":1,"outcome":"complete","role":"planner","summary":{"tasks":4}}]}}
                """)!.AsObject();
            RenderActiveRun();
            BindingRequire(RunUsage.Text.Contains("In 43") && RunUsage.Text.Contains("Out 12") &&
                RunUsage.Text.Contains("Reasoning 8") && RunUsage.Text.Contains("tasks 4") &&
                RunTiming.Text.Contains("Estimated finish") && RunNext.Text.Contains("Next") &&
                RunActivity.Text.Contains("Checking instructions"), "The live card lost usage, timing or the proposal.");
            activeRun.Remove("progress");
            activeRun["status"] = "waiting";
            activeRun["guided_output"] = true;
            activeRun["template_path"] = @"C:\Example\Template.xlsx";
            activeRun["source_path"] = @"C:\Example\Inputs";
            activeRun["extra_source_paths"] = new JsonArray(@"C:\Example\More");
            activeRun["output_dir"] = @"C:\Example\Results\paused";
            activeRun["message"] = "Reached capacity";
            RenderActiveRun();
            BindingRequire(RunHelp.Visibility == Visibility.Visible && ReviewRun.Visibility == Visibility.Visible &&
                ActiveRunMessage.Text.Contains("progress is saved"), "A pause left no direct next step.");
            var local = LocalCopyRequest(activeRun);
            BindingRequire(LocalCopyButton.Visibility == Visibility.Visible && local.Text("execution_mode") == "deterministic"
                && local.Text("output_dir") == @"C:\Example\Results" && local["extra_source_paths"]?.AsArray().Count == 1
                && !local.ContainsKey("plan_path") && activeRun.Text("execution_mode") == "agentic",
                "An independent local audit needs the original folders and must leave the paused AI run intact.");
            return new JsonObject { ["limit_persisted_in_isolation"] = true, ["heading_choice_reset"] = true, ["refresh_preserves_drafts"] = true,
                ["sample_proposal_usage_and_eta"] = true, ["sample_capacity_guidance"] = true, ["separate_local_copy"] = true };
        }
        finally
        {
            TemplatePath.Text = template;
            await RefreshCurrentCardAsync();
            await SaveIndependentSettingsAsync(original.DeepClone().AsObject());
            LoadSettings(original);
        }
    }
}
