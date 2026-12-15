using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Called by the installed WPF probe with its own synthetic data directory.
    private async Task<JsonObject> ExerciseLearningControlsAsync(EngineClient client, JsonObject demonstration)
    {
        LearningRequire(installationProbe && ReferenceEquals(engine, client) && demonstration.Flag("demonstration")
            && demonstration.Text("status") == "verified" && !RunIsBusy(demonstration),
            "Learning controls require an isolated, completed synthetic audit.");
        var original = (await RequestAsync("intelligence.status"))["config"]!.AsObject();
        var originalMemory = await RequestAsync("memory.status");
        var previousRun = activeRun;
        bool jsonOpen = learningJsonGroup.IsExpanded, detailsOpen = learningDetailsGroup.IsExpanded;
        var evidence = new JsonObject();
        async Task ClickAsync(string name)
        {
            var button = intelligenceActions[name].Button;
            LearningRequire(button.IsVisible && button.IsEnabled, "Learning control unavailable · " + name);
            learningProbeClick = null;
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await (learningProbeClick ?? throw new InvalidOperationException("Learning click was not dispatched."));
        }
        async Task WaitForMemoryAsync()
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(1));
            while (readingMemoryPage || memoryBusy) await Task.Delay(20, timeout.Token);
        }

        try
        {
            activeRun = (JsonObject)demonstration.DeepClone();
            await OpenIntelligencePageAsync();
            await RefreshIntelligenceAsync(reloadPreferences: true, suggestions: false);
            learningJsonGroup.IsExpanded = learningDetailsGroup.IsExpanded = true;
            await AwaitProbeLayoutAsync();
            await ClickAsync("Show current overview");
            var overview = JsonNode.Parse(intelligenceDetails.Text);
            LearningRequire(intelligenceEnabled.IsVisible && intelligenceAdvanced.IsVisible && !intelligenceAdvanced.IsReadOnly
                && intelligenceDetails.IsReadOnly && overview?["scope"].Text("key") == intelligenceTenantKey
                && overview?["counts"] is JsonObject && learningScopeSummary.Text.Length > 0,
                "The learning editor or current scope overview did not render.");
            evidence["live_scope_overview"] = true;

            intelligenceAutoPromote.IsChecked = !original.Flag("auto_promote");
            LearningRequire(JsonNode.Parse(intelligenceAdvanced.Text).Flag("auto_promote") != original.Flag("auto_promote"),
                "A form edit did not reach the JSON draft.");
            await ClickAsync("Validate JSON");
            LearningRequire(learningJsonStatus.Text.Contains("auto_promote", StringComparison.Ordinal)
                && JsonNode.DeepEquals(original, (await RequestAsync("intelligence.status"))["config"]),
                "Checking a form draft changed a saved preference.");
            await ClickAsync("Save learning preferences");
            var expected = (JsonObject)original.DeepClone();
            expected["auto_promote"] = !original.Flag("auto_promote");
            LearningRequire(JsonNode.DeepEquals(expected, (await RequestAsync("intelligence.status"))["config"]),
                "The form save changed unrelated learning or privacy settings.");
            evidence["form_to_json_and_scoped_save"] = true;

            intelligenceAdvanced.Text = "{\"enabled\":true,\"enabled\":false}";
            await ClickAsync("Validate JSON");
            LearningRequire(learningJsonStatus.Text.StartsWith("Validation failed", StringComparison.Ordinal), "Duplicate JSON fields were accepted.");
            var invalid = (JsonObject)expected.DeepClone();
            invalid["max_runtime_ms"] = 0;
            intelligenceAdvanced.Text = invalid.ToJsonString();
            await ClickAsync("Validate JSON");
            LearningRequire(learningJsonStatus.Text.Contains("max_runtime_ms", StringComparison.Ordinal)
                && JsonNode.DeepEquals(expected, (await RequestAsync("intelligence.status"))["config"]),
                "The engine did not reject an invalid JSON limit without saving.");
            await ClickAsync("Discard JSON edits");
            LearningRequire(JsonNode.DeepEquals(expected, JsonNode.Parse(intelligenceAdvanced.Text))
                && intelligenceAutoPromote.IsEnabled, "Discarding JSON edits failed to restore the saved form.");
            intelligenceAdvanced.Text = original.ToJsonString();
            await ClickAsync("Save advanced learning settings");
            LearningRequire(JsonNode.DeepEquals(original, (await RequestAsync("intelligence.status"))["config"])
                && intelligenceAutoPromote.IsChecked == original.Flag("auto_promote"),
                "A JSON save did not update the form.");
            evidence["json_validation_discard_and_apply"] = true;

            activeRun["invocation_active"] = true;
            RefreshAvailability();
            LearningRequire(!IntelligenceMutationButtonsEnabled && IntelligenceReadButtonEnabled &&
                learningProgress.Text.Contains("audit", StringComparison.OrdinalIgnoreCase),
                "The active audit did not explain unavailable learning actions.");
            await NavigateBehaviorPageAsync("Audit memory");
            await WaitForMemoryAsync();
            LearningRequire(refreshMemoryButton.IsEnabled && saveMemoryChoices?.IsEnabled == false &&
                memoryActionHelp.Text.Contains("audit", StringComparison.OrdinalIgnoreCase),
                "An active audit blocked memory review or failed to explain the save restriction.");
            memoryEnabled.IsChecked = !originalMemory.Flag("enabled");
            refreshMemoryButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await WaitForMemoryAsync();
            LearningRequire(memoryEnabled.IsChecked != originalMemory.Flag("enabled")
                && (await RequestAsync("memory.status")).Flag("enabled") == originalMemory.Flag("enabled"),
                "Refreshing memory lost or persisted an unsaved preference.");
            activeRun = (JsonObject)demonstration.DeepClone();
            RefreshAvailability();
            LearningRequire(saveMemoryChoices!.IsEnabled && memoryActionHelp.Text.Contains("Unsaved", StringComparison.Ordinal),
                "Memory controls did not recover when the audit released the workspace.");
            saveMemoryChoices.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            await WaitForMemoryAsync();
            LearningRequire((await RequestAsync("memory.status")).Flag("enabled") != originalMemory.Flag("enabled"),
                "The memory save button did not persist the draft.");
            evidence["audit_guard_explained_memory_read_and_save"] = true;
            return evidence;
        }
        finally
        {
            activeRun = previousRun;
            learningJsonGroup.IsExpanded = jsonOpen;
            learningDetailsGroup.IsExpanded = detailsOpen;
            await RequestAsync("intelligence.configure", new JsonObject { ["config"] = original.DeepClone() });
            await RequestAsync("memory.configure", new JsonObject { ["enabled"] = originalMemory.Flag("enabled"),
                ["auto_learn"] = originalMemory.Flag("auto_learn") });
            savedMemoryChoices = null;
            await RefreshMemoryAsync();
            LoadIntelligencePreferences(original);
            await OpenIntelligencePageAsync();
            await RefreshIntelligenceAsync(suggestions: false);
            RefreshAvailability();
        }
    }
}
