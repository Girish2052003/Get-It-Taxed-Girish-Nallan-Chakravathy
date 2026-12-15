using System.Text.Json.Nodes;
using System.Windows;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Exact services and model IDs only. See docs/REASONING.md. These are
    // options, never evidence that a particular account has model access.
    private static string[] DocumentedEfforts(string protocol, string endpoint, string model)
    {
        string address = endpoint.Trim().TrimEnd('/');
        string id = model.Trim();
        if (address == "https://api.openai.com/v1" && protocol is "openai_responses" or "openai_chat")
        {
            return id switch
            {
                "gpt-6.3-astra" or "gpt-6.2-astra" or "gpt-6.2-sol" or "gpt-6.1-sol" or "gpt-6-astra"
                    => ["low", "medium", "high", "xhigh", "max"],
                "gpt-6.1-terra" or "gpt-6-luna" => ["none", "low", "medium", "high", "xhigh", "max"],
                "gpt-5.5" or "gpt-5.4" or "gpt-5.4-2026-03-05" or "gpt-5.4-nano" or
                "gpt-5.4-mini" or "gpt-5.4-mini-2026-03-17" or "gpt-5.2" or "gpt-5.2-2025-12-11"
                    => ["none", "low", "medium", "high", "xhigh"],
                "gpt-5.5-pro" or "gpt-5.5-pro-2026-04-23" or "gpt-5.4-pro" or "gpt-5.2-pro"
                    when protocol == "openai_responses" => ["medium", "high", "xhigh"],
                "gpt-5.1" or "gpt-5.1-2025-11-13" => ["none", "low", "medium", "high"],
                "gpt-5" or "gpt-5-2025-08-07" or "gpt-5-mini" or "gpt-5-nano"
                    => ["minimal", "low", "medium", "high"],
                "o3" or "o3-mini" or "o4-mini" => ["low", "medium", "high"],
                _ => []
            };
        }
        if (protocol == "gemini" && address is "https://generativelanguage.googleapis.com/v1beta" or "https://generativelanguage.googleapis.com/v1")
        {
            if (id.StartsWith("models/", StringComparison.Ordinal)) id = id[7..];
            return id switch
            {
                "gemini-4-neon" or "gemini-4-hydrogen" => ["low", "medium", "high", "xhigh"],
                "gemini-4-carbon" or "gemini-4-argon" or "gemini-3.8-flash" or "gemini-3.1-pro-preview"
                    => ["low", "medium", "high"],
                "gemini-3.6-flash" or "gemini-3.5-flash-lite" or "gemini-3.1-flash-lite" or "gemini-3-flash-preview"
                    => ["minimal", "low", "medium", "high"],
                "gemini-3-pro-preview" => ["low", "high"],
                _ => []
            };
        }
        if (protocol == "openai_chat" && address is "https://api.deepseek.com" or "https://api.deepseek.com/v1"
            && id is "deepseek-flash" or "deepseek-v4-pro" or "deepseek-v4-flash")
            return ["low", "high", "max"];
        return [];
    }

    private static string EffortLabel(string value) => value.ToLowerInvariant() switch
    {
        "none" or "false" or "off" => "Off",
        "true" or "on" => "On",
        "minimal" => "Minimal · quickest",
        "low" => "Low · quick checks",
        "medium" => "Medium · balanced",
        "high" => "High · harder questions",
        "xhigh" => "Extra high · more time",
        "max" => "Maximum · highest usage",
        _ => value
    };

    private void UpdateEffortAdvice()
    {
        if (EffortAdvice is null || ProfileEffort is null || ProfileModel is null) return;
        string selected = ChoiceId(ProfileEffort);
        string source = currentProfile?.Original["capability_evidence"]?["reasoning_efforts"].Text("source") ?? "";
        EffortAdvice.Text = string.IsNullOrWhiteSpace(ProfileModel.Text)
            ? "Choose a model to see its options."
            : ProfileEffort.Items.Count <= 1
            ? "Automatic is ready. This model has no confirmed levels to choose from."
            : selected.Length == 0
            ? "Start with Automatic. The model chooses how much to think."
            : selected.ToLowerInvariant() switch
            {
                "high" or "xhigh" or "max" => "More time for hard questions. This can take longer and cost more.",
                "low" or "minimal" => "A quicker option for straightforward checks.",
                "none" or "false" or "off" => "Extra thinking is switched off for this model.",
                _ => "This choice applies to new requests with this model."
            };
        if (ProfileEffort.Items.Count > 1)
            EffortAdvice.Text += source == "provider_documentation" ? " Options from the model guide."
                : source == "provider_metadata" ? " Options from your provider." : "";
    }

    private static JsonObject? SelectedListing(ProfileDraft draft) =>
        draft.CatalogueConnection == CatalogueIdentity(draft)
            ? draft.Listings?.OfType<JsonObject>().FirstOrDefault(m => m.Text("id") == draft.Model.Trim()) : null;

    // This local path also works with a new key that has not been saved yet.
    // It never makes a request or sends an API key to a new address.
    private void RefreshReasoningSelection()
    {
        if (loadingProfile || currentProfile is not { } draft || autoCapabilities?.IsChecked != true) return;
        loadingProfile = true;
        try
        {
            bool changed = draft.Model.Trim() != ProfileModel.Text.Trim() ||
                draft.Endpoint.Trim().TrimEnd('/') != ProfileEndpoint.Text.Trim().TrimEnd('/') ||
                draft.Protocol != ChoiceId(ProfileProtocol);
            if (changed)
            {
                SupportedEfforts.Text = "";
                RebuildEffortChoices("");
            }
            CaptureProfile();
            if (SelectedListing(draft) is { } listing && listing["capabilities"] is JsonObject facts && facts.Count > 0)
                ApplyDiscoveredCapabilities(draft, listing);
            else ApplyDocumentedEffort(draft);
            UpdateEffortAdvice();
        }
        catch (UserInputException)
        {
            EffortAdvice.Text = "Finish editing the connection to check this model.";
        }
        finally { loadingProfile = false; }
    }

    private void ApplyDocumentedEffort(ProfileDraft draft)
    {
        if (autoCapabilities?.IsChecked != true || SupportedEfforts.Text.Length != 0 ||
            draft.Original["capability_evidence"]?["reasoning_efforts"].Text("status") == "unsupported" ||
            draft.Original["capability_evidence"]?["thinking"].Text("status") == "unsupported") return;
        var options = DocumentedEfforts(draft.Protocol, draft.Endpoint, draft.Model);
        if (options.Length == 0) return;
        if (draft.Original["capabilities"] is not JsonObject caps) draft.Original["capabilities"] = caps = new();
        if (draft.Original["capability_evidence"] is not JsonObject evidence) draft.Original["capability_evidence"] = evidence = new();
        draft.Original["capability_identity"] = CapabilityIdentity(draft);
        caps["reasoning_efforts"] = new JsonArray(options.Select(v => (JsonNode?)JsonValue.Create(v)).ToArray());
        evidence["reasoning_efforts"] = new JsonObject { ["status"] = "supported", ["source"] = "provider_documentation" };
        SupportedEfforts.Text = draft.Efforts = string.Join(", ", options);
        RebuildEffortChoices(draft.Effort);
        draft.Effort = ChoiceId(ProfileEffort);
    }
}
