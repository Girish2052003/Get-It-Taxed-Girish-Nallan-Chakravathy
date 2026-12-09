using Avalonia.Controls;
using System.Diagnostics;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly TextBox updateUrl = Input(), publisherKey = Input(), updatePackage = Input(), updateDetails = Readout();
    private readonly CheckBox updateAutoCheck = Check("Check the signed update feed automatically");
    private readonly CheckBox updateAutoDownload = Check("Download and verify available updates automatically while idle");
    private readonly TextBlock updateStatus = Hint("Online and offline updates verify the pinned publisher signature, file hashes and installed architecture before activation.");
    private bool maintenanceBusy, updateAvailable;
    private string? inspectedPackage;
    private DateTime lastUpdateCheck = DateTime.MinValue;
    private string automaticDownloadIdentity = "";
    private long updateInspectionRevision;
    private void BuildUpdatesPage()
    {
        var page = Page("Updates", "Software updates and recovery", "Use signed online releases or import a signed package offline. Updates preserve local settings, protected credentials, audit history and memory; active audits must finish or stop first.");
        var source = Section(page, "Publisher update source");
        Field(source, "Signed update feed URL", updateUrl); Field(source, "Pinned publisher public key", publisherKey); source.Children.Add(updateAutoCheck); source.Children.Add(updateAutoDownload);
        source.Children.Add(Hint("Saved automatic preferences run in online mode while the application is idle, at most every six hours. Activation always requires your separate install-and-restart action."));
        Action(Row(source), "Save update source", SaveUpdateSourceAsync, () => Idle && !localJobRunning && !maintenanceBusy && !savingSettings);
        var update = Section(page, "Download or import a signed release");
        var buttons = Row(update);
        MaintenanceAction(buttons, "Check for updates", async () =>
        {
            var result = await RequestAsync("updates.check"); updateAvailable = result.Flag("available"); RenderUpdate(result);
        });
        MaintenanceAction(buttons, "Download available release", async () =>
        {
            var result = await RequestAsync("updates.download", timeout: TimeSpan.FromMinutes(30));
            if (result.Text("package_path").Length == 0) throw new InvalidOperationException("The engine did not return the downloaded package.");
            updatePackage.Text = result.Text("package_path"); await InspectUpdateAsync();
        }, () => updateAvailable);
        MaintenanceAction(buttons, "Import signed package…", async () =>
        {
            string[] files = await PickFilesAsync("Import a signed update package", ["*.gitu", "*.zip"]); if (files.Length == 0) return;
            updatePackage.Text = files[0]; await InspectUpdateAsync();
        });
        Field(update, "Local signed update package", updatePackage);
        updatePackage.TextChanged += (_, _) => { updateInspectionRevision++; inspectedPackage = null; RefreshActions(); };
        var activation = Row(update);
        MaintenanceAction(activation, "Inspect package", InspectUpdateAsync);
        MaintenanceAction(activation, "Install verified release and restart", async () =>
        {
            string path = inspectedPackage ?? throw new InvalidOperationException("Inspect the package successfully first.");
            if (!await ConfirmAsync("Install verified update?", "Get It Taxed will close and restart to activate this verified release. Local user data remains in its separate application-data folder.")) return;
            var result = await RequestAsync("updates.install", new JsonObject { ["package_path"] = path }, TimeSpan.FromMinutes(15));
            await ActivateVersionAsync(result);
        }, () => inspectedPackage is not null);
        MaintenanceAction(activation, "Roll back and restart", async () =>
        {
            if (!await ConfirmAsync("Roll back the application?", "Restore the previous available application version and restart? Current user settings and audit history remain retained.")) return;
            await ActivateVersionAsync(await RequestAsync("updates.rollback", timeout: TimeSpan.FromMinutes(10)));
        });
        update.Children.Add(updateStatus); update.Children.Add(updateDetails);
        var diagnostics = Section(page, "Local diagnostics", "Diagnostic export is optional and stays on your computer. The engine excludes client source contents, workbook instructions and credentials.");
        Action(Row(diagnostics), "Export diagnostics…", ExportDiagnosticsAsync);
    }
    private void MaintenanceAction(Panel panel, string label, Func<Task> operation, Func<bool>? condition = null) => Action(panel, label, async () =>
    {
        maintenanceBusy = true; RefreshActions();
        try { await operation(); } finally { maintenanceBusy = false; RefreshActions(); }
    }, () => Idle && !localJobRunning && !maintenanceBusy && (condition?.Invoke() ?? true));
    private async Task InspectUpdateAsync()
    {
        inspectedPackage = null;
        long revision = updateInspectionRevision;
        string path = RequireFile(updatePackage, "signed update package");
        var result = await RequestAsync("updates.inspect", new JsonObject { ["package_path"] = path }, TimeSpan.FromMinutes(10));
        if (revision != updateInspectionRevision || !string.Equals(Path.GetFullPath(Text(updatePackage)), path,
            OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal))
        { updateStatus.Text = "The package selection changed during inspection. Inspect the currently selected package before installing."; return; }
        if (result.Flag("verified") && result.Flag("compatible")) inspectedPackage = path;
        RenderUpdate(result);
    }
    private Task SaveUpdateSourceAsync() => WithSettingsWriteAsync(async () =>
    {
        var snapshot = (JsonObject)settings.DeepClone();
        snapshot["updates"] = new JsonObject { ["manifest_url"] = Text(updateUrl), ["trusted_public_key"] = Text(publisherKey),
            ["auto_check"] = updateAutoCheck.IsChecked is true, ["auto_download"] = updateAutoDownload.IsChecked is true };
        var response = await RequestAsync("settings.save", new JsonObject { ["settings"] = snapshot });
        settings = (JsonObject)(response["settings"]?.DeepClone() ?? throw new InvalidOperationException("Saved settings were not returned."));
        inspectedPackage = null; updateInspectionRevision++; updateAvailable = false; lastUpdateCheck = DateTime.MinValue; automaticDownloadIdentity = "";
        ShowNotice("Publisher update source saved. Provider drafts remain available for their separate Save action.");
    });
    private void RenderUpdate(JsonObject result)
    {
        updateStatus.Text = result.Text("version") + " " + result.Text("message", "The update request completed.") +
            "\nPlatform: " + result.Text("platform", result["release"].Text("platform", result["manifest"].Text("platform", "see verified metadata below"))) +
            " · Signature verified: " + (result.Flag("verified") ? "yes" : "see inspection outcome") + " · Compatible: " + (result.Flag("compatible") ? "yes" : "see inspection outcome");
        updateDetails.Text = result.ToJsonString(JsonFields.Indented);
    }
    private async Task MaybeCheckUpdatesAsync()
    {
        if (!Idle || maintenanceBusy || localJobRunning || savingSettings || settings.Text("network_mode") != "online" ||
            !settings["updates"].Flag("auto_check") || DateTime.UtcNow - lastUpdateCheck < TimeSpan.FromHours(6)) return;
        lastUpdateCheck = DateTime.UtcNow; maintenanceBusy = true; RefreshActions();
        try
        {
            var result = await RequestAsync("updates.check"); updateAvailable = result.Flag("available"); RenderUpdate(result);
            string identity = result.Text("version") + "\n" + settings["updates"].Text("manifest_url");
            if (Idle && !localJobRunning && updateAvailable && settings["updates"].Flag("auto_download") && automaticDownloadIdentity != identity)
            {
                var package = await RequestAsync("updates.download", timeout: TimeSpan.FromMinutes(30));
                if (package.Text("package_path").Length == 0) throw new InvalidOperationException("The engine did not return the downloaded package.");
                updatePackage.Text = package.Text("package_path"); await InspectUpdateAsync();
                if (!string.Equals(inspectedPackage, Path.GetFullPath(package.Text("package_path")),
                    OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal)) return;
                automaticDownloadIdentity = identity;
                ShowNotice("A signed update has been downloaded and inspected. Open Updates when you are ready to install and restart.");
            }
        }
        catch (Exception exception) { updateStatus.Text = "Automatic update check: " + SafeMessage(exception); }
        finally { maintenanceBusy = false; RefreshActions(); }
    }
    private async Task ActivateVersionAsync(JsonObject result)
    {
        if (!result.Flag("restart_required")) { RenderUpdate(result); return; }
        string activator = result.Text("activation_executable");
        var app = new DirectoryInfo(AppContext.BaseDirectory);
        string? root = app.Parent?.FullName;
        string filename = OperatingSystem.IsWindows() ? "GetItTaxed.Launcher.exe" : "GetItTaxed";
        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (!string.Equals(app.Name, "app", comparison) || root is null || activator.Length == 0 ||
            !string.Equals(Path.GetFullPath(activator), Path.Combine(root, filename), comparison) || !File.Exists(activator))
            throw new InvalidOperationException("The engine did not provide the installed application update activator.");
        var start = new ProcessStartInfo(activator) { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true };
        start.ArgumentList.Add("--activate");
        await StopEngineAsync();
        try { using var process = Process.Start(start) ?? throw new InvalidOperationException("The prepared update could not be started."); }
        catch { connection.Text = "Update activation could not start. Reconnect to continue using this version."; throw; }
        closing = true; ClearProfileSecrets(); AllowClose(); Close();
    }
}
