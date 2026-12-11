using Avalonia.Controls;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly ComboBox mlPackGroups = new(), mlPackSources = new(), mlAssetAlgorithms = new(), mlInstalledPacks = new();
    private readonly TextBox mlPackUrl = Input(), mlPackHash = Input(), mlAssetPath = Input(), mlAssetHash = Input(), mlAssetSource = Input(), mlAssetLicence = Input();
    private readonly TextBox mlProvisioningDetails = Readout(150);
    private readonly TextBlock mlProvisioningSummary = Hint("Check optional ML packs to see available choices for this computer."), mlProvisioningProgress = Hint("");
    private readonly TextBlock mlPackSourceDetails = Hint("");
    private readonly CheckBox mlPackConsent = Check("I trust this source and authorize the selected catalogue lookup, library or model change.");
    private bool MlProvisioningIdle => Idle && !localJobRunning && !savingSettings && !maintenanceBusy && !memoryBusy;

    private void BuildMlProvisioningPanel(Panel parent)
    {
        var panel = Section(parent, "Optional learning libraries and model files", "Get It Taxed checks the available algorithms and this computer's resources. Choose extra libraries only when they help your work. Local import works offline; downloads need your saved online permission and a trusted checksum.");
        Action(Row(panel), "Check suitable ML packs", RefreshMlProvisioningAsync, () => ready && !closing && !mlProvisioningReading);
        panel.Children.Add(mlProvisioningSummary); Field(panel, "Optional library group", mlPackGroups);
        mlPackGroups.SelectionChanged += (_, _) => ShowMlPackGroup();
        panel.Children.Add(new Expander { Header = "Benefits, availability and resource guidance", Content = mlProvisioningDetails });
        Field(panel, "Reviewed library or model download offered for this group", mlPackSources);
        mlPackSources.SelectionChanged += (_, _) => ShowMlPackSource();
        panel.Children.Add(mlPackSourceDetails);
        panel.Children.Add(mlPackConsent);
        panel.Children.Add(Hint("Libraries run with your account's permissions. No library, model or cloud service is installed or selected silently."));
        var primary = Row(panel);
        MlProvisioningAction(primary, "Find published ML packs", FindPublishedMlPacksAsync);
        MlProvisioningAction(primary, "Install selected library or model", InstallSuggestedMlPackAsync, () => mlPackSources.SelectedItem is MlPackSource);
        MlProvisioningAction(primary, "Import local ML pack…", ImportGuidedMlPackAsync);
        MlProvisioningAction(primary, "Import trusted library and model catalogue…", ImportMlCatalogueAsync);
        var custom = new StackPanel { Spacing = 6 };
        Field(custom, "Pack download URL", mlPackUrl); Field(custom, "Trusted SHA-256 (required for downloads, optional for local imports)", mlPackHash);
        MlProvisioningAction(Row(custom), "Download this ML pack", DownloadMlPackAsync);
        panel.Children.Add(new Expander { Header = "Use a publisher's URL and checksum", Content = custom });
        var assets = new StackPanel { Spacing = 6 };
        Field(assets, "Algorithm that needs local model files", mlAssetAlgorithms);
        FileField(assets, "Local model folder", mlAssetPath, true);
        Field(assets, "Trusted model-folder SHA-256 (optional)", mlAssetHash);
        Field(assets, "Declared model source URL (HTTPS, optional)", mlAssetSource);
        Field(assets, "Declared licence (required with source)", mlAssetLicence);
        MlProvisioningAction(Row(assets), "Use this local model folder", AdmitMlAssetAsync);
        MlProvisioningAction(Row(assets), "Evaluate declared local asset", EvaluateMlAssetAsync);
        assets.Children.Add(Hint("The app checks and fingerprints the chosen files. A hash recorded without a trusted expected hash identifies the files; it does not identify their publisher. Declared source and licence are user-supplied metadata. Evaluation checks only supported local encoder behavior; it cannot establish financial authority or real-world accuracy. Missing provenance remains explicit."));
        panel.Children.Add(new Expander { Header = "Add local model files for an algorithm", Content = assets });
        Field(panel, "Installed optional library pack", mlInstalledPacks);
        var maintenance = Row(panel);
        MlProvisioningAction(maintenance, "Remove selected optional pack", RemoveMlPackAsync, () => mlInstalledPacks.SelectedItem is MlInstalledPack);
        Action(maintenance, "Cancel ML pack operation", CancelMlProvisioningAsync, () => ready && !closing && mlProvisioningRunning);
        panel.Children.Add(mlProvisioningProgress);
    }
    private void MlProvisioningAction(Panel panel, string label, Func<Task> action, Func<bool>? extra = null) => Action(panel, label, action,
        () => MlProvisioningIdle && !mlProvisioningBusy && !mlProvisioningRunning && (extra?.Invoke() ?? true));
    private void RefreshMlProvisioningAvailability()
    {
        bool editable = MlProvisioningIdle && !mlProvisioningBusy && !mlProvisioningRunning;
        foreach (var control in new Control[] { mlPackGroups, mlPackSources, mlAssetAlgorithms, mlInstalledPacks, mlPackUrl, mlPackHash, mlAssetPath, mlAssetHash, mlAssetSource, mlAssetLicence, mlPackConsent }) control.IsEnabled = editable;
        mlPackGroups.IsEnabled = ready && !closing && !mlProvisioningReading;
        foreach (var (button, enabled) in actions) button.IsEnabled = !inFlightActions.Contains(button) && enabled();
    }
    private async Task<string?> ChooseMlCatalogueFileAsync() => (await PickFilesAsync("Choose a trusted ML pack catalogue", ["*.json"])).FirstOrDefault();
    private async Task OpenMlProvisioningAsync()
    {
        await NavigateAsync("Local models"); await RefreshMlProvisioningAsync(); mlPackGroups.BringIntoView();
    }
}
