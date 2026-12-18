using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;
using System.Windows.Documents;
using System.Windows.Input;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record Walkthrough(string Title, string Page, string Question, string Keywords, params string[] Steps);
    private static readonly Walkthrough[] Topics =
    [
        new("Ask about a file", "Workspace", "How do I add data?", "workspace file files folder spreadsheet question data analyze analyse rows excel count upload attach",
            "Choose Add file or Add folder. Workspace is for quick questions about your records.",
            "Choose a question such as Count rows, or write your own. Choose Send.",
            "Check the result and its source. Open Past questions to return to an earlier answer."),
        new("Start an audit", "Audit", "How do I start an audit?", "start audit new template master source folder workbook annexures run begin",
            "Open Template audit. Choose Local rules for your first check without an AI account.",
            "Choose your report template and source folder. For local checks, select Row 1 has column names only if every plain source sheet starts with labels and no transactions.",
            "Pick a separate folder for reports. Open More file options only for extra folders, linked sheets or template changes.",
            "Start the audit. Open Audit history to check anything missing or unclear before using the figures."),
        new("Review reports", "History", "Where are my reports?", "history report reports output results pause resume stop cancel continue progress missing errors evidence partial unresolved findings",
            "Find the audit by template, date, mode or status. Select it and choose View details.",
            "Choose Open Excel results or Open partial results. The Audit status tab lists gaps. With multiple branches, open the links on Start here. Check the source before relying on the figures.",
            "For a paused audit, fix the issue shown, then choose Resume audit. The original mode and limits still apply."),
        new("Manage audit history", "History", "Can I remove a run?", "remove delete clear erase history list search find filter",
            "In Audit history, search for your audit. Choose View details to check the selected run before removing anything.",
            "Choose Remove selected audit for one run. Clear all audit history affects every run. Review the confirmation carefully.",
            "Removal is permanent. It erases the app’s checkpoints and evidence copies. Choose Keep audits to cancel."),
        new("Try a sample", "Audit", "Can I try a sample?", "sample demo test tutorial practice beginner example",
            "Choose Run offline sample in Template audit. It uses practice data and needs no API key.",
            "Open Audit history to review the sample and its findings. Use Start audit when you’re ready to choose your own files.",
            "To try your saved AI models, choose Test configured models. Your provider may charge for that separate test."),
        new("Connect ChatGPT or Codex", "Connections", "How do I connect ChatGPT?", "chatgpt codex mcp plugin assistant access pairing disconnect",
            "Open Connections and review what you want to share. You can allow access without choosing any audit files.",
            "Choose Connect ChatGPT and approve this PC in the correct account. For local Codex, choose Open Codex setup instead.",
            "Ask your chosen plugin to list audit modes. Check the last successful call under that connection. Use Pause or Disconnect here to stop access."),
        new("Connect AI", "Providers", "How do I connect AI?", "connect setup activate enable online provider openai open ai claude gemini deepseek kimi qwen key api password token service",
            "Choose the company that issued your API key. Check that the address belongs to that service. A chat subscription alone may not include API access.",
            "Enable internet for model lists if asked. Paste the key only in the API key box. Choose Find models.",
            "Choose a model. Use it for every step if you want a single setup. Allow sharing only if the selected online services may receive audit data.",
            "Complete connections save automatically when idle. Use Save settings for permission changes. Choose Test connection before using the model."),
        new("Manage a saved key", "Providers", "How can I change my key?", "replace saved show reveal remove hidden masked key credentials",
            "In Connect AI, pick your saved connection. Verify the service and address before editing its key.",
            "Use Replace key to enter a new one. Use Show for 15 seconds only when your screen is private.",
            "Check the save status. Keep all keys out of chat and support messages."),
        new("Set up local AI", "Local models", "Can I run AI offline?", "local offline ollama pc computer gguf zip install import runtime download weights memory private",
            "Install Ollama with internet enabled, or import a trusted Ollama ZIP. Then choose Start Ollama.",
            "Choose a size and Download model, or enter a name and import your GGUF files. Download size is different from the memory needed to run it.",
            "Refresh models. Open Which model fits this computer? to compare installed choices. Select a model and choose Use for every audit step.",
            "Test the model with a sample. You can now use either AI mode without sending the audit to an online service."),
        new("Privacy and internet", "Runtime", "What can leave my PC?", "network settings internet consent share privacy remote allowed blocked permission cloud disable",
            "Open Settings. Use Offline to keep model connections on this PC. Choose Private network only for a server on your network.",
            "Online allows model lists. Tick the sharing box only if online services may receive audit data. Signed app updates check online separately."),
        new("Audit memory", "Audit memory", "Can I reuse a method?", "remember methods corrections mappings examples company prior past reports audit memory",
            "Choose what the app may remember and save your choice. Select a company for examples specific to that company.",
            "Open Past reports and backups to add examples. Review a saved method before approving or correcting it. Each audit checks current figures."),
        new("Learning controls", "Learning", "How do I pause learning?", "learning pause forget rating feedback algorithms train training models alia suggestions activity",
            "Open Activity and privacy in Learning. Choose Pause ALIA to pause learning.",
            "For individual choices, open Learning settings. Review the scope and choose Save learning preferences.",
            "Review past choices, give feedback or inspect saved models. Use Private backups before clearing anything."),
        new("Update the app", "Updates", "How do I update?", "update upgrade version package rollback undo restart gitu online install download",
            "Signed app updates install automatically. Save your changes when the notice appears. The app waits for current work to finish before restarting.",
            "For an offline update, choose Import package and inspect the file. Stop if any publisher or file check fails.",
            "If the new version gives you trouble, open Updates and choose Undo last update."),
        new("Get support", "Diagnostics", "How do I get help?", "diagnostics support crash problem bug stuck error log help broken",
            "Try Refresh or press Ctrl+R. Read the next step shown with the warning.",
            "If you still need help, save a support file under Help & diagnostics. Check it for private information before sharing."),
        new("Compare modes", "Audit", "Which mode fits?", "mode modes deterministic hybrid agentic agent agents difference choose led assisted rules three",
            "Local rules checks the records on your PC. No AI account is needed. You review unclear items.",
            "With AI help starts with rules and can ask a model about unclear items. Without a model, those items wait for your review.",
            "AI-led lets a model plan the work. Connect AI or set up AI on this PC first. The app still checks the figures."),
        new("Fix model discovery", "Providers", "Why is the list empty?", "find models discover discovery empty blank stale failed rejected unauthorized list unavailable connection 401 403 429",
            "Check the service name and address. For OpenAI choose the OpenAI button. A local address such as 127.0.0.1 points to your PC.",
            "Enable internet for an online service. Enter the key for that service and choose Find models. You can leave the model blank for this step.",
            "If access is refused, check the key and account permissions. If the list is unavailable, check your provider’s limits or enter a model name it documents."),
        new("Thinking and cost", "Providers", "What affects cost?", "effort reasoning thinking cost token budget price length spending limits temperature",
            "In Connect AI, pick your model. Leave thinking on Automatic or choose a listed level. Lower levels can be quicker and cost less.",
            "If a reply ran out of room, select a larger supported reply length or a model with more room. Choose models for this audit, then resume. Repeating unchanged settings may leave it paused.",
            "For a whole audit, open Settings and Time and usage limits. Presets save immediately for future audits. Cost depends on the provider and model."),
        new("Customize workspace", "Workspace", "Can I change the look?", "theme dark light customize colour color text size appearance zoom profile layout slider sidebar font fonts themes pace scroll scrolling speed",
            "Open Customize workspace, then Appearance. Choose a quick theme or installed font. System follows Windows.",
            "Use Fine-tune colors, size and effects to adjust text and accent. Interaction pace changes scrolling, slider repeats and settings search.",
            "Review your changes. For the full list of controls, open Settings and All preferences."),
        new("Reset or back up", "Workspace", "Can I undo a change?", "factory reset restore default backup clear profile import undo",
            "Open Customize workspace, then Back up, import or reset. Back up your profile first.",
            "Use Reset profile for just this profile. For appearance only, use Reset appearance. Review the confirmation before proceeding.",
            "Reset app settings under Customize your profile has a wider effect. Read the list carefully. You can cancel before confirming."),
        new("Forecast sales", "Workspace", "Can I forecast a trend?", "forecast prediction sales customer product area daily weekly trends date chart group filter analysis",
            "Add your records in Workspace. Open Data options to choose the date, amount and grouping columns.",
            "Use Analyze to compare groups, or Forecast to estimate future values. Choose the time period and review the assumptions.",
            "Check dates and missing rows. Forecasts are estimates and can change with new records."),
        new("Use a private server", "Providers", "How do I use my server?", "advanced server custom protocol url endpoint base address vps compatible json parameters",
            "Choose Other service. Under Advanced settings, choose the format your server supports and enter the base address its owner gave you.",
            "Verify the host before entering a key. Choose the matching network in Settings. Use Find models or enter the model name.",
            "Keep the other limits at their defaults unless the provider documents a change. Save and test with sample data."),
        new("Assign models", "Runtime", "Can I split model roles?", "roles routing steps separate models planner verifier repair different assign",
            "Save a connection for each model under Connect AI. Leave the all-steps box off for additional choices.",
            "In Settings open Use different models for each step. Choose a model to plan, check and correct. Save your choices.")
    ];

    private readonly TextBox guideQuestion = new() { MaxLength = 400, MinWidth = 65, TextWrapping = TextWrapping.Wrap,
        MaxLines = 4, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, IsUndoEnabled = false };
    private readonly StackPanel guideMessages = new(), guideCard = new();
    private readonly ScrollViewer guideScroll = new() { MaxHeight = 212, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    private readonly WrapPanel guideSuggestions = new();
    private readonly Grid guideGreeting = new();
    private readonly ComboBox guidePicker = new();
    private readonly TextBlock guideTitle = new(), guideStepTitle = new(), guideInstruction = new(), guideStatus = new();
    private readonly Button guidePrevious = new() { Content = "Previous" }, guideForward = new() { Content = "Next step" };
    private Button guideGo = null!;
    private Walkthrough? guideTopic;
    private string? guidePageSeen;
    private int guideStep;
    private int guideSession;
    private bool askingGuide;

    private void BuildChat(Panel panel)
    {
        var templates = new ResourceDictionary { Source = new Uri("/GetItTaxed.Desktop;component/GuideTemplates.xaml", UriKind.Relative) };
        GuideToggle.ContentTemplate = (DataTemplate)templates["ChatbotLabel"];
        GuideToggle.ToolTip = "Chat about this page or get step-by-step help";
        foreach (var topic in Topics.Where(t => t.Title is "Start an audit" or "Fix model discovery" or "Reset or back up" or "Update the app"))
            WsButton(HelpTopics, topic.Title, () =>
            {
                if (!guideOpen) GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                ShowTopic(topic, 0);
                ContentScroller.ScrollToHome();
                return Task.CompletedTask;
            });

        var header = new DockPanel();
        panel.Children.Add(header);
        var clear = WsButton(header, "Clear chat", () => { ClearGuideChat(); return Task.CompletedTask; });
        DockPanel.SetDock(clear, Dock.Right);
        guideTitle.FontSize = 18;
        guideTitle.FontWeight = FontWeights.SemiBold;
        guideTitle.TextWrapping = TextWrapping.Wrap;
        guideTitle.VerticalAlignment = VerticalAlignment.Center;
        header.Children.Add(guideTitle);
        guideTip.TextWrapping = TextWrapping.Wrap;
        guideTip.Margin = new Thickness(12, 8, 12, 8);
        var greeting = new Border { CornerRadius = new CornerRadius(12, 12, 12, 3) };
        greeting.SetResourceReference(Border.BackgroundProperty, "SidebarHover");
        guideGreeting.Children.Add(greeting);
        guideGreeting.Children.Add(guideTip);
        guideGreeting.HorizontalAlignment = HorizontalAlignment.Left;
        guideGreeting.Margin = new Thickness(0, 4, 0, 5);
        panel.Children.Add(guideGreeting);
        panel.Children.Add(guideSuggestions);
        guideScroll.Content = guideMessages;
        AdaptiveName(guideScroll, "Guide conversation");
        AutomationProperties.SetLiveSetting(guideMessages, AutomationLiveSetting.Polite);
        panel.Children.Add(guideScroll);

        // These controls stay mounted. Stepping updates the card in place, even
        // when typed as a follow-up, and never creates another transcript entry.
        guideCard.Margin = new Thickness(12, 7, 0, 3);
        guideStepTitle.FontSize = 16;
        guideStepTitle.FontWeight = FontWeights.SemiBold;
        guideInstruction.TextWrapping = guideStepTitle.TextWrapping = TextWrapping.Wrap;
        guideInstruction.Margin = new Thickness(0, 4, 0, 3);
        AutomationProperties.SetLiveSetting(guideInstruction, AutomationLiveSetting.Polite);
        guideCard.Children.Add(guideStepTitle);
        guideCard.Children.Add(guideInstruction);
        var actions = WsRow(guideCard);
        guidePrevious.Margin = guideForward.Margin = new Thickness(0, 4, 8, 4);
        guideForward.Style = (Style)FindResource("PrimaryButton");
        actions.Children.Add(guidePrevious);
        actions.Children.Add(guideForward);
        guidePrevious.Click += (_, _) => MoveGuide(-1);
        guideForward.Click += (_, _) => MoveGuide(1);
        guideGo = WsButton(actions, "", OpenGuideDestinationAsync);
        var stepSurface = new Border { BorderThickness = new Thickness(3, 0, 0, 0), Margin = new Thickness(0, 5, 0, 5) };
        stepSurface.SetResourceReference(Border.BorderBrushProperty, "Accent");
        stepSurface.SetBinding(VisibilityProperty, new System.Windows.Data.Binding("Visibility") { Source = guideCard });
        stepSurface.Child = new Grid { Children = { guideCard } };
        panel.Children.Add(stepSurface);
        guideStatus.TextWrapping = TextWrapping.Wrap;
        AutomationProperties.SetLiveSetting(guideStatus, AutomationLiveSetting.Polite);
        panel.Children.Add(guideStatus);

        var input = new DockPanel { Margin = new Thickness(0, 7, 0, 5) };
        panel.Children.Add(input);
        var submit = new Button { Content = "Ask", Style = (Style)FindResource("PrimaryButton"), Margin = new Thickness(6, 0, 0, 0) };
        DockPanel.SetDock(submit, Dock.Right);
        input.Children.Add(submit);
        AdaptiveName(submit, "Ask the offline guide");
        AdaptiveName(guideQuestion, "Ask about Get It Taxed. Press Enter for offline help.");
        var field = new Grid();
        field.Children.Add(guideQuestion);
        var hint = new TextBlock { Text = "Ask a question…", IsHitTestVisible = false, Margin = new Thickness(15, 0, 0, 0),
            VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis };
        field.Children.Add(hint);
        guideQuestion.TextChanged += (_, _) => WsVisible(hint, guideQuestion.Text.Length == 0);
        input.Children.Add(field);
        submit.Click += (_, _) => AskOffline();
        guideQuestion.KeyDown += (_, e) => { if (e.Key == Key.Enter) { e.Handled = true; AskOffline(); } };
        var options = new DockPanel();
        panel.Children.Add(options);
        var model = WsButton(options, "Ask my model…", AskConnectedAsync);
        DockPanel.SetDock(model, Dock.Right);
        var privacy = WsLabel(options, "Ask works offline. Keep keys and client details out of chat.");
        privacy.VerticalAlignment = VerticalAlignment.Center;

        var suggestions = OptionalSection(panel, "All topics and suggestions");
        var row = WsRow(suggestions);
        guidePicker.ItemsSource = Topics.Select(t => t.Title).ToArray();
        guidePicker.Width = 210;
        guidePicker.Margin = new Thickness(0, 4, 8, 4);
        AdaptiveName(guidePicker, "Choose a help topic");
        row.Children.Add(guidePicker);
        WsButton(row, "Show steps", () =>
        {
            if (guidePicker.SelectedIndex >= 0) ShowTopic(Topics[guidePicker.SelectedIndex], 0);
            guideStepTitle.BringIntoView();
            return Task.CompletedTask;
        });
        suggestions.Children.Add(behaviorSuggestionStatus);
        suggestions.Children.Add(behaviorSuggestions);
        GuidePanel.IsVisibleChanged += (_, _) => { if (GuidePanel.IsVisible) guideQuestion.Focus(); };
    }

    private void ClearGuideChat()
    {
        guideSession++;
        guideStep = 0;
        priorGuideExchange = null;
        guideMessages.Children.Clear();
        guideQuestion.Clear();
        guideStatus.Text = "";
        guideTopic = null;
        WelcomeGuide();
        guideQuestion.Focus();
    }

    private void WelcomeGuide()
    {
        if (guidePageSeen != GuidePage && guideTopic?.Page != GuidePage) guideTopic = null;
        guidePageSeen = GuidePage;
        guideTitle.Text = "Chat with the guide  ·  " + PageCaption(GuidePage);
        var current = Topics.First(t => t.Page == GuidePage);
        guideTip.Text = GuideAdvice(current);
        guideSuggestions.Children.Clear();
        foreach (var title in GuideChoices())
        {
            var topic = Topics.Single(t => t.Title == title);
            var choice = WsButton(guideSuggestions, topic.Question, () =>
            {
                AddMessage("You", topic.Question);
                AddMessage("Guide", GuideAdvice(topic));
                ShowTopic(topic, 0);
                return Task.CompletedTask;
            });
            choice.ContentTemplate = (DataTemplate)FindResource("WrappedOption");
        }
        if (guideTopic is not null) ShowTopic(guideTopic, guideStep);
        else
        {
            guidePicker.SelectedIndex = Array.IndexOf(Topics, current);
            guideDestination = current.Page;
            WsVisible(guideGreeting, true);
            WsVisible(guideSuggestions, true);
            WsVisible(guideCard, false);
        }
        ApplyVisualTree(GuidePanel);
    }

    private void AddMessage(string author, string message)
    {
        if (guideMessages.Children.Count >= 30) guideMessages.Children.RemoveAt(0);
        bool mine = author == "You";
        var bubble = new Grid { HorizontalAlignment = mine ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            Margin = mine ? new Thickness(28, 4, 0, 4) : new Thickness(0, 4, 28, 4) };
        var fill = new Border { CornerRadius = mine ? new CornerRadius(12, 12, 3, 12) : new CornerRadius(12, 12, 12, 3) };
        fill.SetResourceReference(Border.BackgroundProperty, mine ? "SidebarActive" : "SidebarHover");
        bubble.Children.Add(fill);
        var text = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(12, 8, 12, 8) };
        text.Inlines.Add(new Bold(new Run(author + "   ")));
        text.Inlines.Add(new Run(message));
        bubble.Children.Add(text);
        guideMessages.Children.Add(bubble);
        ApplyVisualTree(bubble);
        guideScroll.UpdateLayout();
        guideScroll.ScrollToVerticalOffset(bubble.TranslatePoint(new Point(), guideMessages).Y);
    }

    private void MoveGuide(int offset)
    {
        if (guideTopic is not { } topic) return;
        int target = guideStep + offset;
        if (target < 0 || target >= topic.Steps.Length)
        {
            guideStatus.Text = target < 0 ? "You’re on the first step." : "That’s the last step. What else can I help with?";
            return;
        }
        bool fromForward = guideForward.IsKeyboardFocused, fromPrevious = guidePrevious.IsKeyboardFocused;
        ShowTopic(topic, target);
        if (!guideForward.IsEnabled && fromForward) guidePrevious.Focus();
        if (!guidePrevious.IsEnabled && fromPrevious) guideForward.Focus();
    }

    private void ShowTopic(Walkthrough topic, int step)
    {
        guideTopic = topic;
        guidePicker.SelectedIndex = Array.IndexOf(Topics, topic);
        guideStep = Math.Clamp(step, 0, topic.Steps.Length - 1);
        guideDestination = topic.Page;
        guideStepTitle.Text = $"{topic.Title}   ·   Step {guideStep + 1} of {topic.Steps.Length}";
        guideInstruction.Text = topic.Steps[guideStep];
        guidePrevious.IsEnabled = guideStep > 0;
        guideForward.IsEnabled = guideStep < topic.Steps.Length - 1;
        guideStatus.Text = "";
        guideGo.Content = topic.Title is "Customize workspace" or "Reset or back up" ? "Customize workspace"
            : topic.Page == GuidePage ? "Try on this page" : "Open " + PageCaption(topic.Page);
        AdaptiveName(guideGo, (string)guideGo.Content);
        WsVisible(guideGreeting, false);
        WsVisible(guideSuggestions, false);
        WsVisible(guideCard, true);
    }

    private async Task OpenGuideDestinationAsync()
    {
        if (guideTopic is not { } topic) return;
        ResetGuide();
        await NavigateBehaviorPageAsync(topic.Page);
        if (topic.Title is "Customize workspace" or "Reset or back up") OpenWorkspacePreferences();
        else ContentScroller.ScrollToHome();
    }
}
