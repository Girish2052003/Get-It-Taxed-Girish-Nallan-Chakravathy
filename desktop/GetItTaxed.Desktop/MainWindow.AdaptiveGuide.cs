#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
#if !WINDOWS
    private readonly Button GuideToggle = new() { Content = "Help", VerticalAlignment = VerticalAlignment.Center };
    private readonly TextBlock VisualPageTitle = new() { Text = "Workspace", VerticalAlignment = VerticalAlignment.Center,
        TextWrapping = TextWrapping.Wrap, FontSize = 19, FontWeight = FontWeight.SemiBold, Margin = new Thickness(14, 0) };
    private readonly StackPanel GuidePanel = new() { IsVisible = false };
    private readonly WrapPanel DisplayActions = new();
#endif
    private bool guideOpen;
    private readonly TextBlock guideTip = new();
    private readonly Button guideNext = new();
    private string guideDestination = "Workspace";
    private string GuidePage =>
#if WINDOWS
        currentPage;
#else
        pageName;
#endif

    private string PageCaption(string page)
    {
        var words = LanguageForShell();
        return (page switch
        {
            "Connections" => "Connections",
            "Audit" => words.Audit, "History" => words.History, "Learning" => words.Learning,
            "Runtime" => words.Runtime, "Providers" => words.Providers, "Updates" => words.Updates,
            "Diagnostics" => words.Diagnostics, "Audit memory" => words.Memory, "Local models" => words.Models,
            _ => words.Workspace
        }).Replace("_", "");
    }

    private static string UpdateSummary(System.Text.Json.Nodes.JsonObject result)
    {
        if (result.Flag("verified") && result.Flag("compatible"))
            return "The publisher and files passed the checks. You can install and restart when you’re ready.";
        if (result.Flag("verified") && result.ContainsKey("available"))
            return result.Flag("available") ? "An update is available. Download it to check the files." : "You’re up to date.";
        return result.Text("message", "Check the update details before continuing.");
    }

    private void InitializeGuide()
    {
        var panel = WsCard(GuidePanel);
#if WINDOWS
        BuildChat(panel);
#else
        WsLabel(panel, "How to use this page", 17);
        guideTip.TextWrapping = TextWrapping.Wrap;
        panel.Children.Add(guideTip);
        var buttons = WsRow(panel);
        guideNext.Margin = new Thickness(0, 6, 8, 4);
        guideNext.Click += async (_, _) => await GuardWorkspaceAsync(() => NavigateBehaviorPageAsync(guideDestination));
        buttons.Children.Add(guideNext);
        WsButton(buttons, "Close help", () => { ResetGuide(); GuideToggle.Focus(); return Task.CompletedTask; });
        panel.Children.Add(behaviorSuggestionStatus);
        panel.Children.Add(behaviorSuggestions);
#endif
        WsButton(DisplayActions, "Text, colors and layout", async () =>
        {
            await NavigateBehaviorPageAsync("Workspace");
            OpenWorkspacePreferences();
        });
        GuideToggle.Click += (_, _) =>
        {
            if (guideOpen) { ResetGuide(); return; }
#if WINDOWS
            WelcomeGuide();
#else
            var (tip, next) = GuidePage switch
            {
                "Audit" => ("Choose a mode and your template. Select the folder with the records and a separate folder for reports. Start the audit, then review the results in Audit history.", "History"),
                "History" => ("Select a saved audit to see its reports. Check any missing or unclear entries before using the figures.", "Audit"),
                "Providers" => ("Choose a service, enter the connection details and test the model. Save it before starting an audit that uses AI.", "Runtime"),
                "Local models" => ("Install and start Ollama. Download a model or import your own files. To use different models for each step, open AI providers.", "Providers"),
                "Runtime" => ("Open Window and text size to change how the app looks. For offline work, keep internet access off. Save your changes before the next audit.", "Providers"),
                "Audit memory" => ("Select an entry to review it. To add an example, enter the company and open Past reports and backups.", "History"),
                "Learning" => ("Open Activity and privacy to choose what the app may remember. You can pause learning or clear saved choices here.", "Workspace"),
                "Updates" => ("Finish or stop any running audit. Check online or choose a saved update file. Review it before restarting. If an update fails, open Help & diagnostics.", "Diagnostics"),
                "Diagnostics" => ("Save a support file when something goes wrong. Check it before sharing it with anyone.", "Updates"),
                _ => ("Choose a file or folder and ask a question in your own words. For a report based on a template, choose New audit.", "Audit")
            };
            guideTip.Text = tip;
            guideDestination = next;
            guideNext.Content = "Open " + PageCaption(next);
            AdaptiveName(guideNext, "Open " + PageCaption(next));
#endif
            GuideToggle.Content = "Close help";
            AdaptiveName(GuideToggle, "Close help");
            guideOpen = true;
            WsVisible(GuidePanel, true);
            ApplyAdaptiveVisuals();
#if WINDOWS
            ContentScroller.ScrollToHome();
#else
            ContentScroller.Offset = default;
#endif
        };
        ResetGuide();
    }

    private void ResetGuide()
    {
        guideOpen = false;
        WsVisible(GuidePanel, false);
        VisualPageTitle.Text = PageCaption(GuidePage);
        GuideToggle.Content = "Ask guide";
        AdaptiveName(GuideToggle, "Help for " + VisualPageTitle.Text);
    }
}
