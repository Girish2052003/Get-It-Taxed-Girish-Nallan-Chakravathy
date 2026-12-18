using System.Text.Json.Nodes;
using System.Windows;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static void ExerciseAuditIdlePolicy()
    {
        // Check the installed decision path without resetting the test host's
        // idle clock. The fake native call records the exact requested flags.
        var source = new AuditIdlePolicy.PowerStatus { ACLineStatus = 1, BatteryFlag = 128 };
        var calls = new List<uint>();
        long now = 0;
        var run = new JsonObject { ["run_id"] = "live", ["invocation_active"] = true, ["status"] = "indexing" };
        var policy = new AuditIdlePolicy(() => source, flags => { calls.Add(flags); return 1; });
        BindingRequire(policy.Observe("live", run, 0, 0) && !policy.Observe("live", run, 1, 1) &&
            !policy.Observe("live", run, 0, 15_000) && !policy.Observe("other", run, 15_000, 15_000),
            "Only a current, fresh audit status may refresh the system idle timer.");
        now = 15_000;
        bool Check() => policy.Observe("live", run, now, now);
        foreach (var state in new[] { "planning", "running", "reporting" })
        {
            run["status"] = state;
            BindingRequire(Check(), "An active audit lost its idle timer refresh.");
            now += 15_000;
        }
        foreach (var state in new[] { "waiting", "cancelled", "failed", "interrupted", "partial", "verified", "unknown" })
        {
            run["status"] = state;
            BindingRequire(!Check(), "A paused or finished audit requested a power change.");
        }
        run["status"] = "running";
        run["invocation_active"] = false;
        BindingRequire(!Check(), "Run history kept the system awake.");
        run["invocation_active"] = true;
        foreach (var key in new[] { "configuration_update_pending", "demonstration", "model_acceptance", "pause" })
        {
            run[key] = true;
            BindingRequire(!Check(), "A sample or suspended audit requested a power change.");
            run.Remove(key);
        }
        foreach (var (line, battery, saver) in new[] { (0, 1, 0), (255, 1, 0), (1, 2, 0),
                                                      (1, 4, 0), (1, 255, 0), (1, 1, 1) })
        {
            source.ACLineStatus = (byte)line;
            source.BatteryFlag = (byte)battery;
            source.SystemStatusFlag = (byte)saver;
            BindingRequire(!Check(), "The audit ignored the power source or battery policy.");
            now += 15_000;
        }
        BindingRequire(!new AuditIdlePolicy(() => null, _ => 1).Observe("live", run, now, now) &&
            !new AuditIdlePolicy(() => throw new EntryPointNotFoundException(), _ => 1).Observe("live", run, now, now) &&
            calls.Count == 4 && calls.All(flags => flags == 1),
            "An unavailable power API or a persistent or display power flag was accepted.");
    }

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
            var agentic = new JsonObject { ["execution_mode"] = "agentic" };
            var imported = new JsonObject { ["execution_mode"] = "agentic", ["plan_path"] = "saved.json" };
            var hybrid = new JsonObject { ["execution_mode"] = "hybrid" };
            var disabled = new JsonObject { ["execution_mode"] = "agentic" };
            foreach (var request in new[] { agentic, imported, hybrid }) AddLocalOptions(request, true, true);
            AddLocalOptions(disabled, false, true);
            BindingRequire(agentic.Flag("local_preview") && agentic.Flag("preview_first_row_headings") &&
                !agentic.ContainsKey("first_row_headings") && imported.Count == 2 && disabled.Count == 1 &&
                hybrid.Flag("first_row_headings") && !hybrid.ContainsKey("local_preview"),
                "The local preview changed an imported, disabled or hybrid request.");
            activeRun["status"] = "planning";
            activeRun["progress"] = JsonNode.Parse("""
                {"page":2,"pages":6,"timeout_seconds":120,"interrupted":"timeout","message":"Retrying this check"}
                """);
            activeRun["usage"] = JsonNode.Parse("""
                {"requests":16,"request_limit":20,"reserved":990,"token_limit":1000}
                """);
            RenderActiveRun();
            BindingRequire(CanStopForLocalCopy(activeRun) && RunNext.Text.Contains("timed out") &&
                ActiveRunCount.Text.Contains("page 2 of 6") && ActiveRunCount.Text.Contains("120") &&
                RunAllowance.Text.Contains("16 of 20") && ActiveRunProgress.Value < ActiveRunProgress.Maximum,
                "Planning needs a visible timeout, budget, page position and local alternative.");
            activeRun["local_preview_status"] = "running";
            BindingRequire(!CanStopForLocalCopy(activeRun), "A local preview was offered a duplicate run.");
            activeRun["local_preview_status"] = "partial";
            activeRun["local_preview_cells"] = 24;
            activeRun["local_preview_dir"] = @"C:\Example\Results\local\Results";
            activeRun["local_preview_workbook"] = @"C:\Example\Results\local\Results\Checked.xlsx";
            RenderActiveRun();
            BindingRequire(PreviewResult.Visibility == Visibility.Visible && PreviewInfo.Text.Contains("24") &&
                LocalCopyButton.Visibility == Visibility.Collapsed && ActiveResult.Visibility == Visibility.Collapsed,
                "Checked local values should remain accessible during AI work.");
            var unsafePath = activeRun.DeepClone().AsObject();
            unsafePath["local_preview_workbook"] = @"C:\Example\Results\local\Results\..\Other.xlsx";
            BindingRequire(!HasLocalWorkbook(unsafePath), "A preview outside the approved folder was offered.");
            unsafePath["local_preview_workbook"] = @"C:\Outside\local\Results\Other.xlsx";
            unsafePath["local_preview_dir"] = @"C:\Outside\local\Results";
            BindingRequire(!HasLocalWorkbook(unsafePath), "A preview outside the selected output root was offered.");
            activeRun["guided_root"] = @"C:\Example\Results\paused";
            activeRun["output_dir"] = @"C:\Example\Results\paused\Details";
            activeRun["status"] = "waiting";
            activeRun["pause"] = JsonNode.Parse("""
                {"category":"model_budget_exhausted","max_calls":20,"used_calls":16,
                 "max_reserved_tokens":1000,"reserved_tokens":990,"requested_reserved_tokens":32}
                """);
            RenderActiveRun();
            BindingRequire(PreviewResult.Visibility == Visibility.Visible && !RunUsage.Text.Contains("tasks 4") &&
                RunLimitsButton.Visibility == Visibility.Visible && RunNext.Text.Contains("Token limit") &&
                ActiveRunMessage.Text.Contains("32") && ActiveRunMessage.Text.Contains("10 remain"),
                "A budget pause lost its reason, the local copy or its next step.");
            activeRun["status"] = "partial";
            activeRun["result_dir"] = @"C:\Example\Results\paused\Results";
            activeRun["result_workbook"] = @"C:\Example\Results\paused\Results\Review.xlsx";
            activeRun["result_kind"] = "review";
            activeRun["filled_cells"] = 0;
            activeRun["summary"] = JsonNode.Parse("""{"verified_cells":0,"required_cells":3}""");
            RenderActiveRun();
            BindingRequire(ActiveResult.Visibility == Visibility.Visible && Equals(ActiveResult.Content, "Open review list") &&
                ActiveRunProgress.Value == 0 && RunNext.Text.Contains("No verified values") &&
                RunLimitsButton.Visibility == Visibility.Collapsed, "An empty review was presented as a completed template.");
            string source = activeRun.Text("source_path"), output = @"C:\Example\Results";
            var selection = AssistantSelection(activeRun.Text("template_path"), source, output, "", "");
            var grant = AssistantGrant(selection, true, false);
            BindingRequire(grant.Count == 6 && grant.Flag("confirmed") && grant.Flag("first_row_headings") &&
                !grant.Flag("share_results") && grant.Text("source_path") == source && selection.Count == 3 &&
                IsAssistantPackage(System.IO.Path.Combine(EngineClient.DataDirectory, "assistant", "Plugins", "Example.zip")) &&
                !IsAssistantPackage(@"C:\Outside\Example.zip"),
                "The local assistant must be limited to the approved files and the private plugin folder.");
            var appGrant = AssistantGrant(null, true, false, fullControl: true);
            var privateGrant = AssistantGrant(selection, true, true, fullControl: true);
            bool missingDenied = false;
            try { AssistantGrant(null, false, false); } catch (UserInputException) { missingDenied = true; }
            BindingRequire(missingDenied && !grant.ContainsKey("full_control") &&
                appGrant.Flag("full_control") && !appGrant.Flag("share_results") && !appGrant.Flag("first_row_headings") &&
                appGrant.Text("template_path").Length == 0 && appGrant.Text("source_path").Length == 0 &&
                appGrant.Text("output_dir").Length == 0 && privateGrant.Flag("full_control") &&
                privateGrant.Flag("share_results") && privateGrant.Text("source_path") == source,
                "The full-control and private data choices must be independent of the legacy audit grant.");
            foreach (var (plan, extra) in new[] { ("existing.json", ""), ("", @"C:\Example\Extra") })
            {
                bool refused = false;
                try { AssistantSelection(activeRun.Text("template_path"), source, output, plan, extra); }
                catch (UserInputException) { refused = true; }
                BindingRequire(refused, "Assistant setup silently dropped a chosen input.");
            }
            string prior = @"C:\Example\Previous.xlsm";
            var lookup = ClarificationChoices(activeRun.Text("template_path"), prior);
            BindingRequire(lookup.Text("reference_path") == prior && lookup.Text("action") == "choices" &&
                lookup.Count == 3 && !ClarificationChoices(activeRun.Text("template_path"), "").ContainsKey("reference_path"),
                "A previous workbook must be optional and only used for suggestions.");
            foreach (string invalid in new[] { "relative.xlsx", @"C:\Example\Previous.pdf" })
            {
                bool refused = false;
                try { ClarificationChoices(activeRun.Text("template_path"), invalid); }
                catch (UserInputException) { refused = true; }
                BindingRequire(refused, "A relative path or incompatible workbook was used for a formula suggestion.");
            }
            await ExerciseAssistantPairingAsync();
            ExerciseAuditIdlePolicy();
            return new JsonObject { ["audit_idle_policy"] = true,
                ["limit_persisted_in_isolation"] = true, ["heading_choice_reset"] = true, ["refresh_preserves_drafts"] = true,
                ["sample_proposal_usage_and_eta"] = true, ["sample_capacity_guidance"] = true, ["separate_local_copy"] = true,
                ["local_preview_while_planning"] = true, ["budget_pause_advice"] = true, ["review_only_delivery"] = true,
                ["assistant_selection_boundaries"] = true, ["assistant_independent_app_grant"] = true,
                ["assistant_pairing_actions"] = true, ["assistant_install_url_validation"] = true,
                ["assistant_live_evidence"] = true, ["assistant_access_editor"] = true,
                ["embedded_webview_probe"] = ChatAccountHost.BrowserProbeRan, ["account_pin_isolation"] = true,
                ["assistant_inline_connections"] = true, ["assistant_background_controls"] = true,
                ["assistant_user_duration"] = true, ["assistant_file_free_pairing"] = true };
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
