using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Never derive model input from transcript controls. Offline questions,
    // contextual tips, status, run details and workspace drafts stay on this PC.
    private sealed record GuideConnection(string Profile, string Endpoint, string Model);
    private sealed record GuideExchange(GuideConnection Destination, string Topic, string Question, string Answer);
    private GuideExchange? priorGuideExchange;

    // Mirror app_guide.py. A safety net for common pastes, not a way to identify
    // every private detail. The user reviews each outgoing message.
    private static readonly Regex GuidePrivate = new(
        @"sk-|AIza|bearer\s|[\w-]{25,}|[\\@]|://|\d{7}|[\x00-\x08\x0b\x0c\x0e-\x1f]" +
        @"|(?:api[ _-]?key|token|password|secret)\s*(?:[:=]|is\s+\S{6})" +
        @"|\b[a-z]:/|(?:^|\s)/\S+|\.(?:xlsx?|xlsm|xlsb|csv|tsv|pdf|docx?|ods|jsonl?|zip)\b",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private string? ReadGuideQuestion()
    {
        string input = guideQuestion.Text.Trim();
        if (input.Length == 0)
        {
            guideStatus.Text = "Type a question, like “Can I use this offline?”";
            guideQuestion.Focus();
            return null;
        }
        if (input.Length > 400 || GuidePrivate.IsMatch(input))
        {
            guideQuestion.Clear();
            guideStatus.Text = "Please leave out private details, file names, links and keys. Ask about the task in general terms.";
            return null;
        }
        guideStatus.Text = "";
        return input;
    }

    private GuideConnection? SavedGuideConnection()
    {
        var planner = settings["profiles"].Entries().FirstOrDefault(p => p.Text("id") == settings["roles"].Text("planner"));
        if (planner is null || planner.Text("id").Length == 0 || planner.Text("model").Length == 0) return null;
        return new(planner.Text("id"), planner.Text("base_url"), planner.Text("model"));
    }

    private JsonObject GuideRequest(GuideConnection destination, string question) => new()
    {
        ["question"] = question,
        ["topic"] = guideTopic is { } topic ? topic.Title + " step " + (guideStep + 1) : PageCaption(GuidePage),
        ["profile"] = destination.Profile, ["endpoint"] = destination.Endpoint, ["model"] = destination.Model,
        ["instructions"] = string.Join("\n", Topics.Select(t => t.Title + " / " + PageCaption(t.Page) + " — " +
            string.Join(" ", t.Steps.Select((step, index) => $"{index + 1}. {step}"))))
    };

    private GuideExchange? GuideFollowUp(GuideConnection destination) =>
        priorGuideExchange?.Destination == destination ? priorGuideExchange : null;

    private static void IncludeGuideExchange(JsonObject request, GuideExchange previous)
    {
        request["include_previous"] = true;
        request["previous"] = new JsonObject
        {
            ["topic"] = previous.Topic, ["question"] = previous.Question, ["answer"] = previous.Answer
        };
    }

    private bool ConfirmGuideRequest(JsonObject request, Uri address, GuideExchange? previous)
    {
        // Use a scrollable review, including the precise excerpt (if requested).
        // Cancel is the default even when the question was sent with Enter.
        var body = new DockPanel { Margin = new Thickness(18) };
        var dialog = new Window
        {
            Title = "Ask my model", Owner = this, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Width = Math.Min(590, ActualWidth - 24), Height = Math.Min(470, ActualHeight - 24),
            Background = BrushFor(Palette.Surface), Foreground = BrushFor(Palette.Text),
            FontFamily = FontFamily, FontSize = FontSize, Content = body, ShowInTaskbar = false
        };
        var buttons = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right };
        DockPanel.SetDock(buttons, Dock.Bottom);
        body.Children.Add(buttons);
        var cancel = new Button { Content = "Cancel", IsCancel = true, IsDefault = true, Margin = new Thickness(0, 8, 8, 0) };
        var send = new Button { Content = "Send once", Style = (Style)FindResource("PrimaryButton"), Margin = new Thickness(0, 8, 0, 0) };
        buttons.Children.Add(cancel);
        buttons.Children.Add(send);
        send.Click += (_, _) => dialog.DialogResult = true;

        var review = new StackPanel();
        body.Children.Add(new ScrollViewer { Content = review, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        WsLabel(review, $"Send to {address.GetLeftPart(UriPartial.Authority)} using {request.Text("model")}?", 17);
        WsLabel(review, "Charges may apply. Remove private details before sending. The app attaches no files or audit records.");
        WsLabel(review, request.Text("topic"), 16);
        WsLabel(review, request.Text("question"));
        var include = new CheckBox { Content = "Include this previous exchange", ContentTemplate = (DataTemplate)FindResource("WrappedOption") };
        if (previous is not null)
        {
            review.Children.Add(include);
            WsLabel(review, previous.Topic);
            WsLabel(review, "You   " + previous.Question);
            WsLabel(review, "Model excerpt   " + previous.Answer);
        }
        WsLabel(OptionalSection(review, "App instructions included"), request.Text("instructions"));
        ApplyVisualTree(body);
        if (dialog.ShowDialog() != true) return false;
        if (previous is not null && include.IsChecked == true) IncludeGuideExchange(request, previous);
        return true;
    }

    private async Task AskConnectedAsync()
    {
        if (askingGuide || ReadGuideQuestion() is not { } question) return;
        var destination = SavedGuideConnection();
        if (destination is null || !Uri.TryCreate(destination.Endpoint, UriKind.Absolute, out var address) ||
            address.Scheme is not ("http" or "https") || address.UserInfo.Length != 0)
        {
            guideStatus.Text = "Choose a planning model in Connect AI and save it first. You can use Ask offline now.";
            return;
        }
        if (!CanRunIdleOperation)
        {
            guideStatus.Text = ready ? "Wait for the current operation to finish, or use Ask offline." :
                "Reconnect to the app engine, or use Ask offline.";
            return;
        }
        var request = GuideRequest(destination, question);
        if (!ConfirmGuideRequest(request, address, GuideFollowUp(destination))) return;
        if (SavedGuideConnection() != destination || !CanRunIdleOperation)
        {
            guideStatus.Text = "The connection or app state changed. Please review your question again.";
            return;
        }
        askingGuide = true;
        int session = guideSession;
        AddMessage("You", question);
        guideQuestion.Clear();
        guideStatus.Text = "Waiting for your model…";
        try
        {
            var answer = await RequestAsync("guide.ask", request, TimeSpan.FromMinutes(3));
            if (session != guideSession || closing) return;
            string text = answer.Text("answer");
            // Only literal text is displayed. The model cannot select a page,
            // move the walkthrough, construct a button or execute an action.
            AddMessage("AI suggestion", text);
            int retained = Math.Min(text.Length, 600);
            if (retained > 0 && char.IsHighSurrogate(text[retained - 1])) retained--;
            priorGuideExchange = new(destination, request.Text("topic"), question, text[..retained]);
        }
        catch (Exception exception) when (exception is not OutOfMemoryException and not StackOverflowException)
        {
            if (guideSession == session && !closing)
                AddMessage("Guide", "I couldn’t get a usable answer. Check the saved connection and sharing permissions, or use Ask offline.");
        }
        finally
        {
            askingGuide = false;
            if (guideSession == session && guideStatus.Text == "Waiting for your model…") guideStatus.Text = "";
        }
    }
}
