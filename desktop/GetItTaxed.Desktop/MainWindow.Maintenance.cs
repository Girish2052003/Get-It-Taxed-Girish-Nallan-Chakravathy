using System.Diagnostics;
using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Win32;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private bool maintenanceBusy;
    private bool pendingUpdateAvailable;
    private string? inspectedPackage;

    private void RefreshMaintenanceAvailability()
    {
        bool enabled = ready && !closing && !maintenanceBusy && !savingSettings;
        SaveUpdateSettingsButton.IsEnabled = enabled && !runningModelProbe;
        ManifestUrl.IsEnabled = enabled;
        PublisherKey.IsEnabled = enabled;
        CheckUpdatesButton.IsEnabled = enabled;
        DownloadUpdateButton.IsEnabled = enabled && pendingUpdateAvailable;
        ImportUpdateButton.IsEnabled = enabled;
        UpdatePackagePath.IsEnabled = enabled;
        InspectUpdateButton.IsEnabled = enabled && !string.IsNullOrWhiteSpace(UpdatePackagePath.Text);
        InstallUpdateButton.IsEnabled = enabled && inspectedPackage is not null;
        RollbackButton.IsEnabled = enabled;
        ExportDiagnosticsButton.IsEnabled = enabled;
    }

    private void ResetUpdateInspection()
    {
        pendingUpdateAvailable = false;
        inspectedPackage = null;
        UpdateStatus.Text = "";
        UpdateDetails.Visibility = Visibility.Collapsed;
        RefreshMaintenanceAvailability();
    }

    private async void SaveUpdateSource_Click(object sender, RoutedEventArgs args) =>
        await ExecuteUiAsync(async () =>
        {
            if (maintenanceBusy || savingSettings)
            {
                return;
            }
            string manifest = ManifestUrl.Text.Trim();
            if (manifest.Length > 0)
            {
                RequireHttpEndpoint(manifest, "Update manifest URL");
            }
            var snapshot = (JsonObject)settings.DeepClone();
            var update = snapshot["updates"] as JsonObject ?? new JsonObject();
            update["manifest_url"] = manifest;
            update["trusted_public_key"] = PublisherKey.Text.Trim();
            if (snapshot["updates"] is null)
            {
                snapshot["updates"] = update;
            }
            savingSettings = true;
            RefreshAvailability();
            try
            {
                JsonObject reply = await RequestAsync("settings.save", new JsonObject { ["settings"] = snapshot });
                settings["updates"] = reply["settings"]?["updates"]?.DeepClone() ?? update.DeepClone();
                ManifestUrl.Text = settings["updates"].Text("manifest_url");
                PublisherKey.Text = settings["updates"].Text("trusted_public_key");
                ResetUpdateInspection();
                ShowNotice("Update source saved.");
            }
            finally
            {
                savingSettings = false;
            }
        }, SaveUpdateSettingsButton);

    private void UpdatePackage_Changed(object sender, TextChangedEventArgs args)
    {
        inspectedPackage = null;
        if (UpdateStatus is not null && UpdateDetails is not null)
        {
            UpdateStatus.Text = "";
            UpdateDetails.Visibility = Visibility.Collapsed;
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
        string path = RequireFile(UpdatePackagePath.Text, "Choose an existing update package.");
        JsonObject response = await RequestAsync("updates.inspect", new JsonObject { ["package_path"] = path },
            TimeSpan.FromMinutes(10));
        if (response.Flag("verified") && response.Flag("compatible"))
        {
            inspectedPackage = path;
        }
        RenderUpdateResponse(response);
    }

    private void RenderUpdateResponse(JsonObject response)
    {
        string version = response.Text("version");
        string message = response.Text("message", "The update request completed.");
        string files = response.NumberText("files");
        UpdateStatus.Text = version.Length == 0 ? message : $"{version} · {message}";
        string notes = response.Text("release_notes");
        UpdateDetails.Text = string.Join(Environment.NewLine, new[]
        {
            files.Length > 0 ? $"Verified files: {files}" : "",
            notes,
        }.Where(line => line.Length > 0));
        UpdateDetails.Visibility = UpdateDetails.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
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
        string script = response.Text("activation_script");
        var appDirectory = new DirectoryInfo(AppContext.BaseDirectory);
        string? installDirectory = appDirectory.Parent?.FullName;
        if (!string.Equals(appDirectory.Name, "app", StringComparison.OrdinalIgnoreCase) || installDirectory is null || script.Length == 0 ||
            !string.Equals(Path.GetFullPath(script), Path.Combine(installDirectory, "activate-update.ps1"),
                StringComparison.OrdinalIgnoreCase) || !File.Exists(script))
        {
            throw new EngineException("update_activation", "The engine did not provide a valid installed update activator.");
        }

        string powershell = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
        var activation = new ProcessStartInfo(powershell)
        {
            WorkingDirectory = installDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        foreach (string argument in new[] { "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script })
        {
            activation.ArgumentList.Add(argument);
        }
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
        if (maintenanceBusy)
        {
            return;
        }
        maintenanceBusy = true;
        UpdateStatus.Text = message;
        UpdateDetails.Visibility = Visibility.Collapsed;
        RefreshMaintenanceAvailability();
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
