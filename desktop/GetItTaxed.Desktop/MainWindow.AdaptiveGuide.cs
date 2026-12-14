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
            "Audit" => words.Audit, "History" => words.History, "Learning" => words.Learning,
            "Runtime" => words.Runtime, "Providers" => words.Providers, "Updates" => words.Updates,
            "Diagnostics" => words.Diagnostics, "Audit memory" => words.Memory, "Local models" => words.Models,
            _ => words.Workspace
        }).Replace("_", "");
    }

    private void InitializeGuide()
    {
        var panel = WsCard(GuidePanel);
        WsLabel(panel, "How to use this page", 17);
        guideTip.TextWrapping = TextWrapping.Wrap;
        panel.Children.Add(guideTip);
        var buttons = WsRow(panel);
        guideNext.Margin = new Thickness(0, 6, 8, 4);
        guideNext.Click += async (_, _) => await GuardWorkspaceAsync(() => NavigateBehaviorPageAsync(guideDestination));
        buttons.Children.Add(guideNext);
#if !WINDOWS
        var support = WsButton(buttons, "Help & diagnostics", () =>
        {
            ResetGuide();
            diagnosticsGroup.IsExpanded = true;
            Avalonia.Threading.Dispatcher.UIThread.Post(() =>
            {
                diagnosticsGroup.Focus();
                diagnosticsGroup.BringIntoView();
            }, Avalonia.Threading.DispatcherPriority.Loaded);
            return Task.CompletedTask;
        });
#endif
        WsButton(buttons, "Close help", () => { ResetGuide(); GuideToggle.Focus(); return Task.CompletedTask; });
        panel.Children.Add(behaviorSuggestionStatus);
        panel.Children.Add(behaviorSuggestions);
        WsButton(DisplayActions, "Text, colors and layout", async () =>
        {
            await NavigateBehaviorPageAsync("Workspace");
            OpenWorkspacePreferences();
        });
        GuideToggle.Click += (_, _) =>
        {
            if (guideOpen) { ResetGuide(); return; }
            var (tip, next) = GuidePage switch
            {
                "Audit" => ("Choose a mode and your template. Select the folder with the records and a separate folder for reports. Start the audit, then review the results in Audit history.", "History"),
                "History" => ("Select a saved audit to see its reports. Check any missing or unclear entries before using the figures.", "Audit"),
                "Providers" => ("Choose a service, enter the connection details and test the model. Save it before starting an audit that uses AI.", "Runtime"),
                "Local models" => ("Choose a model that fits this computer. Download it or import your own file, then start the service.", "Providers"),
                "Runtime" => ("Open Window and text size to change how the app looks. For offline work, keep internet access off. Save your changes before the next audit.", "Providers"),
                "Audit memory" => ("Select a company before reviewing saved work. Check that the old information still applies to your new audit.", "History"),
                "Learning" => ("Open Activity and privacy to choose what the app may remember. You can pause learning or clear saved choices here.", "Workspace"),
                "Updates" => ("Finish or stop any running audit. Check for an update or choose a saved update file. Review it before restarting.", "History"),
                "Diagnostics" => ("Save a support file when something goes wrong. Check it before sharing it with anyone.", "Updates"),
                _ => ("Choose a file or folder and ask a question in your own words. For a report based on a template, choose New audit.", "Audit")
            };
            guideTip.Text = tip;
#if !WINDOWS
            WsVisible(support, GuidePage == "Updates");
#endif
            guideDestination = next;
            guideNext.Content = "Open " + PageCaption(next);
            AdaptiveName(guideNext, "Open " + PageCaption(next));
            GuideToggle.Content = "Close help";
            guideOpen = true;
            WsVisible(GuidePanel, true);
            ApplyAdaptiveVisuals();
#if WINDOWS
            ContentScroller.ScrollToTop();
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
        GuideToggle.Content = "Help";
        AdaptiveName(GuideToggle, "Help for " + VisualPageTitle.Text);
    }
}
