using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Called by --integration-test in the installed, isolated WPF window.
    // The sample endpoint is loopback-only and receives no credential.
    private async Task<JsonObject> ExerciseProviderWorkflowAsync()
    {
        if (!installationProbe || !ready || !activeRun.Flag("demonstration") || settings["profiles"].Entries().Any()
            || settings.Text("network_mode") != "offline" || settings.Flag("allow_remote_ai"))
            throw new InvalidOperationException("The provider check requires a fresh offline demonstration.");
        var original = settings.DeepClone().AsObject();
        try
        {
            autoCatalogue!.IsChecked = autoCapabilities!.IsChecked = false;
            ProvidersNavigation.IsChecked = true;
            var shortcut = CompanyChoices.Children.OfType<Button>().First();
            shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            string first = currentProfile!.Id;
            await ProbeModelAsync(discover: false);
            BindingRequire(ConnectionTestTitle.Text.Contains("failed") && FailedTestActions.IsVisible && TestModelButton.IsEnabled,
                "Missing model guidance was not shown next to the test control.");
            ExerciseReasoningPicker();
            RemoveProfileButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(currentProfile is null && ProfilesEmpty.IsVisible && shortcut.IsEnabled,
                "Removing the last draft left the service shortcut disabled.");
            shortcut.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(currentProfile is not null && currentProfile.Id != first && shortcut.IsEnabled && ProfileKey.IsVisible,
                "Reusing the same service required restarting.");
            using var server = new TcpListener(IPAddress.Loopback, 0);
            server.Start();
            ProfileProtocol.SelectedValue = "openai_chat";
            ProfileEndpoint.Text = $"http://127.0.0.1:{((IPEndPoint)server.LocalEndpoint).Port}/v1";
            ProfileName.Text = "Synthetic service";
            ProfileModel.Text = "synthetic-workflow";
            ProfileTimeout.Text = "10";
            SupportedEfforts.Text = "low, high";
            ProfileEffort.SelectedValue = "high";
            var large = LengthChoices.Children.OfType<Button>().Single(b => b.Content as string == 65536.ToString("N0"));
            large.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            BindingRequire(large.IsEnabled && ProfileTokens.Text == "65536", "The large reply preset was unavailable.");
            await SaveProviderEditsAsync();
            BindingRequire(!settings["profiles"].Entries().Any() && currentProfile!.ReviewAddress,
                "An unfinished address was silently accepted.");

            using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(25));
            Task testing = ProbeModelAsync(discover: false);
            BindingRequire(ConnectionTestTitle.Text.StartsWith("Testing") && !TestModelButton.IsEnabled,
                "The pending sample was not visible.");
            using (var socket = await server.AcceptTcpClientAsync(limit.Token))
            {
                await using var stream = socket.GetStream();
                using var reader = new StreamReader(stream, Encoding.ASCII, leaveOpen: true);
                int bytes = 0;
                while (await reader.ReadLineAsync(limit.Token) is { Length: > 0 } header)
                {
                    if (header.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase))
                        bytes = int.Parse(header.Split(':')[1]);
                }
                BindingRequire(bytes > 0 && bytes < 100000, "The synthetic sample had an unexpected request size.");
                await reader.ReadBlockAsync(new char[bytes].AsMemory(), limit.Token);
                const string body = """{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{\"ok\":true}"}}]}""";
                byte[] response = Encoding.ASCII.GetBytes($"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {body.Length}\r\nConnection: close\r\n\r\n{body}");
                await stream.WriteAsync(response, limit.Token);
                await testing.WaitAsync(limit.Token);
            }
            BindingRequire(ConnectionTestTitle.Text.Contains("passed") && !FailedTestActions.IsVisible && TestModelButton.IsEnabled,
                "The verified JSON sample did not produce visible success.");
            ShowListing(currentProfile!, new JsonObject { ["complete"] = false }, automatic: true);
            BindingRequire(ConnectionTestTitle.Text.Contains("passed"), "Model discovery erased the test result.");

            // Make unrelated, unsaved edits. A provider save must not adopt them.
            CurrentNetworkMode = "online";
            AllowRemoteAi.IsChecked = true;
            MaxWorkers.Text = "unfinished";
            await SaveProviderEditsAsync();
            var persisted = (await RequestAsync("settings.get"))["settings"]!;
            var saved = persisted["profiles"].Entries().Single();
            BindingRequire(saved.Number("max_output_tokens") == 65536 && saved.Text("reasoning_effort") == "high"
                && saved.Text("model") == "synthetic-workflow" && HasSavedAuditRoles() && ProviderLastSaved.Text.Length > 0
                && persisted.Text("network_mode") == "offline" && !persisted.Flag("allow_remote_ai")
                && MaxWorkers.Text == "unfinished" && ConnectionTestTitle.Text.Contains("passed"),
                "Autosave lost model choices or adopted unrelated pending settings.");
            var demonstration = activeRun;
            try
            {
                activeRun = new JsonObject { ["status"] = "running" };
                ProfileEffort.SelectedValue = "low";
                await SaveProviderEditsAsync();
                BindingRequire(!providerSaveTimer.IsEnabled && settings["profiles"].Entries().Single().Text("reasoning_effort") == "high",
                    "Autosave changed a running audit's settings.");
            }
            finally { activeRun = demonstration; }
            ProfileTokens.Text = "";
            await SaveProviderEditsAsync();
            BindingRequire(ProviderSaveStatus.Text.Contains("not saved") && settings["profiles"].Entries().Single().Number("max_output_tokens") == 65536
                && ConnectionTestTitle.Text.Contains("not tested"), "An incomplete edit changed saved settings or kept obsolete test results.");
            ProfileTokens.Text = "32768";
            ProfileEffort.SelectedValue = "low";
            ProfileModel.Text = "synthetic-replacement";
            BindingRequire(providerSaveTimer.IsEnabled, "Model edits did not schedule autosave.");
            await SaveProviderEditsAsync();
            saved = (await RequestAsync("settings.get"))["settings"]!["profiles"].Entries().Single();
            BindingRequire(saved.Number("max_output_tokens") == 32768 && saved.Text("reasoning_effort") == "low"
                && saved.Text("model") == "synthetic-replacement", "A later model and reasoning change did not survive autosave.");
            // Model limits come from provider metadata. A larger preset never
            // overrides a smaller known bound, even via direct text entry.
            currentProfile!.Original["capabilities"]!["max_output_tokens"] = 32768;
            UpdateReplyAdvice();
            ProfileTokens.Text = "65536";
            await SaveProviderEditsAsync();
            BindingRequire(!large.IsEnabled && ProviderSaveStatus.Text.Contains("not saved") &&
                settings["profiles"].Entries().Single().Number("max_output_tokens") == 32768,
                "A known model limit failed to constrain the picker and typed value.");
            currentProfile.Original["has_api_key"] = true;
            currentProfile.Original["credential_state"] = "present";
            RefreshGuidance();
            BindingRequire(!ProfileKey.IsVisible && ShowProviderKey.IsVisible && KeyStatus.Text.Contains("••••") &&
                KeyStatus.Text.Contains("Saved on this PC"), "The saved-key indicator or controls were missing.");
            RemoveConnection(currentProfile!);
            await FlushProviderEditsAsync();
            BindingRequire(!settings["profiles"].Entries().Any() && !HasSavedAuditRoles() && shortcut.IsEnabled,
                "A confirmed connection removal did not clear the saved profile and its roles.");
            VerifyIsolatedProviderKey();
            return new JsonObject
            {
                ["same_service_reselected"] = true, ["inline_pending_pass_failure"] = true, ["synthetic_loopback_only"] = true,
                ["model_effort_and_65536_saved"] = true, ["model_specific_reasoning_picker"] = true, ["network_and_runtime_drafts_preserved"] = true,
                ["removed_saved_connection"] = true, ["isolated_dpapi_round_trip"] = true,
                ["known_output_bound_checked"] = true, ["masked_key_indicator"] = true, ["active_audit_preserved"] = true
            };
        }
        finally
        {
            providerSaveTimer.Stop();
            await RequestAsync("settings.save", new JsonObject { ["settings"] = original.DeepClone() });
            LoadSettings(original);
        }
    }

    private void ExerciseReasoningPicker()
    {
        var draft = currentProfile!;
        // All selections are synchronous and offline. Do not issue a billable probe.
        autoCapabilities!.IsChecked = true;
        try
        {
            ProfileModel.Text = "gpt-5.4-mini";
            BindingRequire(ProfileEffort.IsVisible && ProfileEffort.Items.Count == 6 &&
                ProfileEffort.SelectedItem is Choice { Value: "" } picked && picked.Label.Contains("Automatic"),
                "The official model did not start with the guided reasoning choices.");
            ProfileEffort.SelectedValue = "xhigh";
            CaptureProfile();
            BindingRequire(BuildProfile(draft, true).Text("reasoning_effort") == "xhigh",
                "An offered choice was not carried into the actual profile.");
            ProfileModel.Text = "gpt-5.1";
            BindingRequire(ProfileEffort.Items.Count == 5 && ChoiceId(ProfileEffort) == "" &&
                !BuildProfile(draft, true).ContainsKey("reasoning_effort"), "The previous effort leaked into another model.");
            ProfileModel.Text = "gpt-5.1-unknown";
            BindingRequire(ProfileEffort.Items.Count == 1 && !ProfileEffort.IsEnabled, "An unfamiliar model inherited guesses.");
            var service = ProfileEndpoint.Text;
            ProfileEndpoint.Text = "http://127.0.0.1:11111/v1";
            ProfileModel.Text = "gpt-5.4-mini";
            BindingRequire(ProfileEffort.Items.Count == 1, "An unrelated server inherited official model settings.");
            draft.Listings = JsonNode.Parse("""
                [{"id":"gpt-5.4-mini","capabilities":{"reasoning_efforts":["fast","custom"]},
                  "evidence":{"reasoning_efforts":{"status":"supported","source":"provider_metadata"}}}]
                """)!.AsArray();
            draft.CatalogueConnection = CatalogueIdentity(draft);
            RefreshReasoningSelection();
            ProfileEffort.SelectedValue = "custom";
            CaptureProfile();
            BindingRequire(ProfileEffort.Items.Count == 3 && BuildProfile(draft, true).Text("reasoning_effort") == "custom",
                "The picker lost the service's own options.");
            loadingProfile = true;
            try
            {
                ApplyDiscoveredCapabilities(draft, new JsonObject { ["capabilities"] = new JsonObject() });
                BindingRequire(ChoiceId(ProfileEffort) == "custom", "An empty detail response erased a valid catalogue choice.");
                ApplyDiscoveredCapabilities(draft, JsonNode.Parse("""
                    {"capabilities":{"reasoning_efforts":[]},"evidence":{"reasoning_efforts":{"status":"unsupported","source":"provider_metadata"}}}
                    """)!.AsObject());
                BindingRequire(ProfileEffort.Items.Count == 1 && ChoiceId(ProfileEffort) == "", "An explicit withdrawal was ignored.");
            }
            finally { loadingProfile = false; }
            ProfileModel.Text = "";
            ProfileEndpoint.Text = service;
        }
        finally { autoCapabilities.IsChecked = false; }
    }

    private static void VerifyIsolatedProviderKey()
    {
        var temp = Directory.CreateTempSubdirectory("GetItTaxed-CredentialProbe-");
        try
        {
            string id = Guid.NewGuid().ToString("N"), synthetic = Guid.NewGuid().ToString("N");
            byte[] plain = Encoding.UTF8.GetBytes(new JsonObject { ["other"] = "unused", [id] = synthetic }.ToJsonString());
            try
            {
                File.WriteAllBytes(Path.Combine(temp.FullName, "credentials.dpapi"),
                    ProtectedData.Protect(plain, null, DataProtectionScope.CurrentUser));
            }
            finally { CryptographicOperations.ZeroMemory(plain); }
            using var result = WindowsProviderKey.Read(temp.FullName, id);
            BindingRequire(result.IsReadOnly() && Reveal(result) == synthetic, "The isolated DPAPI read returned the wrong profile.");
            bool missing = false;
            try { using var unexpected = WindowsProviderKey.Read(temp.FullName, "missing"); }
            catch (InvalidOperationException) { missing = true; }
            BindingRequire(missing, "A missing credential unexpectedly resolved to a different profile.");
        }
        finally { temp.Delete(true); }
    }
}
