using Microsoft.Win32;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private StackPanel? localModelsPanel;
    private TextBlock? localModelsStatus;
    private TextBlock? localModelsProgress;
    private ComboBox? localInstalledModels;
    private TextBox? localModelName;
    private TextBox? localEndpoint;
    private TextBox? runtimeChecksum;
    private TextBox? runtimeDownloadUrl;
    private readonly List<Button> localMutationButtons = [];
    private Button? localCancelButton;
    private Button? localRefreshButton;
    private bool localModelsBusy;

    private void InitializeLocalModels()
    {
        localModelsPanel = new StackPanel();
        var card = new Border { Style = (Style)FindResource("Card"), Child = localModelsPanel };
        localModelsPanel.Children.Add(new TextBlock { Text = "Optional local runtime and models", Style = (Style)FindResource("CardTitle") });
        localModelsPanel.Children.Add(new TextBlock
        {
            Text = "Use any configured provider above, or optionally let Get It Taxed manage Ollama on this computer. Choose your own models: import a runtime ZIP and GGUF files offline, or download them in online mode. Other local runtimes, private servers and hosted APIs remain available through provider profiles.",
            Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 6, 0, 12)
        });
        localModelsStatus = new TextBlock { Text = "Refresh to see the installed runtime and models.", TextWrapping = TextWrapping.Wrap };
        localModelsPanel.Children.Add(localModelsStatus);
        var runtimeButtons = new WrapPanel { Margin = new Thickness(0, 10, 0, 0) };
        AddLocalButton(runtimeButtons, "Install official native Ollama runtime", async () => await LocalJobAsync("runtime.install", new()));
        AddLocalButton(runtimeButtons, "Import runtime ZIP", ImportLocalRuntimeAsync);
        AddLocalButton(runtimeButtons, "Start runtime", async () => await LocalJobAsync("start", new JsonObject { ["endpoint"] = localEndpoint!.Text.Trim() }));
        AddLocalButton(runtimeButtons, "Stop runtime", async () => { await RequestAsync("models.local.stop"); await RefreshLocalModelsAsync(); });
        localRefreshButton = AddLocalButton(runtimeButtons, "Refresh", RefreshLocalModelsAsync, mutation: false);
        localModelsPanel.Children.Add(runtimeButtons);
        localModelsPanel.Children.Add(LocalLabel("Installed models"));
        localInstalledModels = new ComboBox { MinWidth = 250, HorizontalAlignment = HorizontalAlignment.Stretch };
        localModelsPanel.Children.Add(localInstalledModels);
        var modelButtons = new WrapPanel();
        AddLocalButton(modelButtons, "Use for all agent roles", async () =>
        {
            string model = SelectedLocalModel();
            await SaveSettingsAsync();
            var response = await RequestAsync("models.local.use", new JsonObject { ["model"] = model });
            if (response["settings"] is JsonObject saved) LoadSettings(saved);
            ShowNotice("Local model assigned. Run ‘Test configured models’ to check audit interpretation before using client data.");
        });
        AddLocalButton(modelButtons, "Delete selected model", async () =>
        {
            string model = SelectedLocalModel();
            if (MessageBox.Show(this, $"Delete the local weights for {model}? Provider profiles using it must be changed first.",
                    "Delete local model", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes)
                await LocalJobAsync("delete", new JsonObject { ["model"] = model });
        });
        localModelsPanel.Children.Add(modelButtons);
        localModelsPanel.Children.Add(LocalLabel("Model name for download or GGUF import"));
        localModelName = new TextBox { ToolTip = "Enter the model identifier from its publisher, or choose a name for your imported GGUF model." };
        localModelsPanel.Children.Add(localModelName);
        var importButtons = new WrapPanel();
        AddLocalButton(importButtons, "Download model", async () => await LocalJobAsync("pull", new JsonObject { ["model"] = localModelName.Text.Trim() }));
        AddLocalButton(importButtons, "Import GGUF files", ImportLocalModelAsync);
        localCancelButton = AddLocalButton(importButtons, "Cancel operation", async () =>
        {
            await RequestAsync("models.local.cancel");
            localModelsProgress!.Text = "Cancellation requested…";
        }, mutation: false);
        localModelsPanel.Children.Add(importButtons);
        localModelsProgress = new TextBlock { TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint"), Margin = new Thickness(0, 8, 0, 8) };
        localModelsPanel.Children.Add(localModelsProgress);
        var advanced = new StackPanel();
        advanced.Children.Add(LocalLabel("Managed loopback endpoint"));
        localEndpoint = new TextBox { Text = "http://127.0.0.1:11435" };
        advanced.Children.Add(localEndpoint);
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
        localModelsPanel.Children.Add(new Expander { Header = "Runtime options and integrity", Content = advanced, Margin = new Thickness(0, 10, 0, 0) });
        ProvidersPage.Children.Add(card);
        RefreshLocalModelsAvailability();
    }

    private TextBlock LocalLabel(string text) => new() { Text = text, Style = (Style)FindResource("FieldLabel"), TextWrapping = TextWrapping.Wrap };

    private Button AddLocalButton(Panel panel, string label, Func<Task> action, bool mutation = true)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 8, 8, 0) };
        button.Click += async (_, _) => await ExecuteUiAsync(action, button);
        panel.Children.Add(button);
        if (mutation) localMutationButtons.Add(button);
        return button;
    }

    private void RefreshLocalModelsAvailability()
    {
        bool available = ready && !closing && !savingSettings && !runningModelProbe;
        foreach (var button in localMutationButtons) button.IsEnabled = available && !localModelsBusy;
        if (localRefreshButton is not null) localRefreshButton.IsEnabled = available && !localModelsBusy;
        if (localCancelButton is not null) localCancelButton.IsEnabled = available && localModelsBusy;
    }

    private string SelectedLocalModel() => localInstalledModels?.SelectedItem as string
        ?? throw new UserInputException("Select an installed local model first.");

    private async Task RefreshLocalModelsAsync()
    {
        JsonObject status = await RequestAsync("models.local.status");
        ApplyLocalModelsStatus(status);
    }

    private void ApplyLocalModelsStatus(JsonObject status)
    {
        if (localModelsStatus is null || localInstalledModels is null || localModelsProgress is null) return;
        bool installed = status["runtime"] is JsonObject;
        localModelsStatus.Text = status.Flag("reachable")
            ? $"Runtime ready · {status.Text("server_version", "version unknown")} · {status.Text("endpoint")}"
            : installed ? "Runtime installed. Start it to load or use a local model." : "No managed runtime installed yet.";
        string recommendedArchitecture = status.Text("recommended_runtime_architecture");
        if (recommendedArchitecture.Length > 0) localModelsStatus.Text += $" · Native runtime choice: {recommendedArchitecture.ToUpperInvariant()}";
        if (status["runtime"] is JsonObject runtime && runtime.Text("architecture").Length > 0)
            localModelsStatus.Text += $" · Installed runtime: {runtime.Text("architecture").ToUpperInvariant()}";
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
        if (localEndpoint is not null && !localEndpoint.IsKeyboardFocused) localEndpoint.Text = status.Text("endpoint", localEndpoint.Text);
    }

    private async Task LocalJobAsync(string action, JsonObject parameters)
    {
        if (localModelsBusy) return;
        localModelsBusy = true;
        RefreshLocalModelsAvailability();
        try
        {
            JsonObject started = await RequestAsync("models.local." + action, parameters);
            string jobId = started.Text("job_id");
            while (!closing)
            {
                JsonObject status = await RequestAsync("models.local.status");
                ApplyLocalModelsStatus(status);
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
            RefreshLocalModelsAvailability();
        }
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
    private TextBox? jsonAdapterText;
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
        jsonAdapterText = new TextBox
        {
            Text = DefaultJsonAdapter, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap,
            FontFamily = new FontFamily("Consolas"), FontSize = 12, MinHeight = 180, MaxHeight = 300,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        };
        jsonAdapterPanel.Children.Add(jsonAdapterText);
        ProfileEditor.Children.Add(jsonAdapterPanel);
    }
}
