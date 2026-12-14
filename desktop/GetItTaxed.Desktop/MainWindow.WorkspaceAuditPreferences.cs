using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly StackPanel auditPreferences = new();
    private readonly CheckBox useAuditPreferences = new() { Content = "Use saved company or workspace preferences for this audit" };
    private readonly TextBox auditPreferenceCompany = new(), auditPreferenceWorkspace = new();
    private TextBlock auditPreferenceSummary = null!;
    private Button reviewAuditPreferences = null!;
    private JsonObject? reviewedAuditRequest, reviewedAuditSettings;
    private EngineClient? reviewedAuditEngine;
    private long auditPreferenceRevision;

    private JsonNode? AuditAdviceRoles =>
        useAuditPreferences.IsChecked == true && ReferenceEquals(reviewedAuditEngine, engine) &&
        reviewedAuditSettings is { } review && review.Text("execution_mode") == SelectedAuditMode &&
        review["roles"] is JsonObject { Count: > 0 } roles ? roles : settings["roles"];

    private void BuildAuditPreferences(Panel host)
    {
        host.Children.Add(auditPreferences);
        auditPreferences.Children.Add(useAuditPreferences);
        var details = new StackPanel();
        auditPreferences.Children.Add(details);
        WsLabel(details, "Enter the names you saved in Workspace settings. Leave unused names blank. The template and records decide what to audit. Saved settings can change whether hidden files are included.");
        var fields = WsRow(details);
        WsField(fields, "Company profile name", auditPreferenceCompany, 230);
        WsField(fields, "Workspace profile name", auditPreferenceWorkspace, 230);
        var actions = WsRow(details);
        WsButton(actions, "Copy names from Workspace", () =>
        {
            if (wsSelectedCompany.Length == 0 && wsSelectedWorkspace.Length == 0)
                throw new UserInputException("Load a company or workspace profile in Workspace settings first.");
            auditPreferenceCompany.Text = wsSelectedCompany;
            auditPreferenceWorkspace.Text = wsSelectedWorkspace;
            return Task.CompletedTask;
        });
        reviewAuditPreferences = WsButton(actions, "Review saved preferences", ReviewAuditPreferencesAsync);
        auditPreferenceSummary = WsLabel(details, "");
        void Changed()
        {
            WsVisible(details, useAuditPreferences.IsChecked == true);
            InvalidateAuditPreferences();
        }
#if WINDOWS
        useAuditPreferences.Checked += (_, _) => Changed();
        useAuditPreferences.Unchecked += (_, _) => Changed();
        foreach (var choice in auditModeButtons.Values) choice.Checked += (_, _) => InvalidateAuditPreferences();
        auditPreferenceCompany.TextChanged += (_, _) => InvalidateAuditPreferences();
        auditPreferenceWorkspace.TextChanged += (_, _) => InvalidateAuditPreferences();
#else
        useAuditPreferences.IsCheckedChanged += (_, _) => Changed();
        foreach (var choice in auditModeButtons.Values) choice.IsCheckedChanged += (_, _) => InvalidateAuditPreferences();
        // A delayed TextChanged can invalidate a review of the newly entered name.
        foreach (var input in new[] { auditPreferenceCompany, auditPreferenceWorkspace })
            input.PropertyChanged += (_, change) =>
            {
                if (change.Property == TextBox.TextProperty) InvalidateAuditPreferences();
            };
#endif
        Changed();
    }

    private void InvalidateAuditPreferences()
    {
        bool hadRoles = reviewedAuditSettings?["roles"] is JsonObject { Count: > 0 };
        auditPreferenceRevision++;
        reviewedAuditRequest = reviewedAuditSettings = null;
        reviewedAuditEngine = null;
        auditPreferenceSummary.Text = "Review the saved settings for the selected audit mode before starting. Draft changes are excluded.";
        if (hadRoles) AuditModeChanged();
    }

    private void ClearAuditPreferences()
    {
        useAuditPreferences.IsChecked = false;
        auditPreferenceCompany.Text = auditPreferenceWorkspace.Text = "";
        InvalidateAuditPreferences();
    }

    private JsonObject AuditPreferenceNames()
    {
        var request = new JsonObject { ["execution_mode"] = SelectedAuditMode };
        if (auditPreferenceCompany.Text is { Length: > 0 } company) request["company"] = company;
        if (auditPreferenceWorkspace.Text is { Length: > 0 } workspace) request["workspace_id"] = workspace;
        if (request.Count == 1) throw new UserInputException("Enter a saved company or workspace profile name.");
        return request;
    }

    private async Task ReviewAuditPreferencesAsync()
    {
        InvalidateAuditPreferences();
        var client = engine;
        var revision = auditPreferenceRevision;
        var request = AuditPreferenceNames();
        var review = await RequestAsync("audit.profile", request);
        if (closing || !ReferenceEquals(client, engine) || revision != auditPreferenceRevision) return;
        if (review.Number("version") != 1 || review.Text("execution_mode") != SelectedAuditMode ||
            review.Text("review_sha256").Length != 64 || review["values"] is not JsonObject values ||
            review["origins"] is not JsonObject origins || review["roles"] is not JsonObject roles)
            throw new UserInputException("Review unavailable. Reload the selected profile before starting.");

        var lines = new List<string>
        {
            $"{JsonFields.Label(review.Text("scope"))} profile   ·   {JsonFields.Label(SelectedAuditMode)}   ·   revision {review.Number("revision")}"
        };
        foreach (var (key, value) in values)
        {
            string displayed = key == "include_hidden_sources" ? (values.Flag(key) ? "yes" : "no") : WsValue(value);
            lines.Add($"{JsonFields.Label(key)}   {displayed}   ·   {origins.Text(key)}");
        }
        foreach (var (role, _) in roles)
            lines.Add($"{JsonFields.Label(role)}   {roles.Text(role, "unassigned")}   ·   {origins.Text(role + "_profile")}");
        if (roles.Count > 0)
            lines.Add($"Shared network policy   {review.Text("network_mode")}   ·   remote AI permission {(review.Flag("allow_remote_ai") ? "on" : "off")}");
        if (values.Text("worker_selection") == "automatic")
            lines.Add("The engine measures capacity at audit start to choose the worker count.");
        if (values.Text("planning_page_selection") == "automatic")
            lines.Add("Automatic page sizing can reduce the displayed limit to fit the selected model.");
        lines.Add("Start audit applies these saved preferences once. Demonstrations and resumed audits use their own settings.");
        auditPreferenceSummary.Text = string.Join(Environment.NewLine, lines);
        reviewedAuditRequest = request;
        reviewedAuditSettings = review;
        reviewedAuditEngine = client;
        if (roles.Count > 0) AuditModeChanged();
    }

    private async Task<JsonObject?> SelectedAuditPreferencesAsync(string mode, bool reviewedPlan)
    {
        if (useAuditPreferences.IsChecked != true)
        {
            await ValidateAuditModeAsync(mode, reviewedPlan);
            return null;
        }
        if (reviewedAuditSettings is not { } review || reviewedAuditRequest is null ||
            !ReferenceEquals(reviewedAuditEngine, engine) || mode != SelectedAuditMode ||
            !JsonNode.DeepEquals(reviewedAuditRequest, AuditPreferenceNames()))
            throw new UserInputException("Review the saved preferences for the current names and audit mode first.");
        if (mode == "agentic" && !reviewedPlan && new[] { "planner", "verifier", "repair" }
            .Any(role => review["roles"].Text(role).Length == 0))
            throw new UserInputException("Full agentic execution needs saved planner, verifier and repair profiles.");
        var choice = reviewedAuditRequest.DeepClone().AsObject();
        choice.Remove("execution_mode");
        choice["review_sha256"] = review.Text("review_sha256");
        return choice;
    }
}
