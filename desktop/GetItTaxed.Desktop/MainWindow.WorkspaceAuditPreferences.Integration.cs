using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia.Controls;
using Avalonia.Interactivity;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Only the isolated ALIA probe calls these helpers. The fixture labels
    // deliberately differ from the financial company and branch in the master.
    private async Task ClickPreferencesReviewAsync()
    {
        await Task.Yield();
        wsProbeClick = null;
        reviewAuditPreferences.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        await (wsProbeClick ?? throw new InvalidOperationException("The preferences review click did not dispatch."));
    }

    private async Task VerifyScopedRoleAdviceAsync(EngineClient client, JsonObject configured)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        const string company = "Scoped protocol fixture";
        var noRoles = configured.DeepClone().AsObject();
        noRoles["roles"] = new JsonObject();
        await client.RequestAsync("settings.save", new() { ["settings"] = noRoles });
        LoadSettings(noRoles);
        LearningRequire(!ModeHasProviders(), "The scoped advice fixture already assigned shared roles.");
        var values = new JsonObject();
        foreach (string role in new[] { "planner", "verifier", "repair" })
            values[role + "_profile"] = configured["roles"].Text(role);
        await client.RequestAsync("workspace.save", new()
        {
            ["mode"] = "agentic", ["company"] = company, ["values"] = values
        });
        useAuditPreferences.IsChecked = true;
        auditPreferenceCompany.Text = company;
        await ClickPreferencesReviewAsync();
        LearningRequire(ModeHasProviders() && SelectedAuditMode == "agentic" &&
            auditModeRecommendation.Text?.Contains("ALIA suggests: " + AuditModes.Single(entry => entry.Id == "hybrid").Label, StringComparison.Ordinal) is true,
            "Mode advice ignored the reviewed role assignments.");
        ClearAuditPreferences();
        LearningRequire(!ModeHasProviders(), "Role advice leaked out of the selected profile.");
    }

    private async Task PrepareAuditPreferenceProbeAsync(EngineClient client)
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        const string company = "Synthetic planning defaults", workspace = "First quarter";
        await client.RequestAsync("workspace.save", new()
        {
            ["mode"] = "deterministic", ["company"] = company,
            ["values"] = new JsonObject { ["worker_selection"] = "manual", ["max_workers"] = 2,
                ["task_timeout_seconds"] = 147.5 }
        });
        await client.RequestAsync("workspace.save", new()
        {
            ["mode"] = "deterministic", ["company"] = company, ["workspace_id"] = workspace,
            ["values"] = new JsonObject { ["max_workers"] = 1, ["include_hidden_sources"] = false }
        });
        LearningRequire(useAuditPreferences.IsChecked != true, "A saved preference was automatically selected.");
        useAuditPreferences.IsChecked = true;
        auditPreferenceCompany.Text = company;
        auditPreferenceWorkspace.Text = workspace;
        async Task Review()
        {
            await ClickPreferencesReviewAsync();
            LearningRequire(reviewedAuditSettings?.Text("scope") == "workspace" &&
                auditPreferenceSummary.Text?.Contains("147.5", StringComparison.Ordinal) is true,
                "The saved workspace review did not show the inherited company deadline.");
        }
        await Review();
        auditPreferenceWorkspace.Text = workspace + " edited";
        bool rejected = false;
        try { await SelectedAuditPreferencesAsync("deterministic", false); }
        catch (UserInputException) { rejected = true; }
        LearningRequire(rejected, "Changing the profile name reused a stale review.");
        auditPreferenceWorkspace.Text = workspace;
        await Review();
    }

    private void VerifyAuditPreferenceProbe(string mode, JsonObject run, JsonObject captured, JsonObject evidence)
    {
        if (mode == "deterministic")
        {
            var scope = run["preference_scope"];
            var settings = captured["settings"];
            LearningRequire(useAuditPreferences.IsChecked != true && reviewedAuditRequest is null &&
                settings.Number("max_workers") == 1 && settings.Text("worker_selection") == "manual" &&
                settings.NumberText("task_timeout_seconds") == "147.5" && run["include_hidden_sources"]?.GetValue<bool>() is false &&
                scope.Text("scope") == "workspace" && scope.Text("review_sha256").Length == 64 &&
                scope?["origins"].Text("max_workers") == "workspace" && scope?["origins"].Text("task_timeout_seconds") == "company",
                "The saved company and workspace settings did not reach the captured audit.");
            evidence["audit_preference_scope"] = new JsonObject
            {
                ["explicit_review"] = true, ["stale_name_blocked"] = true, ["company_deadline"] = 147.5,
                ["workspace_workers"] = 1, ["hidden_sources"] = false
            };
        }
        else
        {
            LearningRequire(!run.ContainsKey("preference_scope"), "The previous profile leaked into another audit.");
            evidence["audit_preference_scope"]!["unscoped_next_run"] = true;
        }
    }
}
