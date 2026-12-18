using System.Text.RegularExpressions;
using System.Windows;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Use existing UI state only. Don't open files, inspect key values, query a
    // service or read a path, company, account or amount back into chat.
    private string[] GuideChoices() => GuidePage switch
    {
        "Workspace" when wsAuditId is not null => ["Review reports", "Start an audit"],
        "Workspace" when wsSource.Text.Length > 0 => ["Ask about a file", "Forecast sales", "Customize workspace"],
        "Workspace" => ["Ask about a file", "Start an audit", "Customize workspace"],
        "Audit" when TrackedAuditActive => ["Review reports", "Compare modes"],
        "Audit" => ["Start an audit", "Compare modes", "Try a sample"],
        "History" => ["Review reports", "Manage audit history", "Start an audit"],
        "Connections" => ["Connect ChatGPT or Codex", "Privacy and internet", "Get support"],
        "Providers" => ["Connect AI", "Fix model discovery", "Thinking and cost"],
        "Local models" => ["Set up local AI", "Assign models", "Privacy and internet"],
        "Runtime" => ["Privacy and internet", "Assign models", "Thinking and cost"],
        "Audit memory" => ["Audit memory", "Learning controls"],
        "Learning" => ["Learning controls", "Audit memory"],
        "Updates" => ["Update the app", TrackedAuditActive ? "Review reports" : "Privacy and internet"],
        _ => ["Get support", "Fix model discovery", "Reset or back up"]
    };

    private string GuideAdvice(Walkthrough topic) => topic.Title switch
    {
        "Ask about a file" when wsRunning => "Your question is still processing. You can wait here or use Cancel in Workspace.",
        "Ask about a file" when wsAuditId is not null => "You’re reviewing an audit. Ask about its issues or evidence, or remove the selection to work with a file.",
        "Ask about a file" when wsSource.Text.Length == 0 => "What would you like to check? Add a file for a quick question, or start a template audit to fill a report.",
        "Ask about a file" when wsPrompt.Text.Length == 0 => "You’ve selected data. Try “Count rows” in Workspace to check what the app can read.",
        "Ask about a file" => "Your source and question are in place. Check the mode, then choose Send in Workspace.",
        "Start an audit" when TrackedAuditActive => "An audit is in progress. You can follow it in Audit history while it runs.",
        "Start an audit" when SelectedAuditMode == "agentic" && !HasSavedAuditRoles() =>
            "AI-led needs a model for each role. Connect AI first, or choose Local rules to start without an account.",
        "Start an audit" when TemplatePath.Text.Length == 0 => "Do you have a template? Choose the workbook you want filled in. To practice first, try the offline sample.",
        "Start an audit" when SourcePath.Text.Length == 0 => "You have a template. Choose the folder containing the records to check.",
        "Start an audit" when OutputPath.Text.Length == 0 => "Choose where to save reports, outside the folder containing your records.",
        "Start an audit" => "All three paths are filled in. Review them and the audit mode before you start.",
        "Review reports" when RunIsBusy(historyRun) => "The selected audit is still running. Wait for its checks to finish before relying on any figures.",
        "Review reports" when historyRun.Text("status") is "waiting" or "partial" or "failed" =>
            "The selected audit needs attention. Check the findings and fix the cause before you resume. New files need a new audit.",
        "Review reports" when historyRun is not null => "Check the selected audit’s status and unresolved items before using its reports.",
        "Review reports" when HistoryGrid.Items.Count == 0 => "No audits are listed here. Clear any search or refresh history. You can also try a sample.",
        "Review reports" => "Which audit would you like to review? Find it by date, template, mode or status and choose View details.",
        "Manage audit history" => "You can search without changing anything. Removing a run permanently loses its local evidence and resume point.",
        "Connect ChatGPT or Codex" => "Keep this PC awake and Get It Taxed running. The two connections show their own recent activity.",
        "Connect AI" when currentProfile is null => "Do you have a provider key? Choose its service first. You can also set up AI on this PC.",
        "Connect AI" when AllowLists.Visibility == Visibility.Visible =>
            "For an online service, enable internet for model lists. Permission to share audit data is separate.",
        "Connect AI" when string.IsNullOrWhiteSpace(ProfileModel.Text) => "Choose Find models to see what the service offers. It’s fine to leave the model blank until then.",
        "Connect AI" => "There’s a model in the form. Check the save status and choose Test connection. That checks access. Review results separately.",
        "Manage a saved key" => "To inspect or change a saved key, use its connection in Connect AI. Keep the key out of chat.",
        "Set up local AI" when localModelsBusy => "A local model task is in progress. Wait for it to finish before starting another.",
        "Set up local AI" when localInstalledModels?.Items.Count > 0 => "Your local list has models. Compare them with the memory on this PC before choosing one.",
        "Set up local AI" => "Would you like to download a model or bring your own? For offline setup, import an Ollama ZIP and compatible GGUF files.",
        "Privacy and internet" when settings.Text("network_mode") == "online" =>
            settings.Flag("allow_remote_ai") ? "Online access and remote AI sharing are enabled. You can change both in Settings." :
                "Online access is on for tasks like model lists. Remote AI sharing is off.",
        "Privacy and internet" when settings.Text("network_mode") == "local" =>
            "Your saved choice allows private network models. Select Offline to limit model connections to this PC.",
        "Privacy and internet" when settings.Text("network_mode") == "offline" =>
            "Offline mode is saved. Use Local rules or a model on this PC. Signed app updates check online separately.",
        "Privacy and internet" => "How private should your setup be? Choose this PC, a private network or online access in Settings.",
        "Audit memory" when memoryEntries.SelectedItem is not null =>
            "You’ve selected a saved entry. Check its scope and evidence before approving it for future work.",
        "Audit memory" => "Want to reuse an approach from an earlier report? Add an example under Past reports and backups. New figures still need fresh checks.",
        "Learning controls" => intelligenceGeneralScope.IsChecked == true
            ? "General learning is selected. Choose a company if you want to review its preferences separately."
            : "Check the selected scope before changing learning preferences. You can review or pause learning here.",
        "Update the app" when TrackedAuditActive => "Automatic installation waits for your current audit to finish.",
        "Update the app" when inspectedPackage is not null => "A package has been inspected. Review the result and save your work before installing.",
        "Update the app" when pendingUpdateAvailable => "An update is available. Download it to check the publisher and package before installation.",
        "Update the app" => "Open Updates and choose Check online. When prompted, choose Download and install once. The app will verify the update and restart automatically.",
        "Get support" when !ready => "The app engine isn’t ready. Try Reconnect if available. I can still walk you through the app offline.",
        "Get support" => "What went wrong? Tell me which action you tried, without pasting logs, keys or client details.",
        "Compare modes" => HasSavedAuditRoles() ? "Your AI roles are assigned. Try Test configured models with practice data before using them on a real audit." :
            "For a first check, choose Local rules. With AI help can start with rules. AI-led needs the model roles set up first.",
        "Fix model discovery" => "Is the model list empty? Check the address and network permission first. A rejected request can also mean the account lacks access.",
        "Thinking and cost" => "Reply length limits one response. For the whole audit, check Time and usage limits in Settings.",
        "Customize workspace" => "You can change fonts, colors and scrolling in Customize workspace. Try a quick theme or restore the Windows font.",
        "Reset or back up" => "Save a backup first. You can reset appearance alone, one profile or the wider app settings.",
        "Forecast sales" => "A forecast needs dated observations. Check the time interval and assumptions before using an estimate.",
        "Use a private server" => "Use the API address and format supplied by the server owner. Check the destination before entering any key.",
        "Assign models" => "You can use one saved connection for every step or assign different models to planning, verification and repair.",
        "Try a sample" => "The offline sample uses practice data. You can explore the results without connecting a model.",
        _ => "Let’s take it one step at a time. You can ask me to explain the current step."
    };

    private string ExplainGuideStep(Walkthrough topic) => (topic.Title, guideStep) switch
    {
        ("Connect AI", 0) or ("Manage a saved key", _) or ("Use a private server", _) =>
            "The service address determines where the key is used. Check the host with your provider before entering anything.",
        ("Connect AI", 1) or ("Fix model discovery", _) =>
            "Find models asks the selected service what your account can access. The model field can stay empty until the list arrives.",
        ("Connect ChatGPT or Codex", _) => "ChatGPT uses the approved account while this PC is awake. Codex uses a separate local plugin. Each shows its own last successful call.",
        ("Connect AI", _) or ("Assign models", _) =>
            "One connection can cover all roles. Separate models are useful when you want different costs or capabilities for each role.",
        ("Start an audit", 1) => "The template tells the app what to fill in. The records folder supplies evidence for each requested figure.",
        ("Start an audit", 2) => "A separate destination keeps generated reports out of future searches for source records.",
        ("Start an audit", _) or ("Try a sample", _) or ("Compare modes", _) =>
            "Local rules can start without a model. An AI-led audit needs saved model roles to plan the work.",
        ("Review reports", _) => "A partial report can contain unresolved items. Check each issue against the original records before relying on the figures.",
        ("Set up local AI", _) => "Ollama runs the model. The model itself is a separate download or import. You need both for local AI.",
        ("Update the app", _) => "The publisher and file checks protect the installation. Stop if either check fails.",
        ("Ask about a file", _) => "Workspace uses the selected records for your question. A template is only needed when you want to fill a report.",
        ("Reset or back up", _) or ("Manage audit history", _) =>
            "Some changes can’t be undone. Check the exact scope in the confirmation and cancel if you’re unsure.",
        ("Privacy and internet", _) => "Signed app updates run automatically. They do not send your audit data or enable remote AI.",
        ("Audit memory", _) or ("Learning controls", _) =>
            "The app can reuse an approach or a preference. It still needs current evidence to verify a new figure.",
        ("Thinking and cost", _) => "Each request can use input, reasoning and reply tokens. A shorter reply alone can’t cap spending across many requests.",
        ("Forecast sales", _) => "Missing dates or inconsistent time intervals can distort the trend. Review the source dates before using any estimate.",
        ("Customize workspace", _) => "Use a quick theme to coordinate the colors, or open the fine-tuning controls to change one thing at a time.",
        _ => "A support file can help explain a problem. Review its contents before sharing it."
    };

    private static Walkthrough? FindGuideTopic(string text, Walkthrough current)
    {
        var direct = Topics.FirstOrDefault(topic => topic.Question.TrimEnd('?').Equals(text, StringComparison.OrdinalIgnoreCase) ||
            topic.Title.Equals(text, StringComparison.OrdinalIgnoreCase));
        if (direct is not null) return direct;
        var words = Regex.Split(text, @"\W+").Where(w => w.Length > 1).ToHashSet();
        bool Has(params string[] values) => values.Any(words.Contains);
        Walkthrough Topic(string title) => Topics.Single(t => t.Title == title);
        if (Has("chatgpt", "codex", "mcp", "plugin") && !Has("api", "key")) return Topic("Connect ChatGPT or Codex");
        if (Has("history", "audit", "audits", "run") && Has("delete", "remove", "clear", "erase", "search", "filter"))
            return Topic("Manage audit history");
        if (Has("key", "credentials") && Has("show", "reveal", "view", "replace", "change", "remove", "saved"))
            return Topic("Manage a saved key");
        if (Has("reset", "factory", "backup") || text.Contains("back up")) return Topic("Reset or back up");
        if (Has("update", "updates", "rollback", "upgrade")) return Topic("Update the app");
        if (Has("learning", "alia", "feedback", "train", "training")) return Topic("Learning controls");
        if (Has("roles", "planner", "verifier", "assign", "routing")) return Topic("Assign models");
        if (Has("reasoning", "budget", "cost", "tokens", "thinking", "limits")) return Topic("Thinking and cost");
        if (Has("modes", "mode", "agentic", "hybrid", "deterministic") || text.Contains("local rules")) return Topic("Compare modes");
        if (Has("sample", "demo")) return Topic("Try a sample");
        if (Has("resume", "partial", "paused", "unresolved", "cancel", "reports", "history") && !Has("memory"))
            return Topic("Review reports");
        if (Has("ollama", "gguf") || Has("local", "offline") && Has("model", "models", "ai"))
            return Topic("Set up local AI");
        if (Has("offline") || text.Contains("without internet")) return Topic("Privacy and internet");
        if (Has("find", "discover", "list", "missing", "empty") && Has("model", "models"))
            return Topic("Fix model discovery");
        if (Has("api", "key") || text.Contains("open ai")) return Topic("Connect AI");
        return Topics.Select(t => (Topic: t, Score: t.Keywords.Split(' ').Count(words.Contains) +
                (text.Contains(t.Title, StringComparison.OrdinalIgnoreCase) ? 5 : 0)))
            .Where(item => item.Score > 0).OrderByDescending(item => item.Score)
            .ThenByDescending(item => item.Topic == current).Select(item => item.Topic).FirstOrDefault();
    }

    private void AskOffline()
    {
        if (ReadGuideQuestion() is not { } input) return;
        guideQuestion.Clear();
        string text = Regex.Replace(input.ToLowerInvariant().TrimEnd('.', '?', '!'), @"\s+", " ")
            .Replace("customise", "customize").Replace("’", "'");
        var current = guideTopic ?? Topics.First(t => t.Page == GuidePage);
        if (text is "next" or "next step" or "then" or "continue" or "what next" or "what's next" or "what do i do next" or "done" or "yes")
        {
            if (guideTopic is null) ShowTopic(current, 0); else MoveGuide(1);
            return;
        }
        if (text is "back" or "go back" or "previous" or "previous step" or "go back a step" or "go back to the previous step" or "back one step" or "repeat" or "again" or "start over")
        {
            if (guideTopic is null || text == "start over") ShowTopic(current, 0);
            else MoveGuide(text is "repeat" or "again" ? 0 : -1);
            return;
        }
        if (Regex.Match(text, @"^(?:go to )?step ([0-9]{1,2})$") is { Success: true } match)
        {
            int number = int.Parse(match.Groups[1].Value);
            if (number >= 1 && number <= current.Steps.Length) ShowTopic(current, number - 1);
            else guideStatus.Text = $"Choose a step from 1 to {current.Steps.Length}.";
            return;
        }
        AddMessage("You", input);
        if (text is "hi" or "hello" or "hey" or "help" or "where am i" or "what can you do" or "what can i do here")
        {
            AddMessage("Guide", $"You’re on {PageCaption(GuidePage)}. I can walk you through a task here. Try “{GuideChoices()[0]}” or ask about another page.");
            return;
        }
        if (text is "thank you" or "thanks")
        {
            AddMessage("Guide", "You’re welcome. Ask me another question whenever you’re ready.");
            return;
        }
        if (guideTopic is not null && text is ("why" or "why is that" or "why do i need this"
            or "tell me more" or "explain" or "explain this step"))
        {
            AddMessage("Guide", ExplainGuideStep(current));
            return;
        }
        var topic = text is "how" or "i'm stuck" or "what now" or "what should i do" or "what should i do now"
            ? current : FindGuideTopic(text, current);
        if (topic is null)
        {
            AddMessage("Guide", $"Which task do you mean? Try “{GuideChoices()[0]}” or “{GuideChoices()[1]}”, or open All topics and suggestions.");
            return;
        }
        AddMessage("Guide", GuideAdvice(topic));
        ShowTopic(topic, guideTopic == topic ? guideStep : 0);
    }
}
