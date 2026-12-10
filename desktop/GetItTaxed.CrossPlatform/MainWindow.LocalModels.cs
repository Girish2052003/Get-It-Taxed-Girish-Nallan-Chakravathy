using Avalonia.Controls;
using System.Globalization;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly TextBlock localStatus = Hint("Refresh to inspect the managed runtime."), localProgress = Hint("");
    private readonly ComboBox installedModels = new();
    private readonly TextBox localModelName = Input(), localEndpoint = Input("http://127.0.0.1:11435"), localStartupTimeout = Input("60"), runtimeChecksum = Input(), runtimeDownloadUrl = Input();
    private readonly ListBox modelRecommendations = new() { MinHeight = 100, MaxHeight = 260 };
    private readonly TextBlock recommendationSummary = Hint("Model recommendations use observed model sizes and current hardware. They do not certify financial audit quality.");
    private readonly TextBox recommendationDetails = Readout();
    private bool localJobRunning, refreshingLocal, localOptionsDirty, applyingLocalOptions;
    private int localOptionsRevision;
    private string localJobId = "";
    private sealed record ModelSuggestion(string Id, string Description) { public override string ToString() => Description; }
    private static string Bytes(JsonNode? parent, string field)
    {
        if (parent?[field] is not JsonValue value || !value.TryGetValue<long>(out long bytes)) return "unknown";
        return (bytes / 1073741824d).ToString("0.##", CultureInfo.InvariantCulture) + " GiB";
    }
    private void BuildLocalModelsPage()
    {
        var page = Page("Local models", "Managed local runtime and models", "Install or import a runtime for this computer, choose your model weights and run locally. Provider profiles also support independently managed runtimes, office servers and VPS endpoints.");
        var runtime = Section(page, "Optional Ollama runtime"); runtime.Children.Add(localStatus);
        var operations = Row(runtime);
        Action(operations, "Install official native runtime", () => StartLocalJobAsync("runtime.install", new()), () => Idle && !localJobRunning);
        Action(operations, "Import runtime archive…", ImportRuntimeAsync, () => Idle && !localJobRunning);
        Action(operations, "Start runtime", StartLocalRuntimeAsync, () => Idle && !localJobRunning);
        Action(operations, "Stop runtime", async () => { await RequestAsync("models.local.stop"); await RefreshLocalModelsAsync(); }, () => Idle && !localJobRunning);
        Action(operations, "Refresh", RefreshLocalModelsAsync);
        Field(runtime, "Managed loopback endpoint", localEndpoint);
        Field(runtime, "Runtime startup timeout in seconds (1–300)", localStartupTimeout);
        runtime.Children.Add(Hint("Default: 60 seconds, including integrity checks and runtime initialization. An audit's remaining time can shorten this limit. Provider request timeouts and financial repair budgets are unchanged."));
        Action(Row(runtime), "Save runtime options", SaveLocalRuntimeOptionsAsync, () => Idle && !localJobRunning);
        localEndpoint.TextChanged += (_, _) => LocalOptionsChanged();
        localStartupTimeout.TextChanged += (_, _) => LocalOptionsChanged();
        runtime.Children.Add(Hint("Downloads require your saved online policy. Offline archive and GGUF import remain available. Runtime compatibility and model inference are measured separately."));
        var models = Section(page, "Installed models"); Field(models, "Selected model", installedModels);
        var manage = Row(models);
        Action(manage, "Use for all agent roles", UseLocalModelAsync, () => Idle && !localJobRunning && !savingSettings && installedModels.SelectedItem is string);
        Action(manage, "Delete selected model", async () =>
        {
            string name = SelectedModel();
            if (await ConfirmAsync("Delete model weights?", $"Delete the local model {name}? Change any provider profile that uses it first."))
                await StartLocalJobAsync("delete", new JsonObject { ["model"] = name });
        }, () => Idle && !localJobRunning && installedModels.SelectedItem is string);
        installedModels.SelectionChanged += (_, _) => RefreshActions();
        Field(models, "Model identifier for download or a name for imported GGUF weights", localModelName);
        var add = Row(models);
        Action(add, "Download model", () => StartLocalJobAsync("pull", new JsonObject { ["model"] = Text(localModelName) }), () => Idle && !localJobRunning);
        Action(add, "Import GGUF files…", ImportGgufAsync, () => Idle && !localJobRunning);
        Action(add, "Cancel provisioning", async () => { await RequestAsync("models.local.cancel"); localProgress.Text = "Cancellation requested…"; }, () => ready && localJobRunning);
        models.Children.Add(localProgress);
        var integrity = new StackPanel { Spacing = 8 };
        Field(integrity, "Expected publisher SHA-256 (required for custom downloads)", runtimeChecksum);
        Field(integrity, "Custom runtime archive download URL", runtimeDownloadUrl);
        Action(Row(integrity), "Download verified runtime archive", () => StartLocalJobAsync("runtime.download", new JsonObject
        { ["url"] = Text(runtimeDownloadUrl), ["sha256"] = Text(runtimeChecksum) }), () => Idle && !localJobRunning);
        runtime.Children.Add(new Expander { Header = "Custom runtime source and integrity", Content = integrity });
        var recommendations = Section(page, "Hardware-aware model guidance", "Observed RAM, GPU memory and installed model sizes inform a conservative ranking. Context/KV-cache demand and audit quality remain explicit uncertainties. Nothing changes your selected model automatically.");
        recommendations.Children.Add(recommendationSummary); recommendations.Children.Add(modelRecommendations);
        var recommendationsButtons = Row(recommendations);
        Action(recommendationsButtons, "Measure and rank installed models", RefreshRecommendationsAsync, () => ready && !localJobRunning);
        Action(recommendationsButtons, "Select this model", () =>
        {
            if (modelRecommendations.SelectedItem is not ModelSuggestion choice) throw new InvalidOperationException("Choose a recommendation.");
            installedModels.SelectedItem = choice.Id; localModelName.Text = choice.Id;
            ShowNotice("Model selected. Choose ‘Use for all agent roles’ to apply it, or configure separate provider roles."); return Task.CompletedTask;
        }, () => ready && modelRecommendations.SelectedItem is ModelSuggestion);
        modelRecommendations.SelectionChanged += (_, _) => RefreshActions();
        recommendations.Children.Add(new Expander { Header = "Measurements, estimates and limitations", Content = recommendationDetails });
        refreshers["Local models"] = RefreshLocalModelsAsync;
        BuildMlProvisioningPanel(page);
    }
    private string SelectedModel() => installedModels.SelectedItem as string ?? throw new InvalidOperationException("Select an installed model first.");
    private async Task RefreshLocalModelsAsync()
    {
        if (refreshingLocal) return;
        refreshingLocal = true;
        try
        {
            int revision = localOptionsRevision;
            var status = await RequestAsync("models.local.status");
            localStatus.Text = status.Flag("reachable") ? $"Ready · {status.Text("server_version", "version unknown")} · {status.Text("endpoint")}" :
                status["runtime"] is JsonObject ? "Runtime installed. Start it to load or use a local model." : "No managed runtime is installed.";
            string architecture = status.Text("recommended_runtime_architecture");
            if (architecture.Length > 0) localStatus.Text += " · recommended native architecture: " + architecture;
            if (status["runtime"] is JsonObject runtime) localStatus.Text += " · installed: " + runtime.Text("architecture", "unknown");
            string? selected = installedModels.SelectedItem as string;
            var models = status["models"].Entries().Select(m => m.Text("name")).Where(m => m.Length > 0).ToArray();
            installedModels.ItemsSource = models; installedModels.SelectedItem = models.Contains(selected) ? selected : models.FirstOrDefault();
            if (revision == localOptionsRevision) ApplyLocalRuntimeOptions(status);
            if (status["job"] is JsonObject job)
            {
                localJobRunning = job.Text("state") == "running";
                var progress = job["progress"];
                localProgress.Text = job.Text("state") is "failed" or "cancelled" or "interrupted" ? job.Text("error", job.Text("state")) :
                    job.Text("state") == "completed" ? "Provisioning completed and recorded." : progress.Text("message", job.Text("state"));
                if (progress.NumberText("completed").Length > 0) localProgress.Text += $" · {progress.NumberText("completed")} / {progress.NumberText("total", "unknown")} bytes";
                localJobId = job.Text("id");
            }
            else { localJobRunning = false; localJobId = ""; }
        }
        finally { refreshingLocal = false; RefreshActions(); }
    }
    private async Task StartLocalJobAsync(string action, JsonObject input)
    {
        if (localJobRunning) throw new InvalidOperationException("Wait for or cancel the current provisioning operation.");
        var response = await RequestAsync("models.local." + action, input);
        localJobId = response.Text("job_id"); localJobRunning = localJobId.Length > 0;
        await RefreshLocalModelsAsync();
    }
    private void LocalOptionsChanged()
    {
        if (applyingLocalOptions) return;
        localOptionsDirty = true; localOptionsRevision++;
    }
    private JsonObject LocalRuntimeOptions()
    {
        if (!int.TryParse(Text(localStartupTimeout), NumberStyles.None, CultureInfo.InvariantCulture, out int timeout) || timeout is < 1 or > 300)
            throw new InvalidOperationException("Runtime startup timeout must be a whole number between 1 and 300 seconds.");
        return new JsonObject { ["endpoint"] = Text(localEndpoint), ["startup_timeout_seconds"] = timeout };
    }
    private void ApplyLocalRuntimeOptions(JsonObject status)
    {
        if (localOptionsDirty) return;
        applyingLocalOptions = true;
        try
        {
            localEndpoint.Text = status.Text("endpoint", localEndpoint.Text ?? "");
            localStartupTimeout.Text = status.NumberText("startup_timeout_seconds", "60");
        }
        finally { applyingLocalOptions = false; }
    }
    private Task SaveLocalRuntimeOptionsAsync() => SaveLocalRuntimeOptionsCoreAsync(showNotice: true);
    private async Task StartLocalRuntimeAsync()
    {
        await SaveLocalRuntimeOptionsCoreAsync(showNotice: false);
        await StartLocalJobAsync("start", new JsonObject());
    }
    private async Task SaveLocalRuntimeOptionsCoreAsync(bool showNotice)
    {
        if (!Idle || localJobRunning) throw new InvalidOperationException("Finish the active audit or provisioning operation before changing runtime options.");
        int revision = localOptionsRevision;
        var saved = await RequestAsync("models.local.configure", LocalRuntimeOptions());
        if (revision == localOptionsRevision) { localOptionsDirty = false; localOptionsRevision++; ApplyLocalRuntimeOptions(saved); }
        if (showNotice) ShowNotice("Runtime options saved. They will be used for manual and automatic local-runtime startup.");
    }
    private async Task ImportRuntimeAsync()
    {
        string[] files = await PickFilesAsync("Import an official or verified local runtime archive", ["*.zip", "*.tar", "*.tar.gz", "*.tgz", "*.tar.zst"]);
        if (files.Length > 0) await StartLocalJobAsync("runtime.import", new JsonObject { ["path"] = files[0], ["sha256"] = Text(runtimeChecksum) });
    }
    private async Task ImportGgufAsync()
    {
        if (Text(localModelName).Length == 0) throw new InvalidOperationException("Enter a name for the imported model first.");
        string[] files = await PickFilesAsync("Import GGUF model files", ["*.gguf"], true);
        if (files.Length > 0) await StartLocalJobAsync("import", new JsonObject { ["model"] = Text(localModelName),
            ["paths"] = new JsonArray(files.Select(f => (JsonNode?)JsonValue.Create(f)).ToArray()) });
    }
    private async Task UseLocalModelAsync()
    {
        string model = SelectedModel();
        await WithSettingsWriteAsync(async () =>
        {
            await SaveSettingsCoreAsync();
            var result = await RequestAsync("models.local.use", new JsonObject { ["model"] = model });
            if (result["settings"] is JsonObject saved) LoadSettingsPreservingUpdateDraft(saved);
        });
        ShowNotice("Local model assigned. Run ‘Test configured models’ before using client data to measure this model's audit interpretation.");
    }
    private async Task RefreshRecommendationsAsync()
    {
        var response = await RequestAsync("models.local.recommendations");
        var choices = response["candidates"].Entries().Select(c => new ModelSuggestion(c.Text("id"),
            $"{c.Text("id")} · {JsonFields.Label(c.Text("assessment"))} · {Bytes(c, "size_bytes")} weights · estimated memory {Bytes(c, "estimated_memory_bytes")}")).ToArray();
        modelRecommendations.ItemsSource = choices;
        modelRecommendations.SelectedItem = choices.FirstOrDefault(c => c.Id == response.Text("recommended_model"));
        recommendationSummary.Text = response.Text("recommended_model").Length > 0 ? "Suggested from current measurements: " + response.Text("recommended_model") : "No measured fit could be recommended.";
        recommendationSummary.Text += "\nCompatibility and audit quality are not established by this ranking.";
        recommendationDetails.Text = response.ToJsonString(JsonFields.Indented);
    }
}
