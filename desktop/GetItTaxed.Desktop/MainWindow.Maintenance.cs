using System.Diagnostics;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Microsoft.Win32;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private bool maintenanceBusy;
    private bool pendingUpdateAvailable;
    private string? inspectedPackage;
    private long updateInspectionRevision;
    private DateTime lastUpdateCheckUtc = DateTime.MinValue;
    private DateTime nextUpdatePollUtc = DateTime.MinValue;
    private DateTime? automaticRestartUtc;
    private bool fetchingMandatoryUpdate;
    private readonly DispatcherTimer updateTimer = new() { Interval = TimeSpan.FromSeconds(15) };
    private bool CanRestartForAutomaticUpdate =>
        CanRunIdleOperation && !refreshingApp && !connecting && !comparingAcceptance &&
        !savingWorkspace && !wsRunning && !behaviorSaving && !flushingProviderEdits &&
        settingsWriteGate.CurrentCount > 0 && OwnedWindows.Count == 0;

    private void InitializeMaintenance()
    {
        if (installationProbe) return;
        updateTimer.Tick += async (_, _) => await MaybeCheckUpdatesAsync();
        updateTimer.Start();
        Closed += (_, _) => updateTimer.Stop();
    }

    private void RefreshMaintenanceAvailability()
    {
        bool enabled = CanRunIdleOperation;
        SaveUpdateSettingsButton.IsEnabled = enabled && !runningModelProbe;
        ManifestUrl.IsEnabled = enabled;
        PublisherKey.IsEnabled = enabled;
        AutomaticUpdateCheck.IsEnabled = false;
        AutomaticUpdateDownload.IsEnabled = false;
        CheckUpdatesButton.IsEnabled = enabled;
        DownloadUpdateButton.IsEnabled = enabled && pendingUpdateAvailable;
        ImportUpdateButton.IsEnabled = enabled;
        UpdatePackagePath.IsEnabled = enabled;
        InspectUpdateButton.IsEnabled = enabled && !string.IsNullOrWhiteSpace(UpdatePackagePath.Text);
        InstallUpdateButton.IsEnabled = enabled && inspectedPackage is not null;
        RollbackButton.IsEnabled = enabled;
        ExportDiagnosticsButton.IsEnabled = ready && !closing && !maintenanceBusy;
    }

    private void ResetUpdateInspection()
    {
        pendingUpdateAvailable = false;
        inspectedPackage = null;
        updateInspectionRevision++;
        UpdateStatus.Text = "";
        UpdateMore.Visibility = Visibility.Collapsed;
        RefreshMaintenanceAvailability();
    }

    private async void SaveUpdateSource_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(SaveUpdateSourceAsync, SaveUpdateSettingsButton);

    private Task SaveUpdateSourceAsync() => WithSettingsWriteAsync(async () =>
        {
            if (AuditOwnsWorkspace) throw new UserInputException("Finish or cancel the active audit before changing its update source.");
            string manifest = ManifestUrl.Text.Trim();
            if (manifest.Length > 0)
            {
                RequireHttpEndpoint(manifest, "Update manifest URL");
            }
            var snapshot = (JsonObject)settings.DeepClone();
            var update = snapshot["updates"] as JsonObject ?? new JsonObject();
            update["manifest_url"] = manifest;
            update["trusted_public_key"] = PublisherKey.Text.Trim();
            update["auto_check"] = AutomaticUpdateCheck.IsChecked is true;
            update["auto_download"] = AutomaticUpdateDownload.IsChecked is true;
            if (snapshot["updates"] is null)
            {
                snapshot["updates"] = update;
            }
            JsonObject reply = await RequestAsync("settings.save", new JsonObject { ["settings"] = snapshot });
            settings["updates"] = reply["settings"]?["updates"]?.DeepClone() ?? update.DeepClone();
            ManifestUrl.Text = settings["updates"].Text("manifest_url");
            PublisherKey.Text = settings["updates"].Text("trusted_public_key");
            AutomaticUpdateCheck.IsChecked = true;
            AutomaticUpdateDownload.IsChecked = true;
            ResetUpdateInspection();
            ShowNotice("Manual update source saved. Automatic updates always use the built-in publisher.");
        });

    private void UpdatePackage_Changed(object sender, TextChangedEventArgs args)
    {
        inspectedPackage = null;
        updateInspectionRevision++;
        if (UpdateStatus is not null && UpdateDetails is not null)
        {
            UpdateStatus.Text = "";
            UpdateMore.Visibility = Visibility.Collapsed;
            RefreshMaintenanceAvailability();
        }
    }

    private async void CheckUpdates_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RunMaintenanceAsync("Checking for updates…", async () =>
        {
            pendingUpdateAvailable = false;
            JsonObject response = await RequestAsync("updates.check");
            pendingUpdateAvailable = response.Flag("available");
            RenderUpdateResponse(response);
        }), CheckUpdatesButton);

    private async void DownloadUpdate_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RunMaintenanceAsync("Downloading and verifying the update package…", async () =>
        {
            JsonObject response = await RequestAsync("updates.download", timeout: TimeSpan.FromMinutes(30));
            string packagePath = response.Text("package_path");
            if (packagePath.Length == 0)
            {
                throw new EngineException("update_response", "The update engine did not provide a downloaded package path.");
            }
            UpdatePackagePath.Text = packagePath;
            await InspectPackageAsync();
        }), DownloadUpdateButton);

    private async void ImportUpdate_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            string original = UpdatePackagePath.Text;
            var dialog = new OpenFileDialog
            {
                Title = "Import a signed update package",
                Filter = "Get It Taxed updates|*.gitu|ZIP archives|*.zip|All files|*.*",
                CheckFileExists = true,
            };
            if (File.Exists(original.Trim()))
            {
                dialog.InitialDirectory = Path.GetDirectoryName(Path.GetFullPath(original.Trim()))!;
            }
            if (dialog.ShowDialog(this) is true)
            {
                UpdatePackagePath.Text = dialog.FileName;
                await RunMaintenanceAsync("Inspecting the update package…", InspectPackageAsync);
            }
        }, ImportUpdateButton);

    private async void InspectUpdate_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(() => RunMaintenanceAsync("Inspecting the update package…", InspectPackageAsync), InspectUpdateButton);

    private async Task InspectPackageAsync()
    {
        inspectedPackage = null;
        long revision = updateInspectionRevision;
        string path = RequireFile(UpdatePackagePath.Text, "Choose an existing update package.");
        JsonObject response = await RequestAsync("updates.inspect", new JsonObject { ["package_path"] = path },
            TimeSpan.FromMinutes(10));
        if (revision != updateInspectionRevision || !string.Equals(Path.GetFullPath(UpdatePackagePath.Text.Trim()), path, StringComparison.OrdinalIgnoreCase))
        {
            UpdateStatus.Text = "The package selection changed during inspection. Inspect the selected package again before installing.";
            return;
        }
        if (response.Flag("verified") && response.Flag("compatible"))
        {
            inspectedPackage = path;
        }
        RenderUpdateResponse(response);
    }

    private void RenderUpdateResponse(JsonObject response)
    {
        string version = response.Text("version");
        string message = UpdateSummary(response);
        string files = response.NumberText("files");
        UpdateStatus.Text = version.Length == 0 ? message : $"{version} · {message}";
        string notes = response.Text("release_notes");
        UpdateDetails.Text = string.Join(Environment.NewLine, new[]
        {
            $"Platform: {response.Text("platform", response["manifest"].Text("platform", response["release"].Text("platform", "see verified manifest")))}",
            $"Signature verified: {(response.Flag("verified") ? "yes" : "see inspection outcome")} · Compatible: {(response.Flag("compatible") ? "yes" : "see inspection outcome")}",
            files.Length > 0 ? $"Verified files: {files}" : "",
            notes,
        }.Where(line => line.Length > 0));
        UpdateMore.IsExpanded = false;
        UpdateMore.Visibility = UpdateDetails.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    // The automatic publisher channel carries no user settings or audit content.
    // Keep transfer in the background. Stage only with exclusive idle ownership.
    private async Task MaybeCheckUpdatesAsync()
    {
        if (installationProbe || !ready || closing || engine is null || fetchingMandatoryUpdate || maintenanceBusy) return;
        var client = engine;
        if (automaticRestartUtc is null)
        {
            if (DateTime.UtcNow < nextUpdatePollUtc) return;
            fetchingMandatoryUpdate = true;
            lastUpdateCheckUtc = DateTime.UtcNow;
            try
            {
                JsonObject result = await client.RequestAsync("updates.automatic.fetch", timeout: TimeSpan.FromMinutes(60));
                if (!ReferenceEquals(client, engine) || closing || !ready) return;
                nextUpdatePollUtc = DateTime.UtcNow.AddMinutes(15);
                if (result.Flag("ready"))
                {
                    automaticRestartUtc = DateTime.UtcNow.AddMinutes(1);
                    UpdateStatus.Text = $"Update {result.Text("version")} is ready. Save your changes. The app will restart automatically in one minute or after your active work finishes.";
                    ShowNotice(UpdateStatus.Text, applicationWide: true);
                }
                else if (result.Flag("recovery_hold") || UpdatePackagePath.Text.Length == 0)
                    UpdateStatus.Text = result.Text("message");
            }
            catch (Exception exception) when (IsUiException(exception))
            {
                if (!ReferenceEquals(client, engine) || closing) return;
                nextUpdatePollUtc = DateTime.UtcNow.AddMinutes(1);
                UpdateStatus.Text = "Automatic update will retry. " + UserMessage(exception);
            }
            finally { fetchingMandatoryUpdate = false; }
            return;
        }

        if (DateTime.UtcNow < automaticRestartUtc.Value || !CanRestartForAutomaticUpdate) return;
        try { await FlushProviderEditsAsync(); }
        catch (Exception exception) when (IsUiException(exception))
        {
            UpdateStatus.Text = "Waiting to save changes before restarting. " + UserMessage(exception);
            return;
        }
        if (!ReferenceEquals(client, engine) || !CanRestartForAutomaticUpdate || providerSaveTimer.IsEnabled) return;
        maintenanceBusy = true;
        RefreshAvailability();
        IsEnabled = false;
        try
        {
            UpdateStatus.Text = "Installing the verified update. The app will restart automatically.";
            JsonObject response = await client.RequestAsync("updates.automatic.install", timeout: TimeSpan.FromMinutes(15));
            await ActivateVersionAsync(response);
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (!ReferenceEquals(client, engine) || closing) return;
            // Another request may have won the engine's idle guard. Recheck the
            // signed release and cached package before making a fresh attempt.
            automaticRestartUtc = null;
            nextUpdatePollUtc = DateTime.UtcNow.AddMinutes(1);
            UpdateStatus.Text = "Automatic installation will retry. " + UserMessage(exception);
        }
        finally
        {
            maintenanceBusy = false;
            if (!closing) { IsEnabled = true; RefreshAvailability(); }
        }
    }

    private async void InstallUpdate_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            string? path = inspectedPackage;
            if (path is not null && ConfirmRestart("Install verified update",
                    "Get It Taxed will close and restart to apply the verified package. Continue?"))
            {
                await RunMaintenanceAsync("Staging the verified app update…", async () =>
                {
                    JsonObject response = await RequestAsync("updates.install", new JsonObject { ["package_path"] = path },
                        TimeSpan.FromMinutes(15));
                    await ActivateVersionAsync(response);
                });
            }
        }, InstallUpdateButton);

    private async void Rollback_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            if (ConfirmRestart("Restore previous version",
                    "Get It Taxed will close and restart using the previous installed version. Continue?"))
            {
                await RunMaintenanceAsync("Preparing the previous installed version…", async () =>
                {
                    JsonObject response = await RequestAsync("updates.rollback");
                    await ActivateVersionAsync(response);
                });
            }
        }, RollbackButton);

    private bool ConfirmRestart(string title, string message) =>
        MessageBox.Show(this, message, title, MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No)
            == MessageBoxResult.Yes;

    private async Task ActivateVersionAsync(JsonObject response)
    {
        if (!response.Flag("restart_required"))
        {
            RenderUpdateResponse(response);
            return;
        }
        string launcher = response.Text("activation_executable");
        var appDirectory = new DirectoryInfo(AppContext.BaseDirectory);
        string? installDirectory = appDirectory.Parent?.FullName;
        if (!string.Equals(appDirectory.Name, "app", StringComparison.OrdinalIgnoreCase) || installDirectory is null || launcher.Length == 0 ||
            !string.Equals(Path.GetFullPath(launcher), Path.Combine(installDirectory, "GetItTaxed.Launcher.exe"),
                StringComparison.OrdinalIgnoreCase) || !File.Exists(launcher))
        {
            throw new EngineException("update_activation", "The engine did not provide a valid installed update activator.");
        }

        var activation = new ProcessStartInfo(launcher)
        {
            WorkingDirectory = installDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        activation.ArgumentList.Add("--activate");
        await StopEngineAsync();
        try
        {
            using var child = Process.Start(activation)
                ?? throw new EngineException("update_activation", "Windows could not start the prepared update.");
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            SetDisconnected("Windows could not start the prepared update. Reconnect to continue using this version.");
            throw;
        }
        shutdownComplete = true;
        closing = true;
        DisposeCredentialDrafts();
        Close();
    }

    private async Task RunMaintenanceAsync(string message, Func<Task> operation)
    {
        RequireIdleOperation();
        maintenanceBusy = true;
        UpdateStatus.Text = message;
        UpdateMore.Visibility = Visibility.Collapsed;
        RefreshAvailability();
        try
        {
            await operation();
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            UpdateStatus.Text = UserMessage(exception);
            throw;
        }
        finally
        {
            maintenanceBusy = false;
            RefreshAvailability();
        }
    }

    private async void ExportDiagnostics_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            var dialog = new SaveFileDialog
            {
                Title = "Save redacted Get It Taxed diagnostics",
                Filter = "ZIP archives|*.zip",
                FileName = $"GetItTaxed-Diagnostics-{DateTime.Now:yyyyMMdd-HHmmss}.zip",
                DefaultExt = ".zip",
                AddExtension = true,
                OverwritePrompt = false,
            };
            if (dialog.ShowDialog(this) is true)
            {
                if (File.Exists(dialog.FileName))
                {
                    throw new UserInputException("Choose a new diagnostic filename.");
                }
                DiagnosticsStatus.Text = "Exporting redacted diagnostics…";
                try
                {
                    JsonObject response = await RequestAsync("diagnostics.export",
                        new JsonObject { ["output_path"] = dialog.FileName }, TimeSpan.FromMinutes(3));
                    DiagnosticsStatus.Text = $"Saved to {response.Text("output_path", dialog.FileName)}";
                }
                catch (Exception exception) when (IsUiException(exception))
                {
                    DiagnosticsStatus.Text = UserMessage(exception);
                    throw;
                }
            }
        }, ExportDiagnosticsButton);
}
