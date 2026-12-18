using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static string RunningVersion => typeof(App).Assembly.GetName().Version!.ToString(3);
    private string? requiredVersion;
    private bool recoveryHold, checkingPublisher, applyingMandatoryUpdate, reviewingUpdateDrafts;
    private string? launcherReadyEvent, launcherTarget, launcherResult;

    private void ReadLauncherHandoff()
    {
        static string? Take(string key)
        {
            string? value = Environment.GetEnvironmentVariable(key);
            Environment.SetEnvironmentVariable(key, null);
            return value;
        }
        // Never forward the launcher's one-time signal to the private engine or its children.
        string? name = Take("GETITTAXED_UPDATE_READY");
        if (name?.StartsWith(@"Local\GetItTaxed.UpdateReady.", StringComparison.Ordinal) == true && name.Length < 240)
            launcherReadyEvent = name;
        string? target = Take("GETITTAXED_UPDATE_TARGET");
        if (Version.TryParse(target, out var version)) launcherTarget = version.ToString();
        launcherResult = Take("GETITTAXED_UPDATE_RESULT");
    }

    private void CompleteLauncherHandoff(string engineVersion)
    {
        if (installationProbe) return;
        // The real desktop has loaded the user's settings. Never acknowledge a
        // smoke test, a stale engine, or the wrong version as a successful start.
        if (engineVersion != RunningVersion ||
            (launcherReadyEvent is not null && launcherTarget != RunningVersion))
            throw new EngineException("version_mismatch", "The desktop and engine versions do not match the update. Run the latest installer to repair the app.");
        if (launcherReadyEvent is string name)
        {
            try
            {
                using var signal = EventWaitHandle.OpenExisting(name);
                if (!signal.Set()) throw new InvalidOperationException();
            }
            catch (Exception ex) when (ex is WaitHandleCannotBeOpenedException || IsUiException(ex))
            {
                throw new EngineException("update_startup", "The installer could not confirm startup. Open Get It Taxed again.");
            }
            launcherReadyEvent = null;
        }
        if (launcherResult == "failed" || (launcherTarget is not null && launcherTarget != RunningVersion && launcherResult != "rolled_back"))
            ShowNotice($"Update {launcherTarget} did not finish. You are still running {RunningVersion}. Retry the update or run the latest installer.", error: true, applicationWide: true);
        else if (launcherResult == "rolled_back")
            ShowNotice($"The previous version was restored. You are running {RunningVersion}.", applicationWide: true);
        // The launcher alone can report 100% once the activation journal commits.
        else if (launcherTarget == RunningVersion)
            ShowNotice($"Get It Taxed {RunningVersion} is running.", applicationWide: true);
        launcherResult = launcherTarget = null;
    }

    private void ShowUpdatePanel(bool show)
    {
        VisualShell.IsEnabled = !show;
        UpdateCurtain.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
        RequiredUpdateBanner.Visibility = Visibility.Collapsed;
    }

    private void PublisherProgress(string step, string detail, int percent, bool indeterminate = false)
    {
        RequiredUpdateStep.Text = step;
        RequiredUpdateDetail.Text = detail;
        RequiredUpdateProgress.IsIndeterminate = indeterminate;
        RequiredUpdateProgress.Value = Math.Clamp(percent, 0, 100);
        RequiredUpdatePercent.Text = indeterminate ? "" : $"{RequiredUpdateProgress.Value:0}%";
    }

    private void ShowPublisherCheck()
    {
        ShowUpdatePanel(true);
        RequiredUpdateTitle.Text = "Checking for updates";
        RequiredUpdateVersions.Text = $"Get It Taxed {RunningVersion}";
        RequiredUpdateButton.Visibility = ReviewUpdateDraftsButton.Visibility = Visibility.Collapsed;
        PublisherProgress("Checking the publisher’s signed update list", "Your audit files stay on this computer.", 0, true);
    }

    private void PublisherFailure(string message)
    {
        ShowUpdatePanel(true);
        RequiredUpdateTitle.Text = "Update paused";
        RequiredUpdateVersions.Text = $"Running {RunningVersion}   →   Required {requiredVersion}";
        RequiredUpdateButton.Content = ready && engine is not null ? "Try again" : "Reconnect";
        RequiredUpdateButton.Visibility = Visibility.Visible;
        ReviewUpdateDraftsButton.Visibility = Visibility.Collapsed;
        PublisherProgress("The new version has not started", message, (int)RequiredUpdateProgress.Value);
        FocusUpdateAction();
    }

    private void FocusUpdateAction()
    {
        // The scroll viewer creates its presentation tree on first layout.
        // Give keyboard users the action as soon as the curtain is displayed.
        UpdateCurtain.UpdateLayout();
        RequiredUpdateButton.Focus();
    }

    private bool HasUpdateDrafts => wsDirty || visualPreview is not null || AssistantSettingsDraft();

    private void ShowRequiredUpdate()
    {
        if (!IsVisible && !installationProbe && !closing) RestoreDesktop();
        ShowUpdatePanel(true);
        RequiredUpdateTitle.Text = "Update required";
        RequiredUpdateVersions.Text = $"Running {RunningVersion}   →   Required {requiredVersion}";
        RequiredUpdateButton.Content = recoveryHold ? "Try again" : "Download and install";
        RequiredUpdateButton.Visibility = Visibility.Visible;
        bool draft = HasUpdateDrafts;
        ReviewUpdateDraftsButton.Visibility = draft ? Visibility.Visible : Visibility.Collapsed;
        string details = recoveryHold
            ? "The previous update was interrupted or rolled back. Retry to continue, or run the latest installer."
            : "Install this signed update to continue. Get It Taxed will verify the files, back up your data and restart automatically.";
        if (draft) details += " Save your changes first to avoid losing unsaved settings on restart.";
        PublisherProgress(recoveryHold ? $"Still running {RunningVersion}" : "Ready to download", details, 0);
        FocusUpdateAction();
    }

    private void WaitForUpdateWindow()
    {
        // Keep cancellation, saving and emergency disconnection accessible while
        // a running job owns the user's workspace. The engine blocks new starts.
        ShowUpdatePanel(false);
        RequiredUpdateBanner.Visibility = Visibility.Visible;
        RequiredUpdateHint.Text = reviewingUpdateDrafts
            ? $"Update {requiredVersion} is required. Finish saving changes, then view the update."
            : $"Update {requiredVersion} is required. Finish your current work before installation.";
        ResumeUpdateButton.IsEnabled = CanRestartForAutomaticUpdate;
    }

    private void OfferUpdateWhenIdle()
    {
        if (requiredVersion is null || checkingPublisher || applyingMandatoryUpdate || closing ||
            !ready || UpdateCurtain.Visibility == Visibility.Visible) return;
        if (CanRestartForAutomaticUpdate && (!reviewingUpdateDrafts || !HasUpdateDrafts))
        {
            reviewingUpdateDrafts = false;
            ShowRequiredUpdate();
        }
        else WaitForUpdateWindow();
    }

    private void ReviewUpdateDrafts_Click(object sender, RoutedEventArgs args)
    {
        reviewingUpdateDrafts = true;
        WaitForUpdateWindow();
    }

    private void ResumeUpdate_Click(object sender, RoutedEventArgs args)
    {
        reviewingUpdateDrafts = false;
        OfferUpdateWhenIdle();
    }

    private async Task MaybeCheckUpdatesAsync(bool manual = false, bool startup = false)
    {
        if (installationProbe || !ready || connecting || closing || engine is null || checkingPublisher || applyingMandatoryUpdate || maintenanceBusy) return;
        if (!manual && !startup && requiredVersion is not null) { OfferUpdateWhenIdle(); return; }
        if (!manual && !startup && DateTime.UtcNow < nextUpdatePollUtc) return;
        var client = engine;
        checkingPublisher = true;
        lastUpdateCheckUtc = DateTime.UtcNow;
        PublisherCheckStatus.Text = "Checking the official update channel…";
        RefreshMaintenanceAvailability();
        try
        {
            var result = await client.RequestAsync("updates.automatic.check", timeout: TimeSpan.FromSeconds(30));
            if (!ReferenceEquals(client, engine) || closing || !ready) return;
            nextUpdatePollUtc = DateTime.UtcNow.AddMinutes(15);
            if (result.Flag("available"))
            {
                requiredVersion = result.Text("version");
                recoveryHold = result.Flag("recovery_hold");
                PublisherCheckStatus.Text = $"Update {requiredVersion} is required.";
                if (CanRestartForAutomaticUpdate) ShowRequiredUpdate();
                else WaitForUpdateWindow();
            }
            else
            {
                requiredVersion = null;
                ShowUpdatePanel(false);
                PublisherCheckStatus.Text = $"Get It Taxed {RunningVersion} is up to date. Checked at {DateTime.Now:t}.";
            }
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (!ReferenceEquals(client, engine) || closing) return;
            nextUpdatePollUtc = DateTime.UtcNow.AddMinutes(1);
            PublisherCheckStatus.Text = (requiredVersion is null
                ? "Update check failed. Retrying in one minute. "
                : "This update is still required. Choose Try again to check the publisher. ") + UserMessage(exception);
            // The engine also checks a cached, signed requirement while offline.
            // A transient failure must never dismiss an already known requirement.
            if (requiredVersion is null) ShowUpdatePanel(false);
            else PublisherFailure(PublisherCheckStatus.Text);
        }
        finally
        {
            checkingPublisher = false;
            if (!closing) RefreshMaintenanceAvailability();
        }
    }

    private void ApplyUpdateProgress(JsonObject data)
    {
        string message = data.Text("message");
        int percent = Math.Clamp(data.Number("percent"), 0, 90);
        bool unknown = data.Flag("indeterminate");
        if (applyingMandatoryUpdate)
        {
            string step = data.Text("stage") switch
            {
                "check" => "Checking the publisher",
                "download" => "Downloading files",
                "verify" or "inspect" => "Verifying the signed package",
                "ready" => "Download verified",
                "stage" => "Preparing the new version",
                "backup" => "Backing up your data",
                "activate" => "Restarting Get It Taxed",
                _ => "Updating Get It Taxed"
            };
            PublisherProgress(step, message, percent, unknown);
        }
        else if (maintenanceBusy) UpdateStatus.Text = unknown ? message : $"{percent}% · {message}";
    }

    private async void RequiredUpdate_Click(object sender, RoutedEventArgs args)
    {
        if (installationProbe || checkingPublisher || applyingMandatoryUpdate || closing || requiredVersion is null) return;
        if (!ready || engine is null)
        {
            ShowPublisherCheck();
            await ConnectAsync();
            return;
        }
        if (!CanRestartForAutomaticUpdate) { WaitForUpdateWindow(); return; }
        var client = engine;
        applyingMandatoryUpdate = true;
        RequiredUpdateButton.Visibility = ReviewUpdateDraftsButton.Visibility = Visibility.Collapsed;
        RequiredUpdateTitle.Text = "Updating Get It Taxed";
        PublisherProgress("Checking the signed update", "Keep this window open. The app will restart automatically.", 0, true);
        try
        {
            await FlushProviderEditsAsync();
            if (!CanRestartForAutomaticUpdate || providerSaveTimer.IsEnabled)
            {
                WaitForUpdateWindow();
                return;
            }
            maintenanceBusy = true;
            RefreshAvailability();
            JsonObject response = await client.RequestAsync("updates.automatic.fetch",
                new JsonObject { ["retry"] = true }, TimeSpan.FromMinutes(60));
            if (closing || !ReferenceEquals(client, engine)) return;
            if (!response.Flag("ready"))
                throw new EngineException("update_not_ready", response.Text("message", "The signed update is unavailable. Try again."));
            requiredVersion = response.Text("version", requiredVersion);
            RequiredUpdateVersions.Text = $"Running {RunningVersion}   →   Required {requiredVersion}";
            var staged = await client.RequestAsync("updates.automatic.install", timeout: TimeSpan.FromMinutes(30));
            if (!staged.Flag("restart_required") || staged.Text("version") != requiredVersion)
                throw new EngineException("update_not_staged", "The installed files are not ready. Retry the update.");
            PublisherProgress("Restarting Get It Taxed", "The launcher will start and check the new version.", 90);
            await System.Windows.Threading.Dispatcher.Yield(DispatcherPriority.Background);
            await ActivateVersionAsync(staged);
        }
        catch (Exception exception) when (IsUiException(exception))
        {
            if (!closing) PublisherFailure(UserMessage(exception));
        }
        finally
        {
            maintenanceBusy = applyingMandatoryUpdate = false;
            if (!closing) RefreshAvailability();
        }
    }
}
