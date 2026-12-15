using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record Walkthrough(string Title, string Page, string Keywords, params string[] Steps);
    private static readonly Walkthrough[] Topics =
    [
        new("Ask about a file", "Workspace", "workspace file folder spreadsheet question data analyze analyse rows excel count",
            "Choose Add file or Add folder. Workspace is for quick questions about your records.",
            "Choose a question such as Count rows, or write your own. Choose Send.",
            "Check the result and its source. Open Past questions to return to an earlier answer."),
        new("Start an audit", "Audit", "start audit new template master source folder workbook annexures run begin",
            "Open Template audit. Choose Local rules for your first check without an AI account.",
            "Choose the workbook that describes the report, then the folder containing the records to check.",
            "Pick a separate folder for reports. Open More file options only for extra folders, linked sheets or template changes.",
            "Start the audit. Open Audit history to check anything missing or unclear before using the figures."),
        new("Review reports", "History", "history report output results pause resume stop cancel continue restart progress missing errors evidence",
            "Select the audit in Audit history. Check its status and anything waiting for review.",
            "Open the output folder for reports. Check unclear entries against the source before relying on them.",
            "For a paused audit, fix the issue shown, then choose Resume audit. The original mode and limits still apply."),
        new("Connect AI", "Providers", "connect setup activate enable online provider openai open ai chatgpt claude gemini deepseek kimi qwen key api password token service",
            "Choose the company that issued your API key. Check that the address belongs to that service. A chat subscription alone may not include API access.",
            "Enable internet for model lists if asked. Paste the key only in the API key box. Choose Find models.",
            "Choose a model. Use it for every step if you want a single setup. Allow sharing only if the selected online services may receive audit data.",
            "Save settings, then test with a sample. Open Template audit and choose With AI help or AI-led."),
        new("Set up local AI", "Local models", "local offline ollama pc computer gguf zip install import runtime download weights memory private",
            "Install Ollama with internet enabled, or import a trusted Ollama ZIP. Then choose Start Ollama.",
            "Choose a size and Download model, or enter a name and import your GGUF files. Download size is different from the memory needed to run it.",
            "Refresh models. Open Which model fits this computer? to compare installed choices. Select a model and choose Use for every audit step.",
            "Test the model with a sample. You can now use either AI mode without sending the audit to an online service."),
        new("Privacy and internet", "Runtime", "network settings internet consent share privacy remote allowed blocked permission cloud disable",
            "Open Settings. Use Offline to keep model connections on this PC. Choose Private network only for a server on your network.",
            "Online allows model lists and updates. Only tick the sharing box if your online services may receive audit data. Save settings."),
        new("Audit memory", "Audit memory", "remember methods corrections mappings examples company prior past reports audit memory",
            "Choose what the app may remember and save your choice. Select a company for examples specific to that company.",
            "Open Past reports and backups to add examples. Review a saved method before approving or correcting it. Each audit checks current figures."),
        new("Learning controls", "Learning", "learning pause forget rating feedback algorithms train training models alia suggestions activity",
            "Choose general learning or select the company. Open Learning settings to change what the app learns.",
            "Review past choices, give feedback or inspect saved models. Use Private backups before clearing anything."),
        new("Update the app", "Updates", "update upgrade version package rollback undo restart gitu online install download",
            "Finish any active audit. Choose Check online and Download update, or Import package for a saved update file.",
            "Inspect the package. Stop if the publisher or file check fails. Install only after the checks pass.",
            "Restart when ready. If the new version gives you trouble, return to Updates for the option to undo the update."),
        new("Get support", "Diagnostics", "diagnostics support crash problem bug stuck error log help broken",
            "Try Refresh or press Ctrl+R. Read the next step shown with the warning.",
            "If you still need help, save a support file under Help & diagnostics. Check it for private information before sharing."),
        new("Compare modes", "Audit", "mode modes deterministic hybrid agentic agent agents difference choose led assisted rules three",
            "Local rules checks the records on your PC. No AI account is needed. You review unclear items.",
            "With AI help starts with rules and can ask a model about unclear items. Without a model, those items wait for your review.",
            "AI-led lets a model plan the work. Connect AI or set up AI on this PC first. The app still checks the figures."),
        new("Fix model discovery", "Providers", "find models discover discovery empty blank stale failed rejected unauthorized list unavailable connection 401 403 429",
            "Check the service name and address. For OpenAI choose the OpenAI button. A local address such as 127.0.0.1 points to your PC.",
            "Enable internet for an online service. Enter the key for that service and choose Find models. You can leave the model blank for this step.",
            "If access is refused, check the key and account permissions. If the list is unavailable, check your provider’s limits or enter a model name it documents."),
        new("Thinking and cost", "Providers", "effort reasoning thinking cost token budget price length spending limits temperature",
            "Open Thinking and reply length. Keep the provider default if unsure. Pick a lower effort or shorter replies to limit usage.",
            "Thinking choices depend on the model. Only use Advanced settings to add options your provider documents.",
            "For a whole audit, open Settings and Time and usage limits. Reply length alone does not set a money limit."),
        new("Customize workspace", "Workspace", "theme dark light customize colour color text size appearance zoom profile layout slider sidebar",
            "Open Customize workspace, then Appearance. Pick a theme, accent and text size. System follows Windows.",
            "Choose Save changes and review them. For the full list of controls, open Settings and All preferences."),
        new("Reset or back up", "Workspace", "factory reset restore default backup clear profile import undo",
            "Open Customize workspace, then Back up, import or reset. Back up your profile first.",
            "Use Reset profile for just this profile. For appearance only, use Reset appearance. Review the confirmation before proceeding.",
            "Reset app settings under Customize your profile has a wider effect. Read the list carefully. You can cancel before confirming."),
        new("Forecast sales", "Workspace", "forecast prediction sales customer product area daily weekly trends date chart group filter analysis",
            "Add your records in Workspace. Open Data options to choose the date, amount and grouping columns.",
            "Use Analyze to compare groups, or Forecast to estimate future values. Choose the time period and review the assumptions.",
            "Check dates and missing rows. Forecasts are estimates and can change with new records."),
        new("Use a private server", "Providers", "advanced server custom protocol url endpoint base address vps compatible json parameters",
            "Choose Other service. Under Advanced settings, choose the format your server supports and enter the base address its owner gave you.",
            "Verify the host before entering a key. Choose the matching network in Settings. Use Find models or enter the model name.",
            "Keep the other limits at their defaults unless the provider documents a change. Save and test with sample data."),
        new("Assign models", "Runtime", "roles routing steps separate models planner verifier repair different assign",
            "Save a connection for each model under Connect AI. Leave the all-steps box off for additional choices.",
            "In Settings open Use different models for each step. Choose a model to plan, check and correct. Save your choices.")
    ];

    private readonly TextBox guideQuestion = new() { MaxLength = 400, MinWidth = 100, ToolTip = "Ask about Get It Taxed. Leave out keys and client information." };
    private readonly StackPanel guideMessages = new();
    private readonly ScrollViewer guideScroll = new() { MaxHeight = 172, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    private readonly WrapPanel guideActions = new();
    private readonly ComboBox guidePicker = new();
    private Walkthrough? guideTopic;
    private int guideStep;
    private int guideSession;
    private bool askingGuide;

    private void BuildChat(Panel panel)
    {
        foreach (var topic in Topics.Where(t => t.Title is "Start an audit" or "Fix model discovery" or "Reset or back up" or "Update the app"))
            WsButton(HelpTopics, topic.Title, () =>
            {
                if (!guideOpen) GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                ShowTopic(topic, 0);
                ContentScroller.ScrollToHome();
                return Task.CompletedTask;
            });
        WsLabel(panel, "Get It Taxed guide", 18);
        guideTip.TextWrapping = TextWrapping.Wrap;
        panel.Children.Add(guideTip);
        guideScroll.Content = guideMessages;
        panel.Children.Add(guideScroll);
        panel.Children.Add(guideActions);
        var input = new DockPanel { Margin = new Thickness(0, 7, 0, 5) };
        panel.Children.Add(input);
        var submit = new Button { Content = "Ask", Style = (Style)FindResource("PrimaryButton"), Margin = new Thickness(8, 0, 0, 0) };
        DockPanel.SetDock(submit, Dock.Right);
        input.Children.Add(submit);
        AdaptiveName(guideQuestion, "Ask the app guide");
        input.Children.Add(guideQuestion);
        submit.Click += (_, _) => AskOffline();
        guideQuestion.KeyDown += (_, e) => { if (e.Key == Key.Enter) { e.Handled = true; AskOffline(); } };
        var row = WsRow(panel);
        var picker = guidePicker;
        picker.ItemsSource = Topics.Select(t => t.Title).ToArray();
        picker.Width = 210;
        picker.Margin = new Thickness(0, 4, 8, 4);
        AdaptiveName(picker, "Choose a help topic");
        row.Children.Add(picker);
        picker.SelectedIndex = 0;
        WsButton(row, "Show steps", () => { ShowTopic(Topics[picker.SelectedIndex], 0); return Task.CompletedTask; });
        WsButton(row, "Ask my model…", AskConnectedAsync);
        WsButton(row, "Clear chat", () => {
            guideSession++; guideMessages.Children.Clear(); guideQuestion.Clear(); guideTopic = null;
            WelcomeGuide(); return Task.CompletedTask;
        });
        var suggestions = OptionalSection(panel, "More suggestions");
        suggestions.Children.Add(behaviorSuggestionStatus);
        suggestions.Children.Add(behaviorSuggestions);
    }

    private void WelcomeGuide()
    {
        guideTip.Text = "Ask about " + PageCaption(GuidePage) + " or choose a topic. Ask works offline. Keep keys and client details out of chat.";
        if (guideTopic == null || guideTopic.Page != GuidePage)
            ShowTopic(Topics.FirstOrDefault(t => t.Page == GuidePage) ?? Topics[0], 0);
        guideQuestion.Focus();
    }

    private void AddMessage(string author, string message)
    {
        if (guideMessages.Children.Count >= 30) guideMessages.Children.RemoveAt(0);
        var text = WsLabel(guideMessages, author + "    " + message);
        text.Margin = new Thickness(0, 8, 0, 5);
        guideScroll.UpdateLayout();
        guideScroll.ScrollToBottom();
    }

    private void ShowTopic(Walkthrough topic, int step)
    {
        guideTopic = topic;
        guidePicker.SelectedIndex = Array.IndexOf(Topics, topic);
        guideStep = Math.Clamp(step, 0, topic.Steps.Length - 1);
        guideDestination = topic.Page;
        AddMessage($"{topic.Title}   ·   {guideStep + 1}/{topic.Steps.Length}", topic.Steps[guideStep]);
        guideActions.Children.Clear();
        if (guideStep > 0) WsButton(guideActions, "Back", () => { ShowTopic(topic, guideStep - 1); return Task.CompletedTask; });
        if (guideStep < topic.Steps.Length - 1)
            WsButton(guideActions, "Next step", () => { ShowTopic(topic, guideStep + 1); return Task.CompletedTask; }, true);
        bool customize = topic.Title is "Customize workspace" or "Reset or back up";
        WsButton(guideActions, customize ? "Customize workspace" : "Open " + PageCaption(topic.Page), async () =>
        {
            ResetGuide();
            await NavigateBehaviorPageAsync(topic.Page);
            if (customize) OpenWorkspacePreferences();
        });
        ApplyAdaptiveVisuals();
    }

    private string? ReadGuideQuestion()
    {
        string input = guideQuestion.Text.Trim();
        if (input.Length == 0) { AddMessage("Guide", "Choose a topic below, or type a question such as “How do I connect AI?”"); return null; }
        if (Regex.IsMatch(input, @"(?i)sk-|AIza|bearer\s|[\w-]{25,}|[\\@]|://|[0-9]{7}"))
        {
            guideQuestion.Clear();
            AddMessage("Guide", "Please remove private details, links and keys. Ask about the task in general terms.");
            return null;
        }
        return input;
    }

    private void AskOffline()
    {
        if (ReadGuideQuestion() is not { } input) return;
        guideQuestion.Clear();
        AddMessage("You", input);
        string normalized = input.ToLowerInvariant().TrimEnd('.', '?', '!');
        var current = guideTopic ?? Topics[0];
        if (normalized is "next" or "next step" or "then" or "continue" or "what next" or "done" or "yes")
        { ShowTopic(current, guideStep + 1); return; }
        if (normalized is "back" or "previous" or "repeat" or "again")
        { ShowTopic(current, normalized is "back" or "previous" ? guideStep - 1 : guideStep); return; }
        var words = Regex.Split(normalized.Replace("updates", "update").Replace("modes", "mode").Replace("customise", "customize"), @"\W+").Where(w => w.Length > 1).Distinct().ToArray();
        var match = Topics.Select(t => (topic: t, score: words.Count(w => t.Keywords.Split(' ').Contains(w)) +
            (normalized.Contains(t.Title.ToLowerInvariant()) ? 5 : 0)))
            .OrderByDescending(x => x.score).ThenByDescending(x => x.topic == current).First();
        if (normalized.Contains("api key") || normalized.Contains("open ai")) { ShowTopic(Topics.Single(t => t.Title == "Connect AI"), 0); return; }
        if (normalized.Contains("reset") || normalized.Contains("factory")) { ShowTopic(Topics.Single(t => t.Title == "Reset or back up"), 0); return; }
        if (normalized.Contains("update") || normalized.Contains("rollback")) { ShowTopic(Topics.Single(t => t.Title == "Update the app"), 0); return; }
        if (match.score == 0)
            AddMessage("Guide", "I’m unsure which task you mean. Pick a topic below, or try “connect AI”, “reset” or “updates”.");
        else ShowTopic(match.topic, 0);
    }

    private async Task AskConnectedAsync()
    {
        if (askingGuide || ReadGuideQuestion() is not { } question) return;
        var planner = settings["profiles"].Entries().FirstOrDefault(p => p.Text("id") == settings["roles"].Text("planner"));
        if (planner is null || TrackedAuditActive)
        { AddMessage("Guide", "Finish any running audit and connect a model first. You can use Ask offline now."); return; }
        var topic = guideTopic ?? Topics[0];
        string destination = Uri.TryCreate(planner.Text("base_url"), UriKind.Absolute, out var address) ? address.Host : planner.Text("name");
        if (MessageBox.Show(this, $"Send the question below, your help topic and the app instructions to {destination} using {planner.Text("model")}? Charges may apply. Remove private details first.\n\n{question}",
            "Ask my model", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) != MessageBoxResult.Yes) return;
        askingGuide = true;
        int session = guideSession;
        AddMessage("You", question);
        guideQuestion.Clear();
        try
        {
            var answer = await RequestAsync("guide.ask", new JsonObject
            {
                ["question"] = question, ["topic"] = topic.Title + " step " + (guideStep + 1),
                ["profile"] = planner.Text("id"), ["endpoint"] = planner.Text("base_url"), ["model"] = planner.Text("model"),
                ["instructions"] = string.Join("\n", Topics.Select(t => t.Title + " / " + PageCaption(t.Page) + " — " + string.Join(" ", t.Steps)))
            }, TimeSpan.FromMinutes(3));
            if (guideSession == session) AddMessage("AI suggestion", answer.Text("answer"));
        }
        catch (Exception)
        {
            if (guideSession == session) AddMessage("Guide", "I couldn’t reach that model. Check its connection and sharing permissions, or use Ask for offline steps.");
        }
        finally { askingGuide = false; }
    }
}
