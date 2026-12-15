using Microsoft.Win32;
using System.Globalization;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly StackPanel localSelection = new(), localDownloads = new();
    private Button installRuntime = null!, launchRuntime = null!, stopRuntime = null!, localNetwork = null!;
    private bool readingLocalPage;
    private readonly TextBlock localSystemDetails = new() { TextWrapping = TextWrapping.Wrap };
    private TextBlock? localModelsStatus;
    private TextBlock? localModelsProgress;
    private ComboBox? localInstalledModels;
    private TextBox? localModelName;
    private TextBox? localEndpoint;
    private TextBox? localStartupTimeout;
    private bool localOptionsDirty, applyingLocalOptions;
    private int localOptionsRevision;
    private TextBox? runtimeChecksum;
    private TextBox? runtimeDownloadUrl;
    private readonly List<Button> localMutationButtons = [];
    private Button? localCancelButton;
    private Button? localRefreshButton;
    private bool localModelsBusy;
    private bool readingLocalRecommendations;
    private ComboBox? localRecommendations;
    private TextBlock? localRecommendationSummary;
    private TextBox? localRecommendationDetails;
    private readonly List<Button> localReadButtons = [];
    private sealed record LocalModelSuggestion(string Id, string Label)
    {
        public override string ToString() => Label;
    }

    private void InitializeLocalModels()
    {
        WsVisible(localDownloads, false);
        WsVisible(localSelection, false);
        var localModelsPanel = new StackPanel();
        LocalModelsPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = localModelsPanel });
        localModelsPanel.Children.Add(new TextBlock { Text = "Set up private AI", Style = (Style)FindResource("CardTitle") });
        localModelsPanel.Children.Add(new TextBlock
        {
            Text = "Ollama runs the model on this PC. Downloads need internet access. You can also bring files on a USB drive.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 12)
        });
        localModelsStatus = new TextBlock { Text = "Choose Refresh models to see the models on this computer.", TextWrapping = TextWrapping.Wrap };
        localModelsPanel.Children.Add(localModelsStatus);
        var runtimeButtons = new WrapPanel { Margin = new Thickness(0, 10, 0, 0) };
        localNetwork = AddLocalButton(runtimeButtons, "Internet settings", () => NavigateBehaviorPageAsync("Runtime"), mutation: false);
        installRuntime = AddLocalButton(runtimeButtons, "Install Ollama", async () => await LocalJobAsync("runtime.install", new()));
        AddLocalButton(runtimeButtons, "Import Ollama ZIP", ImportLocalRuntimeAsync);
        launchRuntime = AddLocalButton(runtimeButtons, "Start Ollama", StartLocalRuntimeAsync);
        stopRuntime = AddLocalButton(runtimeButtons, "Stop Ollama", StopLocalRuntimeAsync);
        localRefreshButton = AddLocalButton(runtimeButtons, "Refresh models", RefreshLocalModelsAsync, mutation: false);
        WsVisible(stopRuntime, false);
        WsVisible(launchRuntime, false);
        localModelsPanel.Children.Add(runtimeButtons);
        var root = localModelsPanel;
        root.Children.Add(localSelection);
        localModelsPanel = localSelection;
        localModelsPanel.Children.Add(LocalLabel("3    Choose an installed model"));
        localInstalledModels = new ComboBox { HorizontalAlignment = HorizontalAlignment.Stretch };
        localModelsPanel.Children.Add(localInstalledModels);
        var modelButtons = new WrapPanel();
        AddLocalButton(modelButtons, "Use for every audit step", UseLocalModelAsync);
        var manage = OptionalSection(localModelsPanel, "Manage installed files");
        AddLocalButton(manage, "Delete selected model", async () =>
        {
            string model = SelectedLocalModel();
            if (MessageBox.Show(this, $"Delete the local weights for {model}? Provider profiles using it must be changed first.",
                    "Delete local model", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes)
                await LocalJobAsync("delete", new JsonObject { ["model"] = model });
        });
        localModelsPanel.Children.Add(modelButtons);
        localModelsPanel.Children.Add(new TextBlock
        {
            Text = "This saves your choice for both AI modes. To change one step, open Settings.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 10)
        });
        var suggestions = OptionalSection(localModelsPanel, "Which model fits this computer?");
        localRecommendationSummary = new TextBlock { Text = "Compare installed models with the memory available. You choose which model to use.", TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint") };
        suggestions.Children.Add(localRecommendationSummary);
        localRecommendations = new ComboBox();
        suggestions.Children.Add(localRecommendations);
        var recommendations = new WrapPanel();
        var measure = AddLocalButton(recommendations, "Measure and rank installed models", RefreshLocalModelRecommendationsAsync, mutation: false);
        localReadButtons.Add(measure);
        AddLocalButton(recommendations, "Select this recommendation", SelectLocalRecommendationAsync, mutation: false);
        suggestions.Children.Add(recommendations);
        localRecommendationDetails = new TextBox { IsReadOnly = true, TextWrapping = TextWrapping.Wrap, AcceptsReturn = true, MaxHeight = 260, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        suggestions.Children.Add(new Expander { Header = "Technical details", Content = localRecommendationDetails });
        root.Children.Insert(root.Children.IndexOf(localSelection), localDownloads);
        localModelsPanel = localDownloads;
        localModelsPanel.Children.Add(LocalLabel("2    Add a model"));
        var sizes = WsRow(localDownloads);
        foreach (var choice in new[] { ("Small · 1.4 GB", "qwen3:1.7b"), ("Medium · 2.5 GB", "qwen3:4b"), ("Large · 5.2 GB", "qwen3:8b") })
            AddDiscoveryButton(sizes, choice.Item1, () => { localModelName!.Text = choice.Item2; return Task.CompletedTask; });
        WsLabel(localDownloads, "Choose a Qwen 3 download size, or type another model name. Start small if memory is limited. Sizes are approximate.");
        localModelsPanel.Children.Add(LocalLabel("Model name for download or import"));
        localModelName = new TextBox { ToolTip = "Enter the model identifier from its publisher, or choose a name for your imported GGUF model." };
        localModelsPanel.Children.Add(localModelName);
        var importButtons = new WrapPanel();
        AddLocalButton(importButtons, "Download model", async () => await LocalJobAsync("pull", new JsonObject { ["model"] = localModelName.Text.Trim() }));
        AddLocalButton(importButtons, "Import GGUF files", ImportLocalModelAsync);
        localCancelButton = AddLocalButton(runtimeButtons, "Cancel operation", async () =>
        {
            await RequestAsync("models.local.cancel");
            localModelsProgress!.Text = "Cancellation requested…";
        }, mutation: false);
        localModelsPanel.Children.Add(importButtons);
        localModelsPanel = root;
        localModelsProgress = new TextBlock { TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint"), Margin = new Thickness(0, 8, 0, 8) };
        localModelsPanel.Children.Add(localModelsProgress);
        var advanced = new StackPanel();
        advanced.Children.Add(localSystemDetails);
        advanced.Children.Add(LocalLabel("Ollama address on this computer"));
        localEndpoint = new TextBox { Text = "http://127.0.0.1:11435" };
        advanced.Children.Add(localEndpoint);
        advanced.Children.Add(LocalLabel("Runtime startup timeout in seconds (1–300)"));
        localStartupTimeout = new TextBox { Text = "60" };
        advanced.Children.Add(localStartupTimeout);
        advanced.Children.Add(new TextBlock { Text = "The default is 60 seconds, including file checks. If an audit has less time left, that limit still applies.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        var runtimeOptions = new WrapPanel();
        AddLocalButton(runtimeOptions, "Save runtime options", SaveLocalRuntimeOptionsAsync);
        advanced.Children.Add(runtimeOptions);
        localEndpoint.TextChanged += (_, _) => LocalOptionsChanged();
        localStartupTimeout.TextChanged += (_, _) => LocalOptionsChanged();
        advanced.Children.Add(LocalLabel("Publisher SHA-256 (optional for imported ZIP, required for custom download)"));
        runtimeChecksum = new TextBox();
        advanced.Children.Add(runtimeChecksum);
        advanced.Children.Add(LocalLabel("Standalone runtime ZIP download URL"));
        runtimeDownloadUrl = new TextBox();
        advanced.Children.Add(runtimeDownloadUrl);
        var customDownload = new WrapPanel();
        AddLocalButton(customDownload, "Download verified runtime", async () => await LocalJobAsync("runtime.download", new JsonObject
        {
            ["url"] = runtimeDownloadUrl.Text.Trim(), ["sha256"] = runtimeChecksum.Text.Trim()
        }));
        advanced.Children.Add(customDownload);
        localModelsPanel.Children.Add(new Expander { Header = "Ollama settings and file checks", Content = advanced, Margin = new Thickness(0, 10, 0, 0) });
        RefreshLocalModelsAvailability();
    }

    private TextBlock LocalLabel(string text) => new() { Text = text, Style = (Style)FindResource("FieldLabel"), TextWrapping = TextWrapping.Wrap };

    private Button AddLocalButton(Panel panel, string label, Func<Task> action, bool mutation = true)
    {
        var button = new Button { Content = label, ContentTemplate = (DataTemplate)FindResource("WrappedOption"),
            Margin = new Thickness(0, 8, 8, 0) };
        button.Click += async (_, _) => await ExecuteUiAsync(async () =>
        {
            if (mutation) RequireIdleOperation();
            await action();
        }, button);
        panel.Children.Add(button);
        if (mutation) localMutationButtons.Add(button);
        return button;
    }

    private void RefreshLocalModelsAvailability()
    {
        bool available = ready && !closing && !savingSettings && !runningModelProbe && !readingLocalPage;
        LocalModelsPage.IsEnabled = !savingSettings;
        foreach (var button in localMutationButtons) button.IsEnabled = CanRunIdleOperation && !readingLocalPage;
        foreach (var button in localReadButtons) button.IsEnabled = available && !readingLocalRecommendations && !localModelsBusy;
        if (localRefreshButton is not null) localRefreshButton.IsEnabled = available && !localModelsBusy;
        if (localCancelButton is not null)
        {
            WsVisible(localCancelButton, localModelsBusy);
            localCancelButton.IsEnabled = ready && !closing && localModelsBusy;
        }
    }

    private string SelectedLocalModel() => localInstalledModels?.SelectedItem as string
        ?? throw new UserInputException("Select an installed local model first.");

    private async Task RefreshLocalModelsAsync()
    {
        int revision = localOptionsRevision;
        var connected = engine;
        localModelsStatus!.Text = "Checking this PC for Ollama and installed models…";
        try
        {
            JsonObject status = await RequestAsync("models.local.status");
            if (ready && !closing && ReferenceEquals(engine, connected)) ApplyLocalModelsStatus(status, revision);
        }
        catch
        {
            localModelsStatus.Text = "Could not check this PC. Choose Refresh models to try again.";
            throw;
        }
    }

    private async Task UseLocalModelAsync()
    {
        RequireIdleOperation();
        string model = SelectedLocalModel();
        await WithSettingsWriteAsync(async () =>
        {
            CaptureProfile();
            var incomplete = profileDrafts.Where(p => !p.Original.ContainsKey("base_url") && string.IsNullOrWhiteSpace(p.Model)).ToList();
            if (incomplete.Count == 0) await SaveSettingsCoreAsync();
            else foreach (var pending in incomplete) profileDrafts.Remove(pending);
            try
            {
            var result = await RequestAsync("models.local.use", new JsonObject { ["model"] = model });
            if (result["settings"] is JsonObject saved) LoadSettingsPreservingUpdateDraft(saved);
            else throw new EngineException("settings_response", "The engine did not confirm the saved local-model roles.");
            }
            finally
            {
                if (incomplete.Count > 0)
                {
                    profileDrafts.AddRange(incomplete);
                    RebuildProfileChoices(incomplete[0].Id);
                }
            }
        });
        ShowNotice("Model saved. In Template audit, choose Test configured models before using client data.");
    }

    private async Task StopLocalRuntimeAsync()
    {
        RequireIdleOperation();
        localModelsBusy = true; RefreshAvailability();
        try { await RequestAsync("models.local.stop"); await RefreshLocalModelsAsync(); }
        finally { localModelsBusy = false; RefreshAvailability(); }
    }

    private async Task RefreshLocalModelRecommendationsAsync()
    {
        if (readingLocalRecommendations) return;
        readingLocalRecommendations = true; RefreshLocalModelsAvailability();
        try
        {
            await RefreshLocalModelsAsync();
            var result = await RequestAsync("models.local.recommendations", timeout: TimeSpan.FromMinutes(2));
            ApplyLocalModelRecommendations(result);
        }
        finally { readingLocalRecommendations = false; RefreshLocalModelsAvailability(); }
    }

    private void ApplyLocalModelRecommendations(JsonObject result)
    {
        if (localRecommendations is null || localRecommendationSummary is null || localRecommendationDetails is null) return;
        var choices = result["candidates"].Entries().Select(item => new LocalModelSuggestion(item.Text("id"),
            $"{item.Text("id")} · {JsonFields.Label(item.Text("assessment"))} · {FormatHardwareBytes(item["size_bytes"])} weights · estimated memory {FormatHardwareBytes(item["estimated_memory_bytes"])}")).ToArray();
        string? selected = (localRecommendations.SelectedItem as LocalModelSuggestion)?.Id;
        localRecommendations.ItemsSource = choices;
        localRecommendations.SelectedItem = choices.FirstOrDefault(item => item.Id == selected)
            ?? choices.FirstOrDefault(item => item.Id == result.Text("recommended_model"));
        localRecommendationSummary.Text = result.Text("recommended_model").Length == 0
            ? "No measured fit can currently be recommended. You can select an installed model manually."
            : "Suggested from current measurements: " + result.Text("recommended_model");
        localRecommendationSummary.Text += "\nThis only estimates memory use. Test the model before using it for an audit. Your settings are unchanged.";
        localRecommendationDetails.Text = result.ToJsonString(JsonFields.Indented);
    }

    private async Task SelectLocalRecommendationAsync()
    {
        if (localRecommendations?.SelectedItem is not LocalModelSuggestion selected)
            throw new UserInputException("Measure the installed models and choose a recommendation first.");
        await RefreshLocalModelsAsync();
        if (localInstalledModels?.ItemsSource is not IEnumerable<string> installed || !installed.Contains(selected.Id, StringComparer.Ordinal))
            throw new UserInputException("That model is no longer in the runtime's installed list. Refresh the recommendations or choose another model.");
        localInstalledModels.SelectedItem = selected.Id;
        ShowNotice("Recommendation selected. Review it, then use ‘Use for every audit step’ while idle. You can still choose any other installed model.");
    }

    private void ApplyLocalModelsStatus(JsonObject status, int optionsRevision)
    {
        if (localModelsStatus is null || localInstalledModels is null || localModelsProgress is null) return;
        bool installed = status["runtime"] is JsonObject;
        bool running = status.Flag("reachable");
        WsVisible(localNetwork, settings.Text("network_mode") != "online");
        WsVisible(installRuntime, !installed && !running);
        WsVisible(launchRuntime, installed && !running);
        WsVisible(stopRuntime, running && installed);
        WsVisible(localDownloads, running);
        WsVisible(localSelection, running && status["models"].Entries().Any());
        localModelsStatus.Text = running
            ? (status["models"].Entries().Any() ? "Choose an installed model in step 3 or add another in step 2."
                : "Ollama is ready. Choose a size below to download a model, or import one.")
            : installed ? "Choose Start Ollama to load your models."
            : settings.Text("network_mode") == "online" ? "1    Install Ollama or import a saved copy."
            : "1    For a download, choose Internet settings and save Online. To stay offline, import an Ollama ZIP.";
        localSystemDetails.Text = $"Ollama {status.Text("server_version", "version unknown")} · {status.Text("endpoint")}";
        string recommendedArchitecture = status.Text("recommended_runtime_architecture");
        if (recommendedArchitecture.Length > 0) localSystemDetails.Text += $" · Recommended version: {recommendedArchitecture.ToUpperInvariant()}";
        if (status["runtime"] is JsonObject runtime && runtime.Text("architecture").Length > 0)
            localSystemDetails.Text += $" · Installed version: {runtime.Text("architecture").ToUpperInvariant()}";
        string? selected = localInstalledModels.SelectedItem as string;
        string[] models = status["models"].Entries().Select(m => m.Text("name")).Where(m => m.Length > 0).ToArray();
        localInstalledModels.ItemsSource = models;
        localInstalledModels.SelectedItem = models.Contains(selected) ? selected : models.FirstOrDefault();
        if (status["job"] is JsonObject job)
        {
            string state = job.Text("state");
            var progress = job["progress"];
            string message = progress.Text("message", state);
            string completed = progress.NumberText("completed");
            string total = progress.NumberText("total");
            if (completed.Length > 0) message += total.Length > 0 ? $" · {completed} / {total} bytes" : $" · {completed} bytes";
            localModelsProgress.Text = state switch
            {
                "completed" => "Operation completed and recorded.",
                "failed" or "cancelled" or "interrupted" => job.Text("error", state),
                _ => message
            };
        }
        if (optionsRevision == localOptionsRevision) ApplyLocalRuntimeOptions(status);
    }

    private async Task LocalJobAsync(string action, JsonObject parameters)
    {
        RequireIdleOperation();
        localModelsBusy = true;
        RefreshAvailability();
        try
        {
            JsonObject started = await RequestAsync("models.local." + action, parameters);
            string jobId = started.Text("job_id");
            while (!closing)
            {
                int revision = localOptionsRevision;
                JsonObject status = await RequestAsync("models.local.status");
                ApplyLocalModelsStatus(status, revision);
                JsonNode? job = status["job"];
                if (job.Text("id") != jobId) throw new UserInputException("The provisioning operation changed. Refresh its status before continuing.");
                string state = job.Text("state");
                if (state != "running")
                {
                    if (state == "failed") throw new UserInputException(job.Text("error", "Local model operation failed."));
                    break;
                }
                await Task.Delay(750);
            }
        }
        finally
        {
            localModelsBusy = false;
            RefreshAvailability();
        }
    }

    private void LocalOptionsChanged()
    {
        if (applyingLocalOptions) return;
        localOptionsDirty = true; localOptionsRevision++;
    }

    private JsonObject LocalRuntimeOptions()
    {
        if (!int.TryParse(localStartupTimeout!.Text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out int timeout) || timeout is < 1 or > 300)
            throw new UserInputException("Runtime startup timeout must be a whole number between 1 and 300 seconds.");
        return new JsonObject { ["endpoint"] = localEndpoint!.Text.Trim(), ["startup_timeout_seconds"] = timeout };
    }

    private void ApplyLocalRuntimeOptions(JsonObject status)
    {
        if (localOptionsDirty || localEndpoint is null || localStartupTimeout is null) return;
        applyingLocalOptions = true;
        try
        {
            localEndpoint.Text = status.Text("endpoint", localEndpoint.Text);
            localStartupTimeout.Text = status.NumberText("startup_timeout_seconds", "60");
        }
        finally { applyingLocalOptions = false; }
    }

    private Task SaveLocalRuntimeOptionsAsync() => SaveLocalRuntimeOptionsCoreAsync(showNotice: true);

    private async Task StartLocalRuntimeAsync()
    {
        await SaveLocalRuntimeOptionsCoreAsync(showNotice: false);
        await LocalJobAsync("start", new JsonObject());
    }

    private async Task SaveLocalRuntimeOptionsCoreAsync(bool showNotice)
    {
        RequireIdleOperation();
        if (localModelsBusy) throw new UserInputException("Finish local model provisioning before changing runtime options.");
        int revision = localOptionsRevision;
        JsonObject saved = await RequestAsync("models.local.configure", LocalRuntimeOptions());
        if (revision == localOptionsRevision) { localOptionsDirty = false; localOptionsRevision++; ApplyLocalRuntimeOptions(saved); }
        if (showNotice) ShowNotice("Runtime options saved. They will be used for manual and automatic local-runtime startup.");
    }

    private async Task ImportLocalRuntimeAsync()
    {
        var dialog = new OpenFileDialog { Title = "Import standalone Ollama runtime", Filter = "Standalone runtime archive|*.zip", CheckFileExists = true };
        if (dialog.ShowDialog(this) is true)
            await LocalJobAsync("runtime.import", new JsonObject { ["path"] = dialog.FileName, ["sha256"] = runtimeChecksum!.Text.Trim() });
    }

    private async Task ImportLocalModelAsync()
    {
        if (string.IsNullOrWhiteSpace(localModelName!.Text)) throw new UserInputException("Enter a name for the imported model first.");
        var dialog = new OpenFileDialog { Title = "Import GGUF model files", Filter = "GGUF model|*.gguf", CheckFileExists = true, Multiselect = true };
        if (dialog.ShowDialog(this) is true)
            await LocalJobAsync("import", new JsonObject
            {
                ["model"] = localModelName.Text.Trim(),
                ["paths"] = new JsonArray(dialog.FileNames.Select(p => (JsonNode?)JsonValue.Create(p)).ToArray())
            });
    }

    private const string DefaultJsonAdapter = """
        {
          "path": "/infer",
          "request": {
            "model": { "$input": "model" },
            "system": { "$input": "system" },
            "prompt": { "$input": "user" },
            "max_new_tokens": { "$input": "max_output_tokens" }
          },
          "response_path": ["text"]
        }
        """;
    private ProviderFieldsEditor? jsonAdapterFields;
    private StackPanel? jsonAdapterPanel;

    private void InitializeJsonAdapter()
    {
        jsonAdapterPanel = new StackPanel { Visibility = Visibility.Collapsed };
        jsonAdapterPanel.Children.Add(LocalLabel("Custom synchronous JSON API mapping"));
        jsonAdapterPanel.Children.Add(new TextBlock
        {
            Text = "Map the provider's JSON fields to inputs such as system, user, model and max_output_tokens. This supports new JSON APIs without executing scripts. Keep credentials in the secure API key field.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap
        });
        jsonAdapterFields = new ProviderFieldsEditor(bindings: true);
        jsonAdapterFields.Load(JsonNode.Parse(DefaultJsonAdapter));
        jsonAdapterFields.Changed += DiscoveryInputChanged;
        jsonAdapterPanel.Children.Add(jsonAdapterFields);
        AdvancedProfilePanel.Children.Add(jsonAdapterPanel);
    }
}
