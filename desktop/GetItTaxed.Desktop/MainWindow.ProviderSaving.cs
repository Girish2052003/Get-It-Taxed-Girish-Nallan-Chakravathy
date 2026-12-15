using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Input;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly DispatcherTimer providerSaveTimer = new() { Interval = TimeSpan.FromMilliseconds(850) };
    private Task providerWrite = Task.CompletedTask;
    private bool flushingProviderEdits;
    private bool providerRoleEdits;

    private void InitializeProviderSaving()
    {
        providerSaveTimer.Tick += async (_, _) => await SaveProviderEditsAsync();
        Closed += (_, _) => providerSaveTimer.Stop();
        ProfileKey.LostKeyboardFocus += (_, _) =>
        {
            if (currentProfile?.Edited == true && !loadingProfile && !savingSettings && !closing) providerSaveTimer.Start();
        };
        CloudChoice.Click += (_, _) => ProviderSaveStatus.Text = ProviderPermissionReminder();
    }

    private string ProviderPermissionReminder() =>
        CurrentNetworkMode != settings.Text("network_mode") || (AllowRemoteAi.IsChecked == true) != settings.Flag("allow_remote_ai")
            ? "Network permission changed. Choose Save settings to apply it." : "";

    private void ProviderSaveConfirmed()
    {
        ProviderLastSaved.Text = $"Last saved on this PC at {DateTime.Now:T}";
        ProviderSaveStatus.Text = ProviderPermissionReminder();
    }

    private void QueueProviderSave(bool rolesOnly = false)
    {
        // Programmatic loading and edits in other settings pages are independent.
        if (!ready || closing || loadingProfile || changingProfileChoices || savingSettings || !ProvidersPage.IsVisible) return;
        if (rolesOnly) providerRoleEdits = true;
        else if (currentProfile is { } draft) draft.Edited = true;
        providerSaveTimer.Stop();
        if (AuditOwnsWorkspace)
        {
            ProviderSaveStatus.Text = "Unsaved changes. Apply models explicitly to change an active audit.";
            return;
        }
        ProviderSaveStatus.Text = "Checking changes…";
        providerSaveTimer.Start();
    }

    // The timer survives navigation. Closing the window also waits for an
    // in-flight write or a debounced edit, without starting an audit switch.
    private async Task FlushProviderEditsAsync()
    {
        if (flushingProviderEdits) return;
        flushingProviderEdits = true;
        try
        {
            await providerWrite;
            if (providerSaveTimer.IsEnabled && CanRunIdleOperation) await SaveProviderEditsAsync();
        }
        finally { flushingProviderEdits = false; }
    }

    private Task SaveProviderEditsAsync()
    {
        if (providerWrite.IsCompleted) providerWrite = SaveProviderEditsCoreAsync();
        return providerWrite;
    }

    private async Task SaveProviderEditsCoreAsync()
    {
        providerSaveTimer.Stop();
        if (!ready || closing) return;
        if (AuditOwnsWorkspace)
        {
            ProviderSaveStatus.Text = "Unsaved changes. Apply models explicitly to change an active audit.";
            return;
        }
        if (!CanRunIdleOperation || refreshingApp || connecting || savingWorkspace || wsRunning || settingsWriteGate.CurrentCount == 0)
        {
            ProviderSaveStatus.Text = "Changes pending. Waiting for the current operation to finish.";
            providerSaveTimer.Start();
            return;
        }
        if (ProfileKey.IsKeyboardFocusWithin)
        {
            using var entry = ProfileKey.SecurePassword;
            if (entry.Length > 0 || currentProfile?.ReplacingKey == true)
            {
                ProviderSaveStatus.Text = "Finish entering the key, then leave the field to save.";
                return;
            }
        }

        // Keep invalid/incomplete drafts on screen. Save complete edits only,
        // preserving the engine's last accepted copy of all other profiles.
        var changed = new Dictionary<ProfileDraft, JsonObject>();
        string problem = "";
        var previousFocus = ProvidersPage.IsKeyboardFocusWithin ? Keyboard.FocusedElement : null;
        try
        {
            if (currentProfile?.Edited == true) CaptureProfile();
            foreach (var draft in profileDrafts.Where(p => p.Edited))
            {
                if (draft.ReviewAddress)
                {
                    problem = "Review the new address. Choose Find models, Test connection or Save settings to confirm it.";
                    continue;
                }
                try { changed.Add(draft, BuildProfile(draft, includeModelSettings: true)); }
                catch (UserInputException ex) { problem = UserMessage(ex); }
            }

            var profiles = new JsonArray();
            foreach (var draft in profileDrafts)
            {
                if (changed.TryGetValue(draft, out var updated)) profiles.Add(updated);
                else if (settings["profiles"].Entries().FirstOrDefault(p => p.Text("id") == draft.Id) is { } existing)
                    profiles.Add(existing.DeepClone());
            }
            var available = profiles.Entries().Select(p => p.Text("id")).ToHashSet(StringComparer.Ordinal);
            var roles = settings["roles"]?.DeepClone().AsObject() ?? new JsonObject();
            foreach (var (role, selector) in new[] { ("planner", PlannerRole), ("verifier", VerifierRole), ("repair", RepairRole) })
            {
                string selected = ChoiceId(selector);
                if (providerRoleEdits && (selected.Length == 0 || available.Contains(selected))) roles[role] = selected;
                else if (roles.Text(role).Length > 0 && !available.Contains(roles.Text(role))) roles[role] = "";
            }
            if (!JsonNode.DeepEquals(settings["profiles"], profiles) || !JsonNode.DeepEquals(settings["roles"], roles))
            {
                ProviderSaveStatus.Text = "Saving connection changes…";
                await WithSettingsWriteAsync(async () =>
                {
                    // Start with a fresh snapshot so a provider edit can never
                    // approve network access or copy other unsaved form values.
                    var latest = (await RequestAsync("settings.get"))["settings"]?.DeepClone().AsObject();
                    if (latest is null || !JsonNode.DeepEquals(latest["profiles"], settings["profiles"])
                        || !JsonNode.DeepEquals(latest["roles"], settings["roles"])
                        || latest.Text("network_mode") != settings.Text("network_mode")
                        || latest.Flag("allow_remote_ai") != settings.Flag("allow_remote_ai"))
                        throw new UserInputException("Saved connections changed elsewhere. Review your edits before saving.");
                    if (AuditOwnsWorkspace || closing) throw new UserInputException("Wait until the audit is idle, then save again.");
                    latest["profiles"] = profiles;
                    latest["roles"] = roles;
                    await SaveIndependentSettingsAsync(latest);
                    AcceptProviderEdits(changed.Keys);
                    ProviderSaveConfirmed();
                }, queueDiscovery: false);
            }
            else
            {
                foreach (var draft in changed.Keys) draft.Edited = false;
                ProviderSaveStatus.Text = ProviderPermissionReminder();
            }
            if (problem.Length > 0) ProviderSaveStatus.Text = "Draft not saved. " + problem;
            else providerRoleEdits = false;
        }
        catch (Exception ex) when (IsUiException(ex))
        {
            if (!closing) ProviderSaveStatus.Text = "Changes not saved. " + UserMessage(ex);
        }
        finally
        {
            foreach (var profile in changed.Values) profile.Remove("api_key");
            if (previousFocus is UIElement { IsVisible: true, IsEnabled: true } field && IsActive &&
                Keyboard.FocusedElement is null) field.Focus();
        }
    }

    private void AcceptProviderEdits(IEnumerable<ProfileDraft> changed)
    {
        // Do not reload the editor here. It owns the cursor, dropdowns,
        // incomplete drafts, catalogue and the most recent test result.
        loadingProfile = true;
        try
        {
            foreach (var draft in changed)
            {
                var saved = settings["profiles"].Entries().Single(p => p.Text("id") == draft.Id);
                draft.Original = saved.DeepClone().AsObject();
                draft.Edited = false;
                draft.Key?.Dispose();
                draft.Key = null;
                draft.ClearKey = draft.ReplacingKey = false;
                if (draft == currentProfile)
                {
                    ProfileKey.Clear();
                    ClearProfileKey.IsChecked = false;
                }
            }
            if (!ProfilePicker.Items.Cast<ProfileChoice>().SequenceEqual(ProfileChoices()))
            {
                ProfilePicker.ItemsSource = ProfileChoices().ToArray();
                ProfilePicker.SelectedValue = currentProfile?.Id;
                RefreshRoleChoices(ChoiceId(PlannerRole), ChoiceId(VerifierRole), ChoiceId(RepairRole));
            }
        }
        finally { loadingProfile = false; }
    }
}
