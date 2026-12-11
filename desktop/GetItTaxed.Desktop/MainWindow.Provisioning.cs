using Microsoft.Win32;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly ComboBox mlPackGroups = new(), mlPackSources = new(), mlAssetAlgorithms = new(), mlInstalledPacks = new();
    private readonly TextBox mlPackUrl = new(), mlPackHash = new(), mlAssetPath = new(), mlAssetHash = new(), mlAssetSource = new(), mlAssetLicence = new();
    private readonly TextBox mlProvisioningDetails = LearningTextBox(150, true);
    private readonly TextBlock mlProvisioningSummary = new() { Text = "Check optional ML packs to see available choices for this computer.", TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock mlProvisioningProgress = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock mlPackSourceDetails = new() { TextWrapping = TextWrapping.Wrap };
    private readonly CheckBox mlPackConsent = new() { Content = "I trust this source and authorize the selected catalogue lookup, library or model change." };
    private readonly List<(Button Button, Func<bool> Enabled)> mlProvisioningButtons = [];
    private bool MlProvisioningIdle => CanRunIdleOperation && !memoryBusy && !intelligenceBusy;

    private void InitializeMlProvisioning()
    {
        var panel = new StackPanel();
        panel.Children.Add(new TextBlock { Text = "Optional learning libraries and model files", Style = (Style)FindResource("CardTitle") });
        panel.Children.Add(new TextBlock { Text = "Get It Taxed checks the available algorithms and this computer's resources. Choose extra libraries only when they help your work. Local import works offline; downloads need your saved online permission and a trusted checksum.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        MlProvisioningButton(panel, "Check suitable ML packs", RefreshMlProvisioningAsync, () => ready && !closing && !mlProvisioningReading);
        panel.Children.Add(mlProvisioningSummary); LearningField(panel, "Optional library group", mlPackGroups);
        mlPackGroups.SelectionChanged += (_, _) => ShowMlPackGroup();
        panel.Children.Add(new Expander { Header = "Benefits, availability and resource guidance", Content = mlProvisioningDetails });
        LearningField(panel, "Reviewed library or model download offered for this group", mlPackSources);
        mlPackSources.SelectionChanged += (_, _) => ShowMlPackSource();
        panel.Children.Add(mlPackSourceDetails);
        panel.Children.Add(mlPackConsent);
        panel.Children.Add(new TextBlock { Text = "Libraries run with your account's permissions. No library, model or cloud service is installed or selected silently.", Style = (Style)FindResource("Hint"), TextWrapping = TextWrapping.Wrap });
        var primary = new WrapPanel(); panel.Children.Add(primary);
        MlProvisioningButton(primary, "Find published ML packs", FindPublishedMlPacksAsync, () => MlProvisioningReady);
        MlProvisioningButton(primary, "Install selected library or model", InstallSuggestedMlPackAsync, () => MlProvisioningReady && mlPackSources.SelectedItem is MlPackSource);
        MlProvisioningButton(primary, "Import local ML pack…", ImportGuidedMlPackAsync, () => MlProvisioningReady);
        MlProvisioningButton(primary, "Import trusted library and model catalogue…", ImportMlCatalogueAsync, () => MlProvisioningReady);
        var custom = new StackPanel();
        LearningField(custom, "Pack download URL", mlPackUrl); LearningField(custom, "Trusted SHA-256 (required for downloads, optional for local imports)", mlPackHash);
        MlProvisioningButton(custom, "Download this ML pack", DownloadMlPackAsync, () => MlProvisioningReady);
        panel.Children.Add(new Expander { Header = "Use a publisher's URL and checksum", Content = custom });
        var assets = new StackPanel();
        LearningField(assets, "Algorithm that needs local model files", mlAssetAlgorithms);
        LearningField(assets, "Local model folder", mlAssetPath);
        MlProvisioningButton(assets, "Choose model folder", () =>
        {
            var dialog = new OpenFolderDialog { Title = "Choose local model files" };
            if (dialog.ShowDialog(this) is true) mlAssetPath.Text = dialog.FolderName;
            return Task.CompletedTask;
        }, () => MlProvisioningReady);
        LearningField(assets, "Trusted model-folder SHA-256 (optional)", mlAssetHash);
        LearningField(assets, "Declared model source URL (HTTPS, optional)", mlAssetSource);
        LearningField(assets, "Declared licence (required with source)", mlAssetLicence);
        MlProvisioningButton(assets, "Use this local model folder", AdmitMlAssetAsync, () => MlProvisioningReady);
        MlProvisioningButton(assets, "Evaluate declared local asset", EvaluateMlAssetAsync, () => MlProvisioningReady);
        assets.Children.Add(new TextBlock { Text = "The app checks and fingerprints the chosen files. A hash recorded without a trusted expected hash identifies the files; it does not identify their publisher. Declared source and licence are user-supplied metadata. Evaluation checks only supported local encoder behavior; it cannot establish financial authority or real-world accuracy. Missing provenance remains explicit.", TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint") });
        panel.Children.Add(new Expander { Header = "Add local model files for an algorithm", Content = assets });
        LearningField(panel, "Installed optional library pack", mlInstalledPacks);
        var maintenance = new WrapPanel(); panel.Children.Add(maintenance);
        MlProvisioningButton(maintenance, "Remove selected optional pack", RemoveMlPackAsync, () => MlProvisioningReady && mlInstalledPacks.SelectedItem is MlInstalledPack);
        MlProvisioningButton(maintenance, "Cancel ML pack operation", CancelMlProvisioningAsync, () => ready && !closing && mlProvisioningRunning);
        panel.Children.Add(mlProvisioningProgress);
        ProvidersPage.Children.Add(new Border { Style = (Style)FindResource("Card"), Child = panel });
    }
    private bool MlProvisioningReady => MlProvisioningIdle && !mlProvisioningBusy && !mlProvisioningRunning;
    private void MlProvisioningButton(Panel panel, string label, Func<Task> action, Func<bool> enabled)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 5, 8, 5) };
        button.Click += async (_, _) => { Task operation = ExecuteUiAsync(action, button); if (installationProbe) aliaProbeAction = operation; await operation; };
        mlProvisioningButtons.Add((button, enabled)); panel.Children.Add(button);
    }
    private void RefreshMlProvisioningAvailability()
    {
        foreach (var control in new Control[] { mlPackGroups, mlPackSources, mlAssetAlgorithms, mlInstalledPacks, mlPackUrl, mlPackHash, mlAssetPath, mlAssetHash, mlAssetSource, mlAssetLicence, mlPackConsent }) control.IsEnabled = MlProvisioningReady;
        mlPackGroups.IsEnabled = ready && !closing && !mlProvisioningReading;
        foreach (var (button, enabled) in mlProvisioningButtons) button.IsEnabled = enabled();
    }
    private Task<string?> ChooseMlCatalogueFileAsync()
    {
        var dialog = new OpenFileDialog { Title = "Choose a trusted ML pack catalogue", Filter = "Pack catalogue|*.json" };
        return Task.FromResult(dialog.ShowDialog(this) is true ? dialog.FileName : null);
    }
    private async Task OpenMlProvisioningAsync()
    {
        await NavigateBehaviorPageAsync("Providers"); await RefreshMlProvisioningAsync(); mlPackGroups.BringIntoView();
    }
}
