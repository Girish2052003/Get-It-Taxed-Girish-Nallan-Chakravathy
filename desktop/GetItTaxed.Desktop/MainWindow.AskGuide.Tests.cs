using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Called with the real WPF controls at narrow width and enlarged text.
    // No model, account, permission dialog, files or provider requests.
    private void CheckGuideConversation()
    {
        if (!IntelligenceProbe) throw new InvalidOperationException("Synthetic test only.");
        void Ask(string input) { guideQuestion.Text = input; AskOffline(); }
        static void Click(Button button) => button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        ClearGuideChat();
        LearningRequire(GuideToggle.ContentTemplate is not null && guideSuggestions.Children.Count >= 2 &&
            guideCard.Visibility == Visibility.Collapsed, "The guide did not open with a chat icon and choices.");
        foreach (var topic in Topics)
            LearningRequire(pages.ContainsKey(topic.Page) && FindGuideTopic(topic.Question.ToLowerInvariant().TrimEnd('?'), Topics[0]) == topic,
                $"The guide lost the page or example for {topic.Title}.");
        var selected = historyRun;
        try
        {
            var review = Topics.Single(topic => topic.Title == "Review reports");
            historyRun = new() { ["status"] = "running", ["run_id"] = "synthetic-private-run" };
            string running = GuideAdvice(review);
            historyRun["status"] = "partial";
            LearningRequire(GuideAdvice(review) != running && !GuideAdvice(review).Contains("synthetic-private-run"),
                "Guide advice did not follow the selected audit’s status or exposed its identity.");
        }
        finally { historyRun = selected; }
        Ask("How do I connect AI?");
        int entries = guideMessages.Children.Count;
        LearningRequire(guideTopic?.Title == "Connect AI" && guideStep == 0 && !guidePrevious.IsEnabled &&
            guideForward.IsEnabled && entries == 2, "The initial guide exchange or controls are missing.");
        string first = guideInstruction.Text;
        Click(guideForward);
        LearningRequire(guideStep == 1 && guideInstruction.Text != first && guidePrevious.IsEnabled,
            "The Next step button did not update the current card.");
        Click(guidePrevious);
        LearningRequire(guideStep == 0 && guideInstruction.Text == first && !guidePrevious.IsEnabled,
            "Previous did not return to the first step.");
        Ask("Next step"); Ask("next"); Ask("previous step"); Ask("repeat");
        LearningRequire(guideStep == 1 && guideMessages.Children.Count == entries,
            "Navigation added repeat messages or moved to the wrong step.");
        WelcomeGuide();
        LearningRequire(guideStep == 1 && guideMessages.Children.Count == entries,
            "Reopening the guide lost the step or duplicated the conversation.");
        Ask("Why?");
        LearningRequire(guideTopic?.Title == "Connect AI" && guideStep == 1 &&
            guideMessages.Children.Count == entries + 2, "A follow-up restarted the task.");
        Ask("Step 4"); Ask("next");
        LearningRequire(guideStep == 3 && !guideForward.IsEnabled && guideStatus.Text.Length > 0,
            "The last step wrapped around.");
        Ask("Go back");
        LearningRequire(guideStep == 2 && guideForward.IsEnabled, "Going back failed to restore navigation.");
        Ask("example@example.test");
        LearningRequire(guideQuestion.Text.Length == 0 && guideMessages.Children.Count == entries + 2,
            "A private-looking paste entered the transcript.");

        var destination = new GuideConnection("sample", "https://example.test", "model");
        var request = GuideRequest(destination, "How do I test it?");
        LearningRequire(!request.ContainsKey("previous") && !request.ToJsonString().Contains("How do I connect AI?") &&
            request.Text("instructions").Length <= 16000 && !GuidePrivate.IsMatch(request.Text("instructions")),
            "An offline question leaked into a model prompt or the app instructions could not be sent.");
        priorGuideExchange = new(destination, "Connect AI", "How do I connect?", "Choose a service.");
        LearningRequire(GuideFollowUp(destination with { Model = "other" }) is null &&
            GuideFollowUp(destination with { Endpoint = "https://other.invalid" }) is null,
            "A changed service could reuse a previous conversation.");
        IncludeGuideExchange(request, GuideFollowUp(destination)!);
        LearningRequire(request.Flag("include_previous") && request["previous"].Text("answer") == "Choose a service.",
            "The selected model exchange was not included.");
        int session = guideSession;
        ClearGuideChat();
        LearningRequire(guideSession != session && priorGuideExchange is null && guideTopic is null &&
            guideMessages.Children.Count == 0 && guideQuestion.Text.Length == 0,
            "Clear chat retained a question, a step, or a previous model exchange.");
    }
}
