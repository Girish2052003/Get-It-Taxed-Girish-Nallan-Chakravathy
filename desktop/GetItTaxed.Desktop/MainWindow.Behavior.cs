using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly CheckBox behaviorConsent = new() { Content = "Allow local learning from page choices and action outcomes" };
    private readonly CheckBox behaviorBackground = new() { Content = "Train eligible learning models while the app is idle" };
    private readonly TextBlock behaviorStatus = new() { Text = "Local activity learning is off until you allow it.", TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock behaviorSuggestionStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly WrapPanel behaviorSuggestions = new();
    private readonly Button behaviorSave = new() { Content = "Save activity choices", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorForget = new() { Content = "Forget activity learning", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorDismiss = new() { Content = "Hide these suggestions", Margin = new Thickness(0, 5, 8, 0) };
    private readonly ComboBox behaviorJobs = new();
    private readonly TextBlock behaviorJobStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly Button behaviorInspectJobs = new() { Content = "Show pending learning", Margin = new Thickness(0, 5, 8, 0) };
    private readonly Button behaviorCancelJob = new() { Content = "Cancel selected training job", Margin = new Thickness(0, 5, 8, 0) };
    private bool behaviorInitialized;

    private void InitializeBehavior()
    {
        behaviorInitialized = true;
        var content = new StackPanel();
        BuildAliaQuickPanel(content);
        content.Children.Add(behaviorStatus);
        var privacy = new StackPanel { Margin = new Thickness(0, 8, 0, 4) };
        privacy.Children.Add(behaviorConsent); privacy.Children.Add(behaviorBackground);
        privacy.Children.Add(new TextBlock
        {
            Text = "The app can remember which pages you visit, how long you stay and which actions work. It leaves out typed text, passwords, keys and financial figures. This history stays on your computer.",
            TextWrapping = TextWrapping.Wrap, Style = (Style)FindResource("Hint"), Margin = new Thickness(0, 5, 0, 2)
        });
        var controls = new WrapPanel(); controls.Children.Add(behaviorSave); controls.Children.Add(behaviorForget); privacy.Children.Add(controls);
        privacy.Children.Add(behaviorJobStatus); privacy.Children.Add(behaviorJobs);
        var jobs = new WrapPanel(); jobs.Children.Add(behaviorInspectJobs); jobs.Children.Add(behaviorCancelJob); privacy.Children.Add(jobs);
        content.Children.Add(new Expander { Header = "What the app can learn", Content = privacy });
        // The page guide hosts suggestions. Activity controls stay under Learning.
        BehaviorHost.Content = new Border { Child = content, Style = (Style)FindResource("Card"), Margin = new Thickness(0, 8, 0, 0) };
        foreach (var box in new[] { behaviorConsent, behaviorBackground })
        {
            box.Checked += (_, _) => { if (!behaviorApplying) behaviorDirty = true; };
            box.Unchecked += (_, _) => { if (!behaviorApplying) behaviorDirty = true; };
        }
        behaviorSave.Click += async (_, _) => await ExecuteUiAsync(SaveBehaviorPreferencesAsync, behaviorSave);
        behaviorForget.Click += async (_, _) => await ExecuteUiAsync(ForgetBehaviorAsync, behaviorForget);
        behaviorDismiss.Click += async (_, _) => await ExecuteUiAsync(DismissBehaviorSuggestionsAsync, behaviorDismiss);
        behaviorInspectJobs.Click += async (_, _) => await ExecuteUiAsync(RefreshBackgroundLearningAsync, behaviorInspectJobs);
        behaviorCancelJob.Click += async (_, _) => await ExecuteUiAsync(CancelBackgroundLearningAsync, behaviorCancelJob);
        behaviorJobs.SelectionChanged += (_, _) => RefreshBehaviorAvailability();
        PreviewMouseMove += (_, _) => NoteApplicationInput();
        PreviewKeyDown += (_, _) => NoteApplicationInput();
        PreviewMouseDown += (_, _) => NoteApplicationInput();
        Activated += (_, _) => NoteApplicationInput();
        RefreshBehaviorAvailability();
    }

    // Permission management is never learned or recommended as a routine action.
    private IEnumerable<string> BehaviorAvailablePages() => pages.Keys.Where(BehaviorPages.ContainsKey);
    private IEnumerable<string> BehaviorInstalledModels() => localInstalledModels?.ItemsSource?.Cast<object>().OfType<string>() ?? [];

    private void RenderBehaviorSuggestions(IEnumerable<string> actions)
    {
        behaviorSuggestions.Children.Clear();
        foreach (string action in actions)
        {
            string? name = BehaviorAvailablePages().FirstOrDefault(name => action == "navigate_" + BehaviorPages[name]);
            if (name is null) continue;
            var button = new Button { Content = PageCaption(name), Margin = new Thickness(0, 5, 8, 0), IsEnabled = ready && !closing };
            button.Click += async (_, _) => await ExecuteUiAsync(() => ChooseBehaviorSuggestionAsync(action), button);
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
        foreach (var item in behaviorSuggestions.Children.OfType<Button>()) item.IsEnabled = available && behaviorEnabled;
    }

    private async Task NavigateBehaviorPageAsync(string name)
    {
        if (!pages.ContainsKey(name)) return;
        foreach (var radio in LogicalDescendants(this).OfType<RadioButton>())
            if (radio.Tag is string tag && tag == name) { radio.IsChecked = true; break; }
        // The native navigation event owns normal view switching and refresh.
        await Task.CompletedTask;
    }

    private static IEnumerable<DependencyObject> LogicalDescendants(DependencyObject parent)
    {
        foreach (object value in LogicalTreeHelper.GetChildren(parent))
            if (value is DependencyObject child)
            {
                yield return child;
                foreach (var descendant in LogicalDescendants(child)) yield return descendant;
            }
    }

    private Task<bool> ConfirmForgetBehaviorAsync() => Task.FromResult(MessageBox.Show(this,
        "Forget this user's saved activity examples and the preference models learned from them? Current audit files, verified audit learning and provider settings stay available.",
        "Forget local activity learning", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes);
}
