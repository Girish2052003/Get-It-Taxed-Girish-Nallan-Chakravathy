using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Media;

namespace GetItTaxed.Desktop;

public sealed partial class MainWindow
{
    private readonly CheckBox behaviorConsent = Check("Allow local learning from page choices and action outcomes");
    private readonly CheckBox behaviorBackground = Check("Train eligible learning models while the app is idle");
    private readonly TextBlock behaviorStatus = Hint("Local activity learning is off until you allow it.");
    private readonly TextBlock behaviorSuggestionStatus = Hint("");
    private readonly WrapPanel behaviorSuggestions = new();
    private readonly Button behaviorSave = new() { Content = "Save activity choices", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorForget = new() { Content = "Forget activity learning", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorDismiss = new() { Content = "Hide these suggestions", Margin = new Thickness(0, 5, 8, 0) };
    private readonly ComboBox behaviorJobs = new();
    private readonly TextBlock behaviorJobStatus = Hint("");
    private readonly Button behaviorInspectJobs = new() { Content = "Show pending learning", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorCancelJob = new() { Content = "Cancel selected training job", Margin = new Thickness(0, 5, 8, 0) };
    private bool behaviorInitialized;

    private Control BuildBehaviorPanel()
    {
        behaviorInitialized = true;
        var content = new StackPanel { Spacing = 5 };
        BuildAliaQuickPanel(content);
        content.Children.Add(behaviorStatus);
        var privacy = new StackPanel { Spacing = 5 };
        privacy.Children.Add(behaviorConsent); privacy.Children.Add(behaviorBackground);
        privacy.Children.Add(Hint("Only this app's built-in page and action names, time on a page, and success or failure are used. Form text, passwords, keys and financial values are excluded. Your choices stay local to the saved user workspace."));
        var controls = Row(privacy); controls.Children.Add(behaviorSave); controls.Children.Add(behaviorForget);
        privacy.Children.Add(behaviorJobStatus); privacy.Children.Add(behaviorJobs);
        var jobs = Row(privacy); jobs.Children.Add(behaviorInspectJobs); jobs.Children.Add(behaviorCancelJob);
        content.Children.Add(new Expander { Header = "Activity privacy and background learning", Content = privacy });
        content.Children.Add(behaviorSuggestionStatus); content.Children.Add(behaviorSuggestions);
        foreach (var box in new[] { behaviorConsent, behaviorBackground })
            box.IsCheckedChanged += (_, _) => { if (!behaviorApplying) behaviorDirty = true; };
        behaviorSave.Click += async (_, _) => await RunUiAsync(SaveBehaviorPreferencesAsync, behaviorSave);
        behaviorForget.Click += async (_, _) => await RunUiAsync(ForgetBehaviorAsync, behaviorForget);
        behaviorDismiss.Click += async (_, _) => await RunUiAsync(DismissBehaviorSuggestionsAsync, behaviorDismiss);
        behaviorInspectJobs.Click += async (_, _) => await RunUiAsync(RefreshBackgroundLearningAsync, behaviorInspectJobs);
        behaviorCancelJob.Click += async (_, _) => await RunUiAsync(CancelBackgroundLearningAsync, behaviorCancelJob);
        behaviorJobs.SelectionChanged += (_, _) => RefreshBehaviorAvailability();
        AddHandler(PointerMovedEvent, (_, _) => NoteApplicationInput(), RoutingStrategies.Tunnel, handledEventsToo: true);
        AddHandler(PointerPressedEvent, (_, _) => NoteApplicationInput(), RoutingStrategies.Tunnel, handledEventsToo: true);
        AddHandler(KeyDownEvent, (_, _) => NoteApplicationInput(), RoutingStrategies.Tunnel, handledEventsToo: true);
        Activated += (_, _) => NoteApplicationInput();
        return new Border { Child = content, Padding = new Thickness(12), Margin = new Thickness(0, 0, 0, 12),
            CornerRadius = new CornerRadius(8), Background = Brushes.White };
    }

    private IEnumerable<string> BehaviorAvailablePages() => pages.Keys;
    private IEnumerable<string> BehaviorInstalledModels() => installedModels.ItemsSource?.Cast<object>().OfType<string>() ?? [];

    private void RenderBehaviorSuggestions(IEnumerable<string> offered)
    {
        behaviorSuggestions.Children.Clear();
        foreach (string action in offered)
        {
            string? name = BehaviorAvailablePages().FirstOrDefault(name => action == "navigate_" + BehaviorPages[name]);
            if (name is null) continue;
            var button = new Button { Content = name, Margin = new Thickness(0, 5, 8, 0), IsEnabled = ready && !closing };
            button.Click += async (_, _) => await RunUiAsync(() => ChooseBehaviorSuggestionAsync(action), button);
            behaviorSuggestions.Children.Add(button);
        }
        if (behaviorSuggestions.Children.Count > 0) behaviorSuggestions.Children.Add(behaviorDismiss);
        else behaviorSuggestionStatus.Text = "";
    }

    private void RefreshBehaviorAvailability()
    {
        if (!behaviorInitialized) return;
        bool available = ready && !closing && behaviorLoaded && !behaviorSaving;
        behaviorConsent.IsEnabled = behaviorBackground.IsEnabled = behaviorSave.IsEnabled = available;
        behaviorForget.IsEnabled = available;
        behaviorInspectJobs.IsEnabled = available;
        behaviorJobs.IsEnabled = available;
        behaviorCancelJob.IsEnabled = available && behaviorJobs.SelectedItem is BehaviorTrainingJob job
            && job.Value.Text("state") is "queued" or "deferred" or "running";
        foreach (var button in behaviorSuggestions.Children.OfType<Button>()) button.IsEnabled = available && behaviorEnabled;
    }
    private Task NavigateBehaviorPageAsync(string name) => NavigateAsync(name);
    private Task<bool> ConfirmForgetBehaviorAsync() => ConfirmAsync("Forget local activity learning",
        "Forget this user's saved activity examples and the preference models learned from them? Current audit files, verified audit learning and provider settings stay available.");
}
